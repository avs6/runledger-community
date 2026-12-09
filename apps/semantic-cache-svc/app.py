"""
Semantic Cache service (PDF gap #1).

Qdrant-backed nearest-neighbour cache over request embeddings, with a MANDATORY scope key
so a cache hit can never cross a tenant / model / knowledge-version / security boundary
(the leakage warning called out in the gap analysis).

Scope key = {tenant, model, system_prompt_hash, knowledge_version, security_scope}
All scope fields are matched EXACTLY as a Qdrant filter; only vectors within the same scope
are eligible for a similarity hit.

Endpoints
---------
GET  /health
POST /lookup {text, scope, threshold?}                         → {hit, score, payload}
POST /store  {text, scope, response, prompt_tokens, ...}       → {stored, id}

Embeddings come from the shared embedding-svc (single model of record); this service never
embeds locally.

Latency (Wave 5.5 #19): Qdrant is called with the async client, so concurrent lookups no
longer serialize behind a blocking call in the event loop; the scope fields and
``expires_at`` have payload indexes, so the filter doesn't scan the collection; one pooled
HTTP client talks to embedding-svc; and recent embeddings are memoized
(``SEMANTIC_CACHE_EMBED_MEMO``, default 4096 texts), so a lookup that misses and the store
that follows embed the text once.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models as qm

QDRANT_URL = os.getenv("QDRANT_URL", "http://runledger-qdrant:6333")
EMBEDDING_SVC_URL = os.getenv("EMBEDDING_SVC_URL", "http://runledger-embedding-svc:8100")
COLLECTION = os.getenv("SEMANTIC_CACHE_COLLECTION", "semantic_cache")
DEFAULT_THRESHOLD = float(os.getenv("SEMANTIC_CACHE_THRESHOLD", "0.95"))
DEFAULT_TTL_SECONDS = int(os.getenv("SEMANTIC_CACHE_TTL_SECONDS", str(24 * 3600)))
VECTOR_DIM = int(os.getenv("EMBEDDING_DIM", "384"))  # bge-small-en-v1.5
EMBED_MEMO_SIZE = int(os.getenv("SEMANTIC_CACHE_EMBED_MEMO", "4096"))
EMBED_TIMEOUT_S = float(os.getenv("SEMANTIC_CACHE_EMBED_TIMEOUT_S", "30"))

_client = AsyncQdrantClient(url=QDRANT_URL)
_http: httpx.AsyncClient | None = None


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> Any:
    global _http
    _http = httpx.AsyncClient(
        timeout=EMBED_TIMEOUT_S,
        limits=httpx.Limits(max_keepalive_connections=32, max_connections=64),
    )
    await _ensure_collection()
    try:
        yield
    finally:
        await _http.aclose()
        await _client.close()


app = FastAPI(title="RunLedger Semantic Cache", version="1.0.0-beta.2", lifespan=_lifespan)


# ── Internal access control ──────────────────────────────────────────────────
# Only RunLedger components may call this service: every request except the
# /health probes must carry X-Internal-Token == INTERNAL_SERVICE_TOKEN. Callers pass
# workspace ids they have already authorized, so this service must never be
# reachable by end users directly. With no token configured the service refuses
# all non-health traffic rather than running open.
_INTERNAL_TOKEN = os.getenv("INTERNAL_SERVICE_TOKEN", "")


def _internal_headers() -> dict[str, str]:
    """Headers for calls to other RunLedger internal services."""
    return {"x-internal-token": _INTERNAL_TOKEN}


@app.middleware("http")
async def _require_internal_token(request: Request, call_next: Any) -> Any:
    if request.url.path.startswith("/health"):
        return await call_next(request)
    if not _INTERNAL_TOKEN:
        return JSONResponse({"detail": "INTERNAL_SERVICE_TOKEN is not configured"}, status_code=503)
    supplied = request.headers.get("x-internal-token", "")
    if not hmac.compare_digest(supplied.encode(), _INTERNAL_TOKEN.encode()):
        return JSONResponse({"detail": "Internal service token required"}, status_code=401)
    return await call_next(request)


# Scope fields that must all match for a hit to be valid.
_SCOPE_FIELDS = ("tenant", "model", "system_prompt_hash", "knowledge_version", "security_scope")


async def _ensure_collection() -> None:
    if not await _client.collection_exists(COLLECTION):
        await _client.create_collection(
            collection_name=COLLECTION,
            vectors_config=qm.VectorParams(size=VECTOR_DIM, distance=qm.Distance.COSINE),
        )
    # Payload indexes for the scope filter (idempotent): without them every lookup
    # filters by scanning the payloads.
    for field in _SCOPE_FIELDS:
        await _client.create_payload_index(
            COLLECTION, field_name=field, field_schema=qm.PayloadSchemaType.KEYWORD
        )
    await _client.create_payload_index(
        COLLECTION, field_name="expires_at", field_schema=qm.PayloadSchemaType.INTEGER
    )


# Recent embeddings by text digest (LRU). The model is deterministic, so a memoized
# vector is the one embedding-svc would return.
_memo: OrderedDict[str, list[float]] = OrderedDict()


async def _embed(text: str) -> list[float]:
    digest = hashlib.sha256(text.encode()).hexdigest()
    cached = _memo.get(digest)
    if cached is not None:
        _memo.move_to_end(digest)
        return cached
    assert _http is not None, "lifespan not started"
    resp = await _http.post(
        f"{EMBEDDING_SVC_URL}/embed", json={"texts": [text]}, headers=_internal_headers()
    )
    resp.raise_for_status()
    vector: list[float] = resp.json()["embeddings"][0]
    if EMBED_MEMO_SIZE > 0:
        _memo[digest] = vector
        while len(_memo) > EMBED_MEMO_SIZE:
            _memo.popitem(last=False)
    return vector


class Scope(BaseModel):
    tenant: str
    model: str
    system_prompt_hash: str = ""
    knowledge_version: str = ""
    security_scope: str = ""


def _scope_filter(scope: Scope) -> qm.Filter:
    now = int(time.time())
    must: list[qm.FieldCondition] = [
        qm.FieldCondition(key=f, match=qm.MatchValue(value=getattr(scope, f)))
        for f in _SCOPE_FIELDS
    ]
    # Not-yet-expired: expires_at is a stored epoch; keep entries with expires_at > now.
    must.append(qm.FieldCondition(key="expires_at", range=qm.Range(gt=now)))
    return qm.Filter(must=must)


class LookupRequest(BaseModel):
    text: str
    scope: Scope
    threshold: float | None = None


class LookupResponse(BaseModel):
    hit: bool
    score: float | None = None
    payload: dict | None = None


class StoreRequest(BaseModel):
    text: str
    scope: Scope
    response: dict
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    ttl_seconds: int | None = None


class StoreResponse(BaseModel):
    stored: bool
    id: str


@app.get("/health")
async def health() -> dict[str, object]:
    ok = True
    try:
        await _client.get_collections()
    except Exception:
        ok = False
    return {"status": "ok" if ok else "degraded", "collection": COLLECTION}


@app.get("/health/ready")
async def readiness() -> dict[str, object]:
    return await health()


@app.post("/lookup", response_model=LookupResponse)
async def lookup(req: LookupRequest) -> LookupResponse:
    threshold = req.threshold if req.threshold is not None else DEFAULT_THRESHOLD
    vector = await _embed(req.text)
    result = await _client.query_points(
        collection_name=COLLECTION,
        query=vector,
        query_filter=_scope_filter(req.scope),
        limit=1,
        score_threshold=threshold,
        with_payload=True,
    )
    hits = result.points
    if not hits:
        return LookupResponse(hit=False)
    top = hits[0]
    return LookupResponse(hit=True, score=top.score, payload=(top.payload or {}).get("response"))


@app.post("/store", response_model=StoreResponse)
async def store(req: StoreRequest) -> StoreResponse:
    vector = await _embed(req.text)
    ttl = req.ttl_seconds if req.ttl_seconds is not None else DEFAULT_TTL_SECONDS
    point_id = str(uuid.uuid4())
    payload = {
        **{f: getattr(req.scope, f) for f in _SCOPE_FIELDS},
        "response": req.response,
        "prompt_tokens": req.prompt_tokens,
        "completion_tokens": req.completion_tokens,
        "created_at": int(time.time()),
        "expires_at": int(time.time()) + ttl,
    }
    await _client.upsert(
        collection_name=COLLECTION,
        points=[qm.PointStruct(id=point_id, vector=vector, payload=payload)],
    )
    return StoreResponse(stored=True, id=point_id)
