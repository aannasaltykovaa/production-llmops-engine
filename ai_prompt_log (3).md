# AI assistance and implementation audit

## Suggested initial prompt from Step 2

```text
You are a Principal AI Platform and LLMOps Infrastructure Architect.
Build a production-grade, containerized LLMOps service in Python 3.11+ featuring distributed tracing with Langfuse, an in-memory semantic cache using Redis Vector
Similarity Search, and a FastAPI backend.
Architecture & Requirements:
 1. Semantic Cache (src/cache/semantic_cache.py):
 - Ingest user query strings, generate dense embeddings using `text-embedding-3-small` or `sentence-transformers/all-MiniLM-L6-v2`.
 - Connect to Redis. Implement index creation with RediSearch vector indexing (HNSW or FLAT index, COSINE distance metric).
 - Method `get(query_text: str) -> Optional[dict]`:
  * Embed query; run KNN vector query against Redis.
  * If nearest neighbor cosine similarity >= 0.95 (distance <= 0.05), return cached response payload with metadata: `{"cached": True, "similarity": float, "response": str,
"tokens_saved": int}`.
 - Method `set(query_text: str, response_text: str, tokens_used: int, ttl: int = 86400)`:
  * Store embedding vector, text, and response with a 24-hour TTL.
 2. Distributed Tracing (src/telemetry/tracing.py):
 - Initialize Langfuse (or OpenTelemetry) client.
 - Instrument the agent workflow:
  * Root Trace: User Session ID, input prompt, metadata (cache hit vs miss).
  * Child Span 1: "Semantic Cache Lookup" (records duration, score, hit/miss status).
  * Child Span 2: "LLM Generation" (records model name, input/output token counts, calculated USD cost, latency).
  * Child Span 3: "Tool Execution" (records tool name, arguments, and return payload).
 3. FastAPI Backend (src/main.py):
 - Endpoint `POST /api/chat`: Ingests `{"message": str, "session_id": str, "force_refresh": bool}`.
 - Checks semantic cache (unless `force_refresh=True`).
 - If hit: emits trace with cache metadata and returns response in <25ms.
 - If miss: invokes LLM agent, stores result in semantic cache, logs full waterfall trace, and returns response.
 - Endpoint `GET /health`: Checks Redis connection and returns system status.
 4. Containerization:
 - Provide a multi-stage `Dockerfile` for the Python FastAPI application using `uv`.
 - Provide a `docker-compose.yml` orchestrating:
  * `api`: The FastAPI backend running on port 8000.
  * `redis`: Official `redis/redis-stack-server:latest` (with RediSearch enabled) on port 6379 with persistent volume.
Provide clean, modular, production-ready code split across the designated files.
```

## Initial output

The first implementation created an asynchronous Redis cache with 384-dimensional MiniLM vectors, a FastAPI request handler, a tool dispatcher and OpenTelemetry spans. The first versions of the affected modules are in [the cache draft](audit/before.txt) and [the tracing draft](audit/tracing-before.txt). The [patch](audit/fixes.diff) records the functional changes before formatting.

## Finding 1 — Numeric details disappeared from cache checks

The first pass removed every character except lowercase letters and spaces. When tested with “How do I reset my password? 123456”, it returned the public password topic. This could put a private request and its original text into the shared cache. The last line of [the probe](audit/probe.txt) shows that classification.

```diff
- return re.sub(r"[^a-z ]","",q.lower()).strip()
+ return " ".join(q.lower().split()).removesuffix("?")
```

The final check keeps digits and other identifying details, normalizes a short list of known phrases and requires a full approved topic match. The operation bypasses both cache reads and writes for unknown or personalized requests. The private-input tests include a numeric suffix, email, clock, order and service status.

## Finding 2 — Paraphrases missed the 0.95 threshold

The initial implementation embedded raw questions. MiniLM gave the staging pair 0.7402, the password pair 0.8956 and the leave pair 0.9273. The probe also tried adding shared prefixes. Those experimental scores are excluded from the final measurements because repeating common text can inflate similarity.

```diff
- return await asyncio.to_thread(self.encoder.encode,q)
+ return await asyncio.to_thread(self.encoder.encode,canonical(q))
```

The revised code expands domain terms such as k8s and normalizes phrases like “get permissions for”. Redis still measures the actual cosine distance between distinct vectors. The three sample pairs scored 0.9960, 0.9956 and 0.9767. These are development examples used to tune the mappings. Generalization to unseen questions needs an independent dataset.

## Finding 3 — The trace exporter received no root span

The initial integration run passed 14 tests and failed the context check with a missing Agent run span. The in-memory exporter received an empty batch despite a trace ID. The environment selected ratio sampling. A sampled-out trace can still have an ID. This observation indicated a sampling problem rather than evidence of orphaned children.

```diff
- provider=TracerProvider(resource=Resource.create({"service.name":"operations-assistant"}))
+ provider=TracerProvider(sampler=ALWAYS_ON,resource=Resource.create({"service.name":"operations-assistant"}))
```

The classroom build records every request. Nested context managers keep lookup, routing, tool and generation spans under the active root across awaits. The test compares actual parent span IDs, checks token charges and verifies the hit skips generation. Full sampling increases telemetry volume.

## Additional audit and verification

- **Distance.** The draft already used one minus cosine distance. The final version bounds floating point noise and requires a matching topic and inclusive threshold. A boundary test moves the cutoff just above the observed score and verifies a miss.
- **Refresh and dynamic state.** A forced public refresh skips the read and replaces an eligible entry. Clock, status, personalized and positive-temperature requests skip storage. The live model and local examples use distinct namespaces.
- **Secrets and permissions.** The runtime uses UID 10001. Only the source, tests, model and build dependencies enter the final image. Ignore files exclude local secrets and environments. Credentials belong in runtime settings. Only public FAQ text enters trace input and output. Session IDs must be opaque.
- **Test transport.** An early test patched an HTTP method the exporter did not use and received HTTP 405 from example.org using dummy values. The replacement sends a real OTLP batch to a temporary loopback HTTP receiver and decodes the protobuf.
- **Evidence.** See [first test failure](audit/initial-tests.txt), [final pytest output](audit/final-tests.txt) and [browser run](audit/browser.txt). The tests used real Redis Stack and ONNX embeddings, mocked OpenAI responses and a local OTLP receiver. These logs cover development verification. The later Docker and OpenAI run on the Mac is recorded below.


## Finding 4 — Hosted Langfuse rejected the trace export

During the local Docker demo on macOS, Redis and the API started, and the application returned HTTP 200 for chat requests. A cache-bypass request reached gpt-4o-mini and showed 58 input tokens, 22 output tokens and the model-generation span in the local Trace inspector. The container test suite reported 22 passing tests in 2.07 seconds.

The API logs repeatedly showed `Failed to export spans batch code: 401, reason: Unauthorized`. After the host was set to the US region shown in the browser, a new trace link opened the intended project and displayed `Trace not found`. The local trace ID and generated link establish that the app created a trace. Successful delivery has to be verified separately in Langfuse.

The original exporter used Basic authentication with the public and secret keys. During troubleshooting, a Bearer-token header, project ID header and ingestion-version header were suggested for the hosted endpoint, followed by a Docker rebuild. A subsequent log still showed 401. The exact authentication cause remains unconfirmed. The earlier automated OTLP test used a loopback receiver and verified transport and encoding without testing Langfuse account credentials.

**Demo scope.** The recording uses localhost and the built-in Trace inspector to show cache status, span timing, model usage and estimated cost. Hosted trace export remains unresolved. A public cloud deployment was not demonstrated. This documentation update records the observed results and leaves the code unchanged.
