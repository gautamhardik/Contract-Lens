"""The answer while it is being written.

A client that streams (POST /api/query/stream) registers a listener for the time of its
question. The model call then runs in streaming mode, and the text of the "answer" field
is passed on as it arrives, before it has been checked against the clauses. It is a
draft: the client must label it so and replace it with the final, checked answer.

The listener travels with the request in a context variable, so providers without
streaming simply never call it.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import re
import time
from typing import Callable, Iterator, Optional

Emit = Callable[[dict], None]
_listener: contextvars.ContextVar[Optional[Emit]] = contextvars.ContextVar("contractlens_draft", default=None)

_START = re.compile(r'"answer"\s*:\s*"')
# An escape or an evidence id that has not fully arrived yet: "\u20", " [E1", " (E2, ".
_OPEN_ESCAPE = re.compile(r"\\(?:u[0-9a-fA-F]{0,3})?$")
_OPEN_ID = re.compile(r"\s*[\[(](?:E[\d,;\s\]\[E&–-]*)?$")


@contextlib.contextmanager
def listening(emit: Optional[Emit]) -> Iterator[None]:
    token = _listener.set(emit)
    try:
        yield
    finally:
        _listener.reset(token)


def active() -> bool:
    return _listener.get() is not None


def writer() -> Optional["DraftWriter"]:
    emit = _listener.get()
    return DraftWriter(emit) if emit else None


def partial_answer(raw: str) -> tuple[str, bool]:
    """(text of the "answer" field so far, whether the field is complete)."""
    m = _START.search(raw)
    if not m:
        return "", False
    body, i = raw[m.end():], 0
    while i < len(body):
        if body[i] == "\\":
            i += 2
        elif body[i] == '"':
            break
        else:
            i += 1
    done = i < len(body)
    body = body[:i] if done else _OPEN_ESCAPE.sub("", body) if not body.endswith("\\\\") else body
    try:
        return json.loads(f'"{body}"', strict=False), done
    except json.JSONDecodeError:
        return "", done


class DraftWriter:
    """Collects the raw reply and reports the readable part a few times a second."""

    def __init__(self, emit: Emit, every_seconds: float = 0.12):
        self.emit, self.every = emit, every_seconds
        self.raw, self.sent, self.last, self.done = "", "", 0.0, False

    def feed(self, piece: str) -> None:
        self.raw += piece
        now = time.monotonic()
        if self.done or now - self.last < self.every and '"' not in piece:
            return
        self.last = now
        from src.rag.generator import strip_evidence_ids
        text, self.done = partial_answer(self.raw)
        if not self.done:
            text = _OPEN_ID.sub("", text)
        text = strip_evidence_ids(text)
        if text and text != self.sent:
            # Only the new part when the text grew; the whole text when it changed.
            grew = bool(self.sent) and text.startswith(self.sent)
            self.emit({"append": text[len(self.sent):]} if grew else {"text": text})
            self.sent = text
        if self.done:
            self.emit({"done": True})
