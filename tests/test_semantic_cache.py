import pytest

from src.cache.semantic_cache import topic, topics

q, p = topics["password"]


async def test_exact(cache):
    await cache.set(q, "instructions", 20)
    data = await cache.get(q)
    assert data["cached"] and data["similarity"] > 0.99 and data["tokens_saved"] == 20
    assert 86395 <= await cache.db.ttl(cache.prefix + "password") <= 86400


@pytest.mark.parametrize("pair", topics.values())
async def test_paraphrase(cache, pair):
    await cache.set(pair[0], "instructions", 20)
    data = await cache.get(pair[1])
    print(pair[0], data["similarity"])
    assert data["cached"] and data["similarity"] >= 0.95


async def test_dissimilar(cache):
    await cache.set(q, "instructions", 20)
    data = await cache.get(topics["vacation"][0])
    assert not data["cached"] and data["similarity"] < 0.8 and "response" not in data


@pytest.mark.parametrize(
    "text",
    [
        q + " 123456",
        "What time is it now?",
        "Check my order",
        "status",
        q + " ann@example.com",
    ],
)
def test_private(text):
    assert topic(text) is None


def test_force_refresh(client):
    def send(**options):
        return client.post("/api/chat", json=dict(message=q, **options)).json()

    assert send()["status"] == "MISS"
    assert send()["cached"]
    for flags in [
        dict(force_refresh=True),
        dict(temperature=0.7),
        dict(personalized=True),
    ]:
        row = send(**flags)
        assert row["status"] == "BYPASS" and "Tool Execution" in [
            s["name"] for s in row["spans"]
        ]


async def test_boundary(cache):
    a, b = topics["password"]
    await cache.set(a, "test", 2)
    result = await cache.get(b)
    score = result["similarity"]
    assert 0.95 < score < 1
    cache.threshold = score
    assert (await cache.get(b))["cached"]
    cache.threshold = score + 0.0001
    assert not (await cache.get(b))["cached"]


async def test_expiration(cache):
    import asyncio

    await cache.set(q, "old", 3, ttl=1)
    await asyncio.sleep(1.1)
    assert not await cache.get(q)
