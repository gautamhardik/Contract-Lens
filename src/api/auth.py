"""Authentication, roles and rate limiting for the ContractLens API.

Configuration (environment):
- CONTRACTLENS_API_KEYS   comma-separated "key:role" pairs, role = viewer | admin.
                          e.g. "k1-xxxx:admin,k2-yyyy:viewer"
- CONTRACTLENS_API_KEY    legacy single key; treated as an admin key.
- CONTRACTLENS_ANON_ROLE  role given to requests without a key. With no keys configured
                          (local development) any role is allowed; default viewer. With
                          keys configured, only "viewer" opens public read-only access;
                          anything else means every request needs a key.
- CONTRACTLENS_ENV        "production" without API keys runs read-only: nobody can
                          upload, delete or clear, and /api/health reports a warning.
- CONTRACTLENS_RATE_LIMIT requests per minute per client (default 120).
- Questions cost model calls, so they have their own, lower limits (admins exempt;
  answers served from the cache do not count):
  CONTRACTLENS_QUERY_RATE_LIMIT          per client per minute (default 6)
  CONTRACTLENS_QUERY_DAILY_LIMIT         per client per day (default 100)
  CONTRACTLENS_QUERY_GLOBAL_DAILY_LIMIT  all clients together per day (default 1500)

Viewers can read and query; admins can also upload, delete and clear contracts.
"""

from __future__ import annotations

import hashlib
import hmac
import os

from src.env import env, env_int
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional

from fastapi import HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)
BEARER_AUTH = HTTPBearer(auto_error=False)

ROLE_RANK = {"viewer": 1, "admin": 2}


@dataclass(frozen=True)
class Principal:
    client_id: str  # stable, non-secret identifier (key fingerprint or client IP)
    role: str
    authenticated: bool


def _configured_keys() -> Dict[str, str]:
    keys: Dict[str, str] = {}
    for item in os.environ.get("CONTRACTLENS_API_KEYS", "").split(","):
        item = item.strip()
        if not item:
            continue
        key, _, role = item.partition(":")
        role = (role or "viewer").strip().lower()
        if key.strip() and role in ROLE_RANK:
            keys[key.strip()] = role
    legacy = os.environ.get("CONTRACTLENS_API_KEY", "").strip()
    if legacy:
        keys[legacy] = "admin"
    return keys


def auth_is_configured() -> bool:
    return bool(_configured_keys())


def _is_production() -> bool:
    return os.environ.get("CONTRACTLENS_ENV", "").lower() == "production"


def check_production_auth() -> Optional[str]:
    """Return a warning if production runs without keys (it is then read-only).

    The service used to refuse to start here; on managed hosts that surfaced only as an
    opaque gateway error, so it now starts read-only and reports the problem instead.
    """
    if _is_production() and not auth_is_configured():
        return ("CONTRACTLENS_ENV=production without CONTRACTLENS_API_KEYS: running read-only "
                "(uploads, deletes and clears are disabled). Set CONTRACTLENS_API_KEYS.")
    return None


def _anon_role() -> str:
    role = env("CONTRACTLENS_ANON_ROLE", "viewer").lower()
    return role if role in ROLE_RANK else "viewer"


def _fingerprint(key: str) -> str:
    return "key_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


class RateLimiter:
    """Sliding-window limiter per client id (thread-safe)."""

    def __init__(self, requests_per_minute: int = 120):
        self.rpm = requests_per_minute
        self._hits: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def is_allowed(self, client_id: str) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits.setdefault(client_id, deque())
            while q and q[0] <= now - 60.0:
                q.popleft()
            if len(q) >= self.rpm:
                return False
            q.append(now)
            if len(self._hits) > 10_000:  # bound memory: drop idle clients
                for cid in [c for c, dq in self._hits.items() if not dq]:
                    del self._hits[cid]
            return True


rate_limiter = RateLimiter(requests_per_minute=env_int("CONTRACTLENS_RATE_LIMIT", 120))


class WindowCounter:
    """In-process fixed-window counters (used when the store keeps no shared ones)."""

    def __init__(self):
        self._counts: Dict[tuple, int] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, window_seconds: int, limit: int) -> bool:
        bucket = int(time.time() // window_seconds)
        with self._lock:
            k = (key, window_seconds, bucket)
            self._counts[k] = self._counts.get(k, 0) + 1
            if len(self._counts) > 20_000:  # drop expired windows
                for old in [x for x in self._counts if x[2] != int(time.time() // x[1])]:
                    del self._counts[old]
            return self._counts[k] <= limit


_window_counter = WindowCounter()


def _counter_allowed(key: str, window_seconds: int, limit: int) -> bool:
    try:
        from src.storage import get_store
        store = get_store()
        if store.shared:
            allowed = store.counter_hit(key, window_seconds, limit)
            if allowed is not None:
                return allowed
    except Exception as exc:
        logging.getLogger("contractlens.auth").warning("Shared counter unavailable: %s", exc)
    return _window_counter.hit(key, window_seconds, limit)


def check_query_quota(principal: "Principal") -> None:
    """Raise 429 when this client, or the whole site, has asked too many questions.

    Each question costs several calls to the free model API, whose own limit is shared
    by every visitor: without this, one script could use it up for everyone."""
    if principal.role == "admin":
        return
    checks = (
        (f"q:{principal.client_id}", 60, env_int("CONTRACTLENS_QUERY_RATE_LIMIT", 6),
         "Too many questions in a minute. Please wait a moment.", 60),
        (f"qd:{principal.client_id}", 86400, env_int("CONTRACTLENS_QUERY_DAILY_LIMIT", 100),
         "Daily question limit reached for this visitor. Please come back tomorrow.", 3600),
        ("qg:all", 86400, env_int("CONTRACTLENS_QUERY_GLOBAL_DAILY_LIMIT", 1500),
         "This demo has reached its daily question budget. Please come back tomorrow.", 3600),
    )
    for key, window, limit, message, retry_after in checks:
        if not _counter_allowed(key, window, limit):
            try:
                from src.api.observability import metrics
                metrics.inc("contractlens_query_quota_rejections_total", window=str(window))
            except Exception:
                pass
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=message,
                                headers={"Retry-After": str(retry_after)})


def _rate_allowed(client_id: str) -> bool:
    """Shared counters when the corpus store is shared (serverless instances each have
    their own memory); the in-process limiter otherwise or if the store fails."""
    try:
        from src.storage import get_store
        store = get_store()
        if store.shared:
            allowed = store.rate_limit_hit(client_id, rate_limiter.rpm)
            if allowed is not None:
                return allowed
    except Exception as exc:
        logging.getLogger("contractlens.auth").warning("Shared rate limit unavailable: %s", exc)
    return rate_limiter.is_allowed(client_id)


def authenticate(
    request: Request,
    api_key: Optional[str] = Security(API_KEY_HEADER),
    bearer: Optional[HTTPAuthorizationCredentials] = Security(BEARER_AUTH),
) -> Principal:
    keys = _configured_keys()
    token = api_key or (bearer.credentials if bearer else None)
    if keys:
        if token:
            for known, role in keys.items():
                if hmac.compare_digest(token.encode("utf-8"), known.encode("utf-8")):
                    return Principal(_fingerprint(known), role, True)
        # A wrong key is always rejected; a missing key gets public read-only access
        # only when that was asked for explicitly (CONTRACTLENS_ANON_ROLE=viewer).
        if token or _anon_role() != "viewer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing API key.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return Principal(f"ip_{_client_ip(request)}", "viewer", False)
    # No keys: development, or production misconfigured (then capped at viewer).
    role = "viewer" if _is_production() else _anon_role()
    return Principal(f"ip_{_client_ip(request)}", role, False)


def _client_ip(request: Request) -> str:
    """Client address for rate limiting. Behind a proxy the socket address is the
    proxy's, so a forwarding header is used, but only one the platform sets itself
    (a visitor could forge any other): on Vercel (VERCEL=1) x-vercel-forwarded-for,
    which Vercel overwrites; elsewhere only CONTRACTLENS_CLIENT_IP_HEADER if set."""
    header = os.environ.get("CONTRACTLENS_CLIENT_IP_HEADER", "").strip() or (
        "x-vercel-forwarded-for" if os.environ.get("VERCEL") == "1" else "")
    if header:
        value = request.headers.get(header, "").split(",")[0].strip()
        if value:
            return value
    return request.client.host if request.client else "unknown"


def require_role(min_role: str):
    """FastAPI dependency: authenticate, enforce role and per-client rate limit."""

    def _dep(request: Request,
             api_key: Optional[str] = Security(API_KEY_HEADER),
             bearer: Optional[HTTPAuthorizationCredentials] = Security(BEARER_AUTH)) -> Principal:
        principal = authenticate(request, api_key, bearer)
        if ROLE_RANK.get(principal.role, 0) < ROLE_RANK[min_role]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"This action requires the '{min_role}' role.")
        if not _rate_allowed(principal.client_id):
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limit exceeded.")
        request.state.principal = principal
        return principal

    return _dep


def _foreign_origin(request: Request, allowed: List[str]) -> bool:
    """True when a browser says this request comes from another website."""
    origin = (request.headers.get("origin") or "").rstrip("/").lower()
    if not origin:
        return request.headers.get("sec-fetch-site", "").lower() == "cross-site"
    if origin in allowed:
        return False
    hosts = {request.headers.get("host", "").lower(), request.headers.get("x-forwarded-host", "").lower()} - {""}
    return origin.split("://", 1)[-1] not in hosts


class RequestGuardMiddleware:
    """Checks made before a request body is read.

    - Requests that change something are refused when a browser sends them from another
      website: a plain form post needs no CORS permission, so CORS alone does not stop it.
    - Uploads need the admin role up front, and every body has a size limit, so nobody
      can fill the disk with a request that is refused afterwards."""

    BODY_LIMIT = 256 * 1024

    def __init__(self, app, allowed_origins: Optional[List[str]] = None):
        self.app = app
        self.allowed = [o.rstrip("/").lower() for o in (allowed_origins or [])]

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        request = Request(scope)
        path = request.url.path.rstrip("/")
        if _foreign_origin(request, self.allowed):
            return await self._refuse(scope, receive, send, 403, "Requests from other websites are not accepted.")
        limit = self.BODY_LIMIT
        if path == "/api/contracts/upload":
            limit = env_int("CONTRACTLENS_MAX_UPLOAD_TOTAL_MB", 100) * 1024 * 1024
            auth = request.headers.get("authorization", "")
            bearer = (HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth[7:].strip())
                      if auth.lower().startswith("bearer ") else None)
            try:
                role = authenticate(request, request.headers.get("x-api-key"), bearer).role
            except HTTPException as exc:
                return await self._refuse(scope, receive, send, exc.status_code, str(exc.detail))
            if ROLE_RANK.get(role, 0) < ROLE_RANK["admin"]:
                return await self._refuse(scope, receive, send, 403, "This action requires the 'admin' role.")
        too_big = f"The request is too large (limit {limit // 1024} KB)." if limit < 1 << 20 else \
            f"The upload is too large (limit {limit // (1 << 20)} MB in total)."
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > limit:
            return await self._refuse(scope, receive, send, 413, too_big)
        seen, started = 0, False

        async def counted():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body") or b"")
                if seen > limit:
                    raise _BodyTooLarge()
            return message

        async def tracked(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, tracked)
        except _BodyTooLarge:
            if not started:
                await self._refuse(scope, receive, send, 413, too_big)

    @staticmethod
    async def _refuse(scope, receive, send, code: int, detail: str) -> None:
        await JSONResponse({"detail": detail}, status_code=code)(scope, receive, send)


class _BodyTooLarge(Exception):
    pass


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Defense-in-depth HTTP security headers."""

    async def dispatch(self, request: Request, call_next):
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if not request.url.path.startswith(("/docs", "/redoc")):  # Swagger UI loads from a CDN
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
        return response
