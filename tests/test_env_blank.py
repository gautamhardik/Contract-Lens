"""Hosting dashboards pass empty form fields as variables set to "".

Before 2026-12-11 that crashed the API at import (int("") for the rate limit), so a
managed deploy showed only a gateway error. Blank must mean "use the default".
"""
import importlib

import pytest

from src.env import env, env_float, env_int

BLANKABLE = [
    "NVIDIA_MODEL_NAME", "NVIDIA_EMBED_MODEL", "NVIDIA_TIMEOUT_SECONDS", "NVIDIA_MAX_TOKENS",
    "CONTRACTLENS_LLM_PLANNER", "CONTRACTLENS_DENSE", "CONTRACTLENS_CORS_ORIGINS",
    "CONTRACTLENS_RATE_LIMIT", "CONTRACTLENS_DATA_DIR", "CONTRACTLENS_LOG_FORMAT",
]


def test_blank_and_unset_both_give_the_default(monkeypatch):
    monkeypatch.setenv("X_BLANK", "   ")
    monkeypatch.delenv("X_UNSET", raising=False)
    assert env("X_BLANK", "d") == env("X_UNSET", "d") == "d"
    assert env_int("X_BLANK", 7) == 7 and env_float("X_BLANK", 1.5) == 1.5
    monkeypatch.setenv("X_BAD", "abc")
    assert env_int("X_BAD", 7) == 7


@pytest.mark.parametrize("name", BLANKABLE)
def test_api_imports_with_blank_setting(monkeypatch, name):
    monkeypatch.setenv(name, "")
    from src.api import auth
    importlib.reload(auth)  # the rate limit is read at import time
    assert auth.rate_limiter.rpm > 0


def test_blank_data_dir_keeps_the_default_location(monkeypatch):
    from src.api import corpus_store
    monkeypatch.setenv("CONTRACTLENS_DATA_DIR", "")
    monkeypatch.delenv("CONTRACTLENS_RAW_DIR", raising=False)
    assert str(corpus_store.raw_dir()).replace("\\", "/") == "Data/raw"


def test_blank_llm_limits_use_defaults(monkeypatch):
    from src.rag.nvidia_provider import NvidiaNIMProvider
    monkeypatch.setenv("NVIDIA_TIMEOUT_SECONDS", "")
    monkeypatch.setenv("NVIDIA_MAX_TOKENS", "")
    p = NvidiaNIMProvider(api_key="k")
    assert p.timeout_seconds == 45.0 and p.max_tokens == 1500
