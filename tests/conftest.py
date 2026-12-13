import os
import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from redis.asyncio import Redis

from src.cache.semantic_cache import Encoder, SemanticCache
from src.main import Settings, create_app


@pytest.fixture(scope="session")
def enc():
    return Encoder()


@pytest.fixture
def url():
    return os.getenv(
        "TEST_REDIS_URL", os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    )


@pytest.fixture
async def cache(enc, url):
    db = Redis.from_url(url, protocol=2)
    cache = SemanticCache(db, enc, scope=uuid.uuid4().hex)
    await cache.setup()
    yield cache
    await db.execute_command("FT.DROPINDEX", cache.index, "DD")
    await db.aclose()


@pytest.fixture
def client(url, enc):
    cfg = Settings(
        _env_file=None,
        redis_url=url,
        openai_api_key="",
        langfuse_project_id="",
        langfuse_secret_key="",
        langfuse_public_key="",
        app_password="",
        semantic_cache_threshold=0.95,
    )
    app = create_app(cfg, scope=uuid.uuid4().hex)
    with patch("src.main.Encoder", return_value=enc), TestClient(app) as c:
        c.exporter = InMemorySpanExporter()
        app.state.provider.add_span_processor(SimpleSpanProcessor(c.exporter))
        yield c
        cache = app.state.cache
        c.portal.call(cache.db.execute_command, "FT.DROPINDEX", cache.index, "DD")
        c.portal.call(cache.db.delete, cache.index + "stats")
