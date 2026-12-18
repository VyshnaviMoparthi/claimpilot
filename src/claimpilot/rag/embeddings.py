"""Embedding providers.

- OpenAIEmbedder: production (text-embedding-3-small, 1536 dims).
- HashingEmbedder: deterministic, offline, free. Used in tests/CI and when no API key is set,
  so the whole pipeline runs without network access. Quality is lexical only; the hybrid
  retriever's keyword search carries most of the weight in that mode.
"""
from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

from ..config import settings

DIM = 1536
_TOKEN = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    name = "hashing-v1"

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            toks = _TOKEN.findall(t.lower())
            feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
            v = [0.0] * DIM
            for f in feats:
                h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
                v[h % DIM] += 1.0 if (h >> 63) & 1 else -1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


class OpenAIEmbedder:
    def __init__(self, model: str | None = None):
        from openai import OpenAI
        self.client = OpenAI(api_key=settings.openai_api_key, max_retries=3, timeout=30)
        self.name = model or settings.embedding_model

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), 100):  # batch to stay under request limits
            resp = self.client.embeddings.create(model=self.name, input=texts[i:i + 100], dimensions=DIM)
            out.extend(d.embedding for d in resp.data)
        return out


class GoogleEmbedder:
    """Gemini embeddings (free tier available). Output dimension pinned to 1536 to match the schema."""

    def __init__(self, model: str | None = None):
        from langchain_google_genai import GoogleGenerativeAIEmbeddings
        model = model or settings.google_embedding_model
        self.name = model
        self.client = GoogleGenerativeAIEmbeddings(model=model, google_api_key=settings.google_api_key)

    def embed(self, texts: list[str]) -> list[list[float]]:
        vecs = self.client.embed_documents(texts, output_dimensionality=DIM)
        out = []
        for v in vecs:  # re-normalize: truncated Gemini vectors are not unit length
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


def get_embedder() -> Embedder:
    p = settings.embedding_provider
    if p == "openai":
        return OpenAIEmbedder()
    if p == "google":
        return GoogleEmbedder()
    return HashingEmbedder()
