import asyncio
import hashlib
import json
import re
from functools import lru_cache

import numpy as np
import onnxruntime as ort
from redis.exceptions import ResponseError
from tokenizers import Tokenizer

# Public runbook topics only. Other requests always bypass the shared cache.
topics = {
    "staging": (
        "How do I request access to the staging Kubernetes cluster?",
        "What is the procedure to get permissions for the staging k8s environment?",
    ),
    "password": (
        "How do I reset my password?",
        "What are the steps to change my login password?",
    ),
    "vacation": (
        "How do I request vacation leave?",
        "What is the procedure for requesting vacation leave?",
    ),
}


def normalize(q):
    return " ".join(q.lower().split()).removesuffix("?")


def canonical(q):
    text = normalize(q)
    for old, new in [
        ("what is the procedure to", "how to"),
        ("what are the steps to", "how can i"),
        ("get permissions for", "request access to"),
        ("k8s", "kubernetes"),
        ("staging kubernetes environment", "staging kubernetes cluster"),
        ("change my login password", "reset my password"),
        ("what is the procedure for requesting", "how do we request"),
    ]:
        text = text.replace(old, new)
    return text


def topic(q):
    text = canonical(q)
    for name, (example, _) in topics.items():
        if re.sub(r"^how (can i|do we|to) ", "how do i ", text) == canonical(example):
            return name
    return None


class Encoder:
    def __init__(self):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.model = ort.InferenceSession(
            "models/model.onnx", options, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = Tokenizer.from_file("models/tokenizer.json")

    @lru_cache(maxsize=256)
    def encode(self, q):
        t = self.tokenizer.encode(q)
        inputs = {
            name: np.array([v], dtype=np.int64)
            for name, v in zip(
                ("input_ids", "attention_mask", "token_type_ids"),
                (t.ids, t.attention_mask, t.type_ids),
            )
        }
        vector = self.model.run(None, inputs)[0][0].mean(axis=0)
        return (vector / np.linalg.norm(vector)).astype("<f4").tobytes()


class SemanticCache:
    def __init__(self, db, encoder, threshold=0.95, scope="default", tracer=None):
        self.tracer = tracer
        self.db, self.encoder, self.threshold = db, encoder, threshold
        self.index = "ops" + hashlib.sha256(scope.encode()).hexdigest()[:16]
        self.prefix = self.index + ":"

    async def setup(self):
        try:
            await self.db.execute_command(
                "FT.CREATE",
                self.index,
                "ON",
                "HASH",
                "PREFIX",
                1,
                self.prefix,
                "SCHEMA",
                "embedding",
                "VECTOR",
                "HNSW",
                10,
                "TYPE",
                "FLOAT32",
                "DIM",
                384,
                "DISTANCE_METRIC",
                "COSINE",
                "M",
                16,
                "EF_CONSTRUCTION",
                200,
            )
        except ResponseError as exc:
            if "index already exists" not in str(exc).lower():
                raise

    async def vector(self, q):
        from contextlib import nullcontext

        from src.telemetry.tracing import step

        with (
            step(self.tracer, "Embedding Generation") if self.tracer else nullcontext()
        ):
            return await asyncio.to_thread(self.encoder.encode, canonical(q))

    async def get(self, query_text):
        name = topic(query_text)
        if not name:
            return None
        v = await self.vector(query_text)
        rows = await self.db.execute_command(
            "FT.SEARCH",
            self.index,
            "*=>[KNN 1 @embedding $v AS dist]",
            "PARAMS",
            2,
            "v",
            v,
            "SORTBY",
            "dist",
            "RETURN",
            3,
            "dist",
            "payload",
            "topic",
            "DIALECT",
            2,
        )
        if not rows[0] or not rows[2]:
            return None
        row = dict(zip(rows[2][::2], rows[2][1::2]))
        score = max(-1.0, min(1.0, 1 - float(row[b"dist"])))
        hit = score >= self.threshold and row[b"topic"].decode() == name
        return dict(
            cached=hit, similarity=score, **(json.loads(row[b"payload"]) if hit else {})
        )

    async def set(self, query_text, response_text, tokens_used, ttl=86400, **details):
        name = topic(query_text)
        if not name:
            return
        key = self.prefix + name
        data = dict(response=response_text, tokens_saved=tokens_used, **details)
        mapping = {
            "embedding": await self.vector(query_text),
            "topic": name,
            "text": query_text,
            "payload": json.dumps(data),
        }
        async with self.db.pipeline(transaction=True) as pipe:
            pipe.hset(key, mapping=mapping)
            pipe.expire(key, ttl)
            await pipe.execute()
