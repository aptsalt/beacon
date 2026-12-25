"""Retrieval layer: embed → cosine retrieve → rerank. Falls back to keyword
scoring when no Cohere key is present, and returns nothing when nothing matches."""
import json
import os
import re
from functools import lru_cache

import config
import numpy as np
from cohere_client import get_client
from connectors import Doc, docs_for

_CACHE_PATH = os.path.join(os.path.dirname(__file__), ".embed_cache.json")


_STOPWORDS = frozenset(
    "a about an and any are as at be by can could do does for from get has have here how i if in is it its "
    "just me my not of on or our should so tell that the their there this to us was we what when where "
    "which who why will with would you your".split()
)


def _terms(text: str) -> set[str]:
    """Lowercased content words, with a trailing plural "s" ignored."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w.rstrip("s") for w in words if len(w) > 1 and w not in _STOPWORDS}


def keyword_score(query: str, text: str) -> float:
    """Share of the query's content words found in `text`."""
    q = _terms(query)
    return len(q & _terms(text)) / len(q) if q else 0.0


# ── Embedding cache (so we don't re-embed the corpus every request) ──────────
def _load_cache() -> dict:
    try:
        with open(_CACHE_PATH) as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cache(cache: dict) -> None:
    try:
        with open(_CACHE_PATH, "w") as f:
            json.dump(cache, f)
    except Exception:
        pass


@lru_cache(maxsize=1)
def _corpus_embeddings() -> dict[str, list[float]]:
    """Embed every doc once (cached on disk by doc id + model)."""
    if not config.HAS_KEY:
        return {}
    from connectors import ALL_DOCS

    cache = _load_cache()
    key_prefix = config.EMBED_MODEL
    missing = [d for d in ALL_DOCS if f"{key_prefix}:{d['id']}" not in cache]
    if missing:
        co = get_client()
        resp = co.embed(
            texts=[d["text"] for d in missing],
            model=config.EMBED_MODEL,
            input_type="search_document",
            embedding_types=["float"],
        )
        vecs = resp.embeddings.float_
        for d, v in zip(missing, vecs, strict=False):
            cache[f"{key_prefix}:{d['id']}"] = v
        _save_cache(cache)
    return {d["id"]: cache[f"{key_prefix}:{d['id']}"] for d in ALL_DOCS}


def retrieve(query: str, connector: str | None = None) -> list[Doc]:
    """Return the top reranked docs for a query, scoped to a connector if given."""
    pool = docs_for(connector)
    if not pool:
        return []

    if not config.HAS_KEY:
        scored = [(keyword_score(query, d["title"] + " " + d["text"]), d) for d in pool]
        matches = sorted((sd for sd in scored if sd[0] > 0), key=lambda sd: sd[0], reverse=True)
        return [d for _, d in matches[: config.RERANK_K]]  # nothing matched: say so, don't guess

    co = get_client()
    # 1) semantic retrieve via embeddings
    emb = _corpus_embeddings()
    q = co.embed(texts=[query], model=config.EMBED_MODEL, input_type="search_query",
                 embedding_types=["float"]).embeddings.float_[0]
    qv = np.array(q)
    scored = []
    for d in pool:
        v = emb.get(d["id"])
        if v is None:
            continue
        dv = np.array(v)
        cos = float(np.dot(qv, dv) / (np.linalg.norm(qv) * np.linalg.norm(dv) + 1e-9))
        scored.append((cos, d))
    scored.sort(key=lambda x: x[0], reverse=True)
    candidates = [d for _, d in scored[: config.RETRIEVE_K]] or pool[: config.RETRIEVE_K]

    # 2) rerank for precision
    try:
        rr = co.rerank(
            query=query,
            documents=[d["title"] + ". " + d["text"] for d in candidates],
            model=config.RERANK_MODEL,
            top_n=config.RERANK_K,
        )
        return [candidates[r.index] for r in rr.results]
    except Exception:
        return candidates[: config.RERANK_K]
