"""OpenRouter as the backup chat provider: used only when NVIDIA cannot answer."""
import os
from unittest.mock import patch

import pytest

from src.rag import resilience
from src.rag.generator import FailoverLLMProvider, LLMUnavailableError, get_default_llm_provider
from src.rag.nvidia_provider import NvidiaNIMProvider, OpenRouterProvider


class Stub:
    is_live = True

    def __init__(self, name, answer=None):
        self.name, self.answer, self.calls = name, answer, []

    def generate(self, system_prompt, user_prompt, purpose="answer", **kw):
        self.calls.append((purpose, kw))
        if self.answer is None:
            raise LLMUnavailableError(f"{self.name} down")
        return self.answer


@pytest.fixture(autouse=True)
def _reset():
    resilience.chat_breaker.reset()
    resilience.backup_chat_breaker.reset()
    yield
    resilience.chat_breaker.reset()
    resilience.backup_chat_breaker.reset()


def test_primary_answers_and_backup_is_not_called():
    p, b = Stub("nvidia:m", "{}"), Stub("openrouter:m", "{}")
    f = FailoverLLMProvider(p, b)
    assert f.generate("s", "u") == "{}"
    assert b.calls == [] and f.name == "nvidia:m"


def test_backup_answers_when_primary_is_down_and_is_credited():
    p, b = Stub("nvidia:m"), Stub("openrouter:m", '{"a":1}')
    f = FailoverLLMProvider(p, b)
    assert f.generate("s", "u", purpose="judge", thinking=False) == '{"a":1}'
    assert b.calls == [("judge", {"thinking": False})]
    assert f.name == "openrouter:m"


def test_both_down_raises_with_both_reasons():
    f = FailoverLLMProvider(Stub("nvidia:m"), Stub("openrouter:m"))
    with pytest.raises(LLMUnavailableError, match="nvidia:m down; backup: openrouter:m down"):
        f.generate("s", "u")


def test_no_backup_when_the_request_was_cancelled():
    import threading
    b = Stub("openrouter:m", "{}")
    f = FailoverLLMProvider(Stub("nvidia:m"), b)
    ev = threading.Event()
    ev.set()
    with resilience.cancellable(ev), pytest.raises(LLMUnavailableError):
        f.generate("s", "u")
    assert b.calls == []


def test_openrouter_turns_reasoning_off_its_own_way_and_has_its_own_breaker():
    sent = []
    prov = OpenRouterProvider(api_key="k", max_retries=1)
    prov._post = lambda payload, timeout=None: sent.append(dict(payload)) or {
        "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]}
    assert prov.generate("s", "u", thinking=False) == "{}"
    assert sent[0]["reasoning"] == {"enabled": False} and "chat_template_kwargs" not in sent[0]
    assert prov.ENDPOINT_URL.startswith("https://openrouter.ai/")
    assert prov.breaker is resilience.backup_chat_breaker
    assert NvidiaNIMProvider(api_key="k").breaker is resilience.chat_breaker


def test_factory_wraps_nvidia_with_openrouter_backup():
    env = {"NVIDIA_API_KEY": "n", "OPENROUTER_API_KEY": "o", "LLM_PROVIDER": "", "CONTRACTLENS_LLM_BACKUP": "on"}
    with patch.dict(os.environ, env):
        prov = get_default_llm_provider()
        assert isinstance(prov, FailoverLLMProvider) and isinstance(prov.backup, OpenRouterProvider)
    with patch.dict(os.environ, {**env, "CONTRACTLENS_LLM_BACKUP": "off"}):
        assert isinstance(get_default_llm_provider(), NvidiaNIMProvider)
    with patch.dict(os.environ, {**env, "NVIDIA_API_KEY": ""}):
        assert isinstance(get_default_llm_provider(), OpenRouterProvider)


def test_long_formats_get_room_at_once_and_questions_switch_sooner(monkeypatch):
    from src.rag.generator import FailoverLLMProvider
    from src.rag.nvidia_provider import NvidiaNIMProvider
    seen = []

    def post(self, payload, timeout=None):
        seen.append((payload["max_tokens"], timeout))
        return {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]}
    monkeypatch.setattr(NvidiaNIMProvider, "_post", post)
    p = NvidiaNIMProvider(api_key="k", model_name="m", max_tokens=1000, timeout_seconds=40)
    f = FailoverLLMProvider(p, p)
    f.generate("s", "which law governs?")
    f.generate("s", "ANSWER FORMAT requested by the user: a report")
    assert seen == [(1000, 22.0), (2000, 40.0)]
