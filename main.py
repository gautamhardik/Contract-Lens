"""Standard entry point for hosts that look for `main:app`.

The application itself lives in src/api/server.py. Run locally with:
    uvicorn main:app --host 0.0.0.0 --port 8000
"""
from src.api.server import app

__all__ = ["app"]
