"""Answers kept on disk, so a question asked before the app restarted is still instant.

An entry is reused only while everything that shaped it is unchanged: the contracts, the
answering code and the model settings are hashed into a fingerprint, and a file with a
different fingerprint is ignored. The file holds questions and answers about the loaded
contracts; it stays in the git-ignored cache directory. CONTRACTLENS_ANSWER_CACHE=off
keeps answers in memory only.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, Iterable

from src.env import env

logger = logging.getLogger("contractlens.answer_cache")
_lock = threading.Lock()
_KEEP = 60
_CODE_DIRS = ("rag", "agent", "retrieval", "catalog", "ingestion", "graph", "temporal")
_SETTINGS = ("NVIDIA_", "OPENROUTER_", "GEMINI_", "LLM_", "CONTRACTLENS_")


def enabled() -> bool:
    return env("CONTRACTLENS_ANSWER_CACHE", "on").lower() not in ("off", "0", "false", "no")


def cache_file() -> Path:
    from src.api.corpus_store import cache_dir
    return Path(cache_dir()) / "answers.json"


def fingerprint(documents: Iterable[Any]) -> str:
    h = hashlib.sha256()
    for doc in sorted(documents, key=lambda d: d.document_id):
        h.update(f"{doc.document_id}|{doc.filename}|".encode("utf-8"))
        for block in doc.get_all_blocks():
            h.update((block.raw_text or "").encode("utf-8", "ignore"))
    src = Path(__file__).resolve().parent.parent
    for name in _CODE_DIRS:
        for path in sorted((src / name).rglob("*.py")):
            h.update(path.read_bytes())
    for key in sorted(os.environ):
        # Settings that change answers; keys and tokens are left out, even hashed.
        if key.startswith(_SETTINGS) and not any(w in key for w in ("KEY", "TOKEN", "SECRET", "LIMIT")):
            h.update(f"{key}={os.environ[key]}|".encode("utf-8"))
    return h.hexdigest()


def load(mark: str) -> Dict[str, Dict[str, Any]]:
    """Saved answers for this fingerprint, by scope-and-question key."""
    try:
        data = json.loads(cache_file().read_text(encoding="utf-8"))
        return dict(data["answers"]) if data.get("fingerprint") == mark else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:
        logger.warning("Saved answers could not be read (%s); starting empty.", exc)
        return {}


def save(mark: str, answers: Dict[str, Dict[str, Any]]) -> None:
    from fastapi.encoders import jsonable_encoder
    path = cache_file()
    try:
        with _lock:
            answers = dict(list(answers.items())[-_KEEP:])  # an answer with its trace is ~0.3 MB
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"fingerprint": mark, "answers": jsonable_encoder(answers)}), encoding="utf-8")
            tmp.replace(path)
    except Exception as exc:
        logger.warning("Answers could not be saved (%s); they stay in memory.", exc)
