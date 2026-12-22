"""ContractLens Production FastAPI Server.

Exposes RESTful endpoints connecting the frozen backend reasoning engine,
portfolio intelligence, operational risk detector, and canonical documents
to the interactive frontend workspace.
"""

from __future__ import annotations

from dotenv import load_dotenv
load_dotenv()

import os
import re
import json
import logging

from src.env import env, env_int, env_float
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import FastAPI, HTTPException, Query, Depends, UploadFile, File, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# Core Frozen Domain Imports
from src.ingestion.reconstructor import StructuralReconstructor
from src.ingestion.extractor import ContractIntelligenceExtractor
from src.ingestion.obligation_extractor import ObligationExtractor
from src.temporal.lifecycle import LifecycleEventEngine
from src.temporal.amendment_engine import AmendmentIntelligenceEngine
from src.retrieval.chunking import SectionAwareChunker
from src.retrieval.lexical import BM25Retriever
from src.retrieval.dense import LSADenseRetriever
from src.retrieval.fusion import HybridRRFRetriever
from src.evidence.resolver import EvidenceResolver
from src.graph.builder import KnowledgeGraphBuilder
from src.graph.query import ContractGraphQueryEngine
from src.rag.generator import FakeLLMProvider, get_default_llm_provider
from src.portfolio.aggregator import PortfolioAggregator, PortfolioOverview
from src.risk.detector import RiskDetector, RiskSeverity, ContractRiskReport
from src.agent.agent import ContractAgent
from src.agent.models import AgentResponse
from src.models.canonical import CanonicalDocument
from src.api.auth import check_query_quota, require_role, check_production_auth, auth_is_configured, RequestGuardMiddleware, SecurityHeadersMiddleware, Principal, authenticate
from fastapi.security import HTTPAuthorizationCredentials
from src.api.observability import metrics, RequestContextMiddleware, configure_logging

import functools
from contextlib import asynccontextmanager
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import Response


def _json_bytes(obj: Any) -> bytes:
    """Serialise for the precomputed caches (dates and enums become strings).

    The standard library replaces orjson: every orjson release up to 3.13.0 has an
    open heap-overflow advisory in dumps() (PYSEC-2026-4406).
    """
    return json.dumps(obj, default=str, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _json_response(obj: Any, status_code: int = 200) -> Response:
    return Response(content=_json_bytes(obj), media_type="application/json", status_code=status_code)
import asyncio

from src.catalog.catalog import ContractCatalog
from src.api import corpus_store
from src.storage import get_store, StoredDocument
import time
import hashlib

logger = logging.getLogger("contractlens.api")


# In-Memory Cache for Loaded Corpus, Precomputed Intelligence & Response Caches
class CorpusState:
    documents: Dict[str, CanonicalDocument] = {}
    intelligence: Dict[str, Any] = {}
    obligations: List[Any] = []
    lifecycle_events: List[Any] = []
    agent: Optional[ContractAgent] = None
    is_loaded: bool = False
    
    # Pre-serialised JSON for the read-only endpoints (rebuilt when the corpus changes)
    precomputed_portfolio_bytes: Optional[bytes] = None
    precomputed_portfolio_day: Optional[str] = None
    precomputed_risks_bytes: Optional[bytes] = None
    precomputed_summaries_bytes: Optional[bytes] = None
    query_cache: Dict[str, Dict[str, Any]] = {}
    query_catalog: Optional[ContractCatalog] = None  # matches the indices questions are answered from
    answer_mark: Optional[str] = None  # fingerprint saved answers must match (src/api/answer_cache.py)
    sources: Dict[str, StoredDocument] = {}
    store_version: Optional[int] = None
    startup_seconds: Optional[float] = None
    corpus_version: int = 0
    dense_backend: str = "none"
    llm_provider: Any = None
    loading: bool = False
    load_error: Optional[str] = None
    auth_warning: Optional[str] = None

    # Multi-worker concurrency safety lock
    lock: asyncio.Lock = asyncio.Lock()

    def build_catalog_snapshot(self) -> ContractCatalog:
        """Construct deeply immutable snapshot of active corpus."""
        return ContractCatalog.from_runtime(
            documents=dict(self.documents),
            intelligences=dict(self.intelligence),
        )


state = CorpusState()


def _load_corpus_in_background() -> None:
    """Load the corpus off the startup path, recording any failure for /api/health.

    Without a warm parse cache (e.g. an image built by a host's own Dockerfile) loading
    takes minutes; the server must answer health checks during that time.
    """
    state.loading = True
    try:
        load_corpus_state()
    except Exception as exc:  # reported by /api/health instead of killing the process
        state.load_error = f"{type(exc).__name__}: {exc}"
        logger.exception("Corpus load failed")
    finally:
        state.loading = False


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Validate configuration, then load the corpus.

    By default the corpus loads in a background thread and the server answers at once
    (/api/health reports "loading"). CONTRACTLENS_BLOCKING_STARTUP=1 waits for the load
    before serving, as the evaluation script needs.
    """
    configure_logging()
    state.auth_warning = check_production_auth()
    if state.auth_warning:
        logger.warning(state.auth_warning)
    if get_store().shared:
        pass  # serverless: each instance loads on its first request (sync_corpus_with_store)
    elif os.environ.get("CONTRACTLENS_BLOCKING_STARTUP", "").lower() in ("1", "true", "yes"):
        await asyncio.to_thread(load_corpus_state)
    elif not state.is_loaded:
        state.loading = True  # set before the thread starts, so no health check sees a gap
        threading.Thread(target=_load_corpus_in_background, name="corpus-load", daemon=True).start()
    yield


_sync_lock = threading.Lock()
_last_version_check = 0.0
_last_failed_load = 0.0


def sync_corpus_with_store() -> None:
    """Shared store (Postgres): load the corpus on an instance's first request and
    reload it when another instance changed it. Checks the version at most every
    CONTRACTLENS_VERSION_CHECK_SECONDS (default 3)."""
    global _last_version_check, _last_failed_load
    store = get_store()
    if not store.shared:
        return
    interval = env_float("CONTRACTLENS_VERSION_CHECK_SECONDS", 3.0)
    retry_after = env_float("CONTRACTLENS_LOAD_RETRY_SECONDS", 15.0)
    if state.is_loaded and time.monotonic() - _last_version_check < interval:
        return
    if not state.is_loaded and time.monotonic() - _last_failed_load < retry_after:
        return  # the last load failed moments ago: do not hammer the database
    with _sync_lock:
        if state.is_loaded and time.monotonic() - _last_version_check < interval:
            return
        if not state.is_loaded and time.monotonic() - _last_failed_load < retry_after:
            return
        _last_version_check = time.monotonic()
        if state.is_loaded:
            try:
                if store.version() == state.store_version:
                    return
            except Exception as exc:
                logger.warning("Corpus version check failed (%s); serving the loaded corpus.", exc)
                return
            logger.info("Corpus changed in the store; reloading.")
            state.is_loaded = False
        state.loading = True
        try:
            load_corpus_state()
            state.load_error = None
        except Exception as exc:
            state.load_error = f"{type(exc).__name__}: {exc}"
            _last_failed_load = time.monotonic()
            logger.exception("Corpus load failed")
        finally:
            state.loading = False


@asynccontextmanager
async def _corpus_change():
    """Serialise a corpus change (upload, delete, clear) with this process's other
    changes and with reloads, then record the store version it leads to.

    The version is recorded only when the store's version moved by exactly this
    process's own changes. If another instance changed the store meanwhile, the old
    value stays, so the next check reloads and picks up that change too."""
    await asyncio.to_thread(_sync_lock.acquire)
    try:
        async with state.lock:
            store = get_store()
            before_version, before_bumps = state.store_version, store.bump_count
            yield store
            own = store.bump_count - before_bumps
            if not store.shared:
                state.store_version = store.version()
            elif own and before_version is not None and store.last_bumped == before_version + own:
                state.store_version = store.last_bumped
    finally:
        _sync_lock.release()


_NO_CORPUS_NEEDED = ("/healthz", "/api/health", "/api/session", "/metrics", "/api/ops/summary", "/docs", "/redoc", "/openapi.json")


async def _corpus_dependency(request: Request) -> None:
    """Make sure the corpus is loaded before a data endpoint answers.

    Without this, a request served while the corpus is still loading (or after a load
    failed) would get an empty contract list with status 200, which a client cannot
    tell apart from "no contracts". It gets 503 with Retry-After instead."""
    path = request.url.path
    if path == "/healthz":
        return
    if get_store().shared:
        await asyncio.to_thread(sync_corpus_with_store)
    if path in _NO_CORPUS_NEEDED or path.startswith("/docs"):
        return
    if not state.is_loaded:
        # Authentication answers first: a caller without access learns nothing more.
        auth = request.headers.get("Authorization", "")
        bearer = (HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth[7:].strip())
                  if auth.lower().startswith("bearer ") else None)
        authenticate(request, request.headers.get("X-API-Key"), bearer)
        if state.load_error and not state.loading:
            detail = "The contracts could not be loaded. Please retry shortly."
        else:
            detail = "The contracts are still loading. Please retry in a few seconds."
        raise HTTPException(status_code=503, detail=detail, headers={"Retry-After": "5"})


app = FastAPI(
    title="ContractLens API",
    description="Business Contract Review & Obligation Tracking Agent Service",
    version="1.0.0",
    lifespan=lifespan,
    dependencies=[Depends(_corpus_dependency)],
)

# Enable GZip compression (reduces payload transfers by ~75-80%)
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Inject security defense-in-depth headers
app.add_middleware(SecurityHeadersMiddleware)

# Enable CORS for the local Vite React development server
_cors_origins = [o.strip() for o in env(
    "CONTRACTLENS_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
).split(",") if o.strip()]
# Inside CORS, so a refusal still reaches the app's own page as a readable error.
app.add_middleware(RequestGuardMiddleware, allowed_origins=_cors_origins)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "X-API-Key", "Authorization", "X-Request-ID"],
    expose_headers=["X-Request-ID"],
)
app.add_middleware(RequestContextMiddleware)


_rebuild_lock = threading.RLock()
_warm_lock = threading.Lock()
_warm_generation = 0
_warm_failure: Optional[str] = None  # status text while the embeddings service is down
# CONTRACTLENS_EMBED_INLINE=1 makes index builds wait for embeddings (offline tools, tests).
_embed_inline = os.environ.get("CONTRACTLENS_EMBED_INLINE", "").strip().lower() in ("1", "true", "yes")


def _warm_embeddings_in_background(chunks: List[Any], missing: int, attempt: int = 1, kind: Optional[str] = None) -> None:
    """Embed `chunks` off the request path, then rebuild indices to use the vectors.
    If the embeddings service is down, try again later (up to 6 times, 10 min apart)."""
    global _warm_generation, _warm_failure
    with _warm_lock:
        _warm_generation += 1
        generation = _warm_generation
        _warm_failure = None

    def work() -> None:
        global _embed_inline, _warm_failure
        t0 = time.perf_counter()
        try:
            from src.retrieval.local_dense import make_neural_retriever
            logger.info("Embedding %d chunks in the background (%s); serving with LSA meanwhile.", missing, kind or "auto")
            make_neural_retriever(kind).index(chunks)  # fills the on-disk cache
        except Exception as exc:
            logger.warning("Background embedding failed (%s); staying on LSA dense retrieval.", exc)
            metrics.record_event("embedding_warm_failure")
            if generation == _warm_generation:
                retry_s = env_float("CONTRACTLENS_EMBED_RETRY_SECONDS", 600.0)
                if attempt < 6 and retry_s > 0:
                    _warm_failure = f"lsa (neural embeddings unavailable; retrying in {int(retry_s // 60)} min)"
                    state.dense_backend = _warm_failure

                    def retry() -> None:
                        if generation == _warm_generation:
                            _warm_embeddings_in_background(chunks, missing, attempt + 1, kind=kind)

                    timer = threading.Timer(retry_s, retry)
                    timer.daemon = True
                    timer.start()
                else:
                    _warm_failure = "lsa (neural embeddings unavailable)"
                    state.dense_backend = _warm_failure
            return
        if generation != _warm_generation:
            return  # the corpus changed meanwhile; a newer warm-up owns the switch
        with _rebuild_lock:
            _embed_inline = True  # vectors are cached now: this rebuild is instant
            try:
                rebuild_corpus_indices()
            finally:
                _embed_inline = False
        metrics.record_event("embedding_warm_success")
        logger.info("Neural embeddings ready after %.0fs; retrieval switched to %s.",
                    time.perf_counter() - t0, state.dense_backend)

    threading.Thread(target=work, name="embedding-warmup", daemon=True).start()


def rebuild_corpus_indices() -> None:
    """Rebuild retrieval indices, knowledge graph, agent, and precomputed caches."""
    with _rebuild_lock:
        _rebuild_corpus_indices()


def _rebuild_corpus_indices() -> None:
    # Work on snapshots: uploads, deletes and the background embedding warm-up change
    # the live collections, and the new agent must not share them with in-flight queries.
    documents = dict(state.documents)
    intelligence = dict(state.intelligence)
    obligations = list(state.obligations)
    lifecycle_events = list(state.lifecycle_events)

    chunker = SectionAwareChunker()
    all_chunks = []
    for d in documents.values():
        all_chunks.extend(chunker.chunk(d))

    bm25 = BM25Retriever(all_chunks)
    dense = None
    warming = False
    from src.retrieval.local_dense import make_neural_retriever, neural_backend
    kind = neural_backend()
    if kind:
        try:
            dense = make_neural_retriever(kind)
            missing = dense.missing_count(all_chunks)
            shared = get_store().shared
            inline_max = env_int("CONTRACTLENS_INLINE_EMBED_MAX", 600)
            if shared and missing > inline_max:
                # Serverless: embedding a whole corpus inside one request would time out.
                # An upload's few hundred chunks are fine; the corpus is embedded by
                # scripts/seed_database.py.
                logger.warning("%d chunks have no embeddings (limit %d per request); using LSA. "
                               "Run scripts/seed_database.py to embed them.", missing, inline_max)
                dense = None
            elif missing and not _embed_inline and not shared:
                # Embedding through the API takes minutes for a fresh corpus. Serve now
                # with BM25 + LSA and switch to neural embeddings when they are ready,
                # instead of failing health checks while the service waits.
                _warm_embeddings_in_background(all_chunks, missing, kind=kind)
                dense, warming = None, True
            if dense is not None and not warming:
                dense.index(all_chunks)
                state.dense_backend = f"{kind}:{dense.model}"
        except Exception as exc:
            logger.warning("Neural embeddings unavailable (%s); using LSA dense retrieval.", exc)
            dense = None
    if dense is None:
        dense = LSADenseRetriever(n_components=min(30, max(2, len(all_chunks))), random_state=42)
        dense.index(all_chunks)
        # The warm-up can fail before this rebuild finishes: keep its status then.
        state.dense_backend = (_warm_failure or "lsa (neural embeddings warming up)") if warming else "lsa"
    # LSA counts less than keyword search: 0.3 and 0.5 tie on CUAD training contracts and
    # 0.3 is better on the bundled ones (scripts/tune_fusion.py). Neural embeddings keep equal weight.
    dense_weight = env_float("CONTRACTLENS_LSA_WEIGHT", 0.3) if state.dense_backend.startswith("lsa") else 1.0
    hybrid = HybridRRFRetriever(lexical_retriever=bm25, dense_retriever=dense, rrf_k=60, dense_weight=dense_weight)
    resolver = EvidenceResolver(list(documents.values()))

    obs_by_doc: Dict[str, List[Any]] = {}
    for ob in obligations:
        obs_by_doc.setdefault(ob.evidence.document_id, []).append(ob)

    evts_by_doc: Dict[str, List[Any]] = {}
    for ev in lifecycle_events:
        evts_by_doc.setdefault(ev.evidence.document_id, []).append(ev)

    graph = KnowledgeGraphBuilder.build_graph(
        list(documents.values()),
        list(intelligence.values()),
        obligations_by_doc=obs_by_doc,
        events_by_doc=evts_by_doc,
    )
    query_engine = ContractGraphQueryEngine(graph)
    llm_provider = get_default_llm_provider()
    state.llm_provider = llm_provider

    from src.agent.llm_planner import LLMToolPlanner, HybridPlanner
    from src.agent.planner import DeterministicPlanner
    if getattr(llm_provider, "is_live", True) and env("CONTRACTLENS_LLM_PLANNER", "hybrid").lower() != "off":
        planner = HybridPlanner(LLMToolPlanner(llm_provider=llm_provider))
    else:
        planner = DeterministicPlanner()

    # Initialize ContractAgent with LLM tool planner & trace callbacks
    state.agent = ContractAgent(
        retriever=hybrid,
        resolver=resolver,
        query_engine=query_engine,
        intel_map=intelligence,
        obligations=obligations,
        events=lifecycle_events,
        llm_provider=llm_provider,
        planner=planner,
    )

    # Pre-serialise the read-only endpoints' JSON once per corpus version
    logger.info("Precomputing portfolio overview and risk analysis caches...")
    docs = list(documents.values())
    overview = PortfolioAggregator.aggregate(
        canonical_docs=docs,
        intelligence_docs=intelligence,
        obligations=obligations,
        events=lifecycle_events,
    )
    state.precomputed_portfolio_bytes = _json_bytes(overview.model_dump())
    state.precomputed_portfolio_day = overview.as_of

    reports = RiskDetector.scan_portfolio(
        canonical_docs=docs,
        intelligence_docs=intelligence,
        obligations_by_doc=obs_by_doc,
    )
    total_signals = sum(r.total_signals for r in reports)
    high_risk_contracts = [r for r in reports if r.risk_score >= 40.0]
    risks_payload = {
        "total_signals": total_signals,
        "high_risk_contracts": len(high_risk_contracts),
        "contract_reports": [r.model_dump() for r in reports],
    }
    state.precomputed_risks_bytes = _json_bytes(risks_payload)

    summaries = []
    for did, doc in documents.items():
        intel = intelligence.get(did)
        parties = [p.name for p in intel.parties] if intel and intel.parties else []
        ctype = intel.contract_type.raw_value if intel and intel.contract_type.is_found else "Agreement"
        eff = intel.effective_date.normalized_value if intel and intel.effective_date.is_found else None
        exp = intel.expiration_date.normalized_value if intel and intel.expiration_date.is_found else None
        gov = intel.governing_law.normalized_value if intel and intel.governing_law.is_found else None
        pay = intel.payment_terms.raw_value if intel and intel.payment_terms.is_found else None

        summaries.append({
            "document_id": did,
            "filename": doc.filename,
            "page_count": doc.page_count,
            "contract_type": ctype,
            "parties": parties,
            "effective_date": eff,
            "expiration_date": exp,
            "governing_law": gov,
            "payment_terms": pay,
        })
    state.precomputed_summaries_bytes = _json_bytes(summaries)
    state.query_cache.clear()
    state.corpus_version += 1
    state.query_catalog = ContractCatalog.from_runtime(documents=documents, intelligences=intelligence)
    _restore_answers(documents.values())


def _restore_answers(documents) -> None:
    """Bring back the answers saved before a restart, if nothing that shapes them changed.
    Only for the single-machine store: hosted instances share no local disk."""
    from src.api import answer_cache
    state.answer_mark = None
    if not answer_cache.enabled() or get_store().shared:
        return
    try:
        state.answer_mark = answer_cache.fingerprint(documents)
        saved = answer_cache.load(state.answer_mark)
        state.query_cache.update({f"v{state.corpus_version}::{k}": v for k, v in saved.items()})
        if saved:
            logger.info("Restored %d saved answers.", len(saved))
    except Exception as exc:
        logger.warning("Saved answers not used: %s", exc)


def load_corpus_state(data_raw_dir: Optional[str] = None, max_docs: Optional[int] = None) -> None:
    """Load every active contract from the corpus store and build all indices.

    File store: PDFs in Data/raw and Data/uploads, served from the on-disk parse cache
    when unchanged. Postgres store: parsed documents are read from the database.
    Extraction (intelligence, obligations, events) is recomputed; it takes seconds.
    """
    if state.is_loaded:
        return

    if data_raw_dir is not None:
        os.environ["CONTRACTLENS_RAW_DIR"] = data_raw_dir

    t0 = time.perf_counter()
    store = get_store()
    version = store.version()
    stored = store.load_documents(max_docs=max_docs)

    documents: Dict[str, CanonicalDocument] = {}
    intelligence: Dict[str, Any] = {}
    obligations: List[Any] = []
    events: List[Any] = []
    sources: Dict[str, StoredDocument] = {}
    ingestor = corpus_store.CorpusIngestor()
    for sd in stored:
        try:
            ing = ingestor.analyze(sd.document)
        except Exception as exc:
            logger.warning("Skipping '%s' - extraction failed: %s", sd.filename, exc)
            continue
        documents[sd.doc_id] = sd.document
        intelligence[sd.doc_id] = ing.intelligence
        obligations.extend(ing.obligations)
        events.extend(ing.events)
        sources[sd.doc_id] = sd

    state.documents, state.intelligence = documents, intelligence
    state.obligations, state.lifecycle_events, state.sources = obligations, events, sources
    rebuild_corpus_indices()
    state.store_version = version
    state.is_loaded = True
    state.startup_seconds = round(time.perf_counter() - t0, 2)
    logger.info(
        "Corpus ready (%s store): %d documents, %d obligations, %d events in %.1fs.",
        store.kind, len(state.documents), len(state.obligations), len(state.lifecycle_events), state.startup_seconds,
    )


def clear_corpus_state() -> None:
    """Wipe in-memory corpus state and rebuild clean empty indices."""
    state.documents, state.intelligence = {}, {}
    state.obligations, state.lifecycle_events, state.sources = [], [], {}
    rebuild_corpus_indices()
    state.is_loaded = True
    logger.info("Corpus State cleared: 0 documents loaded.")


# Request / Response Schemas
class QueryRequest(BaseModel):
    query: str
    document_id: Optional[str] = Field(None, max_length=100)
    document_ids: Optional[List[str]] = Field(None, max_length=200)
    conversation_id: Optional[str] = Field(None, max_length=200)
    # The user's previous question, so a follow-up such as "make that a table" or
    # "now as a memo" is answered about the same contract text.
    previous_query: Optional[str] = Field(None, max_length=4000)


class ContractSummary(BaseModel):
    document_id: str
    filename: str
    page_count: int
    contract_type: str
    parties: List[str]
    effective_date: Optional[str] = None
    expiration_date: Optional[str] = None
    governing_law: Optional[str] = None
    payment_terms: Optional[str] = None


# --- Endpoints ---

def _llm_status() -> Dict[str, Any]:
    prov = state.llm_provider
    if prov is None:
        return {"mode": "not_initialized"}
    if not getattr(prov, "is_live", True):
        return {"mode": "offline", "provider": getattr(prov, "name", "offline"),
                "note": "No LLM configured: answers are extractive quotes."}
    info: Dict[str, Any] = {"mode": "live", "provider": getattr(prov, "name", type(prov).__name__)}
    if hasattr(prov, "check_model"):
        info["model_check"] = prov.check_model()
    from src.rag import resilience
    info["circuit"] = {"chat": resilience.chat_breaker.snapshot(),
                       "embeddings": resilience.embedding_breaker.snapshot()}
    if getattr(prov, "backup", None) is not None:
        info["backup_provider"] = prov.backup.name
        info["circuit"]["backup_chat"] = resilience.backup_chat_breaker.snapshot()
    return info


@app.get("/api/session")
def get_session(request: Request) -> Dict[str, Any]:
    """Who the caller is, so the UI shows only the actions it may use. A missing or
    wrong key where one is required gives role null (the UI then asks for a key)."""
    auth = request.headers.get("Authorization", "")
    bearer = (HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth[7:].strip())
              if auth.lower().startswith("bearer ") else None)
    try:
        principal = authenticate(request, request.headers.get("X-API-Key"), bearer)
    except HTTPException:
        return {"role": None, "authenticated": False, "keys_required": True}
    return {"role": principal.role, "authenticated": principal.authenticated,
            "keys_required": auth_is_configured()}


@app.get("/healthz", include_in_schema=False)
def liveness() -> Dict[str, str]:
    return {"status": "ok"}


def _caller_is_admin(request: Request) -> bool:
    """True when the request carries an admin key (or anonymous users are admins, i.e.
    local development). Used to decide how much operational detail to disclose."""
    key = request.headers.get("X-API-Key")
    auth = request.headers.get("Authorization", "")
    bearer = None
    if auth.lower().startswith("bearer "):
        bearer = HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth[7:].strip())
    try:
        return authenticate(request, key, bearer).role == "admin"
    except HTTPException:
        return False


@app.get("/api/health")
def get_health(request: Request) -> Response:
    """Readiness: 200 only when the corpus is loaded and the configured LLM is usable.

    Anyone may call it (load balancers do), so only admins see exception text, model
    names and configuration; everyone else gets the status and generic problem names.
    """
    llm = _llm_status()
    model_ok = (llm.get("model_check") or {}).get("available")
    problems = []
    loading = state.loading and not state.is_loaded
    if state.load_error:
        problems.append(f"corpus load failed: {state.load_error}")
    elif not state.is_loaded and not loading:
        problems.append("corpus not loaded")
    if llm.get("mode") == "live" and model_ok is False:
        problems.append(f"LLM model unavailable: {(llm.get('model_check') or {}).get('reason')}")
    warnings = [state.auth_warning] if state.auth_warning else []
    if (llm.get("circuit") or {}).get("chat", {}).get("state") == "open":
        warnings.append("LLM endpoint is failing; answers are extractive until it recovers.")
    check = llm.get("model_check") or {}
    if check.get("failover"):
        warnings.append(
            f"Configured LLM model '{check.get('configured_model')}' is unavailable; "
            f"running on fallback model '{check.get('model')}'. Update NVIDIA_MODEL_NAME."
        )
    summary = metrics.summary()
    body = {
        # "loading" answers 200: the process is up and will be ready without intervention.
        "status": "degraded" if problems else ("loading" if loading else "healthy"),
        "problems": problems,
        "warnings": warnings,
        "loaded_documents": len(state.documents),
        "total_obligations": len(state.obligations),
        "total_events": len(state.lifecycle_events),
        "corpus_load_seconds": state.startup_seconds,
        "auth": "api_keys" if auth_is_configured() else "open (development)",
        "dense_retrieval": state.dense_backend,
        "storage": get_store().kind,
        "llm": llm,
        "fallback_answer_rate": summary.get("fallback_answer_rate"),
        "caches_active": state.precomputed_portfolio_bytes is not None,
    }
    if not _caller_is_admin(request):
        generic = []
        for p in problems:
            generic.append(p.split(":", 1)[0])  # e.g. "corpus load failed", without the exception text
        body = {
            "status": body["status"],
            "problems": generic,
            "warnings": ["configuration warning (details for admins)"] if warnings else [],
            "loaded_documents": body["loaded_documents"],
        }
    return _json_response(body, status_code=200 if not problems else 503)


@app.get("/metrics", include_in_schema=False, dependencies=[Depends(require_role("admin"))])
def prometheus_metrics() -> Response:
    gauges = {
        "contractlens_documents_loaded": len(state.documents),
        "contractlens_obligations_loaded": len(state.obligations),
        "contractlens_corpus_load_seconds": state.startup_seconds or 0,
        "contractlens_query_cache_entries": len(state.query_cache),
    }
    return Response(metrics.prometheus(gauges), media_type="text/plain; version=0.0.4")


@app.get("/api/ops/summary", dependencies=[Depends(require_role("admin"))])
def ops_summary() -> Dict[str, Any]:
    """Live operational summary computed from real traffic in this process."""
    out = metrics.summary()
    out["llm"] = _llm_status()
    out["documents_loaded"] = len(state.documents)
    out["corpus_load_seconds"] = state.startup_seconds
    return out


@app.get("/api/portfolio", dependencies=[Depends(require_role("viewer"))])
def get_portfolio_overview() -> Response:
    """Return precomputed portfolio-wide KPIs; recomputed when the day changes, because
    the upcoming-milestone window is relative to today."""
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).date().isoformat()
    if state.precomputed_portfolio_bytes and state.precomputed_portfolio_day == today:
        return Response(content=state.precomputed_portfolio_bytes, media_type="application/json")

    docs = list(state.documents.values())
    overview = PortfolioAggregator.aggregate(
        canonical_docs=docs,
        intelligence_docs=state.intelligence,
        obligations=state.obligations,
        events=state.lifecycle_events,
    )
    body = _json_bytes(overview.model_dump())
    state.precomputed_portfolio_bytes, state.precomputed_portfolio_day = body, overview.as_of
    return Response(content=body, media_type="application/json")


@app.get("/api/contracts", dependencies=[Depends(require_role("viewer"))])
def list_contracts() -> Response:
    """Return precomputed summary cards for all contracts in <0.5ms."""
    if state.precomputed_summaries_bytes:
        return Response(content=state.precomputed_summaries_bytes, media_type="application/json")

    summaries = []
    for did, doc in state.documents.items():
        intel = state.intelligence.get(did)
        parties = [p.name for p in intel.parties] if intel and intel.parties else []
        ctype = intel.contract_type.raw_value if intel and intel.contract_type.is_found else "Agreement"
        eff = intel.effective_date.normalized_value if intel and intel.effective_date.is_found else None
        exp = intel.expiration_date.normalized_value if intel and intel.expiration_date.is_found else None
        gov = intel.governing_law.normalized_value if intel and intel.governing_law.is_found else None
        pay = intel.payment_terms.raw_value if intel and intel.payment_terms.is_found else None

        summaries.append({
            "document_id": did,
            "filename": doc.filename,
            "page_count": doc.page_count,
            "contract_type": ctype,
            "parties": parties,
            "effective_date": eff,
            "expiration_date": exp,
            "governing_law": gov,
            "payment_terms": pay,
        })
    return _json_response(summaries)


@app.get("/api/contracts/{document_id}", dependencies=[Depends(require_role("viewer"))])
def get_contract_detail(document_id: str) -> Dict[str, Any]:
    """Return full canonical structure (pages, blocks, bounding boxes) and intelligence."""
    doc = state.documents.get(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document {document_id} not found.")

    intel = state.intelligence.get(document_id)
    doc_obs = [ob.model_dump() for ob in state.obligations if ob.evidence.document_id == document_id]
    doc_evts = [ev.model_dump() for ev in state.lifecycle_events if ev.evidence.document_id == document_id]

    return {
        "document": doc.model_dump(),
        "intelligence": intel.model_dump() if intel else None,
        "obligations": doc_obs,
        "lifecycle_events": doc_evts,
    }


@app.post("/api/contracts/upload", dependencies=[Depends(require_role("admin"))])
async def upload_contract(
    file: Optional[UploadFile] = File(None),
    files: Optional[List[UploadFile]] = File(None),
) -> Dict[str, Any]:
    """Validate, store and ingest uploaded contract PDF(s); rolls back on any failure."""
    upload_list: List[UploadFile] = []
    if files:
        upload_list.extend(files)
    if file:
        upload_list.append(file)
    if not upload_list:
        raise HTTPException(status_code=400, detail="No PDF file was provided in the upload request.")

    max_mb = env_int("CONTRACTLENS_MAX_UPLOAD_MB", 25)
    MAX_FILE_SIZE = max_mb * 1024 * 1024
    max_files = env_int("CONTRACTLENS_MAX_UPLOAD_FILES", 10)
    if len(upload_list) > max_files:
        raise HTTPException(status_code=400, detail=f"At most {max_files} files per upload.")

    # 1. Read and check every file in memory. Nothing is stored until the whole
    #    request is valid, so a rejected file cannot leave others behind.
    pending: List[tuple] = []  # (safe_filename, contents, digest)
    for f in upload_list:
        if not f.filename or not f.filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail=f"File '{f.filename}' is not supported. Only PDF files (.pdf) are allowed.")
        safe_filename = Path(f.filename).name
        if not safe_filename or ".." in safe_filename or "/" in safe_filename or "\\" in safe_filename:
            raise HTTPException(status_code=400, detail=f"Invalid filename or path traversal detected in '{f.filename}'.")
        # Read in pieces and stop at the limit, so an oversized file is never held in memory.
        buf = bytearray()
        while piece := await f.read(1 << 20):
            buf.extend(piece)
            if len(buf) > MAX_FILE_SIZE:
                raise HTTPException(status_code=413, detail=f"File '{safe_filename}' exceeds the {max_mb} MB limit.")
        contents = bytes(buf)
        if len(contents) < 5 or not contents.startswith(b"%PDF-"):
            raise HTTPException(status_code=400, detail=f"Corrupted or invalid PDF in '{safe_filename}': missing '%PDF-' magic bytes.")
        pending.append((safe_filename, contents, hashlib.sha256(contents).hexdigest()))

    def parse(path: str, doc_id: str) -> CanonicalDocument:
        corpus_store.check_pdf_limits(Path(path))
        return corpus_store.parse_pdf(path, doc_id)  # OCR for scanned PDFs when configured

    async with _corpus_change() as store:
        # 2. Duplicate check under the lock, so two concurrent uploads of the same file
        #    cannot both pass it (the store also enforces it across instances).
        seen: set = set()
        for safe_filename, _, digest in pending:
            if digest in seen or await asyncio.to_thread(store.has_content, digest):
                raise HTTPException(status_code=409, detail=f"'{safe_filename}' is already in the corpus (identical content).")
            seen.add(digest)

        ingestor = corpus_store.CorpusIngestor()
        ingestion_stage = "STORING"
        results: List[Dict[str, Any]] = []
        added: List[StoredDocument] = []
        try:
            for safe_filename, contents, digest in pending:
                doc_id = store.next_document_id(digest) if store.kind == "file" else None

                ingestion_stage = f"EXTRACTING ({safe_filename})"
                sd = await asyncio.to_thread(store.add_document, safe_filename, contents, parse, doc_id)
                added.append(sd)

                ingestion_stage = f"UNDERSTANDING ({safe_filename})"
                ing = await asyncio.to_thread(ingestor.analyze, sd.document)
                doc = sd.document
                state.documents = {**state.documents, sd.doc_id: doc}
                state.intelligence = {**state.intelligence, sd.doc_id: ing.intelligence}
                state.obligations = state.obligations + ing.obligations
                state.lifecycle_events = state.lifecycle_events + ing.events
                state.sources = {**state.sources, sd.doc_id: sd}

                intel = ing.intelligence
                results.append({
                    "status": "success",
                    "document_id": sd.doc_id,
                    "filename": sd.filename,
                    "page_count": doc.page_count,
                    "contract_type": intel.contract_type.raw_value if intel.contract_type.is_found else "Agreement",
                    "parties": [pt.name for pt in intel.parties] if intel.parties else [],
                    "obligations_extracted": len(ing.obligations),
                    "events_extracted": len(ing.events),
                })

            ingestion_stage = "INDEXING"
            await asyncio.to_thread(rebuild_corpus_indices)  # embeds the new chunks
            metrics.record_event("ingestion_success", len(results))
        except Exception as e:
            logger.exception("Failed during ingestion stage %s", ingestion_stage)
            metrics.record_event("ingestion_failure")
            ids = {sd.doc_id for sd in added}
            state.documents = {k: v for k, v in state.documents.items() if k not in ids}
            state.intelligence = {k: v for k, v in state.intelligence.items() if k not in ids}
            state.sources = {k: v for k, v in state.sources.items() if k not in ids}
            state.obligations = [ob for ob in state.obligations if ob.evidence.document_id not in ids]
            state.lifecycle_events = [ev for ev in state.lifecycle_events if ev.evidence.document_id not in ids]
            remaining = [c.text for d in state.documents.values() for c in SectionAwareChunker().chunk(d)]
            for sd in added:
                try:
                    store.undo_add(sd, keep_texts=remaining)  # a revived cleared copy is hidden again
                except Exception:
                    logger.warning("Could not roll back stored upload %s", sd.doc_id, exc_info=True)
            if added:
                rebuild_corpus_indices()
            rejected = isinstance(e, corpus_store.UploadRejected)
            if rejected and "already in the corpus" in str(e):
                raise HTTPException(status_code=409, detail=str(e))
            raise HTTPException(
                status_code=422 if rejected else 500,
                detail=f"Ingestion failed at stage [{ingestion_stage}]" + (f": {e}" if rejected else "."),
            )

    if len(results) == 1:
        single = results[0]
        single["ingestion_stage"] = "READY"
        single["message"] = f"Successfully ingested {single['filename']} as {single['document_id']} and updated live indices."
        return single
    return {
        "status": "success",
        "ingestion_stage": "READY",
        "total_ingested": len(results),
        "documents": results,
        "message": f"Successfully ingested {len(results)} contracts into the corpus and rebuilt live indices.",
    }


@app.post("/api/contracts/clear", dependencies=[Depends(require_role("admin"))])
async def clear_contracts() -> Dict[str, Any]:
    """Remove all contracts from the corpus. The clear survives a restart; no file is
    deleted, and POST /api/contracts/restore brings everything back."""
    async with _corpus_change() as store:
        await asyncio.to_thread(store.clear, list(state.sources.values()))
        clear_corpus_state()
        return {
            "status": "success",
            "message": "Corpus state and indices cleared cleanly. 0 documents loaded.",
            "loaded_documents": 0,
        }


@app.post("/api/contracts/restore", dependencies=[Depends(require_role("admin"))])
async def restore_contracts() -> Dict[str, Any]:
    """Undo removals and clears: reload every built-in contract and every kept upload."""
    await asyncio.to_thread(_sync_lock.acquire)
    try:
        await asyncio.to_thread(get_store().restore)
        state.is_loaded = False
        async with state.lock:
            await asyncio.to_thread(load_corpus_state)
        return {"status": "success", "loaded_documents": len(state.documents)}
    finally:
        _sync_lock.release()


@app.delete("/api/contracts/{document_id}", dependencies=[Depends(require_role("admin"))])
async def delete_contract(document_id: str) -> Dict[str, Any]:
    """Remove one contract for good.

    An uploaded file is deleted. A built-in contract's file is kept (Data/raw is never
    modified) and the removal is recorded, so it does not come back after a restart.
    """
    async with _corpus_change() as store:
        if document_id not in state.documents:
            raise HTTPException(status_code=404, detail=f"Document '{document_id}' not found in active corpus.")
        removed_doc = state.documents[document_id]
        sd = state.sources.get(document_id)
        state.documents = {k: v for k, v in state.documents.items() if k != document_id}
        state.intelligence = {k: v for k, v in state.intelligence.items() if k != document_id}
        state.sources = {k: v for k, v in state.sources.items() if k != document_id}
        state.obligations = [ob for ob in state.obligations if ob.evidence.document_id != document_id]
        state.lifecycle_events = [ev for ev in state.lifecycle_events if ev.evidence.document_id != document_id]
        await asyncio.to_thread(rebuild_corpus_indices)
        try:
            if sd is not None:
                # An upload goes with everything derived from it (PDF, parsed text and
                # embedding vectors other contracts do not share); a built-in one is hidden.
                remaining = [c.text for d in state.documents.values() for c in SectionAwareChunker().chunk(d)]
                await asyncio.to_thread(store.remove_document, sd, remaining)
        except Exception:
            logger.warning("Could not delete all stored data for %s", document_id, exc_info=True)
        return {
            "status": "success",
            "message": f"Successfully removed contract '{removed_doc.filename}' ({document_id}).",
            "remaining_documents": len(state.documents),
        }


@app.get("/api/risks", dependencies=[Depends(require_role("viewer"))])
def get_portfolio_risks() -> Response:
    """Return precomputed portfolio-wide risk flags and high-impact warnings in <0.5ms."""
    if state.precomputed_risks_bytes:
        return Response(content=state.precomputed_risks_bytes, media_type="application/json")

    docs = list(state.documents.values())
    obs_by_doc: Dict[str, List[Any]] = {}
    for ob in state.obligations:
        obs_by_doc.setdefault(ob.evidence.document_id, []).append(ob)

    reports = RiskDetector.scan_portfolio(
        canonical_docs=docs,
        intelligence_docs=state.intelligence,
        obligations_by_doc=obs_by_doc,
    )
    total_signals = sum(r.total_signals for r in reports)
    high_risk_contracts = [r for r in reports if r.risk_score >= 40.0]

    return _json_response({
        "total_signals": total_signals,
        "high_risk_contracts": len(high_risk_contracts),
        "contract_reports": [r.model_dump() for r in reports],
    })


@app.get("/api/risks/{document_id}", dependencies=[Depends(require_role("viewer"))])
def get_contract_risks(document_id: str) -> Dict[str, Any]:
    """Return specific risk signals and remediation recommendations for one contract."""
    doc = state.documents.get(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document {document_id} not found.")

    intel = state.intelligence.get(document_id)
    doc_obs = [ob for ob in state.obligations if ob.evidence.document_id == document_id]
    report = RiskDetector.analyze_contract(doc, intel, doc_obs)
    return report.model_dump()


@app.get("/api/amendments/{document_id}", dependencies=[Depends(require_role("viewer"))])
def get_amendment_comparison(document_id: str) -> Dict[str, Any]:
    """Generate structured side-by-side clause diffs between amendment and parent agreement."""
    doc = state.documents.get(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document {document_id} not found.")

    engine = AmendmentIntelligenceEngine(
        canonical_docs=state.documents,
        intel_map=state.intelligence,
    )

    parent_doc = None
    target_amend_doc = None

    # Check if requested doc is amendment or base agreement
    resolution = engine.resolve_parent(document_id)
    if resolution:
        target_amend_doc = doc
        parent_doc = state.documents.get(resolution.parent_doc_id)
    else:
        # Check if requested doc is parent of any registered amendment
        for other_id in state.documents.keys():
            if other_id == document_id:
                continue
            cand_res = engine.resolve_parent(other_id)
            if cand_res and cand_res.parent_doc_id == document_id:
                target_amend_doc = state.documents.get(other_id)
                parent_doc = doc
                break

    if not parent_doc or not target_amend_doc:
        raise HTTPException(
            status_code=404,
            detail=f"No associated parent/amendment counterpart resolved for document {document_id}."
        )

    engine = AmendmentIntelligenceEngine(
        canonical_docs=state.documents,
        intel_map=state.intelligence,
    )
    report = engine.compare_versions(
        amendment_doc_id=target_amend_doc.document_id,
        parent_doc_id=parent_doc.document_id,
    )
    if not report:
        raise HTTPException(status_code=400, detail="Unable to compare document versions.")
    return report.model_dump()


def _query_cache_key(req: "QueryRequest") -> str:
    # A JSON list, so no id can be written to look like two others.
    scope = json.dumps(sorted(set(req.document_ids or ([req.document_id] if req.document_id else []))))
    return f"v{state.corpus_version}::{scope}::{' '.join(req.query.strip().lower().split())}"


def _record_query(req: "QueryRequest", response: AgentResponse, latency_ms: float, principal: Optional[Principal], cached: bool) -> None:
    md = response.metadata or {}
    metrics.record_query({
        "at": round(time.time(), 1),
        "client": principal.client_id if principal else None,
        "route": response.trace.route.value if response.trace else None,
        "grounding_status": response.grounding_status.value if response.grounding_status else None,
        "answer_mode": md.get("answer_mode"),
        "citations": len(response.citations or []),
        "tool_calls": response.trace.total_tool_calls if response.trace else 0,
        "latency_ms": round(latency_ms, 1),
        "cached": cached,
        "llm_error": md.get("llm_error"),
    })


def _process_within_budget(cancel_event: Optional[threading.Event] = None, lease: Optional[int] = None,
                           started: Optional[threading.Event] = None, on_draft=None, **kwargs) -> AgentResponse:
    """Run the agent with a total time budget for all its model calls.

    Every NVIDIA call made while answering shortens its timeout to the time left and
    skips retries that cannot finish (src/rag/resilience.py), so a slow or failing
    endpoint ends in an extractive answer instead of a request killed by the host.
    Once `cancel_event` is set (the visitor stopped or left), no further model call
    is sent and the run ends quickly.
    """
    from src.rag import draft, resilience
    if started is not None:
        started.set()
    try:
        with resilience.deadline(env_float("CONTRACTLENS_QUERY_BUDGET_SECONDS", 110.0)), \
                resilience.cancellable(cancel_event), draft.listening(on_draft):
            return state.agent.process_query(**kwargs)
    finally:
        _release_query_slot(lease)


# Questions run in worker threads. A cap keeps a burst of questions from taking every
# thread (which would stall health checks and page loads) and from piling up model calls.
# Slots are leases that expire after the time budget, so a slot whose owner never
# started (for example a stream the client dropped before it began) is not lost.
_query_slots_lock = threading.Lock()
_query_leases: Dict[int, float] = {}
_lease_ids = iter(range(1, 1 << 62))


def _take_query_slot() -> int:
    limit = env_int("CONTRACTLENS_MAX_CONCURRENT_QUERIES", 4)
    ttl = env_float("CONTRACTLENS_QUERY_BUDGET_SECONDS", 110.0) + 30.0
    now = time.monotonic()
    with _query_slots_lock:
        for lease, expires in list(_query_leases.items()):
            if expires < now:
                del _query_leases[lease]
        if len(_query_leases) >= limit:
            metrics.inc("contractlens_query_busy_rejections_total")
            raise HTTPException(status_code=503, detail="The assistant is busy with other questions. Please retry in a few seconds.",
                                headers={"Retry-After": "5"})
        lease = next(_lease_ids)
        _query_leases[lease] = now + ttl
    return lease


def _release_query_slot(lease: Optional[int]) -> None:
    if lease is None:
        return
    with _query_slots_lock:
        _query_leases.pop(lease, None)


async def _run_query(req: "QueryRequest", step_callback=None,
                     cancel_event: Optional[threading.Event] = None, lease: Optional[int] = None,
                     on_draft=None) -> AgentResponse:
    """Run one question. The caller must have taken a slot (_take_query_slot); the
    worker thread gives it back when it finishes, even if the caller went away."""
    # The catalog of the last finished index build. Waiting for state.lock here made every
    # question wait for a running upload (OCR can take minutes) while holding a slot.
    catalog = state.query_catalog
    if catalog is None:
        try:
            catalog = state.build_catalog_snapshot()
        except BaseException:
            _release_query_slot(lease)
            raise
    started = threading.Event()
    try:
        return await asyncio.to_thread(
            _process_within_budget,
            cancel_event=cancel_event,
            lease=lease,
            started=started,
            on_draft=on_draft,
            query=req.query,
            catalog=catalog,
            document_id=req.document_id,
            document_ids=req.document_ids,
            step_callback=step_callback,
        )
    except BaseException:
        if not started.is_set():  # cancelled before the worker ran: it cannot release
            _release_query_slot(lease)
        raise


_FOLLOWUP_REF = re.compile(r"\b(this|that|it|these|those|above|previous|last|same|the\s+answer)\b", re.I)
_FOLLOWUP_ONLY = re.compile(r"^\s*(?:now\s+|please\s+|can\s+you\s+)?(?:make\s+it|shorter|longer|simpler|in\s+more\s+detail|more\s+detail|"
                            r"rewrite|rephrase|expand|elaborate|shorten|simplify|again|reformat|format\s+it|turn\s+it)\b", re.I)


_ABOUT_OTHER = re.compile(r"^\s*(?:and\s+|ok(?:ay)?,?\s+)?(?:what|how)\s+about\s+(?:the\s+|in\s+(?:the\s+)?|for\s+(?:the\s+)?)?(?P<x>.{2,120}?)\s*\??\s*$"
                          r"|^\s*and\s+(?:for|in|the)\s+(?:the\s+)?(?P<y>.{2,120}?)\s*\??\s*$", re.I)
_POINTS_BACK = re.compile(r"^\s*(?:and|also|then|so|but)\b|\b(?:it|its|they|them|their|this|that|there|those|these)\b", re.I)


def _base_question(prev: str) -> str:
    """The question itself: "which law ...? (make that a table)" without the format request."""
    from src.rag.formats import format_instruction
    m = re.search(r"\s*\(([^()]*)\)\s*$", prev)
    if m and (format_instruction(m.group(1)) or _FOLLOWUP_ONLY.search(m.group(1))):
        return prev[:m.start()].strip() or prev
    return prev


# "Summary of both docs", "overview of the contract": the request names what it is about.
_NAMES_CONTRACTS = re.compile(r"\b(?:both|all|each|every|the|my|these|those|two)\s+(?:of\s+)?(?:the\s+|my\s+|these\s+)?(?:two\s+|loaded\s+|selected\s+)?"
                              r"(?:contracts?|agreements?|doc(?:ument)?s?|files?|pdfs?)\b", re.I)


def _resolve_followup(req: "QueryRequest") -> None:
    """Turn a follow-up into a complete question, without a model call:

    - "make that a table" -> "<previous question> (make that a table)"
    - "what about Beta?" after a question about Acme -> the same question about Beta
    - "and how much notice?" -> the question, in the contract asked about before"""
    prev = _base_question((req.previous_query or "").strip())
    q = req.query.strip()
    if not prev or prev == q:
        return
    from src.rag.formats import format_instruction
    words = len(q.split())
    is_format = format_instruction(q) is not None
    named = _NAMES_CONTRACTS.search(q)
    if named and is_format and not _FOLLOWUP_ONLY.search(q) \
            and not _FOLLOWUP_REF.search(q[:named.start()] + q[named.end():]):
        return  # a complete request of its own, not the last question in another format
    if _FOLLOWUP_ONLY.search(q) or (is_format and (_FOLLOWUP_REF.search(q) or words <= 6)):
        req.query = f"{prev[:1200]} ({q})"[:2000]
        return
    catalog = state.query_catalog
    if catalog is None or words > 14:
        return
    from src.agent.smalltalk import reply
    from src.catalog.doc_resolver import correct_names, resolve_document, swap_document
    if reply(q, catalog) is not None:
        return
    prev_doc = resolve_document(prev, catalog)
    about = _ABOUT_OTHER.search(q)
    if about:
        subject = correct_names(about.group("x") or about.group("y"), catalog)
        if resolve_document(subject, catalog):
            swapped = swap_document(prev[:1200], subject, catalog)
            if swapped:
                req.query = swapped[:2000]
            return
    selected = req.document_id or req.document_ids
    if prev_doc and not selected and (about or _POINTS_BACK.search(q)) and not resolve_document(correct_names(q, catalog), catalog):
        name = re.sub(r"\.pdf$", "", catalog.documents[prev_doc].filename, flags=re.I)
        req.query = f"{q.rstrip('?. ')} in the {name}?"[:2000]


def _validate_query(req: "QueryRequest") -> None:
    if not state.agent:
        raise HTTPException(status_code=503, detail="Agent service is not initialized.")
    if not req.query or not req.query.strip() or len(req.query) > 2000:
        raise HTTPException(status_code=400, detail="Query must be 1-2000 characters.")
    wanted = set(req.document_ids or []) | ({req.document_id} if req.document_id else set())
    if wanted - set(state.documents):
        raise HTTPException(status_code=404, detail="A selected contract is no longer loaded. Clear the selection and try again.")


def _public_answer(response: AgentResponse) -> Dict[str, Any]:
    """The answer as clients get it. The working data of each step stays on the server:
    it holds drafts that were withheld because they could not be checked, whole contract
    passages (about half a megabyte per answer) and raw errors of the model service."""
    body = response.model_dump()
    for step in (body.get("trace") or {}).get("steps") or []:
        call, result = step.get("tool_call") or {}, step.get("result") or {}
        call["arguments"] = {k: v for k, v in (call.get("arguments") or {}).items()
                             if k not in ("evidence_bundle", "graph_results")}
        step["result"] = {k: result.get(k) for k in ("call_id", "tool_name", "status", "latency_ms")}
    md = body.get("metadata") or {}
    if md.get("llm_error"):
        md["llm_error"] = "The language model could not be reached."
    for failure in md.get("tool_failures") or []:
        failure.pop("error", None)
    return body


def _cache_answer(cache_key: str, response: AgentResponse, dumped: Dict[str, Any]) -> None:
    # Do not cache degraded answers: the next request should retry the LLM.
    md = response.metadata or {}
    if md.get("answer_mode") != "fallback" and not md.get("answer_withheld"):
        if len(state.query_cache) >= 256:
            state.query_cache.pop(next(iter(state.query_cache)))
        state.query_cache[cache_key] = dumped
        if state.answer_mark:
            from src.api import answer_cache
            prefix = f"v{state.corpus_version}::"
            answer_cache.save_later(state.answer_mark, {k[len(prefix):]: v for k, v in list(state.query_cache.items())
                                                        if k.startswith(prefix)})


@app.post("/api/query")
async def process_agent_query(
    req: QueryRequest,
    principal: Principal = Depends(require_role("viewer")),
) -> Dict[str, Any]:
    """Answer a question with the grounded agent (cached per corpus version and scope)."""
    _validate_query(req)
    _resolve_followup(req)
    cache_key = _query_cache_key(req)
    cached = state.query_cache.get(cache_key)
    if cached is not None:
        metrics.inc("contractlens_query_cache_hits_total")
        return cached

    lease = _take_query_slot()  # "busy" first, so a 503 costs no quota
    try:
        check_query_quota(principal)
    except HTTPException:
        _release_query_slot(lease)
        raise
    t0 = time.perf_counter()
    response = await _run_query(req, lease=lease)
    latency_ms = (time.perf_counter() - t0) * 1000.0
    response.metadata["latency_ms"] = round(latency_ms, 1)
    _record_query(req, response, latency_ms, principal, cached=False)
    response.metadata["resolved_query"] = req.query  # the next follow-up builds on this
    dumped = _public_answer(response)
    _cache_answer(cache_key, response, dumped)
    return dumped


def _status_event(md: Dict[str, Any]) -> Dict[str, str]:
    if md.get("verified"):
        return {"step": "verified", "message": "Claims checked against the cited clauses"}
    if md.get("answer_withheld"):
        return {"step": "unverified", "message": "Answer could not be verified and was withheld"}
    return {"step": "unverified", "message": "Answer not fully checked against the cited clauses"}


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@app.post("/api/query/stream")
async def stream_agent_query(req: QueryRequest, principal: Principal = Depends(require_role("viewer"))):
    """Server-Sent Events: tool steps as they happen, the answer while it is written, then
    the final checked answer.

    `draft` events carry the text before it has been checked: {"text": all so far} or
    {"append": new part}. Clients label it as a draft and replace it with the answer in
    `token` / `complete`, which may differ or be withheld. CONTRACTLENS_STREAM_DRAFTS=off
    sends the checked answer only."""
    from fastapi.responses import StreamingResponse

    _validate_query(req)
    _resolve_followup(req)
    cache_key = _query_cache_key(req)
    cached = state.query_cache.get(cache_key)
    if cached is not None:
        metrics.inc("contractlens_query_cache_hits_total")

        async def replay():
            yield _sse("status", _status_event(cached.get("metadata") or {}))
            yield _sse("token", {"token": cached.get("answer", "")})
            yield _sse("complete", {**cached, "cached": True})

        return StreamingResponse(replay(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    lease = _take_query_slot()  # before the response starts, so "busy" is a real 503
    try:
        check_query_quota(principal)
    except HTTPException:
        _release_query_slot(lease)
        raise
    loop = asyncio.get_running_loop()
    queue: "asyncio.Queue[Any]" = asyncio.Queue()
    cancel_event = threading.Event()

    def capture_step(tool_name: str, action_label: str) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, ("trace", {"tool_name": tool_name, "label": action_label}))

    def capture_draft(event: Dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, ("draft", event))

    drafts_on = env("CONTRACTLENS_STREAM_DRAFTS", "on").lower() not in ("off", "false", "0", "no")

    async def runner() -> None:
        t0 = time.perf_counter()
        try:
            resp = await _run_query(req, step_callback=capture_step, cancel_event=cancel_event, lease=lease,
                                    on_draft=capture_draft if drafts_on else None)
            latency_ms = (time.perf_counter() - t0) * 1000.0
            resp.metadata["latency_ms"] = round(latency_ms, 1)
            resp.metadata["resolved_query"] = req.query
            _record_query(req, resp, latency_ms, principal, cached=False)
            await queue.put(("complete", resp))
        except Exception as exc:  # reported to the client as an error event
            logger.exception("Streaming query failed")
            await queue.put(("error", exc))

    async def event_generator():
        task = asyncio.create_task(runner())
        try:
            yield ": ping\n\n"
            yield _sse("status", {"step": "reading", "message": "Reading your question"})
            while True:
                kind, payload = await queue.get()
                if kind == "trace":
                    yield _sse("trace", payload)
                elif kind == "draft":
                    if payload.get("done"):
                        yield _sse("status", {"step": "verifying", "message": "Checking the answer against the clauses"})
                    else:
                        yield _sse("draft", payload)
                elif kind == "complete":
                    md = payload.metadata or {}
                    yield _sse("status", _status_event(md))
                    yield _sse("token", {"token": payload.answer})
                    body = _public_answer(payload)
                    _cache_answer(cache_key, payload, body)
                    body["provider_telemetry"] = {"answer_mode": md.get("answer_mode"), "provider": md.get("provider")}
                    yield _sse("complete", body)
                    break
                else:
                    yield _sse("error", {"message": "The query failed; see server logs with this request id."})
                    break
        except asyncio.CancelledError:
            cancel_event.set()  # the worker thread stops sending model calls
            task.cancel()
            raise

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
