#!/usr/bin/env python
"""Multi-protocol compatibility tests: inbound dialects and outbound channel protocols.

Runs against a throwaway SQLite DB and an httpx MockTransport standing in for
OpenAI-compatible, native Anthropic and native Gemini upstreams.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="vega-compat-test-"))
DATA = TMP / "data"
DATA.mkdir(parents=True)

os.environ["GATEWAY_DATA_DIR"] = str(DATA)
os.environ["GATEWAY_SECRET_KEY"] = "test-secret-key-for-compat-suite-0123456789abcdef"
os.environ["GATEWAY_ADMIN_PASSWORD"] = "AdminTestPassword123!"
os.environ["GATEWAY_COOKIE_SECURE"] = "0"
os.environ["GATEWAY_PUBLIC_URL"] = ""
for key in (
    "GATEWAY_GITHUB_CLIENT_ID",
    "GATEWAY_GITHUB_CLIENT_SECRET",
    "GATEWAY_GITHUB_REDIRECT_URI",
    "GATEWAY_GOOGLE_CLIENT_ID",
    "GATEWAY_GOOGLE_CLIENT_SECRET",
    "GATEWAY_GOOGLE_REDIRECT_URI",
    "GATEWAY_SMTP_HOST",
    "GATEWAY_SMTP_USER",
    "GATEWAY_SMTP_PASSWORD",
    "GATEWAY_SMTP_FROM",
):
    os.environ[key] = ""

sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import config  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.main import app  # noqa: E402
from app.models import RequestLog  # noqa: E402

CHECKS = 0
FAILURES: list[str] = []


def check(cond: bool, label: str) -> None:
    global CHECKS
    CHECKS += 1
    if cond:
        print(f"  ok - {label}")
    else:
        print(f"  FAIL - {label}")
        FAILURES.append(label)


def parse_sse(text: str) -> list[tuple[str, str]]:
    events: list[tuple[str, str]] = []
    event = ""
    data: list[str] = []
    for line in text.splitlines():
        if line == "":
            if data:
                events.append((event, "\n".join(data)))
            event = ""
            data = []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            value = line[5:]
            if value.startswith(" "):
                value = value[1:]
            data.append(value)
    if data:
        events.append((event, "\n".join(data)))
    return events


def sse_payloads(text: str) -> list[dict]:
    out = []
    for _event, data in parse_sse(text):
        if data.strip() == "[DONE]":
            continue
        try:
            obj = json.loads(data)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def ndjson_payloads(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def latest_log() -> RequestLog | None:
    with session_scope() as db:
        return db.scalars(select(RequestLog).order_by(RequestLog.id.desc())).first()


CALLS: list[dict[str, Any]] = []


def sse_bytes(*events: str) -> bytes:
    return "".join(events).encode("utf-8")


def mock_upstream(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    path = request.url.path
    query = str(request.url.query.decode() if isinstance(request.url.query, bytes) else request.url.query)
    body: dict[str, Any] = {}
    if request.content:
        try:
            parsed = json.loads(request.content)
            if isinstance(parsed, dict):
                body = parsed
        except ValueError:
            pass
    CALLS.append(
        {
            "host": host,
            "method": request.method,
            "path": path,
            "query": query,
            "headers": {k.lower(): v for k, v in request.headers.items()},
            "body": body,
        }
    )

    # ------------------------------------------------------------ OpenAI-compatible upstream
    if host == "openai.mock":
        if request.method == "GET" and path.endswith("/models"):
            return httpx.Response(200, json={"object": "list", "data": [{"id": "gpt-x"}, {"id": "gpt-4o-mini"}]})
        if path.endswith("/embeddings"):
            raw = body.get("input", "")
            inputs = raw if isinstance(raw, list) else [raw]
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {"object": "embedding", "index": i, "embedding": [0.1, 0.2]}
                        for i in range(len(inputs))
                    ],
                    "model": body.get("model") or "",
                    "usage": {"prompt_tokens": 2 * len(inputs), "total_tokens": 2 * len(inputs)},
                },
            )
        if body.get("model") == "fail-test":
            return httpx.Response(
                400,
                json={"error": {"message": "mock rejected the request", "type": "invalid_request_error", "code": "bad_request"}},
            )
        has_tools = bool(body.get("tools"))
        model = body.get("model") or ""
        if body.get("stream"):
            if has_tools:
                return httpx.Response(
                    200,
                    headers={"content-type": "text/event-stream"},
                    content=sse_bytes(
                        'data: {"id":"chatcmpl-t","object":"chat.completion.chunk","created":1,"model":"' + model + '","choices":[{"index":0,"delta":{"role":"assistant","tool_calls":[{"index":0,"id":"call_stream","type":"function","function":{"name":"get_weather","arguments":""}}]},"finish_reason":null}]}\n\n',
                        'data: {"id":"chatcmpl-t","object":"chat.completion.chunk","created":1,"model":"' + model + '","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\\"city\\": \\"Paris\\"}"}}]},"finish_reason":null}]}\n\n',
                        'data: {"id":"chatcmpl-t","object":"chat.completion.chunk","created":1,"model":"' + model + '","choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}]}\n\n',
                        'data: {"id":"chatcmpl-t","object":"chat.completion.chunk","created":1,"model":"' + model + '","choices":[],"usage":{"prompt_tokens":11,"completion_tokens":7,"total_tokens":18}}\n\n',
                        "data: [DONE]\n\n",
                    ),
                )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=sse_bytes(
                    f'data: {{"id":"chatcmpl-s","object":"chat.completion.chunk","created":1,"model":"{model}","choices":[{{"index":0,"delta":{{"role":"assistant"}},"finish_reason":null}}]}}\n\n',
                    f'data: {{"id":"chatcmpl-s","object":"chat.completion.chunk","created":1,"model":"{model}","choices":[{{"index":0,"delta":{{"content":"Hello "}},"finish_reason":null}}]}}\n\n',
                    f'data: {{"id":"chatcmpl-s","object":"chat.completion.chunk","created":1,"model":"{model}","choices":[{{"index":0,"delta":{{"content":"world"}},"finish_reason":null}}]}}\n\n',
                    f'data: {{"id":"chatcmpl-s","object":"chat.completion.chunk","created":1,"model":"{model}","choices":[{{"index":0,"delta":{{}},"finish_reason":"stop"}}]}}\n\n',
                    f'data: {{"id":"chatcmpl-s","object":"chat.completion.chunk","created":1,"model":"{model}","choices":[],"usage":{{"prompt_tokens":11,"completion_tokens":7,"total_tokens":18}}}}\n\n',
                    "data: [DONE]\n\n",
                ),
            )
        if has_tools:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_abc",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": '{"city": "Paris"}'},
                    }
                ],
            }
            finish = "tool_calls"
        else:
            message = {"role": "assistant", "content": "Hello from OpenAI"}
            finish = "stop"
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "created": 1,
                "model": model,
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
            },
        )

    # ------------------------------------------------------------ native Anthropic upstream
    if host == "anthropic.mock":
        if request.headers.get("x-api-key") != "anthropic-key" or request.headers.get("authorization"):
            return httpx.Response(
                401,
                json={"type": "error", "error": {"type": "authentication_error", "message": "bad anthropic key"}},
            )
        if not request.headers.get("anthropic-version"):
            return httpx.Response(400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "missing version"}})
        if request.method == "GET" and path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "claude-x", "type": "model"}], "has_more": False})
        if not path.endswith("/messages"):
            return httpx.Response(404, json={"type": "error", "error": {"type": "not_found_error", "message": "bad path"}})
        model = body.get("model") or ""
        has_tools = bool(body.get("tools"))
        if body.get("stream"):
            if has_tools:
                return httpx.Response(
                    200,
                    headers={"content-type": "text/event-stream"},
                    content=sse_bytes(
                        'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_t","type":"message","role":"assistant","model":"'
                        + model
                        + '","content":[],"stop_reason":null,"usage":{"input_tokens":13,"output_tokens":0}}}\n\n',
                        'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"tool_use","id":"toolu_1","name":"get_weather","input":{}}}\n\n',
                        'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{\\"city\\": \\"Paris\\"}"}}\n\n',
                        'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n',
                        'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"tool_use","stop_sequence":null},"usage":{"output_tokens":5}}\n\n',
                        'event: message_stop\ndata: {"type":"message_stop"}\n\n',
                    ),
                )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=sse_bytes(
                    'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_s","type":"message","role":"assistant","model":"'
                    + model
                    + '","content":[],"stop_reason":null,"usage":{"input_tokens":13,"output_tokens":0}}}\n\n',
                    'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n',
                    'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Claude "}}\n\n',
                    'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"says hi"}}\n\n',
                    'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n',
                    'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn","stop_sequence":null},"usage":{"output_tokens":5}}\n\n',
                    'event: message_stop\ndata: {"type":"message_stop"}\n\n',
                ),
            )
        if has_tools:
            return httpx.Response(
                200,
                json={
                    "id": "msg_t",
                    "type": "message",
                    "role": "assistant",
                    "model": model,
                    "content": [{"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "Paris"}}],
                    "stop_reason": "tool_use",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 13, "output_tokens": 5},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [{"type": "text", "text": "Hello from Claude"}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 13, "output_tokens": 5},
            },
        )

    # ------------------------------------------------------------ native Gemini upstream
    if host == "gemini.mock":
        if request.headers.get("x-goog-api-key") != "gemini-key" or request.headers.get("authorization"):
            return httpx.Response(403, json={"error": {"code": 403, "message": "bad gemini key", "status": "PERMISSION_DENIED"}})
        if request.method == "GET" and path.endswith("/models"):
            return httpx.Response(200, json={"models": [{"name": "models/gemini-x"}, {"name": "models/gemini-test"}]})
        if path.endswith(":batchEmbedContents"):
            reqs = body.get("requests") if isinstance(body.get("requests"), list) else []
            return httpx.Response(
                200,
                json={"embeddings": [{"values": [0.3, 0.4]} for _ in reqs]},
            )
        if ":generateContent" in path or ":streamGenerateContent" in path:
            streaming = ":streamGenerateContent" in path
            if body.get("tools"):
                if streaming:
                    return httpx.Response(
                        200,
                        headers={"content-type": "text/event-stream"},
                        content=sse_bytes(
                            'data: {"candidates":[{"content":{"role":"model","parts":[{"functionCall":{"name":"get_weather","args":{"city":"Paris"}}}]},"finishReason":"STOP","index":0}]}\n\n',
                        ),
                    )
                return httpx.Response(
                    200,
                    json={
                        "candidates": [
                            {
                                "content": {"role": "model", "parts": [{"functionCall": {"name": "get_weather", "args": {"city": "Paris"}}}]},
                                "finishReason": "STOP",
                                "index": 0,
                            }
                        ],
                        "usageMetadata": {"promptTokenCount": 17, "candidatesTokenCount": 9, "totalTokenCount": 26},
                    },
                )
            if streaming:
                return httpx.Response(
                    200,
                    headers={"content-type": "text/event-stream"},
                    content=sse_bytes(
                        'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"Hello "}]},"index":0}]}\n\n',
                        'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"from Gemini"}]},"finishReason":"STOP","index":0}],"usageMetadata":{"promptTokenCount":17,"candidatesTokenCount":9,"totalTokenCount":26}}\n\n',
                    ),
                )
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {"role": "model", "parts": [{"text": "Hello from Gemini"}]},
                            "finishReason": "STOP",
                            "index": 0,
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 17, "candidatesTokenCount": 9, "totalTokenCount": 26},
                    "modelVersion": body.get("model") or "gemini-test",
                },
            )
    return httpx.Response(500, json={"error": {"message": f"unexpected mock call {host} {path}"}})


try:
    with TestClient(app) as client:
        old_http = app.state.http
        mock_http = httpx.AsyncClient(transport=httpx.MockTransport(mock_upstream))
        app.state.http = mock_http

        r = client.post("/login", data={"username": "admin", "password": "AdminTestPassword123!"}, follow_redirects=False)
        check(r.status_code == 303, "admin can sign in for setup")

        r = client.get("/admin/channels")
        check(r.status_code == 200 and 'id="f-protocol"' in r.text and 'value="anthropic"' in r.text and 'value="gemini"' in r.text, "channel form exposes the protocol selector")

        r = client.post("/admin/api/channels", json={"name": "bad-proto", "provider": "custom", "protocol": "unknown", "base_url": "https://example.com/v1", "api_key": "k", "models": ["m"]})
        check(r.status_code == 422, "admin rejects unknown channel protocols")

        channel_defs = [
            {
                "name": "Mock OpenAI",
                "provider": "custom",
                "protocol": "openai",
                "base_url": "https://openai.mock/v1",
                "api_key": "openai-key",
                "models": ["gpt-4o-mini", "fail-test"],
            },
            {
                "name": "Mock Anthropic",
                "provider": "anthropic",
                "protocol": "anthropic",
                "base_url": "https://anthropic.mock/v1",
                "api_key": "anthropic-key",
                "models": ["claude-test"],
            },
            {
                "name": "Mock Gemini",
                "provider": "gemini-native",
                "protocol": "gemini",
                "base_url": "https://gemini.mock/v1beta",
                "api_key": "gemini-key",
                "models": ["gemini-test"],
            },
        ]
        channel_ids: dict[str, int] = {}
        for definition in channel_defs:
            r = client.post("/admin/api/channels", json=definition)
            check(r.status_code == 201 and r.json().get("protocol") == definition["protocol"], f"admin creates {definition['protocol']} channel with protocol field")
            if r.status_code == 201:
                channel_ids[definition["protocol"]] = r.json()["id"]

        r = client.get("/admin/api/channels")
        check(r.status_code == 200 and {c["protocol"] for c in r.json()} >= {"openai", "anthropic", "gemini"}, "admin channel list includes protocol")

        print("== admin protocol-aware probes")
        r = client.post(
            "/admin/api/channels/fetch-models",
            json={"base_url": "https://gemini.mock/v1beta", "api_key": "gemini-key", "protocol": "gemini"},
        )
        check(r.status_code == 200 and r.json().get("models") == ["gemini-test", "gemini-x"], "fetch-models understands native Gemini model names")
        last_call = CALLS[-1]
        check(last_call["path"] == "/v1beta/models" and last_call["query"] == "pageSize=1000", "Gemini fetch-models uses the native models URL")
        check(last_call["headers"].get("x-goog-api-key") == "gemini-key" and "authorization" not in last_call["headers"], "Gemini fetch-models authenticates with x-goog-api-key")

        r = client.post(
            "/admin/api/channels/fetch-models",
            json={"base_url": "https://anthropic.mock/v1", "api_key": "anthropic-key", "protocol": "anthropic"},
        )
        check(r.status_code == 200 and r.json().get("models") == ["claude-x"], "fetch-models understands Anthropic model list")
        last_call = CALLS[-1]
        check(last_call["headers"].get("x-api-key") == "anthropic-key" and last_call["headers"].get("anthropic-version"), "Anthropic fetch-models sends x-api-key and version header")

        r = client.post(
            f"/admin/api/channels/{channel_ids.get('anthropic')}/test",
            json={"mode": "chat", "model": "claude-test"},
        )
        check(r.status_code == 200 and r.json().get("ok") is True, "channel chat test works for native Anthropic")
        last_call = CALLS[-1]
        check(last_call["path"] == "/v1/messages" and last_call["body"].get("max_tokens") == 1 and last_call["headers"].get("x-api-key") == "anthropic-key", "Anthropic chat probe uses /messages and x-api-key")

        r = client.post(
            f"/admin/api/channels/{channel_ids.get('gemini')}/test",
            json={"mode": "chat", "model": "gemini-test"},
        )
        check(r.status_code == 200 and r.json().get("ok") is True, "channel chat test works for native Gemini")

        r = client.post(
            f"/admin/api/channels/{channel_ids.get('gemini')}/test",
            json={"mode": "models"},
        )
        check(r.status_code == 200 and r.json().get("ok") is True and "2 models listed" in r.json().get("detail", ""), "Gemini models probe reports native model count")

        r = client.post("/admin/api/tokens", json={"name": "compat-test"})
        check(r.status_code == 201 and r.json().get("key", "").startswith("sk-gw-"), "admin creates a gateway API key")
        API_KEY = r.json().get("key", "")
        r = client.post("/admin/api/tokens", json={"name": "compat-limited", "allowed_models": ["gpt-4o-mini"]})
        check(r.status_code == 201 and r.json().get("allowed_models") == ["gpt-4o-mini"], "admin creates a model-restricted API key")
        LIMITED_KEY = r.json().get("key", "")
        AUTH = {"Authorization": "Bearer " + API_KEY}
        X_KEY = {"x-api-key": API_KEY}
        GOOG_KEY = {"x-goog-api-key": API_KEY}

        print("== auth headers and model lists")
        r = client.get("/v1/models", headers={"x-api-key": API_KEY})
        check(r.status_code == 200 and {"gpt-4o-mini", "claude-test", "gemini-test"}.issubset({m["id"] for m in r.json().get("data", [])}), "/v1/models accepts x-api-key")
        r = client.get(f"/v1/models?key={API_KEY}")
        check(r.status_code == 200, "/v1/models accepts the key query parameter")
        r = client.get("/v1/models", headers={"api-key": API_KEY})
        check(r.status_code == 200, "/v1/models accepts api-key header")
        r = client.get("/v1beta/models", headers=GOOG_KEY)
        check(r.status_code == 200 and any(m["name"] == "models/gpt-4o-mini" for m in r.json().get("models", [])), "Gemini models endpoint lists models/ names")
        r = client.get("/api/tags", headers={"Authorization": "Bearer " + API_KEY})
        check(r.status_code == 200 and any(m["name"] == "claude-test" for m in r.json().get("models", [])), "Ollama tags endpoint lists models")

        print("== dialect-shaped auth errors")
        r = client.post("/v1/messages", json={"model": "gpt-4o-mini", "max_tokens": 8, "messages": []})
        check(r.status_code == 401 and r.json().get("type") == "error" and r.json().get("error", {}).get("type") == "authentication_error", "Anthropic auth error uses Anthropic shape")
        r = client.post("/v1beta/models/gpt-4o-mini:generateContent", json={"contents": []})
        check(r.status_code == 401 and r.json().get("error", {}).get("status") == "UNAUTHENTICATED", "Gemini auth error uses Gemini shape")
        r = client.post("/v1/responses", json={"model": "gpt-4o-mini", "input": "hi"})
        check(r.status_code == 401 and "error" in r.json(), "Responses auth error uses Responses shape")
        r = client.post("/api/chat", json={"model": "gpt-4o-mini", "messages": []})
        check(r.status_code == 401 and isinstance(r.json().get("error"), str), "Ollama auth error uses a plain error string")

        print("== Anthropic inbound to OpenAI channel")
        r = client.post(
            "/v1/messages",
            headers={**X_KEY, "anthropic-version": "2023-06-01"},
            json={
                "model": "gpt-4o-mini",
                "max_tokens": 64,
                "temperature": 0.2,
                "system": "Be brief",
                "messages": [
                    {"role": "user", "content": "Hi"},
                    {
                        "role": "assistant",
                        "content": [{"type": "tool_use", "id": "toolu_9", "name": "get_weather", "input": {"city": "Rome"}}],
                    },
                    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_9", "content": "Sunny"}]},
                ],
            },
        )
        check(r.status_code == 200 and r.json().get("type") == "message" and r.json().get("role") == "assistant", "Anthropic /v1/messages returns a native message")
        anthropic_resp = r.json()
        check(anthropic_resp.get("content", [{}])[0].get("text") == "Hello from OpenAI", "Anthropic response renders canonical text")
        check(anthropic_resp.get("usage") == {"input_tokens": 11, "output_tokens": 7}, "Anthropic response renders usage")
        last_call = CALLS[-1]
        sent = last_call["body"]
        check(last_call["host"] == "openai.mock" and last_call["headers"].get("authorization") == "Bearer openai-key", "OpenAI-compatible channel uses Bearer auth")
        check(sent.get("messages", [{}])[0] == {"role": "system", "content": "Be brief"} and sent.get("max_tokens") == 64, "Anthropic system and max_tokens translate to OpenAI")
        roles = [m.get("role") for m in sent.get("messages", [])]
        check(roles == ["system", "user", "assistant", "tool"], "Anthropic tool_use/tool_result translate to OpenAI messages")
        check(sent["messages"][2].get("tool_calls", [{}])[0].get("function", {}).get("name") == "get_weather", "Anthropic tool_use translates to OpenAI tool_calls")
        check(sent["messages"][3].get("tool_call_id") == "toolu_9" and sent["messages"][3].get("content") == "Sunny", "Anthropic tool_result translates to OpenAI tool message")
        row = latest_log()
        check(row is not None and row.prompt_tokens == 11 and row.completion_tokens == 7 and not row.estimated, "non-stream translated request logs exact usage")

        r = client.post(
            "/v1/messages",
            headers=X_KEY,
            json={"model": "gpt-4o-mini", "max_tokens": 32, "stream": True, "messages": [{"role": "user", "content": "Hi"}]},
        )
        check(r.status_code == 200 and "text/event-stream" in r.headers.get("content-type", ""), "Anthropic stream returns SSE")
        events = parse_sse(r.text)
        names = [e for e, _ in events]
        check("message_start" in names and "content_block_delta" in names and "message_stop" in names, "Anthropic stream emits Anthropic SSE events")
        deltas = []
        for _e, data in events:
            try:
                obj = json.loads(data)
            except ValueError:
                continue
            if obj.get("type") == "content_block_delta" and obj.get("delta", {}).get("type") == "text_delta":
                deltas.append(obj["delta"].get("text", ""))
        check("".join(deltas) == "Hello world", "Anthropic stream renders streamed text deltas")
        row = latest_log()
        check(row is not None and row.stream and row.prompt_tokens == 11 and row.completion_tokens == 7, "Anthropic stream logs streamed usage")

        r = client.post("/v1/messages/count_tokens", headers=X_KEY, json={"model": "gpt-4o-mini", "max_tokens": 8, "messages": [{"role": "user", "content": "Count these tokens"}]})
        check(r.status_code == 200 and r.json().get("input_tokens", 0) > 0, "Anthropic count_tokens estimates locally")
        r = client.post("/v1/messages/count_tokens", headers={"x-api-key": LIMITED_KEY}, json={"model": "nope", "messages": [{"role": "user", "content": "hi"}]})
        check(r.status_code == 403 and r.json().get("type") == "error" and r.json().get("error", {}).get("type") == "permission_error", "Anthropic count_tokens enforces model allow-list")
        r = client.post("/v1beta/models/nope:countTokens", headers={"x-goog-api-key": LIMITED_KEY}, json={"contents": [{"role": "user", "parts": [{"text": "hi"}]}]})
        check(r.status_code == 403 and r.json().get("error", {}).get("status") == "PERMISSION_DENIED", "Gemini countTokens enforces model allow-list")

        print("== OpenAI inbound to native Anthropic channel")
        r = client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={
                "model": "claude-test",
                "max_tokens": 50,
                "messages": [
                    {"role": "system", "content": "Be nice"},
                    {"role": "user", "content": "Hello"},
                ],
            },
        )
        check(r.status_code == 200 and r.json().get("choices", [{}])[0].get("message", {}).get("content") == "Hello from Claude", "native Anthropic response renders as OpenAI chat completion")
        check(r.json().get("usage") == {"prompt_tokens": 13, "completion_tokens": 5, "total_tokens": 18}, "native Anthropic usage translates to OpenAI usage")
        last_call = CALLS[-1]
        sent = last_call["body"]
        check(last_call["path"] == "/v1/messages" and last_call["headers"].get("x-api-key") == "anthropic-key" and last_call["headers"].get("anthropic-version"), "Anthropic channel calls native /messages with x-api-key")
        check(sent.get("system") == "Be nice" and sent.get("max_tokens") == 50 and sent.get("stream") is None, "OpenAI system/max_tokens translate to Anthropic")
        check(sent.get("messages") == [{"role": "user", "content": [{"type": "text", "text": "Hello"}]}], "OpenAI user message translates to Anthropic content blocks")
        row = latest_log()
        check(row is not None and row.prompt_tokens == 13 and row.completion_tokens == 5 and row.upstream_model == "claude-test", "native Anthropic usage is logged")

        r = client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={"model": "claude-test", "stream": True, "messages": [{"role": "user", "content": "Hello"}]},
        )
        check(r.status_code == 200 and "text/event-stream" in r.headers.get("content-type", ""), "OpenAI stream from Anthropic channel returns SSE")
        check(r.text.rstrip().endswith("data: [DONE]"), "OpenAI stream from Anthropic channel ends with DONE")
        payloads = sse_payloads(r.text)
        text = "".join(
            (c.get("delta") or {}).get("content", "")
            for p in payloads
            for c in (p.get("choices") or [])
            if isinstance(c, dict) and isinstance(c.get("delta"), dict)
        )
        check(text == "Claude says hi", "Anthropic native stream translates to OpenAI chunks")
        check(all(not p.get("usage") for p in payloads if not p.get("choices")), "unrequested usage-only chunk is dropped for OpenAI clients")
        row = latest_log()
        check(row is not None and row.stream and row.prompt_tokens == 13 and row.completion_tokens == 5, "Anthropic stream usage is logged")

        tools_payload = [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Weather lookup",
                    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}},
                },
            }
        ]
        r = client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={"model": "claude-test", "messages": [{"role": "user", "content": "Weather?"}], "tools": tools_payload},
        )
        check(r.status_code == 200, "tool request to Anthropic channel succeeds")
        choice = r.json().get("choices", [{}])[0]
        call = (choice.get("message") or {}).get("tool_calls", [{}])[0]
        check(call.get("function", {}).get("name") == "get_weather" and json.loads(call.get("function", {}).get("arguments", "{}")) == {"city": "Paris"}, "Anthropic tool_use renders as OpenAI tool_calls")
        check(choice.get("finish_reason") == "tool_calls", "Anthropic tool_use maps finish_reason to tool_calls")
        sent = CALLS[-1]["body"]
        check(sent.get("tools", [{}])[0].get("name") == "get_weather" and "input_schema" in sent["tools"][0], "OpenAI tools translate to Anthropic tools")

        print("== OpenAI inbound to native Gemini channel")
        r = client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={
                "model": "gemini-test",
                "max_tokens": 40,
                "messages": [
                    {"role": "system", "content": "Be brief"},
                    {"role": "user", "content": "Hello"},
                ],
            },
        )
        check(r.status_code == 200 and r.json().get("choices", [{}])[0].get("message", {}).get("content") == "Hello from Gemini", "native Gemini response renders as OpenAI chat completion")
        check(r.json().get("usage") == {"prompt_tokens": 17, "completion_tokens": 9, "total_tokens": 26}, "native Gemini usage translates to OpenAI usage")
        last_call = CALLS[-1]
        sent = last_call["body"]
        check(last_call["path"] == "/v1beta/models/gemini-test:generateContent" and last_call["headers"].get("x-goog-api-key") == "gemini-key", "Gemini channel calls native generateContent with x-goog-api-key")
        check(sent.get("systemInstruction") == {"parts": [{"text": "Be brief"}]} and sent.get("generationConfig", {}).get("maxOutputTokens") == 40, "OpenAI system/max_tokens translate to Gemini")
        check(sent.get("contents") == [{"role": "user", "parts": [{"text": "Hello"}]}], "OpenAI messages translate to Gemini contents")
        row = latest_log()
        check(row is not None and row.prompt_tokens == 17 and row.completion_tokens == 9, "native Gemini usage is logged")

        r = client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={"model": "gemini-test", "stream": True, "messages": [{"role": "user", "content": "Hello"}]},
        )
        check(r.status_code == 200 and r.text.rstrip().endswith("data: [DONE]"), "Gemini native stream translates to OpenAI SSE")
        payloads = sse_payloads(r.text)
        text = "".join(
            (c.get("delta") or {}).get("content", "")
            for p in payloads
            for c in (p.get("choices") or [])
            if isinstance(c, dict) and isinstance(c.get("delta"), dict)
        )
        check(text == "Hello from Gemini", "Gemini streamed text becomes OpenAI deltas")
        last_call = CALLS[-1]
        check(":streamGenerateContent" in last_call["path"] and last_call["query"] == "alt=sse", "Gemini streaming channel calls streamGenerateContent?alt=sse")
        row = latest_log()
        check(row is not None and row.stream and row.prompt_tokens == 17 and row.completion_tokens == 9, "Gemini stream usage is logged")

        r = client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={"model": "gemini-test", "messages": [{"role": "user", "content": "Weather?"}], "tools": tools_payload},
        )
        choice = r.json().get("choices", [{}])[0]
        call = (choice.get("message") or {}).get("tool_calls", [{}])[0]
        check(call.get("function", {}).get("name") == "get_weather" and json.loads(call.get("function", {}).get("arguments", "{}")) == {"city": "Paris"}, "Gemini functionCall renders as OpenAI tool_calls")
        sent = CALLS[-1]["body"]
        check(sent.get("tools", [{}])[0].get("functionDeclarations", [{}])[0].get("name") == "get_weather", "OpenAI tools translate to Gemini functionDeclarations")

        print("== Gemini inbound to OpenAI channel")
        r = client.post(
            "/v1beta/models/gpt-4o-mini:generateContent",
            headers=GOOG_KEY,
            json={
                "systemInstruction": {"parts": [{"text": "Be brief"}]},
                "contents": [{"role": "user", "parts": [{"text": "Hi"}]}],
                "generationConfig": {"maxOutputTokens": 33, "temperature": 0.4},
            },
        )
        check(r.status_code == 200 and r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text") == "Hello from OpenAI", "Gemini generateContent renders canonical text")
        check(r.json().get("usageMetadata") == {"promptTokenCount": 11, "candidatesTokenCount": 7, "totalTokenCount": 18}, "Gemini response renders usageMetadata")
        sent = CALLS[-1]["body"]
        check(sent.get("messages", [{}])[0] == {"role": "system", "content": "Be brief"} and sent.get("max_tokens") == 33 and sent.get("temperature") == 0.4, "Gemini system/generationConfig translate to OpenAI")
        row = latest_log()
        check(row is not None and row.endpoint == "chat/completions" and row.prompt_tokens == 11 and row.completion_tokens == 7, "Gemini inbound logs exact usage")

        r = client.post(
            "/v1beta/models/gpt-4o-mini:streamGenerateContent",
            headers=GOOG_KEY,
            json={"contents": [{"role": "user", "parts": [{"text": "Hi"}]}]},
        )
        check(r.status_code == 200 and "application/json" in r.headers.get("content-type", ""), "Gemini default stream returns a JSON array")
        chunks = r.json()
        check(isinstance(chunks, list) and len(chunks) >= 2, "Gemini stream array is valid JSON with multiple chunks")
        streamed = "".join(
            part.get("text", "")
            for chunk in chunks
            for cand in (chunk.get("candidates") or [])
            for part in (cand.get("content") or {}).get("parts", [])
        )
        check(streamed == "Hello world", "Gemini stream array contains streamed text")
        check(any(chunk.get("usageMetadata", {}).get("totalTokenCount") == 18 for chunk in chunks if isinstance(chunk, dict)), "Gemini stream array includes usageMetadata")
        row = latest_log()
        check(row is not None and row.stream and row.prompt_tokens == 11 and row.completion_tokens == 7, "Gemini inbound stream logs usage")

        r = client.post(
            "/v1beta/models/gpt-4o-mini:streamGenerateContent?alt=sse",
            headers=GOOG_KEY,
            json={"contents": [{"role": "user", "parts": [{"text": "Hi"}]}]},
        )
        check(r.status_code == 200 and "text/event-stream" in r.headers.get("content-type", ""), "Gemini alt=sse stream returns SSE")
        payloads = sse_payloads(r.text)
        sse_text = "".join(
            part.get("text", "")
            for p in payloads
            for cand in (p.get("candidates") or [])
            for part in (cand.get("content") or {}).get("parts", [])
        )
        check("Hello world" in sse_text, "Gemini alt=sse stream carries text")

        r = client.post(
            "/v1beta/models/gpt-4o-mini:generateContent",
            headers=GOOG_KEY,
            json={
                "contents": [{"role": "user", "parts": [{"text": "Weather?"}]}],
                "tools": [{"functionDeclarations": [{"name": "get_weather", "parameters": {"type": "object"}}]}],
            },
        )
        part = r.json()["candidates"][0]["content"]["parts"][0]
        check(part.get("functionCall", {}).get("name") == "get_weather" and part.get("functionCall", {}).get("args") == {"city": "Paris"}, "OpenAI tool_calls render as Gemini functionCall")
        sent = CALLS[-1]["body"]
        check(sent.get("tools", [{}])[0].get("function", {}).get("name") == "get_weather", "Gemini functionDeclarations translate to OpenAI tools")

        r = client.post(
            "/v1beta/models/gpt-4o-mini:countTokens",
            headers=GOOG_KEY,
            json={"contents": [{"role": "user", "parts": [{"text": "Count this"}]}]},
        )
        check(r.status_code == 200 and r.json().get("totalTokens", 0) > 0, "Gemini countTokens estimates locally")

        r = client.post(
            "/v1beta/models/gemini-test:embedContent",
            headers=GOOG_KEY,
            json={"content": {"parts": [{"text": "hello"}]}},
        )
        check(r.status_code == 200 and r.json().get("embedding", {}).get("values") == [0.3, 0.4], "Gemini embedContent returns embedding values")
        last_call = CALLS[-1]
        check(last_call["host"] == "gemini.mock" and last_call["path"].endswith(":batchEmbedContents"), "Gemini embeddings upstream uses batchEmbedContents")

        r = client.post(
            "/v1beta/models/gemini-test:batchEmbedContents",
            headers=GOOG_KEY,
            json={"requests": [{"content": {"parts": [{"text": "a"}]}}, {"content": {"parts": [{"text": "b"}]}}]},
        )
        check(r.status_code == 200 and len(r.json().get("embeddings", [])) == 2, "Gemini batchEmbedContents returns both embeddings")

        r = client.post(
            "/v1/embeddings",
            headers=AUTH,
            json={"model": "gemini-test", "input": ["a", "b"]},
        )
        check(r.status_code == 200 and len(r.json().get("data", [])) == 2 and r.json()["data"][0]["embedding"] == [0.3, 0.4], "OpenAI embeddings translate to Gemini channel")

        r = client.post(
            "/v1/embeddings",
            headers=AUTH,
            json={"model": "claude-test", "input": "a"},
        )
        check(r.status_code == 400 and r.json().get("error", {}).get("code") == "unsupported_endpoint", "unsupported endpoint returns dialect-shaped error")

        print("== Responses API")
        r = client.post(
            "/v1/responses",
            headers=AUTH,
            json={
                "model": "gpt-4o-mini",
                "instructions": "Be brief",
                "input": "Hi",
                "max_output_tokens": 20,
            },
        )
        check(r.status_code == 200 and r.json().get("object") == "response" and r.json().get("status") == "completed", "Responses API returns a response object")
        output = r.json().get("output", [{}])[0]
        check(output.get("type") == "message" and output.get("content", [{}])[0].get("text") == "Hello from OpenAI", "Responses API renders output_text")
        check(r.json().get("usage", {}).get("input_tokens") == 11 and r.json().get("usage", {}).get("output_tokens") == 7, "Responses API renders usage")
        sent = CALLS[-1]["body"]
        check(sent.get("messages", [{}])[0] == {"role": "system", "content": "Be brief"} and sent.get("max_tokens") == 20, "Responses instructions and max_output_tokens translate")

        r = client.post(
            "/v1/responses",
            headers=AUTH,
            json={"model": "gpt-4o-mini", "input": "Hi", "stream": True},
        )
        check(r.status_code == 200 and "text/event-stream" in r.headers.get("content-type", ""), "Responses stream returns SSE")
        events = parse_sse(r.text)
        names = [e for e, _ in events]
        check("response.created" in names and "response.output_text.delta" in names and "response.completed" in names, "Responses stream emits Responses events")
        deltas = []
        for _e, data in events:
            try:
                obj = json.loads(data)
            except ValueError:
                continue
            if obj.get("type") == "response.output_text.delta":
                deltas.append(obj.get("delta", ""))
        check("".join(deltas) == "Hello world", "Responses stream carries text deltas")
        row = latest_log()
        check(row is not None and row.stream and row.prompt_tokens == 11 and row.completion_tokens == 7, "Responses stream logs usage")

        r = client.post(
            "/v1/responses",
            headers=AUTH,
            json={
                "model": "gpt-4o-mini",
                "input": "Weather?",
                "tools": [{"type": "function", "name": "get_weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}],
            },
        )
        output = r.json().get("output", [{}])[0]
        check(output.get("type") == "function_call" and output.get("name") == "get_weather", "Responses API renders function_call output")

        print("== Ollama inbound")
        r = client.post(
            "/api/chat",
            headers=AUTH,
            json={
                "model": "gpt-4o-mini",
                "stream": False,
                "messages": [{"role": "user", "content": "Hi"}],
                "options": {"temperature": 0.3, "num_predict": 12},
            },
        )
        check(r.status_code == 200 and r.json().get("message", {}).get("content") == "Hello from OpenAI" and r.json().get("done") is True, "Ollama /api/chat returns native message")
        check(r.json().get("prompt_eval_count") == 11 and r.json().get("eval_count") == 7, "Ollama /api/chat renders token counts")
        sent = CALLS[-1]["body"]
        check(sent.get("max_tokens") == 12 and sent.get("temperature") == 0.3, "Ollama options translate to OpenAI")

        r = client.post(
            "/api/chat",
            headers=AUTH,
            json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Hi"}]},
        )
        check(r.status_code == 200 and "application/x-ndjson" in r.headers.get("content-type", ""), "Ollama /api/chat streams NDJSON by default")
        lines = ndjson_payloads(r.text)
        check("".join((line.get("message") or {}).get("content", "") for line in lines) == "Hello world", "Ollama chat stream carries message deltas")
        check(lines[-1].get("done") is True and lines[-1].get("prompt_eval_count") == 11 and lines[-1].get("eval_count") == 7, "Ollama chat stream final line carries usage")
        row = latest_log()
        check(row is not None and row.stream and row.prompt_tokens == 11 and row.completion_tokens == 7, "Ollama stream logs usage")

        r = client.post(
            "/api/generate",
            headers=AUTH,
            json={"model": "gpt-4o-mini", "stream": False, "system": "Be brief", "prompt": "Hi"},
        )
        check(r.status_code == 200 and r.json().get("response") == "Hello from OpenAI" and r.json().get("done") is True, "Ollama /api/generate returns native response")
        sent = CALLS[-1]["body"]
        check(sent.get("messages", [{}])[0] == {"role": "system", "content": "Be brief"}, "Ollama generate system prompt translates")

        r = client.post(
            "/api/generate",
            headers=AUTH,
            json={"model": "gpt-4o-mini", "prompt": "Hi"},
        )
        lines = ndjson_payloads(r.text)
        check("".join(line.get("response", "") for line in lines) == "Hello world" and lines[-1].get("done") is True, "Ollama generate stream renders NDJSON responses")

        r = client.post(
            "/api/embeddings",
            headers=AUTH,
            json={"model": "gpt-4o-mini", "prompt": "hello"},
        )
        check(r.status_code == 200 and r.json().get("embedding") == [0.1, 0.2], "Ollama legacy embeddings endpoint renders a vector")
        r = client.post(
            "/api/embed",
            headers=AUTH,
            json={"model": "gpt-4o-mini", "input": ["a", "b"]},
        )
        check(r.status_code == 200 and r.json().get("embeddings") == [[0.1, 0.2], [0.1, 0.2]] and r.json().get("model") == "gpt-4o-mini", "Ollama embed endpoint renders vectors")

        print("== error shapes and limits")
        r = client.post("/v1/messages", headers=X_KEY, json={"model": "missing-model", "max_tokens": 8, "messages": [{"role": "user", "content": "Hi"}]})
        check(r.status_code == 404 and r.json().get("type") == "error" and r.json().get("error", {}).get("type") == "not_found_error", "Anthropic model-not-found error uses Anthropic shape")
        r = client.post("/v1beta/models/missing-model:generateContent", headers=GOOG_KEY, json={"contents": [{"role": "user", "parts": [{"text": "Hi"}]}]})
        check(r.status_code == 404 and r.json().get("error", {}).get("status") == "NOT_FOUND", "Gemini model-not-found error uses Gemini shape")
        r = client.post("/api/chat", headers=AUTH, json={"model": "missing-model", "messages": [{"role": "user", "content": "Hi"}]})
        check(r.status_code == 404 and isinstance(r.json().get("error"), str), "Ollama model-not-found error uses plain error string")
        r = client.post("/v1/chat/completions", headers=AUTH, json={"model": "missing-model", "messages": [{"role": "user", "content": "Hi"}]})
        check(r.status_code == 404 and r.json().get("error", {}).get("code") == "model_not_found", "OpenAI model-not-found error keeps OpenAI shape")
        r = client.post("/v1/messages", headers=X_KEY, json={"model": "fail-test", "max_tokens": 8, "messages": [{"role": "user", "content": "Hi"}]})
        check(r.status_code == 400 and r.json().get("type") == "error" and "mock rejected" in r.json().get("error", {}).get("message", ""), "upstream error is rendered in the inbound dialect")

        old_limit = config.MAX_BODY_BYTES
        config.MAX_BODY_BYTES = 128
        try:
            oversized = b'{"model":"gpt-4o-mini","max_tokens":8,"messages":[{"role":"user","content":"' + b"x" * 300 + b'"}]}'
            r = client.post("/v1/messages", headers={**X_KEY, "content-type": "application/json"}, content=oversized)
            check(r.status_code == 413 and r.json().get("error", {}).get("type") == "request_too_large", "Anthropic route body cap returns Anthropic 413 shape")
            r = client.post("/api/chat", headers={**AUTH, "content-type": "application/json"}, content=oversized)
            check(r.status_code == 413 and isinstance(r.json().get("error"), str), "Ollama route body cap returns Ollama 413 shape")
        finally:
            config.MAX_BODY_BYTES = old_limit

        r = client.post(
            "/v1/messages",
            headers={**X_KEY, "Origin": "http://evil.example", "content-type": "application/json"},
            json={"model": "gpt-4o-mini", "max_tokens": 8, "messages": [{"role": "user", "content": "Hi"}]},
        )
        check(r.status_code == 200, "API-key relay routes are exempt from browser CSRF origin checks")
        r = client.post(
            "/api/chat",
            headers={**AUTH, "Origin": "http://evil.example"},
            json={"model": "gpt-4o-mini", "stream": False, "messages": [{"role": "user", "content": "Hi"}]},
        )
        check(r.status_code == 200, "Ollama routes are exempt from browser CSRF origin checks")

        app.state.http = old_http
        try:
            asyncio.run(mock_http.aclose())
        except Exception:
            pass
finally:
    pass

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILED out of {CHECKS}:")
    for f in FAILURES:
        print("  -", f)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)
shutil.rmtree(TMP, ignore_errors=True)
print(f"ALL COMPAT TESTS PASSED ({CHECKS} checks)")
