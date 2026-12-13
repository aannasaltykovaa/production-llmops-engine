import asyncio
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBasic
from openai import AsyncOpenAI, OpenAIError
from pydantic import BaseModel, ConfigDict, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError

from src.agent.backend import run
from src.cache.semantic_cache import Encoder, SemanticCache, topics
from src.config import Settings
from src.telemetry.tracing import configure


class Chat(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    message: str = Field(min_length=1, max_length=1500)
    session_id: str = Field(default="guest", pattern="^[A-Za-z0-9_-]{1,64}$")
    force_refresh: bool = False
    personalized: bool = False
    temperature: float = Field(0, ge=0, le=1)


def create_app(cfg=None, scope="ops-v1"):
    cfg = cfg or Settings()

    @asynccontextmanager
    async def lifespan(app):
        st = app.state
        st.cfg = cfg
        st.provider = configure(cfg)
        st.tracer = st.provider.get_tracer("ops")
        key = cfg.openai_api_key.get_secret_value()
        st.client = AsyncOpenAI(api_key=key, timeout=20, max_retries=1) if key else None
        db = Redis.from_url(
            cfg.redis_url, protocol=2, socket_timeout=3, socket_connect_timeout=3
        )
        try:
            st.cache = SemanticCache(
                db,
                Encoder(),
                cfg.semantic_cache_threshold,
                scope + (cfg.model if key else "offline"),
                st.tracer,
            )
            await st.cache.setup()
            for first, second in topics.values():
                await st.cache.vector(first)
                await st.cache.vector(second)
            yield
        finally:
            await db.aclose()
            if st.client:
                await st.client.close()
            await asyncio.to_thread(st.provider.shutdown)

    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def auth(creds=Depends(HTTPBasic(auto_error=False))):
        pwd = cfg.app_password.get_secret_value()
        if pwd and (
            not creds
            or creds.username != "ops"
            or not secrets.compare_digest(pwd.encode(), creds.password.encode())
        ):
            raise HTTPException(401, "Sign in", headers={"WWW-Authenticate": "Basic"})

    @api.get("/")
    async def home(user=Depends(auth)):
        return FileResponse("src/app.html")

    @api.get("/health")
    async def health():
        cache = api.state.cache
        try:
            await cache.db.ping()
            await cache.db.execute_command("FT.INFO", cache.index)
            return {
                "status": "ok",
                "redis": True,
                "model": cfg.model if api.state.client else "Local example",
                "export": bool(cfg.langfuse_project_id),
            }
        except RedisError:
            return JSONResponse({"status": "unavailable", "redis": False}, 503)

    @api.get("/metrics")
    async def metrics(user=Depends(auth)):
        cache = api.state.cache
        m = {
            k.decode(): float(v)
            for k, v in (await cache.db.hgetall(cache.index + "stats")).items()
        }
        n = int(m.get("queries", 0))
        return dict(
            queries=n,
            hit_rate=100 * m.get("hits", 0) / max(n, 1),
            saved_seconds=m.get("saved_ms", 0) / 1000,
            saved_usd=m.get("saved_usd", 0),
        )

    @api.post("/api/chat")
    async def chat(req: Chat, user=Depends(auth)):
        try:
            return await run(req, api.state)
        except RedisError:
            raise HTTPException(503, "Redis unavailable") from None
        except (OpenAIError, RuntimeError):
            raise HTTPException(
                502, "Generation failed. Check the model, key and API balance."
            ) from None

    return api


app = create_app()
