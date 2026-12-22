"""Wire-format translation between OpenAI, Anthropic, Gemini, Ollama and Responses APIs.

The gateway's canonical internal format is the OpenAI Chat Completions schema. Inbound
compatibility endpoints translate their request into that shape and render responses back;
upstream adapters (see upstream.py) translate canonical requests to native provider APIs.
"""

from __future__ import annotations

import json
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from .relay_errors import RelayError


# --------------------------------------------------------------------------- helpers


def _now() -> int:
    return int(time.time())


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(12)}"


def _json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {_json(data)}\n\n"


def _as_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out: list[str] = []
        for part in content:
            if isinstance(part, str):
                out.append(part)
            elif isinstance(part, dict):
                text = part.get("text")
                if isinstance(text, str):
                    out.append(text)
                elif isinstance(part.get("content"), str):
                    out.append(part["content"])
        return "".join(out)
    if isinstance(content, dict):
        return _as_text([content])
    return "" if content is None else str(content)


def _parse_data_url(url: str) -> Optional[tuple[str, str]]:
    if not isinstance(url, str) or not url.startswith("data:"):
        return None
    head, sep, payload = url[5:].partition(",")
    if not sep:
        return None
    mime = head.split(";", 1)[0] or "application/octet-stream"
    if ";base64" in head:
        return mime, payload
    return mime, payload


def _parse_json_object(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _parse_json_any(value: Any, fallback: Any = None) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return fallback if fallback is not None else value
    return value


def _content_to_parts(content: Any) -> list[dict]:
    """Normalise OpenAI/Anthropic-style message content into a list of parts."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    if isinstance(content, dict):
        return [content]
    if isinstance(content, list):
        return [p for p in content if isinstance(p, (dict, str))]
    return []


def _part_text(part: Any) -> str:
    if isinstance(part, str):
        return part
    if not isinstance(part, dict):
        return ""
    if isinstance(part.get("text"), str):
        return part["text"]
    if part.get("type") == "input_text" and isinstance(part.get("text"), str):
        return part["text"]
    if isinstance(part.get("content"), str):
        return part["content"]
    if isinstance(part.get("content"), list):
        return _as_text(part["content"])
    return ""


def _image_from_part(part: dict) -> Optional[str]:
    """Return an image URL/data URL from an OpenAI, Anthropic or Responses image part."""
    ptype = part.get("type")
    if ptype == "image_url":
        raw = part.get("image_url")
        if isinstance(raw, dict):
            return raw.get("url") if isinstance(raw.get("url"), str) else None
        return raw if isinstance(raw, str) else None
    if ptype == "input_image":
        raw = part.get("image_url")
        if isinstance(raw, str):
            return raw
        if isinstance(raw, dict) and isinstance(raw.get("url"), str):
            return raw["url"]
        return part.get("url") if isinstance(part.get("url"), str) else None
    if ptype == "image":
        source = part.get("source")
        if isinstance(source, dict):
            if source.get("type") == "base64":
                return f"data:{source.get('media_type', 'image/jpeg')};base64,{source.get('data', '')}"
            if isinstance(source.get("url"), str):
                return source["url"]
    return None


def _guess_mime(url: str) -> str:
    low = (url or "").lower().split("?", 1)[0]
    if low.endswith(".png"):
        return "image/png"
    if low.endswith(".webp"):
        return "image/webp"
    if low.endswith(".gif"):
        return "image/gif"
    return "image/jpeg"


def _estimate_text_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def estimate_prompt_tokens(body: dict) -> int:
    """Rough prompt estimate for local count_tokens endpoints."""
    messages = body.get("messages")
    if isinstance(messages, list):
        chars = 0
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if isinstance(content, str):
                chars += len(content)
            elif isinstance(content, list):
                for part in content:
                    chars += len(_part_text(part))
            if msg.get("tool_calls"):
                chars += len(_json(msg["tool_calls"]))
        return _estimate_text_tokens("x" * chars) + 4 * len(messages)
    source = body.get("prompt") or body.get("input") or ""
    if not isinstance(source, str):
        source = _json(source)
    return _estimate_text_tokens(source)


# --------------------------------------------------------------------------- finish reasons


_ANTHROPIC_STOP = {
    "stop": "end_turn",
    "length": "max_tokens",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "content_filter": "end_turn",
}
_OPENAI_STOP = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
    "pause_turn": "stop",
    "refusal": "content_filter",
}
_GEMINI_FINISH = {
    "stop": "STOP",
    "length": "MAX_TOKENS",
    "tool_calls": "STOP",
    "content_filter": "SAFETY",
}
_OPENAI_FROM_GEMINI = {
    "STOP": "stop",
    "MAX_TOKENS": "length",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
    "BLOCKLIST": "content_filter",
    "PROHIBITED_CONTENT": "content_filter",
    "SPII": "content_filter",
    "MALFORMED_FUNCTION_CALL": "stop",
    "OTHER": "stop",
}


# --------------------------------------------------------------------------- Anthropic inbound


def anthropic_to_openai_request(body: dict, model: str) -> dict:
    """Anthropic Messages request -> canonical OpenAI chat request."""
    messages: list[dict] = []
    system = body.get("system")
    if isinstance(system, str) and system:
        messages.append({"role": "system", "content": system})
    elif isinstance(system, list):
        text = _as_text(system)
        if text:
            messages.append({"role": "system", "content": text})

    for raw in body.get("messages") or []:
        if not isinstance(raw, dict):
            continue
        role = raw.get("role") or "user"
        content = raw.get("content")
        if isinstance(content, str):
            messages.append({"role": role, "content": content})
            continue
        parts: list[dict] = []
        tool_calls: list[dict] = []
        tool_result_parts: list[dict] = []
        for block in content or []:
            if isinstance(block, str):
                parts.append({"type": "text", "text": block})
                continue
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                parts.append({"type": "text", "text": block.get("text", "")})
            elif btype == "image":
                url = _image_from_part(block)
                if url:
                    parts.append({"type": "image_url", "image_url": {"url": url}})
            elif btype == "tool_use":
                tool_calls.append(
                    {
                        "id": block.get("id") or _new_id("call"),
                        "type": "function",
                        "function": {
                            "name": block.get("name") or "tool",
                            "arguments": _json(block.get("input") or {}),
                        },
                    }
                )
            elif btype == "tool_result":
                result_text = _as_text(block.get("content"))
                tool_result_parts.append(
                    {
                        "role": "tool",
                        "tool_call_id": block.get("tool_use_id") or "",
                        "content": result_text,
                    }
                )
            elif btype == "thinking":
                if isinstance(block.get("thinking"), str) and block["thinking"]:
                    parts.append({"type": "text", "text": block["thinking"]})
        if tool_result_parts and role == "user":
            # Anthropic bundles tool results into the next user turn. Emit tool messages
            # first, then any remaining text as a user message.
            for item in tool_result_parts:
                messages.append(item)
            text = "".join(p.get("text", "") for p in parts if p.get("type") == "text")
            images = [p for p in parts if p.get("type") != "text"]
            if text or images:
                if images:
                    messages.append({"role": "user", "content": images + ([{"type": "text", "text": text}] if text else [])})
                else:
                    messages.append({"role": "user", "content": text})
            continue
        if tool_calls:
            msg: dict[str, Any] = {"role": "assistant"}
            text = "".join(p.get("text", "") for p in parts if p.get("type") == "text")
            if text:
                msg["content"] = text
            msg["tool_calls"] = tool_calls
            messages.append(msg)
            if parts and any(p.get("type") != "text" for p in parts):
                extra = [p for p in parts if p.get("type") != "text"]
                if extra:
                    messages.append({"role": "user", "content": extra})
            continue
        if len(parts) == 1 and parts[0].get("type") == "text":
            messages.append({"role": role, "content": parts[0].get("text", "")})
        elif parts:
            messages.append({"role": role, "content": parts})
        elif not tool_result_parts:
            messages.append({"role": role, "content": ""})

    out: dict[str, Any] = {"model": model, "messages": messages}
    if body.get("max_tokens") is not None:
        out["max_tokens"] = body["max_tokens"]
    for src, dst in (
        ("temperature", "temperature"),
        ("top_p", "top_p"),
        ("top_k", "top_k"),
    ):
        if body.get(src) is not None:
            out[dst] = body[src]
    if body.get("stop_sequences") is not None:
        out["stop"] = body["stop_sequences"]
    if body.get("stream") is not None:
        out["stream"] = bool(body["stream"])
    tools = []
    for tool in body.get("tools") or []:
        if not isinstance(tool, dict):
            continue
        name = tool.get("name")
        if not name and isinstance(tool.get("function"), dict):
            # Already OpenAI-shaped tool passed to the Anthropic endpoint.
            fn = tool["function"]
            name = fn.get("name")
            description = fn.get("description", "")
            schema = fn.get("parameters") or {}
        else:
            description = tool.get("description", "")
            schema = tool.get("input_schema") or {}
        if not name:
            continue
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description or "",
                    "parameters": schema if isinstance(schema, dict) else {},
                },
            }
        )
    if tools:
        out["tools"] = tools
    choice = body.get("tool_choice")
    if isinstance(choice, dict):
        ctype = choice.get("type")
        if ctype == "auto":
            out["tool_choice"] = "auto"
        elif ctype == "any":
            out["tool_choice"] = "required"
        elif ctype == "none":
            out["tool_choice"] = "none"
        elif ctype == "tool" and choice.get("name"):
            out["tool_choice"] = {"type": "function", "function": {"name": choice["name"]}}
    elif isinstance(choice, str) and choice:
        out["tool_choice"] = choice
    metadata = body.get("metadata")
    if isinstance(metadata, dict) and isinstance(metadata.get("user_id"), str):
        out["user"] = metadata["user_id"]
    return out


def openai_to_anthropic_request(body: dict, model: str) -> tuple[dict, bool]:
    """Canonical OpenAI chat request -> Anthropic Messages request body + stream flag."""
    system_parts: list[str] = []
    messages: list[dict] = []
    tool_names: dict[str, str] = {}

    def add_message(role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"].extend(blocks)
        else:
            messages.append({"role": role, "content": blocks})

    for raw in body.get("messages") or []:
        if not isinstance(raw, dict):
            continue
        role = raw.get("role") or "user"
        content = raw.get("content")
        if role in ("system", "developer"):
            text = _as_text(content)
            if text:
                system_parts.append(text)
            continue
        if role == "tool":
            name = tool_names.get(raw.get("tool_call_id") or "", raw.get("name") or "tool")
            block: dict[str, Any] = {
                "type": "tool_result",
                "tool_use_id": raw.get("tool_call_id") or "",
                "content": _as_text(content),
            }
            add_message("user", [block])
            continue
        blocks: list[dict] = []
        if isinstance(content, str):
            if content:
                blocks.append({"type": "text", "text": content})
        else:
            for part in _content_to_parts(content):
                if isinstance(part, str):
                    if part:
                        blocks.append({"type": "text", "text": part})
                    continue
                ptype = part.get("type")
                if ptype in ("text", "input_text"):
                    text = part.get("text", "")
                    if text:
                        blocks.append({"type": "text", "text": text})
                else:
                    url = _image_from_part(part)
                    if url:
                        parsed = _parse_data_url(url)
                        if parsed:
                            blocks.append(
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": parsed[0],
                                        "data": parsed[1],
                                    },
                                }
                            )
                        else:
                            blocks.append({"type": "image", "source": {"type": "url", "url": url}})
        if role == "assistant":
            for call in raw.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                fn = call.get("function") or {}
                call_id = call.get("id") or _new_id("toolu")
                name = fn.get("name") or "tool"
                tool_names[call_id] = name
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": call_id,
                        "name": name,
                        "input": _parse_json_object(fn.get("arguments")),
                    }
                )
            add_message("assistant", blocks)
        else:
            add_message("user", blocks)

    if not messages:
        messages.append({"role": "user", "content": [{"type": "text", "text": " "}]})

    max_tokens = body.get("max_completion_tokens") or body.get("max_tokens") or 4096
    out: dict[str, Any] = {
        "model": model,
        "max_tokens": int(max_tokens) if isinstance(max_tokens, (int, float)) else 4096,
        "messages": messages,
    }
    if system_parts:
        out["system"] = "\n\n".join(system_parts)
    for src, dst in (("temperature", "temperature"), ("top_p", "top_p")):
        if body.get(src) is not None:
            out[dst] = body[src]
    stop = body.get("stop")
    if isinstance(stop, str) and stop:
        out["stop_sequences"] = [stop]
    elif isinstance(stop, list) and stop:
        out["stop_sequences"] = [str(s) for s in stop if s]
    tools = []
    for tool in body.get("tools") or []:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        name = fn.get("name")
        if not name:
            continue
        tools.append(
            {
                "name": name,
                "description": fn.get("description") or "",
                "input_schema": fn.get("parameters") if isinstance(fn.get("parameters"), dict) else {"type": "object", "properties": {}},
            }
        )
    if tools:
        out["tools"] = tools
    choice = body.get("tool_choice")
    if choice == "auto":
        out["tool_choice"] = {"type": "auto"}
    elif choice == "required":
        out["tool_choice"] = {"type": "any"}
    elif choice == "none":
        out["tool_choice"] = {"type": "none"}
    elif isinstance(choice, dict):
        fn = choice.get("function") if isinstance(choice.get("function"), dict) else {}
        name = fn.get("name") or choice.get("name")
        if name:
            out["tool_choice"] = {"type": "tool", "name": name}
    if isinstance(body.get("user"), str) and body["user"]:
        out["metadata"] = {"user_id": body["user"]}
    stream = bool(body.get("stream"))
    if stream:
        out["stream"] = True
    return out, stream


def anthropic_to_openai_response(obj: dict, model: str) -> dict:
    """Anthropic Messages response -> canonical OpenAI chat response."""
    content = obj.get("content") if isinstance(obj.get("content"), list) else []
    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    tool_calls: list[dict] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            text_parts.append(block.get("text", ""))
        elif btype == "thinking":
            reasoning_parts.append(block.get("thinking", ""))
        elif btype == "tool_use":
            tool_calls.append(
                {
                    "id": block.get("id") or _new_id("call"),
                    "type": "function",
                    "function": {
                        "name": block.get("name") or "tool",
                        "arguments": _json(block.get("input") or {}),
                    },
                }
            )
    message: dict[str, Any] = {"role": "assistant"}
    text = "".join(text_parts)
    if text:
        message["content"] = text
    elif not tool_calls:
        message["content"] = ""
    else:
        message["content"] = None
    if reasoning_parts:
        message["reasoning_content"] = "".join(reasoning_parts)
    if tool_calls:
        message["tool_calls"] = tool_calls
    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
    prompt = int(usage.get("input_tokens") or 0)
    completion = int(usage.get("output_tokens") or 0)
    finish = _OPENAI_STOP.get(obj.get("stop_reason") or "", "stop")
    if tool_calls and finish == "stop":
        finish = "tool_calls"
    return {
        "id": "chatcmpl-" + str(obj.get("id") or secrets.token_hex(12)).replace("msg_", ""),
        "object": "chat.completion",
        "created": _now(),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": finish,
            }
        ],
        "usage": {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion},
    }


def openai_to_anthropic_response(obj: dict, model: str) -> dict:
    """Canonical OpenAI chat response -> Anthropic Messages response."""
    choices = obj.get("choices") if isinstance(obj.get("choices"), list) else []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    content: list[dict] = []
    reasoning = message.get("reasoning_content")
    if isinstance(reasoning, str) and reasoning:
        content.append({"type": "thinking", "thinking": reasoning})
    text = message.get("content")
    if isinstance(text, list):
        text = _as_text(text)
    if isinstance(text, str) and text:
        content.append({"type": "text", "text": text})
    for call in message.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        fn = call.get("function") or {}
        content.append(
            {
                "type": "tool_use",
                "id": call.get("id") or _new_id("toolu"),
                "name": fn.get("name") or "tool",
                "input": _parse_json_object(fn.get("arguments")),
            }
        )
    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    stop = _ANTHROPIC_STOP.get(choice.get("finish_reason") or "stop", "end_turn")
    if any(b.get("type") == "tool_use" for b in content) and stop == "end_turn":
        stop = "tool_use"
    return {
        "id": "msg_" + str(obj.get("id") or secrets.token_hex(12)).replace("chatcmpl-", ""),
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": prompt, "output_tokens": completion},
    }


# --------------------------------------------------------------------------- Gemini inbound


def _gemini_parts_to_openai_parts(parts: Any) -> list[dict]:
    out: list[dict] = []
    for part in parts or []:
        if isinstance(part, str):
            out.append({"type": "text", "text": part})
            continue
        if not isinstance(part, dict):
            continue
        if isinstance(part.get("text"), str):
            out.append({"type": "text", "text": part["text"]})
        inline = part.get("inlineData") or part.get("inline_data")
        if isinstance(inline, dict) and inline.get("data"):
            mime = inline.get("mimeType") or inline.get("mime_type") or "image/jpeg"
            out.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{inline['data']}"}})
        file_data = part.get("fileData") or part.get("file_data")
        if isinstance(file_data, dict) and file_data.get("fileUri"):
            out.append({"type": "image_url", "image_url": {"url": file_data["fileUri"]}})
    return out


def _gemini_contents_to_messages(contents: Any) -> list[dict]:
    messages: list[dict] = []
    tool_ids: dict[str, str] = {}
    for item in contents or []:
        if not isinstance(item, dict):
            continue
        role = item.get("role") or "user"
        parts = item.get("parts") or []
        texts: list[str] = []
        images: list[dict] = []
        tool_calls: list[dict] = []
        tool_results: list[dict] = []
        for part in parts:
            if not isinstance(part, dict):
                if isinstance(part, str):
                    texts.append(part)
                continue
            if isinstance(part.get("text"), str):
                texts.append(part["text"])
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                mime = inline.get("mimeType") or inline.get("mime_type") or "image/jpeg"
                images.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{inline['data']}"}})
            file_data = part.get("fileData") or part.get("file_data")
            if isinstance(file_data, dict) and file_data.get("fileUri"):
                images.append({"type": "image_url", "image_url": {"url": file_data["fileUri"]}})
            call = part.get("functionCall") or part.get("function_call")
            if isinstance(call, dict):
                name = call.get("name") or "tool"
                call_id = _new_id("call")
                tool_ids[name] = call_id
                tool_calls.append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": name, "arguments": _json(call.get("args") or {})},
                    }
                )
            resp = part.get("functionResponse") or part.get("function_response")
            if isinstance(resp, dict):
                name = resp.get("name") or "tool"
                payload = resp.get("response")
                content = _json(payload) if isinstance(payload, (dict, list)) else str(payload or "")
                tool_results.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_ids.get(name, f"call_{name}"),
                        "content": content,
                    }
                )
        if role == "model" or role == "assistant":
            msg: dict[str, Any] = {"role": "assistant"}
            text = "".join(texts)
            if text:
                msg["content"] = text
            if tool_calls:
                msg["tool_calls"] = tool_calls
            if not text and not tool_calls:
                msg["content"] = ""
            messages.append(msg)
            if images:
                messages.append({"role": "user", "content": images})
        else:
            for item in tool_results:
                messages.append(item)
            if images and texts:
                messages.append(
                    {
                        "role": "user",
                        "content": images + [{"type": "text", "text": "".join(texts)}],
                    }
                )
            elif images:
                messages.append({"role": "user", "content": images})
            elif texts or not tool_results:
                messages.append({"role": "user", "content": "".join(texts)})
    return messages


def gemini_to_openai_request(body: dict, model: str, stream: bool) -> dict:
    """Gemini generateContent request -> canonical OpenAI chat request."""
    out: dict[str, Any] = {"model": model, "messages": []}
    system = body.get("systemInstruction") or body.get("system_instruction")
    if isinstance(system, dict):
        text = _as_text(system.get("parts") or system.get("text"))
        if text:
            out["messages"].append({"role": "system", "content": text})
    elif isinstance(system, str) and system:
        out["messages"].append({"role": "system", "content": system})
    out["messages"].extend(_gemini_contents_to_messages(body.get("contents")))

    gen = body.get("generationConfig") or body.get("generation_config") or {}
    if isinstance(gen, dict):
        if gen.get("temperature") is not None:
            out["temperature"] = gen["temperature"]
        if gen.get("topP") is not None:
            out["top_p"] = gen["topP"]
        if gen.get("topK") is not None:
            out["top_k"] = gen["topK"]
        max_tokens = gen.get("maxOutputTokens")
        if max_tokens is not None:
            out["max_tokens"] = max_tokens
        if gen.get("stopSequences"):
            out["stop"] = gen["stopSequences"]
        if gen.get("candidateCount") is not None:
            out["n"] = gen["candidateCount"]
        if gen.get("presencePenalty") is not None:
            out["presence_penalty"] = gen["presencePenalty"]
        if gen.get("frequencyPenalty") is not None:
            out["frequency_penalty"] = gen["frequencyPenalty"]
        mime = gen.get("responseMimeType")
        if mime == "application/json":
            if isinstance(gen.get("responseSchema") or gen.get("response_schema"), dict):
                out["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "response",
                        "schema": gen.get("responseSchema") or gen.get("response_schema"),
                    },
                }
            else:
                out["response_format"] = {"type": "json_object"}

    tools: list[dict] = []
    for group in body.get("tools") or []:
        if not isinstance(group, dict):
            continue
        for decl in group.get("functionDeclarations") or group.get("function_declarations") or []:
            if not isinstance(decl, dict) or not decl.get("name"):
                continue
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": decl["name"],
                        "description": decl.get("description") or "",
                        "parameters": decl.get("parameters")
                        if isinstance(decl.get("parameters"), dict)
                        else {"type": "object", "properties": {}},
                    },
                }
            )
    if tools:
        out["tools"] = tools
    tool_config = body.get("toolConfig") or body.get("tool_config") or {}
    if isinstance(tool_config, dict):
        cfg = tool_config.get("functionCallingConfig") or tool_config.get("function_calling_config") or {}
        if isinstance(cfg, dict):
            mode = str(cfg.get("mode") or "").upper()
            if mode == "AUTO":
                out["tool_choice"] = "auto"
            elif mode == "NONE":
                out["tool_choice"] = "none"
            elif mode == "ANY":
                names = cfg.get("allowedFunctionNames") or cfg.get("allowed_function_names") or []
                if isinstance(names, list) and len(names) == 1 and isinstance(names[0], str):
                    out["tool_choice"] = {"type": "function", "function": {"name": names[0]}}
                else:
                    out["tool_choice"] = "required"
    out["stream"] = stream
    return out


def openai_to_gemini_request(body: dict, model: str) -> dict:
    """Canonical OpenAI chat request -> Gemini generateContent request body."""
    system_parts: list[str] = []
    contents: list[dict] = []
    tool_names: dict[str, str] = {}

    def add_content(role: str, parts: list[dict]) -> None:
        if not parts:
            return
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": parts})

    for raw in body.get("messages") or []:
        if not isinstance(raw, dict):
            continue
        role = raw.get("role") or "user"
        content = raw.get("content")
        if role in ("system", "developer"):
            text = _as_text(content)
            if text:
                system_parts.append(text)
            continue
        if role == "tool":
            name = tool_names.get(raw.get("tool_call_id") or "", raw.get("name") or "tool")
            payload = _parse_json_any(_as_text(content), {"result": _as_text(content)})
            if not isinstance(payload, dict):
                payload = {"result": payload}
            add_content(
                "user",
                [{"functionResponse": {"name": name, "response": payload}}],
            )
            continue
        parts: list[dict] = []
        if isinstance(content, str):
            if content:
                parts.append({"text": content})
        else:
            for part in _content_to_parts(content):
                if isinstance(part, str):
                    if part:
                        parts.append({"text": part})
                    continue
                ptype = part.get("type")
                if ptype in ("text", "input_text"):
                    text = part.get("text", "")
                    if text:
                        parts.append({"text": text})
                else:
                    url = _image_from_part(part)
                    if url:
                        parsed = _parse_data_url(url)
                        if parsed:
                            parts.append({"inlineData": {"mimeType": parsed[0], "data": parsed[1]}})
                        else:
                            parts.append({"fileData": {"fileUri": url, "mimeType": _guess_mime(url)}})
        if role == "assistant":
            for call in raw.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                fn = call.get("function") or {}
                name = fn.get("name") or "tool"
                tool_names[call.get("id") or ""] = name
                parts.append(
                    {
                        "functionCall": {
                            "name": name,
                            "args": _parse_json_object(fn.get("arguments")),
                        }
                    }
                )
            add_content("model", parts)
        else:
            add_content("user", parts)

    if not contents:
        contents.append({"role": "user", "parts": [{"text": " "}]})

    out: dict[str, Any] = {"contents": contents}
    if system_parts:
        out["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
    gen: dict[str, Any] = {}
    if body.get("temperature") is not None:
        gen["temperature"] = body["temperature"]
    if body.get("top_p") is not None:
        gen["topP"] = body["top_p"]
    if body.get("top_k") is not None:
        gen["topK"] = body["top_k"]
    max_tokens = body.get("max_completion_tokens") or body.get("max_tokens")
    if max_tokens is not None:
        gen["maxOutputTokens"] = max_tokens
    stop = body.get("stop")
    if isinstance(stop, str) and stop:
        gen["stopSequences"] = [stop]
    elif isinstance(stop, list) and stop:
        gen["stopSequences"] = [str(s) for s in stop if s]
    if isinstance(body.get("n"), int) and body["n"] > 0:
        gen["candidateCount"] = body["n"]
    if body.get("presence_penalty") is not None:
        gen["presencePenalty"] = body["presence_penalty"]
    if body.get("frequency_penalty") is not None:
        gen["frequencyPenalty"] = body["frequency_penalty"]
    response_format = body.get("response_format")
    if isinstance(response_format, dict):
        rtype = response_format.get("type")
        if rtype == "json_object":
            gen["responseMimeType"] = "application/json"
        elif rtype == "json_schema":
            gen["responseMimeType"] = "application/json"
            schema = (response_format.get("json_schema") or {}).get("schema")
            if isinstance(schema, dict):
                gen["responseSchema"] = schema
    if gen:
        out["generationConfig"] = gen

    declarations: list[dict] = []
    for tool in body.get("tools") or []:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        name = fn.get("name")
        if not name:
            continue
        declarations.append(
            {
                "name": name,
                "description": fn.get("description") or "",
                "parameters": fn.get("parameters")
                if isinstance(fn.get("parameters"), dict)
                else {"type": "object", "properties": {}},
            }
        )
    if declarations:
        out["tools"] = [{"functionDeclarations": declarations}]
    choice = body.get("tool_choice")
    if choice is not None:
        mode = "AUTO"
        allowed: list[str] = []
        if choice == "required":
            mode = "ANY"
        elif choice == "none":
            mode = "NONE"
        elif isinstance(choice, dict):
            fn = choice.get("function") if isinstance(choice.get("function"), dict) else {}
            name = fn.get("name") or choice.get("name")
            if name:
                mode = "ANY"
                allowed = [name]
        cfg: dict[str, Any] = {"mode": mode}
        if allowed:
            cfg["allowedFunctionNames"] = allowed
        out["toolConfig"] = {"functionCallingConfig": cfg}
    return out


def _gemini_parts_from_openai_message(message: dict) -> list[dict]:
    parts: list[dict] = []
    reasoning = message.get("reasoning_content")
    if isinstance(reasoning, str) and reasoning:
        parts.append({"text": reasoning, "thought": True})
    content = message.get("content")
    if isinstance(content, list):
        content = _as_text(content)
    if isinstance(content, str) and content:
        parts.append({"text": content})
    for call in message.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        fn = call.get("function") or {}
        parts.append(
            {
                "functionCall": {
                    "name": fn.get("name") or "tool",
                    "args": _parse_json_object(fn.get("arguments")),
                }
            }
        )
    return parts


def gemini_to_openai_response(obj: dict, model: str) -> dict:
    """Gemini generateContent response -> canonical OpenAI chat response."""
    candidates = obj.get("candidates") if isinstance(obj.get("candidates"), list) else []
    cand = candidates[0] if candidates and isinstance(candidates[0], dict) else {}
    content = cand.get("content") if isinstance(cand.get("content"), dict) else {}
    parts = content.get("parts") if isinstance(content.get("parts"), list) else []
    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    tool_calls: list[dict] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if isinstance(part.get("text"), str):
            if part.get("thought"):
                reasoning_parts.append(part["text"])
            else:
                text_parts.append(part["text"])
        call = part.get("functionCall") or part.get("function_call")
        if isinstance(call, dict):
            tool_calls.append(
                {
                    "id": _new_id("call"),
                    "type": "function",
                    "function": {
                        "name": call.get("name") or "tool",
                        "arguments": _json(call.get("args") or {}),
                    },
                }
            )
    message: dict[str, Any] = {"role": "assistant"}
    text = "".join(text_parts)
    if text:
        message["content"] = text
    elif not tool_calls:
        message["content"] = ""
    else:
        message["content"] = None
    if reasoning_parts:
        message["reasoning_content"] = "".join(reasoning_parts)
    if tool_calls:
        message["tool_calls"] = tool_calls
    finish = _OPENAI_FROM_GEMINI.get(str(cand.get("finishReason") or "STOP").upper(), "stop")
    if tool_calls and finish == "stop":
        finish = "tool_calls"
    if not candidates:
        finish = "content_filter"
    usage = obj.get("usageMetadata") if isinstance(obj.get("usageMetadata"), dict) else {}
    prompt = int(usage.get("promptTokenCount") or 0)
    total = int(usage.get("totalTokenCount") or 0)
    candidates_tokens = int(usage.get("candidatesTokenCount") or 0)
    thoughts = int(usage.get("thoughtsTokenCount") or 0)
    completion = max(candidates_tokens + thoughts, total - prompt if total >= prompt else 0)
    return {
        "id": "chatcmpl-" + secrets.token_hex(12),
        "object": "chat.completion",
        "created": _now(),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": finish,
            }
        ],
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion if not total else max(total, prompt + completion),
        },
    }


def _gemini_usage(usage: Optional[tuple[int, int]]) -> Optional[dict]:
    if not usage:
        return None
    prompt, completion = usage
    return {
        "promptTokenCount": prompt,
        "candidatesTokenCount": completion,
        "totalTokenCount": prompt + completion,
    }


def openai_to_gemini_response(obj: dict, model: str) -> dict:
    """Canonical OpenAI chat response -> Gemini generateContent response."""
    choices = obj.get("choices") if isinstance(obj.get("choices"), list) else []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    parts = _gemini_parts_from_openai_message(message)
    if not parts:
        parts = [{"text": ""}]
    finish = _GEMINI_FINISH.get(choice.get("finish_reason") or "stop", "STOP")
    out: dict[str, Any] = {
        "candidates": [
            {
                "content": {"parts": parts, "role": "model"},
                "finishReason": finish,
                "index": 0,
            }
        ],
        "modelVersion": model,
    }
    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    if usage:
        out["usageMetadata"] = _gemini_usage((prompt, completion))
    return out


# --------------------------------------------------------------------------- Ollama inbound


def ollama_to_openai_request(body: dict, endpoint: str, model: str) -> dict:
    """Ollama /api/chat or /api/generate request -> canonical OpenAI chat request."""
    messages: list[dict] = []
    if endpoint == "generate":
        if body.get("system"):
            messages.append({"role": "system", "content": _as_text(body["system"])})
        prompt = body.get("prompt")
        if isinstance(prompt, list):
            prompt = "\n".join(str(p) for p in prompt)
        user_msg: dict[str, Any] = {"role": "user", "content": str(prompt or "")}
        images = body.get("images")
        if isinstance(images, list) and images:
            parts = [{"type": "text", "text": str(prompt or "")}]
            for img in images:
                if isinstance(img, str) and img:
                    if img.startswith("data:"):
                        parts.append({"type": "image_url", "image_url": {"url": img}})
                    else:
                        parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img}"}})
            user_msg["content"] = parts
        messages.append(user_msg)
    else:
        for raw in body.get("messages") or []:
            if not isinstance(raw, dict):
                continue
            role = raw.get("role") or "user"
            content = raw.get("content")
            if isinstance(content, list):
                content = _as_text(content)
            msg: dict[str, Any] = {"role": role, "content": content if isinstance(content, str) else str(content or "")}
            if isinstance(raw.get("images"), list) and raw["images"]:
                parts = [{"type": "text", "text": msg["content"]}]
                for img in raw["images"]:
                    if isinstance(img, str) and img:
                        url = img if img.startswith("data:") else f"data:image/jpeg;base64,{img}"
                        parts.append({"type": "image_url", "image_url": {"url": url}})
                msg["content"] = parts
            if isinstance(raw.get("tool_calls"), list) and raw["tool_calls"]:
                calls: list[dict] = []
                for call in raw["tool_calls"]:
                    if not isinstance(call, dict):
                        continue
                    fn = call.get("function") if isinstance(call.get("function"), dict) else call
                    calls.append(
                        {
                            "id": call.get("id") or _new_id("call"),
                            "type": "function",
                            "function": {
                                "name": fn.get("name") or "tool",
                                "arguments": _json(fn.get("arguments") or {})
                                if not isinstance(fn.get("arguments"), str)
                                else fn["arguments"],
                            },
                        }
                    )
                if calls:
                    msg["tool_calls"] = calls
            if role == "tool" and raw.get("tool_name") and not msg.get("tool_call_id"):
                msg["tool_call_id"] = f"call_{raw['tool_name']}"
            messages.append(msg)
    out: dict[str, Any] = {"model": model, "messages": messages}
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    if options.get("temperature") is not None:
        out["temperature"] = options["temperature"]
    if options.get("top_p") is not None:
        out["top_p"] = options["top_p"]
    if options.get("top_k") is not None:
        out["top_k"] = options["top_k"]
    if options.get("num_predict") is not None:
        out["max_tokens"] = options["num_predict"]
    if options.get("stop") is not None:
        out["stop"] = options["stop"]
    if options.get("seed") is not None:
        out["seed"] = options["seed"]
    if options.get("presence_penalty") is not None:
        out["presence_penalty"] = options["presence_penalty"]
    if options.get("frequency_penalty") is not None:
        out["frequency_penalty"] = options["frequency_penalty"]
    if body.get("format") == "json":
        out["response_format"] = {"type": "json_object"}
    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        converted = []
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
            if not fn.get("name"):
                continue
            converted.append(
                {
                    "type": "function",
                    "function": {
                        "name": fn["name"],
                        "description": fn.get("description") or "",
                        "parameters": fn.get("parameters") if isinstance(fn.get("parameters"), dict) else {},
                    },
                }
            )
        if converted:
            out["tools"] = converted
    out["stream"] = bool(body.get("stream", True))
    return out


def openai_to_ollama_response(obj: dict, model: str, endpoint: str) -> dict:
    choices = obj.get("choices") if isinstance(obj.get("choices"), list) else []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    text = message.get("content")
    if isinstance(text, list):
        text = _as_text(text)
    text = text if isinstance(text, str) else ""
    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    done_reason = "length" if choice.get("finish_reason") == "length" else "stop"
    if endpoint == "generate":
        return {
            "model": model,
            "created_at": _iso_now(),
            "response": text,
            "done": True,
            "done_reason": done_reason,
            "prompt_eval_count": prompt,
            "eval_count": completion,
        }
    out_message: dict[str, Any] = {"role": "assistant", "content": text}
    calls = []
    for call in message.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        fn = call.get("function") or {}
        calls.append(
            {
                "function": {
                    "name": fn.get("name") or "tool",
                    "arguments": _parse_json_object(fn.get("arguments")),
                }
            }
        )
    if calls:
        out_message["tool_calls"] = calls
    return {
        "model": model,
        "created_at": _iso_now(),
        "message": out_message,
        "done": True,
        "done_reason": done_reason,
        "prompt_eval_count": prompt,
        "eval_count": completion,
    }


# --------------------------------------------------------------------------- Responses API


def responses_to_openai_request(body: dict, model: str) -> dict:
    """OpenAI Responses API request -> canonical OpenAI chat request."""
    messages: list[dict] = []
    instructions = body.get("instructions")
    if isinstance(instructions, str) and instructions:
        messages.append({"role": "system", "content": instructions})
    raw_input = body.get("input")
    if isinstance(raw_input, str):
        messages.append({"role": "user", "content": raw_input})
    elif isinstance(raw_input, list):
        for item in raw_input:
            if isinstance(item, str):
                messages.append({"role": "user", "content": item})
                continue
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype == "function_call":
                call = {
                    "id": item.get("call_id") or item.get("id") or _new_id("call"),
                    "type": "function",
                    "function": {
                        "name": item.get("name") or "tool",
                        "arguments": item.get("arguments") if isinstance(item.get("arguments"), str) else _json(item.get("arguments") or {}),
                    },
                }
                if messages and messages[-1].get("role") == "assistant":
                    messages[-1].setdefault("tool_calls", []).append(call)
                else:
                    messages.append({"role": "assistant", "content": None, "tool_calls": [call]})
                continue
            if itype == "function_call_output":
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": item.get("call_id") or item.get("id") or "",
                        "content": _as_text(item.get("output")),
                    }
                )
                continue
            role = item.get("role")
            if role in ("system", "developer", "user", "assistant"):
                content = item.get("content")
                if isinstance(content, str):
                    messages.append({"role": "system" if role == "developer" else role, "content": content})
                    continue
                parts: list[dict] = []
                for part in content or []:
                    if isinstance(part, str):
                        parts.append({"type": "text", "text": part})
                        continue
                    if not isinstance(part, dict):
                        continue
                    ptype = part.get("type")
                    if ptype in ("input_text", "output_text", "text"):
                        parts.append({"type": "text", "text": part.get("text", "")})
                    else:
                        url = _image_from_part(part)
                        if url:
                            parts.append({"type": "image_url", "image_url": {"url": url}})
                if len(parts) == 1 and parts[0].get("type") == "text":
                    messages.append({"role": role, "content": parts[0]["text"]})
                else:
                    messages.append({"role": role, "content": parts})
    out: dict[str, Any] = {"model": model, "messages": messages}
    if body.get("max_output_tokens") is not None:
        out["max_tokens"] = body["max_output_tokens"]
    for src, dst in (("temperature", "temperature"), ("top_p", "top_p")):
        if body.get(src) is not None:
            out[dst] = body[src]
    text_cfg = body.get("text") if isinstance(body.get("text"), dict) else {}
    fmt = text_cfg.get("format") if isinstance(text_cfg.get("format"), dict) else {}
    if fmt.get("type") == "json_schema":
        out["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": fmt.get("name") or "response",
                "schema": fmt.get("schema") if isinstance(fmt.get("schema"), dict) else {},
                "strict": bool(fmt.get("strict")),
            },
        }
    elif fmt.get("type") == "json_object":
        out["response_format"] = {"type": "json_object"}
    tools = []
    for tool in body.get("tools") or []:
        if not isinstance(tool, dict) or tool.get("type") != "function":
            continue
        if isinstance(tool.get("function"), dict):
            fn = tool["function"]
        else:
            fn = tool
        if not fn.get("name"):
            continue
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": fn["name"],
                    "description": fn.get("description") or "",
                    "parameters": fn.get("parameters") if isinstance(fn.get("parameters"), dict) else {},
                    "strict": fn.get("strict"),
                },
            }
        )
    if tools:
        out["tools"] = tools
    choice = body.get("tool_choice")
    if isinstance(choice, str):
        out["tool_choice"] = choice
    elif isinstance(choice, dict):
        fn = choice.get("function") if isinstance(choice.get("function"), dict) else choice
        if fn.get("name"):
            out["tool_choice"] = {"type": "function", "function": {"name": fn["name"]}}
    out["stream"] = bool(body.get("stream"))
    return out


def _responses_usage(obj: dict) -> dict:
    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    return {
        "input_tokens": prompt,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens": completion,
        "output_tokens_details": {"reasoning_tokens": 0},
        "total_tokens": prompt + completion,
    }


def _responses_output(obj: dict) -> tuple[list[dict], str]:
    choices = obj.get("choices") if isinstance(obj.get("choices"), list) else []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    content = message.get("content")
    if isinstance(content, list):
        content = _as_text(content)
    text = content if isinstance(content, str) else ""
    output: list[dict] = []
    if text:
        output.append(
            {
                "id": _new_id("msg"),
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        )
    for call in message.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        fn = call.get("function") or {}
        args = fn.get("arguments")
        if not isinstance(args, str):
            args = _json(args or {})
        output.append(
            {
                "id": _new_id("fc"),
                "type": "function_call",
                "status": "completed",
                "arguments": args,
                "call_id": call.get("id") or _new_id("call"),
                "name": fn.get("name") or "tool",
            }
        )
    return output, text


def _responses_object(obj: dict, model: str, status: str = "completed") -> dict:
    output, _ = _responses_output(obj)
    return {
        "id": _new_id("resp"),
        "object": "response",
        "created_at": _now(),
        "status": status,
        "error": None,
        "incomplete_details": None,
        "instructions": None,
        "max_output_tokens": None,
        "model": model,
        "output": output,
        "parallel_tool_calls": True,
        "previous_response_id": None,
        "reasoning": {"effort": None, "summary": None},
        "store": False,
        "temperature": 1.0,
        "text": {"format": {"type": "text"}},
        "tool_choice": "auto",
        "tools": [],
        "top_p": 1.0,
        "truncation": "disabled",
        "usage": _responses_usage(obj),
        "metadata": {},
    }


def openai_to_responses_response(obj: dict, model: str) -> dict:
    return _responses_object(obj, model, "completed")


# --------------------------------------------------------------------------- stream renderers


class AnthropicStreamRenderer:
    """Render canonical OpenAI stream chunks as Anthropic Messages SSE events."""

    def __init__(self, model: str) -> None:
        self.model = model
        self.msg_id = _new_id("msg")
        self.started = False
        self.finished = False
        self.next_index = 0
        self.active_kind: Optional[str] = None
        self.active_index: Optional[int] = None
        self.tool_blocks: dict[int, int] = {}
        self.stop_reason: Optional[str] = None
        self.input_tokens = 0
        self.output_tokens = 0

    def _close_active(self) -> list[str]:
        if self.active_kind is None or self.active_index is None:
            return []
        out = [_sse("content_block_stop", {"type": "content_block_stop", "index": self.active_index})]
        self.active_kind = None
        self.active_index = None
        return out

    def _start_block(self, kind: str, content_block: dict) -> list[str]:
        out = self._close_active()
        index = self.next_index
        self.next_index += 1
        self.active_kind = kind
        self.active_index = index
        out.append(
            _sse(
                "content_block_start",
                {"type": "content_block_start", "index": index, "content_block": content_block},
            )
        )
        return out

    def start(self) -> str:
        self.started = True
        return _sse(
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": self.msg_id,
                    "type": "message",
                    "role": "assistant",
                    "model": self.model,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": self.input_tokens, "output_tokens": 0},
                },
            },
        )

    def feed(self, chunk: dict) -> list[str]:
        out: list[str] = []
        if not self.started:
            out.append(self.start())
        if isinstance(chunk.get("error"), dict):
            message = chunk["error"].get("message") or "Upstream error"
            out.append(_sse("error", {"type": "error", "error": {"type": "api_error", "message": message}}))
            self.finished = True
            return out
        usage = chunk.get("usage") if isinstance(chunk.get("usage"), dict) else None
        if usage:
            self.input_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or self.input_tokens)
            self.output_tokens = int(
                usage.get("completion_tokens") or usage.get("output_tokens") or self.output_tokens
            )
        choices = chunk.get("choices") if isinstance(chunk.get("choices"), list) else []
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                if self.active_kind != "thinking":
                    out.extend(self._start_block("thinking", {"type": "thinking", "thinking": ""}))
                out.append(
                    _sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": self.active_index,
                            "delta": {"type": "thinking_delta", "thinking": reasoning},
                        },
                    )
                )
            content = delta.get("content")
            if isinstance(content, str) and content:
                if self.active_kind != "text":
                    out.extend(self._start_block("text", {"type": "text", "text": ""}))
                out.append(
                    _sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": self.active_index,
                            "delta": {"type": "text_delta", "text": content},
                        },
                    )
                )
            for call in delta.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                idx = int(call.get("index") or 0)
                fn = call.get("function") if isinstance(call.get("function"), dict) else {}
                if idx not in self.tool_blocks:
                    out.extend(
                        self._start_block(
                            "tool",
                            {
                                "type": "tool_use",
                                "id": call.get("id") or _new_id("toolu"),
                                "name": fn.get("name") or "tool",
                                "input": {},
                            },
                        )
                    )
                    self.tool_blocks[idx] = self.active_index or 0
                target = self.tool_blocks[idx]
                if self.active_index != target:
                    out.extend(self._close_active())
                    self.active_kind = "tool"
                    self.active_index = target
                args = fn.get("arguments")
                if isinstance(args, str) and args:
                    out.append(
                        _sse(
                            "content_block_delta",
                            {
                                "type": "content_block_delta",
                                "index": target,
                                "delta": {"type": "input_json_delta", "partial_json": args},
                            },
                        )
                    )
            finish = choice.get("finish_reason")
            if finish:
                self.stop_reason = _ANTHROPIC_STOP.get(str(finish), "end_turn")
        return out

    def finish(self) -> list[str]:
        if self.finished:
            return []
        self.finished = True
        out = self._close_active()
        out.append(
            _sse(
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": self.stop_reason or "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": self.output_tokens, "input_tokens": self.input_tokens},
                },
            )
        )
        out.append(_sse("message_stop", {"type": "message_stop"}))
        return out


class GeminiStreamRenderer:
    """Render canonical OpenAI stream chunks as Gemini generateContent responses."""

    def __init__(self, model: str, mode: str = "sse") -> None:
        self.model = model
        self.mode = mode
        self.first = True
        self.finished = False
        self.finish_reason: Optional[str] = None
        self.usage: Optional[tuple[int, int]] = None
        self.tool_calls: dict[int, dict] = {}

    def _emit(self, obj: dict) -> str:
        payload = _json(obj)
        if self.mode == "array":
            prefix = "[" if self.first else ","
            self.first = False
            return prefix + payload
        return f"data: {payload}\n\n"

    def start(self) -> str:
        # _emit opens the JSON array on its first item; there is no separate prefix.
        return ""

    def feed(self, chunk: dict) -> list[str]:
        out: list[str] = []
        if isinstance(chunk.get("error"), dict):
            out.append(self._emit({"error": {"code": 502, "message": chunk["error"].get("message") or "Upstream error", "status": "UNAVAILABLE"}}))
            self.finished = True
            return out
        usage = chunk.get("usage") if isinstance(chunk.get("usage"), dict) else None
        if usage:
            self.usage = (
                int(usage.get("prompt_tokens") or 0),
                int(usage.get("completion_tokens") or 0),
            )
        for choice in chunk.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            parts: list[dict] = []
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                parts.append({"text": reasoning, "thought": True})
            content = delta.get("content")
            if isinstance(content, str) and content:
                parts.append({"text": content})
            if parts:
                out.append(
                    self._emit(
                        {
                            "candidates": [
                                {
                                    "content": {"parts": parts, "role": "model"},
                                    "index": 0,
                                }
                            ],
                            "modelVersion": self.model,
                        }
                    )
                )
            for call in delta.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                idx = int(call.get("index") or 0)
                fn = call.get("function") if isinstance(call.get("function"), dict) else {}
                entry = self.tool_calls.setdefault(idx, {"name": "", "arguments": ""})
                if fn.get("name"):
                    entry["name"] = fn["name"]
                if isinstance(fn.get("arguments"), str):
                    entry["arguments"] += fn["arguments"]
            finish = choice.get("finish_reason")
            if finish:
                self.finish_reason = _GEMINI_FINISH.get(str(finish), "STOP")
        return out

    def finish(self) -> list[str]:
        if self.finished:
            return []
        self.finished = True
        out: list[str] = []
        if self.tool_calls:
            parts = []
            for idx in sorted(self.tool_calls):
                entry = self.tool_calls[idx]
                args = _parse_json_object(entry.get("arguments"))
                parts.append({"functionCall": {"name": entry.get("name") or "tool", "args": args}})
            out.append(
                self._emit(
                    {
                        "candidates": [
                            {
                                "content": {"parts": parts, "role": "model"},
                                "index": 0,
                            }
                        ],
                        "modelVersion": self.model,
                    }
                )
            )
        final: dict[str, Any] = {
            "candidates": [
                {
                    "content": {"parts": [], "role": "model"},
                    "finishReason": self.finish_reason or "STOP",
                    "index": 0,
                }
            ],
            "modelVersion": self.model,
        }
        usage = _gemini_usage(self.usage)
        if usage:
            final["usageMetadata"] = usage
        out.append(self._emit(final))
        if self.mode == "array":
            out.append("]")
        return out


class OllamaStreamRenderer:
    """Render canonical OpenAI stream chunks as Ollama NDJSON lines."""

    def __init__(self, model: str, endpoint: str = "chat") -> None:
        self.model = model
        self.endpoint = endpoint
        self.finished = False
        self.finish_reason: Optional[str] = None
        self.usage: Optional[tuple[int, int]] = None
        self.tool_calls: dict[int, dict] = {}

    def start(self) -> str:
        return ""

    def _line(self, obj: dict) -> str:
        return _json(obj) + "\n"

    def feed(self, chunk: dict) -> list[str]:
        out: list[str] = []
        if isinstance(chunk.get("error"), dict):
            out.append(self._line({"error": chunk["error"].get("message") or "Upstream error"}))
            self.finished = True
            return out
        usage = chunk.get("usage") if isinstance(chunk.get("usage"), dict) else None
        if usage:
            self.usage = (int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0))
        for choice in chunk.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            content = delta.get("content")
            if isinstance(content, str) and content:
                if self.endpoint == "generate":
                    out.append(self._line({"model": self.model, "created_at": _iso_now(), "response": content, "done": False}))
                else:
                    out.append(
                        self._line(
                            {
                                "model": self.model,
                                "created_at": _iso_now(),
                                "message": {"role": "assistant", "content": content},
                                "done": False,
                            }
                        )
                    )
            for call in delta.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                idx = int(call.get("index") or 0)
                fn = call.get("function") if isinstance(call.get("function"), dict) else {}
                entry = self.tool_calls.setdefault(idx, {"name": "", "arguments": ""})
                if fn.get("name"):
                    entry["name"] = fn["name"]
                if isinstance(fn.get("arguments"), str):
                    entry["arguments"] += fn["arguments"]
            if choice.get("finish_reason"):
                self.finish_reason = "length" if choice["finish_reason"] == "length" else "stop"
        return out

    def finish(self) -> list[str]:
        if self.finished:
            return []
        self.finished = True
        prompt, completion = self.usage or (0, 0)
        reason = self.finish_reason or "stop"
        if self.endpoint == "generate":
            return [
                self._line(
                    {
                        "model": self.model,
                        "created_at": _iso_now(),
                        "response": "",
                        "done": True,
                        "done_reason": reason,
                        "prompt_eval_count": prompt,
                        "eval_count": completion,
                    }
                )
            ]
        message: dict[str, Any] = {"role": "assistant", "content": ""}
        if self.tool_calls:
            calls = []
            for idx in sorted(self.tool_calls):
                entry = self.tool_calls[idx]
                calls.append(
                    {
                        "function": {
                            "name": entry.get("name") or "tool",
                            "arguments": _parse_json_object(entry.get("arguments")),
                        }
                    }
                )
            message["tool_calls"] = calls
        return [
            self._line(
                {
                    "model": self.model,
                    "created_at": _iso_now(),
                    "message": message,
                    "done": True,
                    "done_reason": reason,
                    "prompt_eval_count": prompt,
                    "eval_count": completion,
                }
            )
        ]


class ResponsesStreamRenderer:
    """Render canonical OpenAI stream chunks as OpenAI Responses API SSE events."""

    def __init__(self, model: str) -> None:
        self.model = model
        self.response_id = _new_id("resp")
        self.created_at = _now()
        self.started = False
        self.finished = False
        self.seq = 0
        self.text = ""
        self.message_item_id = _new_id("msg")
        self.message_added = False
        self.content_added = False
        self.tool_calls: dict[int, dict] = {}
        self.finish_reason = "stop"
        self.usage: Optional[tuple[int, int]] = None

    def _event(self, event: str, data: dict) -> str:
        data = {"type": event, **data, "sequence_number": self.seq}
        self.seq += 1
        return _sse(event, data)

    def _skeleton(self, status: str) -> dict:
        return {
            "id": self.response_id,
            "object": "response",
            "created_at": self.created_at,
            "status": status,
            "error": None,
            "incomplete_details": None,
            "instructions": None,
            "max_output_tokens": None,
            "model": self.model,
            "output": [],
            "parallel_tool_calls": True,
            "previous_response_id": None,
            "reasoning": {"effort": None, "summary": None},
            "store": False,
            "temperature": 1.0,
            "text": {"format": {"type": "text"}},
            "tool_choice": "auto",
            "tools": [],
            "top_p": 1.0,
            "truncation": "disabled",
            "usage": None,
            "metadata": {},
        }

    def start(self) -> str:
        self.started = True
        return self._event("response.created", {"response": self._skeleton("in_progress")}) + self._event(
            "response.in_progress", {"response": self._skeleton("in_progress")}
        )

    def feed(self, chunk: dict) -> list[str]:
        out: list[str] = []
        if not self.started:
            out.append(self.start())
        if isinstance(chunk.get("error"), dict):
            message = chunk["error"].get("message") or "Upstream error"
            out.append(self._event("error", {"code": "upstream_error", "message": message, "param": None}))
            self.finished = True
            return out
        usage = chunk.get("usage") if isinstance(chunk.get("usage"), dict) else None
        if usage:
            self.usage = (
                int(usage.get("prompt_tokens") or 0),
                int(usage.get("completion_tokens") or 0),
            )
        for choice in chunk.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            content = delta.get("content")
            if isinstance(content, str) and content:
                if not self.message_added:
                    self.message_added = True
                    out.append(
                        self._event(
                            "response.output_item.added",
                            {
                                "output_index": 0,
                                "item": {
                                    "id": self.message_item_id,
                                    "type": "message",
                                    "status": "in_progress",
                                    "role": "assistant",
                                    "content": [],
                                },
                            },
                        )
                    )
                if not self.content_added:
                    self.content_added = True
                    out.append(
                        self._event(
                            "response.content_part.added",
                            {
                                "item_id": self.message_item_id,
                                "output_index": 0,
                                "content_index": 0,
                                "part": {"type": "output_text", "text": "", "annotations": []},
                            },
                        )
                    )
                self.text += content
                out.append(
                    self._event(
                        "response.output_text.delta",
                        {
                            "item_id": self.message_item_id,
                            "output_index": 0,
                            "content_index": 0,
                            "delta": content,
                            "logprobs": [],
                        },
                    )
                )
            for call in delta.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                idx = int(call.get("index") or 0)
                fn = call.get("function") if isinstance(call.get("function"), dict) else {}
                entry = self.tool_calls.setdefault(
                    idx, {"id": call.get("id") or _new_id("call"), "name": "", "arguments": ""}
                )
                if fn.get("name"):
                    entry["name"] = fn["name"]
                if isinstance(fn.get("arguments"), str):
                    entry["arguments"] += fn["arguments"]
            if choice.get("finish_reason"):
                self.finish_reason = str(choice["finish_reason"])
        return out

    def finish(self) -> list[str]:
        if self.finished:
            return []
        self.finished = True
        out: list[str] = []
        output_items: list[dict] = []
        if self.message_added or not self.tool_calls:
            if not self.message_added:
                self.message_added = True
                out.append(
                    self._event(
                        "response.output_item.added",
                        {
                            "output_index": 0,
                            "item": {
                                "id": self.message_item_id,
                                "type": "message",
                                "status": "in_progress",
                                "role": "assistant",
                                "content": [],
                            },
                        },
                    )
                )
            if not self.content_added:
                self.content_added = True
                out.append(
                    self._event(
                        "response.content_part.added",
                        {
                            "item_id": self.message_item_id,
                            "output_index": 0,
                            "content_index": 0,
                            "part": {"type": "output_text", "text": "", "annotations": []},
                        },
                    )
                )
            out.append(
                self._event(
                    "response.output_text.done",
                    {
                        "item_id": self.message_item_id,
                        "output_index": 0,
                        "content_index": 0,
                        "text": self.text,
                        "logprobs": [],
                    },
                )
            )
            out.append(
                self._event(
                    "response.content_part.done",
                    {
                        "item_id": self.message_item_id,
                        "output_index": 0,
                        "content_index": 0,
                        "part": {"type": "output_text", "text": self.text, "annotations": []},
                    },
                )
            )
            item = {
                "id": self.message_item_id,
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [{"type": "output_text", "text": self.text, "annotations": []}],
            }
            out.append(self._event("response.output_item.done", {"output_index": 0, "item": item}))
            output_items.append(item)
        for idx in sorted(self.tool_calls):
            entry = self.tool_calls[idx]
            item = {
                "id": _new_id("fc"),
                "type": "function_call",
                "status": "completed",
                "arguments": entry.get("arguments") or "{}",
                "call_id": entry.get("id") or _new_id("call"),
                "name": entry.get("name") or "tool",
            }
            out_index = len(output_items)
            out.append(
                self._event(
                    "response.output_item.added",
                    {"output_index": out_index, "item": {**item, "status": "in_progress", "arguments": ""}},
                )
            )
            out.append(
                self._event(
                    "response.function_call_arguments.done",
                    {"item_id": item["id"], "output_index": out_index, "arguments": item["arguments"]},
                )
            )
            out.append(self._event("response.output_item.done", {"output_index": out_index, "item": item}))
            output_items.append(item)
        prompt, completion = self.usage or (0, 0)
        final = self._skeleton("completed")
        final["output"] = output_items
        final["usage"] = {
            "input_tokens": prompt,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": completion,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": prompt + completion,
        }
        out.append(self._event("response.completed", {"response": final}))
        return out


# --------------------------------------------------------------------------- non-stream rendering


def render_response(dialect: str, canonical: dict, model: str, endpoint: str, opts: Optional[dict] = None) -> dict:
    """Render a canonical OpenAI response object in the requested inbound dialect."""
    opts = opts or {}
    if dialect == "openai":
        return canonical
    if endpoint == "embeddings":
        if dialect == "gemini":
            data = canonical.get("data") if isinstance(canonical.get("data"), list) else []
            embeddings = []
            for item in data:
                if isinstance(item, dict) and isinstance(item.get("embedding"), list):
                    embeddings.append({"values": item["embedding"]})
            if opts.get("embed") == "single":
                return {"embedding": embeddings[0] if embeddings else {"values": []}}
            return {"embeddings": embeddings}
        if dialect == "ollama":
            data = canonical.get("data") if isinstance(canonical.get("data"), list) else []
            vectors = [
                item["embedding"]
                for item in data
                if isinstance(item, dict) and isinstance(item.get("embedding"), list)
            ]
            if opts.get("embed") == "embeddings":
                return {"embedding": vectors[0] if vectors else []}
            return {"model": model, "embeddings": vectors}
        return canonical
    if dialect == "anthropic":
        return openai_to_anthropic_response(canonical, model)
    if dialect == "gemini":
        return openai_to_gemini_response(canonical, model)
    if dialect == "ollama":
        return openai_to_ollama_response(canonical, model, opts.get("ollama_endpoint", "chat"))
    if dialect == "responses":
        return openai_to_responses_response(canonical, model)
    return canonical


def make_stream_renderer(dialect: str, model: str, opts: Optional[dict] = None):
    opts = opts or {}
    if dialect == "anthropic":
        return AnthropicStreamRenderer(model)
    if dialect == "gemini":
        return GeminiStreamRenderer(model, opts.get("gemini_stream_mode", "sse"))
    if dialect == "ollama":
        return OllamaStreamRenderer(model, opts.get("ollama_endpoint", "chat"))
    if dialect == "responses":
        return ResponsesStreamRenderer(model)
    return None


def error_payload(dialect: str, status: int, message: str, code: str = "gateway_error", type_: str = "gateway_error") -> tuple[dict, int]:
    """Return (body, status_code) shaped for the inbound dialect."""
    if dialect == "anthropic":
        err_type = {
            "authentication_error": "authentication_error",
            "permission_error": "permission_error",
            "invalid_request_error": "invalid_request_error",
            "rate_limit_error": "rate_limit_error",
            "insufficient_quota": "rate_limit_error",
            "upstream_error": "api_error",
            "gateway_error": "api_error",
        }.get(type_, type_ if type_ in ("invalid_request_error", "authentication_error", "permission_error", "not_found_error", "request_too_large", "rate_limit_error", "api_error", "overloaded_error") else "api_error")
        if status == 404 and type_ == "invalid_request_error":
            err_type = "not_found_error"
        if status == 413:
            err_type = "request_too_large"
        return {"type": "error", "error": {"type": err_type, "message": message}}, status
    if dialect == "gemini":
        gemini_status = {
            400: "INVALID_ARGUMENT",
            401: "UNAUTHENTICATED",
            403: "PERMISSION_DENIED",
            404: "NOT_FOUND",
            413: "INVALID_ARGUMENT",
            429: "RESOURCE_EXHAUSTED",
            502: "UNAVAILABLE",
            503: "UNAVAILABLE",
        }.get(status, "INTERNAL")
        return {"error": {"code": status, "message": message, "status": gemini_status}}, status
    if dialect == "ollama":
        return {"error": message}, status
    if dialect == "responses":
        return {
            "error": {
                "message": message,
                "type": type_,
                "code": code,
                "param": None,
            }
        }, status
    return {"error": {"message": message, "type": type_, "code": code}}, status
