"""OpenAI 兼容 LLM：消息转换、非流式/流式解析、降级链组装。"""

from types import SimpleNamespace

import pytest

from facta.core.gateway import FallbackLLM
from facta.core.llm import OpenAICompatibleLLM, get_llm
from facta.core.types import Message


class _Completions:
    def __init__(self, result):
        self.result = result
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        return self.result


class _Client:
    def __init__(self, result):
        self.completions = _Completions(result)


def _llm(result, monkeypatch, **env):
    import openai

    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: SimpleNamespace(
        chat=SimpleNamespace(completions=_Completions(result))
    ))
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return OpenAICompatibleLLM("TESTX", "http://default", "default-model")


def test_missing_key_raises(monkeypatch):
    monkeypatch.delenv("TESTX_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="TESTX_API_KEY"):
        OpenAICompatibleLLM("TESTX", "u", "m")


def test_env_overrides_and_pricing(monkeypatch):
    import openai

    captured = {}

    def fake_openai(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(chat=SimpleNamespace(completions=_Completions(None)))

    monkeypatch.setattr(openai, "OpenAI", fake_openai)
    monkeypatch.setenv("TESTX_API_KEY", "k")
    monkeypatch.setenv("TESTX_BASE_URL", "http://override")
    monkeypatch.setenv("TESTX_MODEL", "override-model")
    monkeypatch.setenv("TESTX_TIMEOUT", "7")
    llm = OpenAICompatibleLLM("TESTX", "http://default", "default-model", 1.0, 2.0)
    assert captured == {"api_key": "k", "base_url": "http://override", "timeout": 7.0}
    assert llm._model == "override-model"
    assert llm.pricing == {"in": 1.0, "out": 2.0}


def test_to_openai_three_shapes():
    assert OpenAICompatibleLLM._to_openai(Message(role="tool", content="ok", tool_call_id="t1")) == {
        "role": "tool", "tool_call_id": "t1", "content": "ok",
    }
    calls = [{"id": "c1", "name": "read_file", "arguments": "{}"}]
    assert OpenAICompatibleLLM._to_openai(Message(role="assistant", content="", tool_calls=calls)) == {
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": "c1", "type": "function",
            "function": {"name": "read_file", "arguments": "{}"},
        }],
    }
    assert OpenAICompatibleLLM._to_openai(Message(role="user", content="hi")) == {
        "role": "user", "content": "hi",
    }


def test_generate_without_usage_or_tools(monkeypatch):
    reply = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="hello", tool_calls=None))],
        usage=None,
    )
    llm = _llm(reply, monkeypatch, TESTX_API_KEY="k")
    msg = llm.generate([Message(role="user", content="hi")])
    assert msg.content == "hello"
    assert msg.usage is None
    assert msg.tool_calls is None


def test_generate_with_usage_and_tool_calls(monkeypatch):
    usage = SimpleNamespace(
        prompt_tokens=3,
        completion_tokens=4,
        prompt_cache_hit_tokens=1,
        prompt_cache_miss_tokens=2,
        completion_tokens_details=SimpleNamespace(reasoning_tokens=5),
    )
    call = SimpleNamespace(id="c1", function=SimpleNamespace(name="read_file", arguments="{}"))
    reply = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))],
        usage=usage,
    )
    llm = _llm(reply, monkeypatch, TESTX_API_KEY="k")
    msg = llm.generate([Message(role="user", content="hi")], tools=[{"type": "function"}])
    assert msg.content == ""
    assert msg.usage == {
        "prompt_tokens": 3,
        "completion_tokens": 4,
        "prompt_cache_hit_tokens": 1,
        "prompt_cache_miss_tokens": 2,
        "reasoning_tokens": 5,
    }
    assert msg.tool_calls == [{"id": "c1", "name": "read_file", "arguments": "{}"}]


def test_generate_stream_usage_only_and_tool_chunks(monkeypatch):
    usage_chunk = SimpleNamespace(
        choices=[],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=2),
    )
    text_chunk = SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content="he", tool_calls=None))],
        usage=None,
    )
    tool_chunk = SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(
            content=None,
            tool_calls=[SimpleNamespace(
                index=0, id="c1",
                function=SimpleNamespace(name="read_file", arguments='{"p":1}'),
            )],
        ))],
        usage=None,
    )
    llm = _llm([usage_chunk, text_chunk, tool_chunk], monkeypatch, TESTX_API_KEY="k")
    chunks = list(llm.generate_stream([Message(role="user", content="hi")], tools=[{"type": "function"}]))
    assert chunks[0].usage["prompt_tokens"] == 1
    assert chunks[1].content == "he"
    assert chunks[2].tool_calls[0]["name"] == "read_file"
    assert chunks[2].usage is None


def test_usage_of_returns_none():
    assert OpenAICompatibleLLM._usage_of(SimpleNamespace(usage=None)) is None


def test_get_llm_unknown_and_backup_chain(monkeypatch):
    with pytest.raises(ValueError, match="未知的模型提供方"):
        get_llm("nope")

    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    chain = get_llm("openai", with_mock_fallback=False)
    assert isinstance(chain, FallbackLLM)
    assert [item.name for item in chain.candidates] == ["openai", "deepseek", "deepseek-flash"]

    single = get_llm("openai")
    assert isinstance(single, FallbackLLM)
    assert single.candidates[-1].name == "mock"
