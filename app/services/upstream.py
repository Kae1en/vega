"""Upstream provider protocol adapters (OpenAI-compatible, Anthropic, Gemini)."""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Optional
from urllib.parse import quote

from . import compat

PROTOCOLS = ("openai", "anthropic", "gemini")
SUPPORTED_ENDPOINTS = {
    "openai": {"chat/completions", "completions", "embeddings"},
    "anthropic": {"chat/completions", "completions"},
    "gemini": {"chat/completions", "completions", "embeddings"},
}
ANTHROPIC_VERSION = "2023-06-01"


class UnsupportedEndpoint(Exception):
    """Raised when a channel protocol cannot serve the requested endpoint."""


@dataclass
class UpstreamRequest:
    method: str
    url: str
    headers: dict[str, str]
    body: Optional[dict] = None
    stream: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


def normalize_protocol(value: Any) -> str:
    proto = str(value or "openai").strip().lower()
    return proto if proto in PROTOCOLS else "openai"


def _base(base_url: str) -> str:
    return (base_url or "").strip().rstrip("/")


def _join(base_url: str, suffix: str) -> str:
    base = _base(base_url)
    return f"{base}/{suffix.lstrip('/')}"


def _model_path(model: str) -> str:
    name = (model or "").strip()
    if name.startswith("models/"):
        name = name[len("models/") :]
    return name


def _accept(stream: bool) -> str:
    return "text/event-stream" if stream else "application/json"


def _set_default_header(headers: dict[str, str], name: str, value: str) -> None:
    lower = name.lower()
    if not any(k.lower() == lower for k in headers):
        headers[name] = value


def _remove_header(headers: dict[str, str], name: str) -> None:
    lower = name.lower()
    for key in [k for k in headers if k.lower() == lower]:
        headers.pop(key, None)


def _completions_to_chat(body: dict) -> dict:
    prompt = body.get("prompt", "")
    if isinstance(prompt, list):
        prompt = "\n".join(str(p) for p in prompt)
    messages: list[dict] = []
    system = body.get("system")
    if isinstance(system, str) and system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": str(prompt)})
    out = {k: v for k, v in body.items() if k not in ("prompt", "system", "best_of", "echo", "suffix", "logprobs")}
    out["messages"] = messages
    return out


def _openai_request(
    channel,
    endpoint: str,
    body: dict,
    stream: bool,
    inject_usage: bool,
    base_headers: dict[str, str],
) -> UpstreamRequest:
    upstream_body = dict(body)
    upstream_body["model"] = channel.upstream_model
    if inject_usage:
        options = dict(upstream_body.get("stream_options") or {}) if isinstance(upstream_body.get("stream_options"), dict) else {}
        options["include_usage"] = True
        upstream_body["stream_options"] = options
    headers = _auth_headers("openai", base_headers, channel.api_key or "")
    headers["Content-Type"] = "application/json"
    headers["Accept"] = _accept(stream)
    return UpstreamRequest(
        method="POST",
        url=_join(channel.base_url, endpoint),
        headers=headers,
        body=upstream_body,
        stream=stream,
    )


def _anthropic_request(
    channel,
    endpoint: str,
    body: dict,
    stream: bool,
    base_headers: dict[str, str],
) -> UpstreamRequest:
    if endpoint not in SUPPORTED_ENDPOINTS["anthropic"]:
        raise UnsupportedEndpoint(endpoint)
    chat_body = _completions_to_chat(body) if endpoint == "completions" else body
    provider_body, provider_stream = compat.openai_to_anthropic_request(chat_body, channel.upstream_model)
    headers = _auth_headers("anthropic", base_headers, channel.api_key or "")
    headers["Content-Type"] = "application/json"
    headers["Accept"] = _accept(stream)
    _set_default_header(headers, "anthropic-version", ANTHROPIC_VERSION)
    if stream:
        provider_body = {**provider_body, "stream": True}
    else:
        provider_body.pop("stream", None)
    return UpstreamRequest(
        method="POST",
        url=_join(channel.base_url, "messages"),
        headers=headers,
        body=provider_body,
        stream=stream,
        meta={"completions": endpoint == "completions"},
    )


def _gemini_embedding_inputs(body: dict) -> list[str]:
    raw = body.get("input", "")
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        texts: list[str] = []
        for item in raw:
            if isinstance(item, str):
                texts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                texts.append(item["text"])
            elif isinstance(item, (int, float)):
                texts.append(str(item))
        return texts or [""]
    return [str(raw or "")]


def _gemini_request(
    channel,
    endpoint: str,
    body: dict,
    stream: bool,
    base_headers: dict[str, str],
) -> UpstreamRequest:
    if endpoint not in SUPPORTED_ENDPOINTS["gemini"]:
        raise UnsupportedEndpoint(endpoint)
    headers = _auth_headers("gemini", base_headers, channel.api_key or "")
    headers["Content-Type"] = "application/json"
    headers["Accept"] = _accept(stream)
    model = _model_path(channel.upstream_model)
    quoted = quote(model, safe="-._~")
    base = _base(channel.base_url)
    if endpoint == "embeddings":
        requests = []
        for text in _gemini_embedding_inputs(body):
            requests.append(
                {
                    "model": f"models/{model}",
                    "content": {"parts": [{"text": text}]},
                }
            )
        return UpstreamRequest(
            method="POST",
            url=f"{base}/models/{quoted}:batchEmbedContents",
            headers=headers,
            body={"requests": requests},
            stream=False,
            meta={"embeddings": True},
        )
    chat_body = _completions_to_chat(body) if endpoint == "completions" else body
    provider_body = compat.openai_to_gemini_request(chat_body, channel.upstream_model)
    if stream:
        url = f"{base}/models/{quoted}:streamGenerateContent?alt=sse"
    else:
        url = f"{base}/models/{quoted}:generateContent"
    return UpstreamRequest(
        method="POST",
        url=url,
        headers=headers,
        body=provider_body,
        stream=stream,
        meta={"completions": endpoint == "completions"},
    )


def build_request(
    channel,
    endpoint: str,
    body: dict,
    stream: bool,
    inject_usage: bool,
    base_headers: dict[str, str],
) -> UpstreamRequest:
    protocol = normalize_protocol(getattr(channel, "protocol", "openai"))
    if protocol == "anthropic":
        return _anthropic_request(channel, endpoint, body, stream, base_headers)
    if protocol == "gemini":
        return _gemini_request(channel, endpoint, body, stream, base_headers)
    return _openai_request(channel, endpoint, body, stream, inject_usage, base_headers)


# --------------------------------------------------------------------------- non-stream response


def _chat_to_completion_response(obj: dict) -> dict:
    choices = obj.get("choices") if isinstance(obj.get("choices"), list) else []
    out_choices = []
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        text = message.get("content")
        if isinstance(text, list):
            text = compat._as_text(text)
        out_choices.append(
            {
                "text": text if isinstance(text, str) else "",
                "index": choice.get("index", 0),
                "logprobs": None,
                "finish_reason": choice.get("finish_reason"),
            }
        )
    return {
        "id": "cmpl-" + str(obj.get("id") or secrets.token_hex(12)).replace("chatcmpl-", ""),
        "object": "text_completion",
        "created": obj.get("created") or int(time.time()),
        "model": obj.get("model") or "",
        "choices": out_choices,
        "usage": obj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


def _gemini_embeddings_response(obj: dict, model: str) -> dict:
    items = obj.get("embeddings") if isinstance(obj.get("embeddings"), list) else []
    if not items and isinstance(obj.get("embedding"), dict):
        items = [obj["embedding"]]
    data = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        values = item.get("values") if isinstance(item.get("values"), list) else []
        data.append({"object": "embedding", "index": idx, "embedding": values})
    return {"object": "list", "data": data, "model": model}


def normalize_response(channel, endpoint: str, obj: dict, model: str) -> dict:
    protocol = normalize_protocol(getattr(channel, "protocol", "openai"))
    if protocol == "openai":
        return obj
    if protocol == "anthropic":
        converted = compat.anthropic_to_openai_response(obj, model)
        return _chat_to_completion_response(converted) if endpoint == "completions" else converted
    if protocol == "gemini":
        if endpoint == "embeddings":
            return _gemini_embeddings_response(obj, model)
        converted = compat.gemini_to_openai_response(obj, model)
        return _chat_to_completion_response(converted) if endpoint == "completions" else converted
    return obj


# --------------------------------------------------------------------------- streaming


async def _iter_sse(resp) -> AsyncIterator[tuple[str, str]]:
    event = ""
    data_lines: list[str] = []
    async for line in resp.aiter_lines():
        if line == "":
            if data_lines:
                yield event, "\n".join(data_lines)
            event = ""
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            value = line[5:]
            if value.startswith(" "):
                value = value[1:]
            data_lines.append(value)
    if data_lines:
        yield event, "\n".join(data_lines)


def _chunk_id() -> str:
    return "chatcmpl-" + secrets.token_hex(12)


def _base_chunk(model: str, delta: Optional[dict] = None, finish: Optional[str] = None, chunk_id: str = "") -> dict:
    return {
        "id": chunk_id or _chunk_id(),
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": delta if delta is not None else {},
                "finish_reason": finish,
            }
        ],
    }


def _usage_chunk(model: str, prompt: int, completion: int, chunk_id: str = "") -> dict:
    return {
        "id": chunk_id or _chunk_id(),
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [],
        "usage": {
            "prompt_tokens": max(0, int(prompt)),
            "completion_tokens": max(0, int(completion)),
            "total_tokens": max(0, int(prompt)) + max(0, int(completion)),
        },
    }


async def _openai_stream(resp, model: str) -> AsyncIterator[dict]:
    async for _event, data in _iter_sse(resp):
        payload = data.strip()
        if not payload:
            continue
        if payload == "[DONE]":
            break
        try:
            obj = json.loads(payload)
        except ValueError:
            continue
        if isinstance(obj, dict):
            yield obj


async def _anthropic_stream(resp, model: str) -> AsyncIterator[dict]:
    chunk_id = _chunk_id()
    started = False
    input_tokens = 0
    output_tokens = 0
    stop_reason: Optional[str] = None
    tool_indices: dict[int, int] = {}
    next_tool = 0
    usage_sent = False
    finish_sent = False

    async for event, data in _iter_sse(resp):
        if not data.strip():
            continue
        try:
            obj = json.loads(data)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        etype = obj.get("type") or event
        if etype == "message_start":
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
            input_tokens = int(usage.get("input_tokens") or 0)
            output_tokens = int(usage.get("output_tokens") or 0)
            if not started:
                started = True
                yield _base_chunk(model, {"role": "assistant"}, None, chunk_id)
        elif etype == "content_block_start":
            block = obj.get("content_block") if isinstance(obj.get("content_block"), dict) else {}
            btype = block.get("type")
            if btype == "tool_use":
                index = int(obj.get("index") or 0)
                tool_idx = next_tool
                next_tool += 1
                tool_indices[index] = tool_idx
                yield _base_chunk(
                    model,
                    {
                        "tool_calls": [
                            {
                                "index": tool_idx,
                                "id": block.get("id") or compat._new_id("call"),
                                "type": "function",
                                "function": {"name": block.get("name") or "tool", "arguments": ""},
                            }
                        ]
                    },
                    None,
                    chunk_id,
                )
        elif etype == "content_block_delta":
            delta = obj.get("delta") if isinstance(obj.get("delta"), dict) else {}
            dtype = delta.get("type")
            if dtype == "text_delta" and isinstance(delta.get("text"), str):
                if not started:
                    started = True
                    yield _base_chunk(model, {"role": "assistant"}, None, chunk_id)
                yield _base_chunk(model, {"content": delta["text"]}, None, chunk_id)
            elif dtype == "thinking_delta" and isinstance(delta.get("thinking"), str):
                yield _base_chunk(model, {"reasoning_content": delta["thinking"]}, None, chunk_id)
            elif dtype == "input_json_delta":
                block_index = int(obj.get("index") or 0)
                tool_idx = tool_indices.get(block_index)
                if tool_idx is None:
                    tool_idx = next_tool
                    next_tool += 1
                    tool_indices[block_index] = tool_idx
                partial = delta.get("partial_json")
                if isinstance(partial, str) and partial:
                    yield _base_chunk(
                        model,
                        {"tool_calls": [{"index": tool_idx, "function": {"arguments": partial}}]},
                        None,
                        chunk_id,
                    )
        elif etype == "message_delta":
            delta = obj.get("delta") if isinstance(obj.get("delta"), dict) else {}
            if delta.get("stop_reason"):
                stop_reason = compat._OPENAI_STOP.get(str(delta["stop_reason"]), "stop")
            usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
            if usage.get("output_tokens") is not None:
                output_tokens = int(usage.get("output_tokens") or 0)
            if usage.get("input_tokens") is not None:
                input_tokens = int(usage.get("input_tokens") or 0)
            if stop_reason and not finish_sent:
                # Emit the finish chunk once; Anthropic sends one message_delta with a stop reason.
                finish_sent = True
                yield _base_chunk(model, {}, stop_reason, chunk_id)
        elif etype == "message_stop":
            yield _usage_chunk(model, input_tokens, output_tokens, chunk_id)
            usage_sent = True
        elif etype == "error":
            err = obj.get("error") if isinstance(obj.get("error"), dict) else {}
            yield {"error": {"message": err.get("message") or "Anthropic stream error", "type": "upstream_error"}}
            return
    if not usage_sent:
        yield _usage_chunk(model, input_tokens, output_tokens, chunk_id)


async def _gemini_stream(resp, model: str) -> AsyncIterator[dict]:
    chunk_id = _chunk_id()
    finish_sent = False
    usage: Optional[tuple[int, int]] = None
    started = False
    tool_index = 0
    async for event, data in _iter_sse(resp):
        if not data.strip():
            continue
        try:
            obj = json.loads(data)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if isinstance(obj.get("error"), dict):
            yield {"error": {"message": obj["error"].get("message") or "Gemini stream error", "type": "upstream_error"}}
            return
        meta = obj.get("usageMetadata") if isinstance(obj.get("usageMetadata"), dict) else None
        if meta:
            prompt = int(meta.get("promptTokenCount") or 0)
            total = int(meta.get("totalTokenCount") or 0)
            candidates_tokens = int(meta.get("candidatesTokenCount") or 0)
            thoughts = int(meta.get("thoughtsTokenCount") or 0)
            completion = max(candidates_tokens + thoughts, total - prompt if total >= prompt else 0)
            usage = (prompt, completion)
        candidates = obj.get("candidates") if isinstance(obj.get("candidates"), list) else []
        cand = candidates[0] if candidates and isinstance(candidates[0], dict) else {}
        content = cand.get("content") if isinstance(cand.get("content"), dict) else {}
        parts = content.get("parts") if isinstance(content.get("parts"), list) else []
        for part in parts:
            if not isinstance(part, dict):
                continue
            if isinstance(part.get("text"), str):
                if not started:
                    started = True
                    yield _base_chunk(model, {"role": "assistant"}, None, chunk_id)
                if part.get("thought"):
                    yield _base_chunk(model, {"reasoning_content": part["text"]}, None, chunk_id)
                else:
                    yield _base_chunk(model, {"content": part["text"]}, None, chunk_id)
            call = part.get("functionCall") or part.get("function_call")
            if isinstance(call, dict):
                if not started:
                    started = True
                    yield _base_chunk(model, {"role": "assistant"}, None, chunk_id)
                yield _base_chunk(
                    model,
                    {
                        "tool_calls": [
                            {
                                "index": tool_index,
                                "id": compat._new_id("call"),
                                "type": "function",
                                "function": {
                                    "name": call.get("name") or "tool",
                                    "arguments": json.dumps(call.get("args") or {}, ensure_ascii=False),
                                },
                            }
                        ]
                    },
                    None,
                    chunk_id,
                )
                tool_index += 1
        finish = cand.get("finishReason")
        if finish and not finish_sent:
            finish_sent = True
            mapped = compat._OPENAI_FROM_GEMINI.get(str(finish).upper(), "stop")
            yield _base_chunk(model, {}, mapped, chunk_id)
        if not candidates and obj.get("promptFeedback") and not finish_sent:
            finish_sent = True
            yield _base_chunk(model, {}, "content_filter", chunk_id)
    if not finish_sent:
        yield _base_chunk(model, {}, "stop", chunk_id)
    if usage is not None:
        yield _usage_chunk(model, usage[0], usage[1], chunk_id)


def _chat_chunk_to_completion(chunk: dict) -> dict:
    if isinstance(chunk.get("error"), dict) or not chunk.get("choices"):
        return chunk
    choices = []
    for choice in chunk.get("choices") or []:
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
        choices.append(
            {
                "text": delta.get("content") if isinstance(delta.get("content"), str) else "",
                "index": choice.get("index", 0),
                "logprobs": None,
                "finish_reason": choice.get("finish_reason"),
            }
        )
    return {
        "id": "cmpl-" + str(chunk.get("id") or "").replace("chatcmpl-", ""),
        "object": "text_completion",
        "created": chunk.get("created") or int(time.time()),
        "model": chunk.get("model") or "",
        "choices": choices,
    }


async def normalize_stream(channel, endpoint: str, resp, model: str) -> AsyncIterator[dict]:
    protocol = normalize_protocol(getattr(channel, "protocol", "openai"))
    if protocol == "anthropic":
        source = _anthropic_stream(resp, model)
    elif protocol == "gemini":
        source = _gemini_stream(resp, model)
    else:
        source = _openai_stream(resp, model)
    async for chunk in source:
        if endpoint == "completions" and isinstance(chunk, dict) and "choices" in chunk:
            yield _chat_chunk_to_completion(chunk)
        else:
            yield chunk


# --------------------------------------------------------------------------- admin probes


def _auth_headers(protocol: str, headers: dict[str, str], api_key: str) -> dict[str, str]:
    """Apply the protocol's auth header, removing every competing auth header first."""
    out = dict(headers or {})
    for name in ("authorization", "x-api-key", "x-goog-api-key", "api-key"):
        _remove_header(out, name)
    proto = normalize_protocol(protocol)
    if api_key:
        if proto == "anthropic":
            out["x-api-key"] = api_key
        elif proto == "gemini":
            out["x-goog-api-key"] = api_key
        else:
            out["Authorization"] = f"Bearer {api_key}"
    return out


def model_list_request(protocol: str, base_url: str, api_key: str, extra_headers: dict[str, str]) -> tuple[str, dict[str, str]]:
    proto = normalize_protocol(protocol)
    headers = _auth_headers(proto, extra_headers, api_key)
    headers["Accept"] = "application/json"
    if proto == "anthropic":
        _set_default_header(headers, "anthropic-version", ANTHROPIC_VERSION)
        return _join(base_url, "models"), headers
    if proto == "gemini":
        return _join(base_url, "models?pageSize=1000"), headers
    return _join(base_url, "models"), headers


def parse_model_ids(payload: Any, protocol: str = "openai") -> list[str]:
    ids: set[str] = set()
    if isinstance(payload, dict):
        items = payload.get("data")
        if items is None:
            items = payload.get("models")
    else:
        items = payload
    if isinstance(items, list):
        for item in items:
            if isinstance(item, str):
                ids.add(item)
            elif isinstance(item, dict):
                if isinstance(item.get("id"), str):
                    ids.add(item["id"])
                elif isinstance(item.get("name"), str):
                    name = item["name"]
                    if normalize_protocol(protocol) == "gemini" and name.startswith("models/"):
                        name = name[len("models/") :]
                    ids.add(name)
    return sorted(ids)


def chat_probe_request(
    protocol: str,
    base_url: str,
    api_key: str,
    model: str,
    extra_headers: dict[str, str],
) -> tuple[str, dict[str, str], dict]:
    proto = normalize_protocol(protocol)
    headers = _auth_headers(proto, extra_headers, api_key)
    headers["Content-Type"] = "application/json"
    headers["Accept"] = "application/json"
    if proto == "anthropic":
        _set_default_header(headers, "anthropic-version", ANTHROPIC_VERSION)
        return (
            _join(base_url, "messages"),
            headers,
            {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}]},
        )
    if proto == "gemini":
        model_path = _model_path(model)
        return (
            f"{_base(base_url)}/models/{quote(model_path, safe='-._~')}:generateContent",
            headers,
            {
                "contents": [{"role": "user", "parts": [{"text": "ping"}]}],
                "generationConfig": {"maxOutputTokens": 1},
            },
        )
    return (
        _join(base_url, "chat/completions"),
        headers,
        {"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1},
    )
