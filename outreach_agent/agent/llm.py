"""LLM provider abstraction.

Lets the agent loop drive either:
  - 'anthropic' — direct Claude via the Anthropic SDK (default)
  - 'hermes'    — Nous Research's Hermes Agent, an OpenAI-compatible endpoint
                  exposing /v1/chat/completions with tool-use support.

The CANONICAL message history format internally matches Anthropic's format:
  [
    {"role": "user", "content": "string"},
    {"role": "assistant", "content": [TextBlock, ToolUseBlock, ...]},
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "...", "content": "..."}]},
  ]
The Hermes client converts to/from OpenAI format at the API boundary.

Both clients return a normalized `LLMResponse` so the agent loop is
provider-agnostic.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import anthropic
from openai import OpenAI

from outreach_agent.config import settings
from outreach_agent.util.logging import get_logger

log = get_logger("agent.llm")


# -------------------------------------------------------------------------
# Normalized response shape — agent loop only sees this
# -------------------------------------------------------------------------


@dataclass
class ToolUse:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class LLMResponse:
    text: str                          # joined text from all text blocks
    tool_uses: list[ToolUse] = field(default_factory=list)
    stop_reason: str = "end_turn"      # 'end_turn' | 'tool_use' | 'max_tokens' | other
    input_tokens: int = 0
    output_tokens: int = 0
    # `assistant_content` is in CANONICAL Anthropic-block format and is what
    # the caller appends to the message history.
    assistant_content: list[dict[str, Any]] = field(default_factory=list)


# -------------------------------------------------------------------------
# Anthropic ↔ OpenAI translators
# -------------------------------------------------------------------------


def _anth_tools_to_openai(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for t in tools or []:
        out.append({
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
            },
        })
    return out


def _block_get(block, attr):
    """Read an attribute from either a dict or an SDK object."""
    if isinstance(block, dict):
        return block.get(attr)
    return getattr(block, attr, None)


def _anth_msgs_to_openai(messages: list[dict[str, Any]],
                        system: str) -> list[dict[str, Any]]:
    """Convert canonical (Anthropic) history → OpenAI messages array."""
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content")

        if role == "user":
            # content can be a plain string OR a list of blocks (tool_result list)
            if isinstance(content, str):
                out.append({"role": "user", "content": content})
                continue
            if isinstance(content, list):
                # Each tool_result becomes a separate OpenAI 'tool' message
                emitted_any = False
                stray_text = []
                for item in content:
                    t = _block_get(item, "type")
                    if t == "tool_result":
                        tool_call_id = _block_get(item, "tool_use_id")
                        result_content = _block_get(item, "content")
                        if isinstance(result_content, list):
                            # blocks → flatten to text
                            result_content = "\n".join(
                                _block_get(b, "text") or "" for b in result_content
                                if _block_get(b, "type") == "text"
                            )
                        out.append({
                            "role": "tool",
                            "tool_call_id": tool_call_id,
                            "content": str(result_content) if result_content is not None else "",
                        })
                        emitted_any = True
                    elif t == "text":
                        stray_text.append(_block_get(item, "text") or "")
                if stray_text:
                    out.append({"role": "user", "content": "\n".join(stray_text)})
                if not emitted_any and not stray_text:
                    out.append({"role": "user", "content": ""})
            continue

        if role == "assistant":
            # content is a list of blocks (TextBlock, ToolUseBlock)
            text_parts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            blocks = content if isinstance(content, list) else [content]
            for b in blocks:
                t = _block_get(b, "type")
                if t == "text":
                    text_parts.append(_block_get(b, "text") or "")
                elif t == "tool_use":
                    tool_calls.append({
                        "id": _block_get(b, "id"),
                        "type": "function",
                        "function": {
                            "name": _block_get(b, "name"),
                            "arguments": json.dumps(_block_get(b, "input") or {}, default=str),
                        },
                    })
            msg_out: dict[str, Any] = {"role": "assistant"}
            msg_out["content"] = "\n".join(text_parts) if text_parts else None
            if tool_calls:
                msg_out["tool_calls"] = tool_calls
            out.append(msg_out)
            continue

    return out


def _openai_resp_to_blocks(resp) -> tuple[list[dict[str, Any]], LLMResponse]:
    """Turn an OpenAI chat.completion response into:
       (assistant_content_blocks_in_anthropic_format, LLMResponse)"""
    choice = resp.choices[0]
    msg = choice.message
    blocks: list[dict[str, Any]] = []
    text = msg.content or ""
    tool_uses: list[ToolUse] = []

    if text:
        blocks.append({"type": "text", "text": text})

    for tc in (msg.tool_calls or []):
        try:
            args = json.loads(tc.function.arguments or "{}")
        except json.JSONDecodeError:
            args = {}
        blocks.append({
            "type": "tool_use",
            "id": tc.id,
            "name": tc.function.name,
            "input": args,
        })
        tool_uses.append(ToolUse(id=tc.id, name=tc.function.name, input=args))

    stop = "tool_use" if tool_uses else (
        "end_turn" if choice.finish_reason in (None, "stop") else (choice.finish_reason or "end_turn")
    )
    usage = getattr(resp, "usage", None)
    return blocks, LLMResponse(
        text=text,
        tool_uses=tool_uses,
        stop_reason=stop,
        input_tokens=getattr(usage, "prompt_tokens", 0) if usage else 0,
        output_tokens=getattr(usage, "completion_tokens", 0) if usage else 0,
        assistant_content=blocks,
    )


# -------------------------------------------------------------------------
# Clients
# -------------------------------------------------------------------------


class AnthropicLLM:
    name = "anthropic"

    def __init__(self) -> None:
        if not settings.anthropic_api_key:
            raise RuntimeError("ANTHROPIC_API_KEY not set")
        self._client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
        self.model = settings.model

    def create(
        self, *, system: str, messages: list[dict[str, Any]],
        tools: list[dict[str, Any]], max_tokens: int = 2048,
    ) -> LLMResponse:
        resp = self._client.messages.create(
            model=self.model, max_tokens=max_tokens,
            system=system, tools=tools, messages=messages,
        )
        text_parts: list[str] = []
        tool_uses: list[ToolUse] = []
        assistant_content: list[dict[str, Any]] = []
        for block in resp.content:
            t = getattr(block, "type", None)
            if t == "text":
                text_parts.append(block.text or "")
                assistant_content.append({"type": "text", "text": block.text or ""})
            elif t == "tool_use":
                tool_uses.append(ToolUse(id=block.id, name=block.name,
                                          input=dict(block.input or {})))
                assistant_content.append({
                    "type": "tool_use", "id": block.id, "name": block.name,
                    "input": dict(block.input or {}),
                })
        usage = getattr(resp, "usage", None)
        return LLMResponse(
            text="\n".join(text_parts).strip(),
            tool_uses=tool_uses,
            stop_reason=str(resp.stop_reason or "end_turn"),
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
            assistant_content=assistant_content,
        )


class HermesLLM:
    """Talks to a Hermes Agent endpoint (OpenAI-compatible).

    Hermes API server: https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server/
    """
    name = "hermes"

    def __init__(self) -> None:
        if not settings.hermes_api_key:
            raise RuntimeError("HERMES_API_KEY not set")
        base = settings.hermes_base_url.rstrip("/")
        if not base.endswith("/v1"):
            base = base + "/v1"
        self._client = OpenAI(
            api_key=settings.hermes_api_key,
            base_url=base,
            # Hermes uses 'Authorization: Bearer ...' — the openai SDK already sends that.
        )
        self.model = settings.hermes_model

    def create(
        self, *, system: str, messages: list[dict[str, Any]],
        tools: list[dict[str, Any]], max_tokens: int = 2048,
    ) -> LLMResponse:
        oai_msgs = _anth_msgs_to_openai(messages, system)
        oai_tools = _anth_tools_to_openai(tools)
        resp = self._client.chat.completions.create(
            model=self.model,
            messages=oai_msgs,
            tools=oai_tools or None,
            tool_choice="auto" if oai_tools else None,
            max_tokens=max_tokens,
        )
        _, normalized = _openai_resp_to_blocks(resp)
        return normalized


# -------------------------------------------------------------------------
# Factory
# -------------------------------------------------------------------------


def get_client():
    """Return the configured LLM client."""
    provider = (settings.llm_provider or "anthropic").lower().strip()
    if provider == "hermes":
        log.info("llm.client", provider="hermes", base_url=settings.hermes_base_url,
                 model=settings.hermes_model)
        return HermesLLM()
    log.info("llm.client", provider="anthropic", model=settings.model)
    return AnthropicLLM()


def provider_label() -> str:
    """Friendly label like 'Claude' or 'Hermes' for status displays."""
    p = (settings.llm_provider or "anthropic").lower().strip()
    if p == "hermes":
        return f"Hermes ({settings.hermes_model})"
    return f"Claude ({settings.model})"
