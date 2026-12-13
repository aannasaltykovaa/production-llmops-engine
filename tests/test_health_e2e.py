from src.cache.semantic_cache import topics


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["redis"]


def test_latency(client):
    for q in topics["staging"]:
        result = client.post("/api/chat", json={"message": q}).json()
    assert result["cached"] and result["latency_ms"] < 25
    assert client.get("/metrics").json()["hit_rate"] == 50
    print("Warm backend hit (ms)", result["latency_ms"])


def test_invalid(client):
    assert client.post("/api/chat", json={"message": " "}).status_code == 422


def test_home(client):
    assert "Force Cache Bypass" in client.get("/").text


def test_access(client):
    from pydantic import SecretStr

    client.app.state.cfg.app_password = SecretStr("unit-test")
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", auth=("ops", "unit-test")).status_code == 200


def test_redis_unavailable(client):
    from unittest.mock import AsyncMock, patch

    from redis.exceptions import ConnectionError

    with patch.object(
        client.app.state.cache.db, "ping", AsyncMock(side_effect=ConnectionError())
    ):
        assert client.get("/health").status_code == 503
