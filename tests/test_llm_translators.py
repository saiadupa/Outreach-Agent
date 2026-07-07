"""Tests for the Anthropic <-> OpenAI translators in agent/llm.py."""
import json


def test_tools_anth_to_openai_shape():
    from outreach_agent.agent.llm import _anth_tools_to_openai
    anth_tools = [
        {"name": "do_thing", "description": "does it",
         "input_schema": {"type": "object", "properties": {"x": {"type": "string"}}}},
    ]
    oai = _anth_tools_to_openai(anth_tools)
    assert len(oai) == 1
    assert oai[0]["type"] == "function"
    assert oai[0]["function"]["name"] == "do_thing"
    assert oai[0]["function"]["parameters"]["properties"]["x"]["type"] == "string"


def test_messages_translation_text_only():
    from outreach_agent.agent.llm import _anth_msgs_to_openai
    oai = _anth_msgs_to_openai(
        [{"role": "user", "content": "hello"}],
        system="you are a bot",
    )
    assert oai[0] == {"role": "system", "content": "you are a bot"}
    assert oai[1] == {"role": "user", "content": "hello"}


def test_messages_translation_assistant_with_tool_use():
    from outreach_agent.agent.llm import _anth_msgs_to_openai
    canonical = [
        {"role": "user", "content": "find x"},
        {"role": "assistant", "content": [
            {"type": "text", "text": "I will search"},
            {"type": "tool_use", "id": "tid1", "name": "web_search",
             "input": {"q": "x"}},
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "tid1", "content": '{"n":3}'}
        ]},
    ]
    oai = _anth_msgs_to_openai(canonical, system="sys")
    # system + user + assistant + tool
    assert len(oai) == 4
    assert oai[2]["role"] == "assistant"
    assert oai[2]["content"] == "I will search"
    assert oai[2]["tool_calls"][0]["function"]["name"] == "web_search"
    # arguments are JSON-encoded for OpenAI
    args = json.loads(oai[2]["tool_calls"][0]["function"]["arguments"])
    assert args == {"q": "x"}
    assert oai[3]["role"] == "tool"
    assert oai[3]["tool_call_id"] == "tid1"
    assert oai[3]["content"] == '{"n":3}'


def test_provider_label_anthropic_default(monkeypatch):
    monkeypatch.delenv("OUTREACH_AGENT_LLM_PROVIDER", raising=False)
    import importlib
    from outreach_agent import config as cfg
    importlib.reload(cfg)
    from outreach_agent.agent import llm
    importlib.reload(llm)
    assert "Claude" in llm.provider_label()


def test_provider_label_hermes(monkeypatch):
    monkeypatch.setenv("OUTREACH_AGENT_LLM_PROVIDER", "hermes")
    monkeypatch.setenv("HERMES_MODEL", "my-hermes")
    import importlib
    from outreach_agent import config as cfg
    importlib.reload(cfg)
    from outreach_agent.agent import llm
    importlib.reload(llm)
    assert llm.provider_label() == "Hermes (my-hermes)"


def test_hermes_refuses_without_key(monkeypatch):
    monkeypatch.setenv("OUTREACH_AGENT_LLM_PROVIDER", "hermes")
    monkeypatch.setenv("HERMES_API_KEY", "")
    import importlib
    from outreach_agent import config as cfg
    importlib.reload(cfg)
    from outreach_agent.agent import llm
    importlib.reload(llm)
    import pytest
    with pytest.raises(RuntimeError, match="HERMES_API_KEY"):
        llm.HermesLLM()


def test_hermes_appends_v1_to_base_url(monkeypatch):
    monkeypatch.setenv("OUTREACH_AGENT_LLM_PROVIDER", "hermes")
    monkeypatch.setenv("HERMES_API_KEY", "xx")
    monkeypatch.setenv("HERMES_BASE_URL", "http://localhost:8642")
    import importlib
    from outreach_agent import config as cfg
    importlib.reload(cfg)
    from outreach_agent.agent import llm
    importlib.reload(llm)
    client = llm.HermesLLM()
    assert str(client._client.base_url).rstrip("/").endswith("/v1")


def test_hermes_does_not_double_v1(monkeypatch):
    monkeypatch.setenv("OUTREACH_AGENT_LLM_PROVIDER", "hermes")
    monkeypatch.setenv("HERMES_API_KEY", "xx")
    monkeypatch.setenv("HERMES_BASE_URL", "http://localhost:8642/v1")
    import importlib
    from outreach_agent import config as cfg
    importlib.reload(cfg)
    from outreach_agent.agent import llm
    importlib.reload(llm)
    client = llm.HermesLLM()
    url = str(client._client.base_url).rstrip("/")
    # Should end with /v1 exactly once
    assert url.endswith("/v1") and not url.endswith("/v1/v1")
