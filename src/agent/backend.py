import json
import re
from time import perf_counter

from src.cache.semantic_cache import topic
from src.telemetry.tracing import step, timeline

from .tools import dispatch


async def run(req, app):
    start = perf_counter()
    events = []
    ctx = timeline.set((start, events))
    cfg, tracer, cache = app.cfg, app.tracer, app.cache
    name = topic(req.message)
    eligible = bool(name and not req.temperature and not req.personalized)
    try:
        with step(
            tracer,
            "Agent run",
            **{
                "session.id": req.session_id,
                "langfuse.session.id": req.session_id,
                "langfuse.trace.input": req.message
                if eligible
                else "[private request]",
                "prompt.version": "ops-v1",
            },
        ) as root:
            tid = format(root.get_span_context().trace_id, "032x")
            bypass = req.force_refresh or not eligible
            with step(tracer, "Semantic Cache Lookup") as lookup:
                entry = None if bypass else await cache.get(req.message)
                hit = bool(entry and entry["cached"])
                status = "BYPASS" if bypass else "HIT" if hit else "MISS"
                score = entry["similarity"] if entry else None
                for s in (lookup, root):
                    s.set_attribute("cache.status", status)
                    if score is not None:
                        s.set_attribute("cache.similarity", score)
            tokens_in = tokens_out = 0
            cost = 0.0
            if hit:
                answer = entry["response"]
            else:
                with step(tracer, "Route request") as route:
                    tool = name or (
                        "clock"
                        if re.search(r"\b(time|clock|date)\b", req.message, re.I)
                        else "status"
                        if "status" in req.message.lower()
                        else "help"
                    )
                    route.set_attribute("tool", tool)
                with step(tracer, "Tool Execution") as sp:
                    context = dispatch(tool)
                    sp.set_attributes(
                        {
                            "langfuse.observation.type": "tool",
                            "tool.name": tool,
                            "langfuse.observation.input": json.dumps({"topic": tool}),
                            "langfuse.observation.output": context,
                        }
                    )
                with step(
                    tracer, "LLM Generation" if app.client else "Local example"
                ) as gen:
                    if app.client:
                        response = await app.client.chat.completions.create(
                            model=cfg.model,
                            messages=[
                                {
                                    "role": "system",
                                    "content": "Answer briefly using only this sample operations tool result. "
                                    + context,
                                },
                                {"role": "user", "content": req.message},
                            ],
                            temperature=req.temperature,
                            max_completion_tokens=220,
                        )
                        answer = response.choices[0].message.content
                        if not answer or response.choices[0].finish_reason != "stop":
                            raise RuntimeError("Incomplete response")
                        tokens_in = response.usage.prompt_tokens
                        tokens_out = response.usage.completion_tokens
                        cost = (
                            tokens_in * cfg.input_per_million
                            + tokens_out * cfg.output_per_million
                        ) / 1e6
                        gen.set_attributes(
                            {
                                "langfuse.observation.type": "generation",
                                "gen_ai.request.model": cfg.model,
                                "langfuse.observation.model.name": cfg.model,
                                "gen_ai.usage.input_tokens": tokens_in,
                                "gen_ai.usage.output_tokens": tokens_out,
                                "cost_usd": cost,
                                "langfuse.observation.usage_details": json.dumps(
                                    dict(input=tokens_in, output=tokens_out)
                                ),
                                "langfuse.observation.cost_details": json.dumps(
                                    dict(total=cost)
                                ),
                            }
                        )
                    else:
                        answer = context
                if eligible:
                    with step(tracer, "Cache update"):
                        await cache.set(
                            req.message,
                            answer,
                            tokens_in + tokens_out,
                            base_ms=(perf_counter() - start) * 1000,
                            base_cost=cost,
                        )
            elapsed = (perf_counter() - start) * 1000
            saved = max(0, entry["base_ms"] - elapsed) if hit else 0
            dollars = entry["base_cost"] if hit else 0
            root.set_attributes(
                {
                    "cost_usd": cost,
                    "tokens.input": tokens_in,
                    "tokens.output": tokens_out,
                    "langfuse.trace.output": answer if eligible else "[private reply]",
                }
            )
            url = (
                f"{cfg.langfuse_host.rstrip('/')}/project/{cfg.langfuse_project_id}/traces/{tid}"
                if cfg.langfuse_project_id
                else None
            )
            result = dict(
                response=answer,
                mode=cfg.model if app.client else "Local example",
                cached=hit,
                status=status,
                similarity=score,
                latency_ms=elapsed,
                cost_usd=cost,
                input_tokens=tokens_in,
                output_tokens=tokens_out,
                tokens_saved=entry["tokens_saved"] if hit else 0,
                trace_id=tid,
                trace_url=url,
                spans=events,
            )
            async with cache.db.pipeline(transaction=True) as p:
                for field, value in zip(
                    ["queries", "hits", "saved_ms", "saved_usd"],
                    [1, int(hit), saved, dollars],
                ):
                    p.hincrbyfloat(cache.index + "stats", field, value)
                await p.execute()
            result["latency_ms"] = (perf_counter() - start) * 1000
            return result
    finally:
        timeline.reset(ctx)
