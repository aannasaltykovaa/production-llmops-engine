# Production LLMOps Engine

A FastAPI operations assistant with Redis vector search, an interactive web console and OpenTelemetry export to Langfuse. It uses fictional IT policies and mock tools. The same application serves the UI and API on port 8000.

## Quick start on a Mac

Start Docker Desktop and open the extracted project folder in VS Code. In Terminal, run each line separately. Copy the template only once.

```bash
cp -n .env.example .env
docker compose up --build -d
docker compose ps
curl -f http://localhost:8000/health
```

Open [the console](http://localhost:8000). The first build downloads Python packages and about 87 MB of model files. Allow time for both services to become healthy. If startup fails, check `docker compose logs --tail=60 api redis`. The example mode works with empty keys and returns local tool text. Live generation and the hosted trace view need the settings below.

## Credentials and configuration

Edit the root .env in VS Code. Save it and run `docker compose up -d --force-recreate api`. Keep .env out of Git and screen recordings. A local file is sufficient for the demo. Restrict it with `chmod 600 .env` on a VM.

| Variable | Purpose |
| --- | --- |
| OPENAI_API_KEY | A funded OpenAI project key enables live completions. Empty selects the local example. |
| MODEL | Defaults to gpt-4o-mini. Use a model supporting temperature and Chat Completions. |
| INPUT_PER_MILLION, OUTPUT_PER_MILLION | Example USD rates of 0.15 and 0.60 per million tokens. Confirm rates for the chosen account and model before reporting costs. |
| REDIS_URL | Compose uses redis://redis:6379/0. Use a dedicated Redis Stack database with Search enabled. |
| SEMANTIC_CACHE_THRESHOLD | Minimum similarity between 0 and 1. Default 0.95. |
| LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY | Create both in the Langfuse project settings. |
| LANGFUSE_PROJECT_ID | Project ID following /project/ in the dashboard URL. Supply it with both keys or leave all three blank. |
| LANGFUSE_HOST | HTTPS origin for the same project, e.g. https://cloud.langfuse.com or https://us.cloud.langfuse.com. Omit /project and API paths. |
| APP_PASSWORD | Optional for localhost. Cloud override requires a strong unique ASCII password for HTTP Basic user ops. |
| DOMAIN | Cloud only. Add a DNS hostname without a scheme to .env for the Caddy proxy. |

Use sample data. Live mode sends the prompt and tool text to OpenAI. The hosted exporter sends approved FAQ text and metadata to Langfuse. Use random session IDs. No API keys belong in a browser form. Open /health to see which generation mode and export configuration are active. Verify actual delivery in the dashboard.

## Architecture

```mermaid
flowchart TD
 U[Browser] --> L[Cloud HTTPS load balancer or Caddy]
 L --> A[FastAPI agent run]
 A --> G{Shared public FAQ?}
 G -->|Yes| E[Local MiniLM embedding]
 E --> R{Redis HNSW search}
 R -->|Hit| H[Return cached reply]
 R -->|Miss| T[Route and dispatch tool]
 G -->|Bypass| T
 T --> M[OpenAI or local example]
 M --> C[Update cache if eligible]
 H --> B[Browser response and metrics]
 C --> B
 A -. root .-> O[OpenTelemetry batch exporter]
 R -. lookup .-> O
 T -. tool .-> O
 M -. generation .-> O
 O --> F[Hosted Langfuse]
```

- src/main.py validates requests, manages startup, checks Redis connectivity and index health, and exposes /metrics. src/app.html provides the console, bypass switch, running totals, waterfall and dashboard link.
- src/agent/backend.py runs a rule-based dispatcher, then passes results from src/agent/tools.py to the model on a live miss. The time tool reads UTC. The status tool returns simulated data. Unknown requests get a clarification prompt.
- src/telemetry/tracing.py runs the asynchronous OTLP/HTTP batch exporter inside the API service. Its active spans follow the async request. Each response includes a 32-character trace ID. Open Trace details to follow that ID into the configured project. Allow a few seconds for export and sign in if prompted.
- Dockerfile uses a Python 3.11 builder and uv.lock. download.py verifies SHA-256 hashes for the [MiniLM tokenizer and ONNX model](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) before installation. The runtime uses UID 10001 and read-only application files. Compose waits for Redis health, stores append-only data in a named volume and isolates port 6379 on a private network. Only the API has outbound access to the hosted services. Its local port binds to loopback. The optional cloud proxy publishes HTTPS.

## Cache behavior and measurements

The cache is deliberately limited to the three public runbook topics in src/cache/semantic_cache.py. It accepts the example questions and approved wording variants. Domain normalization expands k8s and maps equivalent phrases before embedding. Unknown, time-dependent, user-specific and variable-temperature queries bypass shared storage. A generic question about resetting a password can be public. Mark account-specific requests personalized=true. Force refresh skips lookup and overwrites an eligible answer after successful generation. Increment the ops-v1 scope when changing runbooks or prompts.

MiniLM mean-pools a single unpadded input, then L2-normalizes its 384 float32 values. An in-process LRU reuses vectors and startup warms the examples. Redis stores one hash per topic with a 24-hour TTL using a transaction. HNSW has M=16 neighboring links per upper layer and efConstruction=200 construction candidates. KNN returns the closest vector. Cosine similarity is the normalized dot product, equal to 1 minus Redis cosine distance. A hit requires the same topic and similarity at least 0.95, equivalent to distance at most 0.05. An unrelated result never supplies reply text.

The staging, password and leave development pairs scored 0.9960, 0.9956 and 0.9767 after normalization. The smoke test checks a warm backend hit under 25 ms. Browser latency also includes network travel. Larger workloads and new phrasing require separate evaluation. See audit/ for the measured examples.

Reported generation cost equals (input tokens × input rate + output tokens × output rate) / 1,000,000. Hits use zero generation tokens. Redis counters cover successful requests across sessions for the current namespace. Estimated savings use the cached generation cost and elapsed time before its cache write, less the hit processing time, floored at zero. Local mode has zero model charges.

## Verify the workflow

1. Start with a fresh topic and Force Cache Bypass off. Send “How do I request access to the staging Kubernetes cluster?” A cold request should show MISS. A previously used topic may already be warm.
2. Send “What is the procedure to get permissions for the staging k8s environment?” Look for HIT, similarity, tokens saved and zero generation cost.
3. Check Force Cache Bypass and submit again. Look for BYPASS and a new tool and generation span. Uncheck it. Ask “What is the time right now?” to verify automatic bypass.
4. Open Trace details after each request. In Langfuse, inspect the root, cache lookup, embedding, routing, tool, generation and update as applicable. Compare usage with the console. Save a sanitized screenshot or a shared trace URL for submission.

```bash
docker compose exec api pytest -v
curl -f http://localhost:8000/health
curl -f http://localhost:8000/metrics
curl -f http://localhost:8000/api/chat -H 'Content-Type: application/json' -d '{"message":"How do I reset my password?","session_id":"demo1","force_refresh":false}'
```

With authentication enabled, add `-u ops` to curl and enter the password when prompted. The tests create unique temporary indexes on Redis Stack and remove them on teardown. The suite uses real embeddings and RediSearch, a mock completion and a loopback OTLP receiver. To run without Docker, provide a running Redis Stack instance, run `uv sync --frozen`, `uv run python download.py`, export REDIS_URL pointing to that instance and run `uv run pytest -v` or `uv run uvicorn src.main:app`. Stop the local stack using `docker compose down`. The named volume persists.

## Cloud VM deployment

Use a Linux VM with Docker Engine and the Compose plugin, e.g. an EC2 Ubuntu VM. Allow inbound TCP 80 and 443, restrict SSH to the administrator's IP and point a DNS A record at the VM. Keep 6379 and 8000 private. Use a dedicated demo account with a spending limit. The example uses a single host, so VM failure interrupts service.

Clone the repository onto the VM, enter its directory and create the secrets file there. Fill in the live keys, Langfuse project details, APP_PASSWORD and DOMAIN before starting.

```bash
cp -n .env.example .env
chmod 600 .env
nano .env
docker compose -f docker-compose.yml -f cloud.yml up --build -d
docker compose -f docker-compose.yml -f cloud.yml ps
docker compose exec api pytest -v
```

Caddy requests a certificate for DOMAIN. Replace the hostname in these commands with the actual domain.

```bash
curl -f https://ops.example.com/health
curl -u ops -f https://ops.example.com/metrics
```

Open the HTTPS URL with the ops credentials and repeat the workflow above. Confirm the live miss, hit and trace link before recording. Share access privately through the course's approved channel. Use `docker compose -f docker-compose.yml -f cloud.yml down` to stop the cloud stack.

## Audit summary

The draft stripped identifying digits, missed paraphrases and inherited a trace sampling policy that dropped a test trace. The revised implementation preserves identifiers for bypass decisions, normalizes domain synonyms and records every demo trace. See [the prompt and audit log](ai_prompt_log.md) for the evidence, code changes and validation limits. Fill in [the submission template](submission_template.md) after publishing.
