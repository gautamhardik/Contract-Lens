"""Vercel Python Function: the FastAPI app.

vercel.json rewrites /api/*, /healthz, /metrics and the API docs here; the app sees the original
path. On Vercel the corpus lives in Neon Postgres and Vercel Blob (DATABASE_URL and
BLOB_READ_WRITE_TOKEN); see docs/DEPLOY_VERCEL.md.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.api.server import app  # noqa: E402

__all__ = ["app"]
