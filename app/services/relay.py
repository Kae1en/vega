from __future__ import annotations

import json
import logging
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Optional
from urllib.parse import quote

import anyio
import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy import select

from .. import config
from ..db import session_scope
from ..models import ApiToken, User
from ..security import hash_key
from ..utils import client_ip, estimate_tokens, utcnow
from . import accounting, compat, routing, upstream
from .relay_errors import RelayError

log = logging.getLogger("gateway.relay")

STREAM_ENDPOINTS = {"chat/completions", "completions"}
PASS_HEADERS = ("x-request-id", "retry-after")
RETRY_STATUS = {401, 403, 404, 408, 429}
FAILURE_STATUS = {401, 403, 408}


@dataclass
class Caller:
    token_id: Optional[int]
    token_name: str
    client_ip: str
    user_id: Optional[int] = None
    balance_usd: Optional[float] = None


@dataclass
class Ctx:
    caller: Caller
    endpoint: str
    started: float
    model: str = ""
    stream: bool = False
    prompt_chars: int = 0
    attempts: int = 0
    plan_free: bool = False
    kind: str = ""
    dialect: str = "openai"
    opts: dict = field(default_factory=dict)

    def elapsed_ms(self) -> int:
        return int((time.perf_counter() - self.started) * 1000)


# --------------------------------------------------------------------------- auth

_hits: dict[int, deque] = defaultdict(deque)
_hits_lock = threading.Lock()


def _rate_limited(token_id: int, rpm: int) -> bool:
    """Per-process sliding-window limiter. With several workers each one keeps its own window."""
    now = time.monotonic()
    cutoff = now - 60.0
    with _hits_lock:
        window = _hits.get(token_id)
        if window is None:
            window = deque()
            _hits[token_id] = window
        while window and window[0] <= cutoff:
            window.popleft()
        if len(window) >= rpm:
            if not window:
                _hits.pop(token_id, None)
            return True
        window.append(now)
        if len(_hits) > 2048:
            for key, dq in list(_hits.items()):
                while dq and dq[0] <= cutoff:
                    dq.popleft()
                if not dq:
                    _hits.pop(key, None)
        return False


def authenticate(request: Request) -> tuple[Caller, ApiToken]:
    """Blocking (one DB read). Call it through authenticate_async from async routes."""
    key = ""
    auth = request.headers.get("authorization", "")
    if auth[:7].lower() == "bearer ":
        key = auth[7:].strip()
    if not key:
        key = request.headers.get("x-api-key", "").strip()
    if not key:
        key = request.headers.get("x-goog-api-key", "").strip()
    if not key:
        key = request.headers.get("api-key", "").strip()
    if not key:
        key = (request.query_params.get("key") or "").strip()
    if not key:
        raise RelayError(
            401, "Missing API key. Send it as 'Authorization: Bearer <key>'.", "missing_api_key", "authentication_error"
        )

    with session_scope() as db:
        token = db.scalar(select(ApiToken).where(ApiToken.key_hash == hash_key(key)))
        owner = db.get(User, token.user_id) if (token is not None and token.user_id) else None
    if token is None:
        raise RelayError(401, "Invalid API key.", "invalid_api_key", "authentication_error")
    if not token.enabled:
        raise RelayError(401, "This API key is disabled.", "key_disabled", "authentication_error")
    if token.expires_at is not None and token.expires_at < utcnow():
        raise RelayError(401, "This API key has expired.", "key_expired", "authentication_error")
    if token.user_id:
        if owner is None or owner.status != "active":
            raise RelayError(403, "This account is suspended.", "account_suspended", "authentication_error")
    if token.rpm_limit > 0 and _rate_limited(token.id, token.rpm_limit):
        raise RelayError(
            429, f"Rate limit of {token.rpm_limit} requests/minute exceeded.", "rate_limit_exceeded", "rate_limit_error"
        )
    balance = float(owner.balance_usd or 0.0) if owner is not None else None
    return Caller(token.id, token.name, client_ip(request), token.user_id, balance), token


async def authenticate_async(request: Request) -> tuple[Caller, ApiToken]:
    return await anyio.to_thread.run_sync(authenticate, request)


# ----------------------------------------------------------------------- helpers


async def _asafe(fn, *args) -> Any:
    """Run a blocking accounting call in a worker thread so SQLite never stalls the event loop."""
    try:
        return await anyio.to_thread.run_sync(fn, *args)
    except Exception:
        log.exception("accounting call failed")
        return None


async def _aclose(resp: httpx.Response) -> None:
    with anyio.CancelScope(shield=True):
        try:
            await resp.aclose()
        except Exception:
            pass


def _loads(raw: Any) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def _as_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def extract_usage(obj: dict) -> Optional[tuple[int, int]]:
    usage = obj.get("usage")
    if not isinstance(usage, dict):
        return None
    prompt = usage.get("prompt_tokens", usage.get("input_tokens"))
    completion = usage.get("completion_tokens", usage.get("output_tokens"))
    if prompt is None and completion is None:
        total = usage.get("total_tokens")
        return (_as_int(total), 0) if total is not None else None
    return _as_int(prompt), _as_int(completion)


def delta_chars(obj: dict) -> int:
    choices = obj.get("choices")
    if not isinstance(choices, list):
        return 0
    count = 0
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta")
        if isinstance(delta, dict):
            for key in ("content", "reasoning_content", "reasoning"):
                value = delta.get(key)
                if isinstance(value, str):
                    count += len(value)
        text = choice.get("text")
        if isinstance(text, str):
            count += len(text)
    return count


def response_chars(obj: dict) -> int:
    choices = obj.get("choices")
    if not isinstance(choices, list):
        return 0
    count = 0
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message")
        if isinstance(message, dict):
            for key in ("content", "reasoning_content"):
                value = message.get(key)
                if isinstance(value, str):
                    count += len(value)
        text = choice.get("text")
        if isinstance(text, str):
            count += len(text)
    return count


def _prompt_chars(body: dict) -> int:
    source = body.get("messages") or body.get("prompt") or body.get("input") or ""
    try:
        return len(json.dumps(source, ensure_ascii=False))
    except (TypeError, ValueError):
        return 0


def _positive_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value) if value > 0 else None
    if isinstance(value, str):
        try:
            parsed = int(value)
        except ValueError:
            return None
        return parsed if parsed > 0 else None
    return None


def _estimate_prompt_tokens(body: dict) -> int:
    """Rough prompt size before sending upstream, used for context-window enforcement."""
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
                    if isinstance(part, str):
                        chars += len(part)
                    elif isinstance(part, dict) and isinstance(part.get("text"), str):
                        chars += len(part["text"])
            if msg.get("tool_calls"):
                try:
                    chars += len(json.dumps(msg["tool_calls"], ensure_ascii=False))
                except (TypeError, ValueError):
                    pass
        return estimate_tokens(chars) + 4 * len(messages)
    source = body.get("prompt") or body.get("input") or ""
    if not isinstance(source, str):
        try:
            source = json.dumps(source, ensure_ascii=False)
        except (TypeError, ValueError):
            source = str(source)
    return estimate_tokens(len(source))


def _apply_model_limits(body: dict, context: int, max_out: int, endpoint: str) -> dict:
    """Apply per-model context window and max output token limits to the request body."""
    context = int(context or 0)
    max_out = int(max_out or 0)
    if endpoint not in ("chat/completions", "completions") or (context <= 0 and max_out <= 0):
        return body
    limited = dict(body)
    prompt_tokens = _estimate_prompt_tokens(limited)
    if context > 0 and prompt_tokens > context:
        raise RelayError(
            400,
            f"The prompt is about {prompt_tokens:,} tokens, which exceeds this model's context window of {context:,} tokens.",
            "context_length_exceeded",
            "invalid_request_error",
        )
    keys = ("max_completion_tokens", "max_tokens") if endpoint == "chat/completions" else ("max_tokens",)
    explicit = {k: v for k in keys if (v := _positive_int(limited.get(k))) is not None}
    budget = max(1, context - prompt_tokens) if context > 0 else None
    if explicit:
        for key, value in explicit.items():
            capped = min(value, max_out) if max_out > 0 else value
            if budget is not None:
                capped = min(capped, budget)
            limited[key] = capped
    elif max_out > 0:
        default = min(max_out, budget) if budget is not None else max_out
        limited["max_tokens"] = default
    return limited


def _snippet(raw: bytes, limit: int = 300) -> str:
    return raw[:limit].decode("utf-8", errors="replace").strip()


def _passthrough(resp: httpx.Response) -> dict[str, str]:
    return {name: resp.headers[name] for name in PASS_HEADERS if name in resp.headers}


async def _read_json_body(request: Request) -> Any:
    """Read the request body with a hard size cap, then parse it as JSON."""
    limit = config.MAX_BODY_BYTES
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise RelayError(413, f"Request body is larger than {limit // (1024 * 1024)} MB.", "body_too_large", "invalid_request_error")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise RelayError(413, f"Request body is larger than {limit // (1024 * 1024)} MB.", "body_too_large", "invalid_request_error")
        chunks.append(chunk)
    try:
        return json.loads(b"".join(chunks))
    except ValueError:
        return None


async def read_json_body(request: Request) -> Any:
    """Read a JSON request body with the gateway size cap (for compatibility routes)."""
    return await _read_json_body(request)


async def _reject(ctx: Ctx, err: RelayError, channel: Optional[routing.ChannelView] = None) -> JSONResponse:
    await _asafe(
        accounting.record_request,
        accounting.RequestRecord(
            token_id=ctx.caller.token_id,
            token_name=ctx.caller.token_name,
            user_id=ctx.caller.user_id,
            channel_id=channel.id if channel else None,
            channel_name=channel.name if channel else "",
            endpoint=ctx.endpoint,
            model=ctx.model,
            upstream_model=channel.upstream_model if channel else ctx.model,
            stream=ctx.stream,
            status_code=err.status,
            success=False,
            latency_ms=ctx.elapsed_ms(),
            attempts=ctx.attempts,
            error=err.message,
            client_ip=ctx.caller.client_ip,
        ),
    )
    return err.response(ctx.dialect)


# ------------------------------------------------------------------------- relay


def playground_channel(request: Request) -> Optional[int]:
    """Optional upstream channel chosen in the playground via X-Gateway-Serving."""
    raw = (request.headers.get("x-gateway-serving") or "").strip()
    if raw.lower().startswith("channel:"):
        raw = raw.split(":", 1)[1].strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def playground_serving(request: Request) -> tuple[Optional[int], Optional[str]]:
    """Channel id and optional upstream model picked in the playground serving selector."""
    channel = playground_channel(request)
    upstream = (request.headers.get("x-gateway-serving-model") or "").strip() or None
    return channel, upstream


_PROTECTED_UPSTREAM_HEADERS = {
    "authorization",
    "proxy-authorization",
    "accept",
    "content-type",
    "content-length",
    "host",
    "connection",
    "transfer-encoding",
    "cookie",
}


def _channel_headers(raw: Any) -> dict[str, str]:
    """Sanitise stored channel extra headers; gateway-managed headers always win."""
    out: dict[str, str] = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        name = str(key or "").strip()
        val = str(value or "").strip()
        if not name or not val or name.lower() in _PROTECTED_UPSTREAM_HEADERS:
            continue
        if any(ch in name for ch in "\r\n\x00") or any(ch in val for ch in "\r\n\x00"):
            continue
        out[name] = val
    return out


def _serving_headers(channel: routing.ChannelView) -> dict[str, str]:
    """Tell the playground which upstream API actually served the request."""
    return {
        "X-Gateway-Serving-Id": str(channel.id),
        "X-Gateway-Serving-Name": quote(channel.name or "", safe=""),
        "X-Gateway-Serving-Provider": quote(channel.provider or "custom", safe=""),
        "X-Gateway-Serving-Provider-Label": quote(routing.provider_label(channel.provider or "custom"), safe=""),
        "X-Gateway-Serving-Model": quote(channel.upstream_model or "", safe=""),
    }


def _gemini_embed_texts(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts: list[str] = []
    if isinstance(content, dict):
        raw_parts = content.get("parts") if isinstance(content.get("parts"), list) else []
        for part in raw_parts:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
    elif isinstance(content, list):
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
    return "".join(parts)


def _translate_inbound(dialect: str, endpoint: str, raw: dict, opts: dict) -> tuple[dict, Any]:
    """Translate an inbound compatibility request body into the canonical OpenAI shape."""
    if dialect == "openai":
        return raw, raw.get("model")
    if dialect == "anthropic":
        model = raw.get("model")
        return compat.anthropic_to_openai_request(raw, model if isinstance(model, str) else ""), model
    if dialect == "gemini":
        model = opts.get("model") or raw.get("model")
        if endpoint == "embeddings":
            if opts.get("embed") == "single":
                inputs = [_gemini_embed_texts(raw.get("content"))]
            else:
                requests = raw.get("requests") if isinstance(raw.get("requests"), list) else []
                inputs = []
                for item in requests:
                    if isinstance(item, dict):
                        inputs.append(_gemini_embed_texts(item.get("content")))
                    elif isinstance(item, str):
                        inputs.append(item)
                if not inputs:
                    inputs = [""]
            body = {"model": model if isinstance(model, str) else "", "input": inputs}
            return body, model
        stream = bool(opts.get("stream"))
        body = compat.gemini_to_openai_request(raw, model if isinstance(model, str) else "", stream)
        return body, model
    if dialect == "ollama":
        model = raw.get("model")
        if endpoint == "embeddings":
            if opts.get("embed") == "embeddings" or "prompt" in raw:
                raw_input = raw.get("prompt")
                if isinstance(raw_input, list):
                    input_value: Any = [str(item) for item in raw_input]
                else:
                    input_value = "" if raw_input is None else str(raw_input)
            else:
                input_value = raw.get("input", raw.get("prompt", ""))
            body = {"model": model if isinstance(model, str) else "", "input": input_value}
            return body, model
        ollama_endpoint = str(opts.get("ollama_endpoint") or "chat")
        body = compat.ollama_to_openai_request(raw, ollama_endpoint, model if isinstance(model, str) else "")
        return body, model
    if dialect == "responses":
        model = raw.get("model")
        return compat.responses_to_openai_request(raw, model if isinstance(model, str) else ""), model
    raise RelayError(400, f"Unsupported API dialect '{dialect}'.", "unsupported_dialect", "invalid_request_error")


def _upstream_error_message(raw: bytes, status: int) -> str:
    obj = _loads(raw)
    message = ""
    if isinstance(obj, dict):
        err = obj.get("error")
        if isinstance(err, dict):
            message = str(err.get("message") or err.get("detail") or "")
        elif isinstance(err, str):
            message = err
        if not message:
            message = str(obj.get("message") or obj.get("detail") or "")
    if not message:
        message = _snippet(raw, 500) or f"Upstream returned HTTP {status}."
    return message


async def relay(
    request: Request,
    endpoint: str,
    caller: Caller,
    token: Optional[ApiToken],
    force_channel: Optional[int] = None,
    force_upstream: Optional[str] = None,
    dialect: str = "openai",
    opts: Optional[dict] = None,
) -> Response:
    ctx = Ctx(
        caller=caller,
        endpoint=endpoint,
        started=time.perf_counter(),
        dialect=(dialect or "openai").strip().lower(),
        opts=dict(opts or {}),
    )

    try:
        raw_body = await _read_json_body(request)
    except RelayError as err:
        return await _reject(ctx, err)
    if not isinstance(raw_body, dict):
        return await _reject(ctx, RelayError(400, "Request body must be a JSON object.", "invalid_json", "invalid_request_error"))

    try:
        body, model = _translate_inbound(ctx.dialect, endpoint, raw_body, ctx.opts)
    except RelayError as err:
        return await _reject(ctx, err)
    if not isinstance(model, str) or not model.strip():
        return await _reject(ctx, RelayError(400, "The 'model' field is required.", "missing_model", "invalid_request_error"))
    model = model.strip()
    ctx.model = model
    ctx.stream = bool(body.get("stream")) and endpoint in STREAM_ENDPOINTS
    ctx.prompt_chars = _prompt_chars(body)

    if token is not None and not routing.token_allows(token.allowed_models, model):
        return await _reject(
            ctx, RelayError(403, f"This API key may not use the model '{model}'.", "model_not_allowed", "permission_error")
        )

    plan = await anyio.to_thread.run_sync(routing.plan_route, model)
    if not plan.channels:
        if plan.pool:
            return await _reject(
                ctx,
                RelayError(
                    503,
                    f"Routing pool '{model}' has no available models right now.",
                    "pool_unavailable",
                    "gateway_error",
                ),
            )
        return await _reject(
            ctx,
            RelayError(
                404,
                f"The model '{model}' does not exist or no enabled channel serves it.",
                "model_not_found",
                "invalid_request_error",
            ),
        )

    if force_channel is not None:
        selected = [
            view
            for view in plan.channels
            if view.id == force_channel
            and (not force_upstream or view.upstream_model == force_upstream)
        ]
        if not selected and force_upstream:
            selected = [view for view in plan.channels if view.id == force_channel]
        plan.channels = selected
        plan.max_attempts = len(plan.channels)
        if not plan.channels:
            return await _reject(
                ctx,
                RelayError(
                    400,
                    "The selected serving API is not available for this model.",
                    "serving_unavailable",
                    "invalid_request_error",
                ),
            )

    ctx.plan_free = plan.free
    if (
        ctx.caller.user_id is not None
        and not plan.free
        and ctx.caller.balance_usd is not None
        and ctx.caller.balance_usd <= 0
    ):
        return await _reject(
            ctx,
            RelayError(
                402,
                "Your balance is empty. Add credit in Billing to keep using the API.",
                "insufficient_balance",
                "insufficient_quota",
            ),
        )
    if token is not None and not plan.free and token.quota_usd > 0 and token.used_usd >= token.quota_usd:
        return await _reject(
            ctx,
            RelayError(429, "This API key has used up its quota.", "insufficient_quota", "insufficient_quota"),
        )

    stream_options = body.get("stream_options")
    wants_usage = (
        ctx.dialect == "openai"
        and isinstance(stream_options, dict)
        and bool(stream_options.get("include_usage"))
    )
    inject_usage = ctx.stream and plan.inject_usage and not wants_usage

    http: httpx.AsyncClient = request.app.state.http
    last: Optional[tuple[routing.ChannelView, int, bytes, str]] = None
    last_error = ""
    last_limit_error: Optional[RelayError] = None
    unsupported_count = 0
    attempt_limit = plan.max_attempts or config.MAX_ATTEMPTS

    for channel in plan.channels[:attempt_limit]:
        try:
            attempt_body = _apply_model_limits(
                body, channel.context_length, channel.max_output_tokens, endpoint
            )
        except RelayError as err:
            # For pools, a member with a smaller context window is skipped so a later member can serve it.
            last_limit_error = err
            if not last_error:
                last_error = f"{channel.name}: {err.message}"
            continue
        headers = _channel_headers(channel.headers)
        try:
            up_req = upstream.build_request(
                channel, endpoint, attempt_body, ctx.stream, inject_usage, headers
            )
        except upstream.UnsupportedEndpoint:
            unsupported_count += 1
            last_error = last_error or f"{channel.name}: protocol '{channel.protocol}' does not support {endpoint}"
            continue
        ctx.attempts += 1

        try:
            request_built = http.build_request(
                up_req.method,
                up_req.url,
                json=up_req.body,
                headers=up_req.headers,
                timeout=httpx.Timeout(channel.timeout, connect=min(10.0, channel.timeout)),
            )
            resp = await http.send(request_built, stream=True)
        except httpx.HTTPError as exc:
            last = None
            last_error = f"{channel.name}: {type(exc).__name__}: {exc}"
            await _asafe(accounting.channel_result, channel.id, False, True, last_error)
            continue

        if resp.status_code < 300:
            protocol = upstream.normalize_protocol(channel.protocol)
            if ctx.stream:
                if protocol == "openai" and ctx.dialect == "openai":
                    return _stream_response(resp, channel, ctx, inject_usage)
                return _stream_response_translated(resp, channel, ctx, inject_usage)
            try:
                raw = await resp.aread()
            except httpx.HTTPError as exc:
                last = None
                last_error = f"{channel.name}: {type(exc).__name__}: {exc}"
                await _asafe(accounting.channel_result, channel.id, False, True, last_error)
                continue
            finally:
                await _aclose(resp)
            if protocol == "openai" and ctx.dialect == "openai":
                return await _json_response(raw, resp, channel, ctx)
            parsed = _loads(raw)
            canonical = parsed if isinstance(parsed, dict) else {}
            if protocol != "openai" and isinstance(parsed, dict):
                canonical = upstream.normalize_response(channel, endpoint, parsed, ctx.model)
            return await _json_response_translated(canonical, resp, channel, ctx)

        try:
            raw = await resp.aread()
        except httpx.HTTPError as exc:
            last = None
            last_error = f"{channel.name}: {type(exc).__name__}: {exc}"
            await _asafe(accounting.channel_result, channel.id, False, True, last_error)
            continue
        finally:
            await _aclose(resp)
        status = resp.status_code
        content_type = resp.headers.get("content-type", "application/json")
        last = (channel, status, raw, content_type)
        last_error = f"{channel.name}: upstream HTTP {status}"

        retriable = status in RETRY_STATUS or status >= 500 or bool(plan.pool)
        if retriable:
            counts = status >= 500 or status in FAILURE_STATUS
            await _asafe(accounting.channel_result, channel.id, False, counts, f"HTTP {status}: {_snippet(raw)}")
            continue
        await _asafe(accounting.channel_result, channel.id, True, False)
        break

    if last is not None:
        channel, status, raw, content_type = last
        if status in (401, 403):
            return await _reject(
                ctx,
                RelayError(502, f"Upstream channel rejected the request (HTTP {status}).", "upstream_auth_error", "upstream_error"),
                channel,
            )
        error_message = _upstream_error_message(raw, status)
        await _asafe(
            accounting.record_request,
            accounting.RequestRecord(
                token_id=ctx.caller.token_id,
                token_name=ctx.caller.token_name,
                user_id=ctx.caller.user_id,
                channel_id=channel.id,
                channel_name=channel.name,
                endpoint=endpoint,
                model=model,
                upstream_model=channel.upstream_model,
                stream=ctx.stream,
                status_code=status,
                success=False,
                latency_ms=ctx.elapsed_ms(),
                attempts=ctx.attempts,
                error=f"HTTP {status}: {error_message[:1000]}",
                client_ip=caller.client_ip,
            ),
        )
        if ctx.dialect != "openai":
            error_body, error_status = compat.error_payload(
                ctx.dialect, status, error_message, "upstream_error", "upstream_error"
            )
            return JSONResponse(error_body, status_code=error_status, headers=_serving_headers(channel))
        return Response(content=raw, status_code=status, media_type=content_type)

    if ctx.attempts == 0 and unsupported_count > 0:
        return await _reject(
            ctx,
            RelayError(
                400,
                f"No enabled channel for model '{model}' supports the '{endpoint}' endpoint.",
                "unsupported_endpoint",
                "invalid_request_error",
            ),
        )
    if last_limit_error is not None and ctx.attempts == 0:
        return await _reject(ctx, last_limit_error)
    return await _reject(
        ctx,
        RelayError(502, f"All upstream channels failed. Last error: {last_error}", "upstream_unavailable", "upstream_error"),
    )


async def _json_response(raw: bytes, resp: httpx.Response, channel: routing.ChannelView, ctx: Ctx) -> Response:
    obj = _loads(raw)
    usage = extract_usage(obj) if isinstance(obj, dict) else None
    estimated = usage is None
    if usage is None:
        completion_chars = response_chars(obj) if isinstance(obj, dict) else 0
        usage = (estimate_tokens(ctx.prompt_chars), estimate_tokens(completion_chars))
    elapsed = ctx.elapsed_ms()

    await _asafe(accounting.channel_result, channel.id, True, False)
    await _asafe(
        accounting.record_request,
        accounting.RequestRecord(
            token_id=ctx.caller.token_id,
            token_name=ctx.caller.token_name,
            user_id=ctx.caller.user_id,
            channel_id=channel.id,
            channel_name=channel.name,
            endpoint=ctx.endpoint,
            model=ctx.model,
            upstream_model=channel.upstream_model,
            stream=False,
            status_code=resp.status_code,
            success=True,
            prompt_tokens=usage[0],
            completion_tokens=usage[1],
            estimated=estimated,
            latency_ms=elapsed,
            ttfb_ms=elapsed,
            attempts=ctx.attempts,
            client_ip=ctx.caller.client_ip,
            pricing_model=channel.price_model or ctx.model,
            free=ctx.plan_free,
        ),
    )
    return Response(
        content=raw,
        status_code=resp.status_code,
        media_type=resp.headers.get("content-type", "application/json"),
        headers={**_passthrough(resp), **_serving_headers(channel)},
    )


async def _json_response_translated(canonical: dict, resp: httpx.Response, channel: routing.ChannelView, ctx: Ctx) -> Response:
    """Render a normalized canonical response in the inbound dialect and account for usage."""
    usage = extract_usage(canonical) if isinstance(canonical, dict) else None
    estimated = usage is None
    if usage is None:
        completion_chars = response_chars(canonical) if isinstance(canonical, dict) else 0
        usage = (estimate_tokens(ctx.prompt_chars), estimate_tokens(completion_chars))
    elapsed = ctx.elapsed_ms()
    rendered = compat.render_response(ctx.dialect, canonical, ctx.model, ctx.endpoint, ctx.opts)
    payload = json.dumps(rendered, ensure_ascii=False).encode("utf-8")

    await _asafe(accounting.channel_result, channel.id, True, False)
    await _asafe(
        accounting.record_request,
        accounting.RequestRecord(
            token_id=ctx.caller.token_id,
            token_name=ctx.caller.token_name,
            user_id=ctx.caller.user_id,
            channel_id=channel.id,
            channel_name=channel.name,
            endpoint=ctx.endpoint,
            model=ctx.model,
            upstream_model=channel.upstream_model,
            stream=False,
            status_code=resp.status_code,
            success=True,
            prompt_tokens=usage[0],
            completion_tokens=usage[1],
            estimated=estimated,
            latency_ms=elapsed,
            ttfb_ms=elapsed,
            attempts=ctx.attempts,
            client_ip=ctx.caller.client_ip,
            pricing_model=channel.price_model or ctx.model,
            free=ctx.plan_free,
        ),
    )
    return Response(
        content=payload,
        status_code=resp.status_code,
        media_type="application/json",
        headers={**_passthrough(resp), **_serving_headers(channel)},
    )


def _stream_media_type(ctx: Ctx) -> str:
    if ctx.dialect == "ollama":
        return "application/x-ndjson"
    if ctx.dialect == "gemini" and ctx.opts.get("gemini_stream_mode", "sse") == "array":
        return "application/json"
    return "text/event-stream"


def _stream_error_bytes(dialect: str, message: str, opts: dict, renderer: Any = None) -> bytes:
    if dialect == "anthropic":
        return f'event: error\ndata: {json.dumps({"type": "error", "error": {"type": "api_error", "message": message}})}\n\n'.encode("utf-8")
    if dialect == "gemini":
        payload = {"error": {"code": 502, "message": message, "status": "UNAVAILABLE"}}
        if opts.get("gemini_stream_mode", "sse") == "array" and renderer is not None:
            return (renderer._emit(payload) + "]").encode("utf-8")
        return ("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8")
    if dialect == "ollama":
        return (json.dumps({"error": message}, ensure_ascii=False) + "\n").encode("utf-8")
    if dialect == "responses":
        payload = {"type": "error", "code": "upstream_error", "message": message, "param": None}
        return f'event: error\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'.encode("utf-8")
    payload = {"error": {"message": message, "type": "upstream_error", "code": "stream_interrupted"}}
    return ("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8")


def _stream_response_translated(
    resp: httpx.Response,
    channel: routing.ChannelView,
    ctx: Ctx,
    drop_usage_chunk: bool,
) -> StreamingResponse:
    async def body_iter() -> AsyncIterator[bytes]:
        ttfb: Optional[int] = None
        chars = 0
        usage: Optional[tuple[int, int]] = None
        upstream_error: Optional[str] = None
        completed = False
        renderer = (
            compat.make_stream_renderer(ctx.dialect, ctx.model, ctx.opts)
            if ctx.dialect != "openai"
            else None
        )
        try:
            if renderer is not None:
                opening = renderer.start()
                if opening:
                    if ttfb is None:
                        ttfb = ctx.elapsed_ms()
                    yield opening.encode("utf-8")
            async for chunk in upstream.normalize_stream(channel, ctx.endpoint, resp, ctx.model):
                if not isinstance(chunk, dict):
                    continue
                if isinstance(chunk.get("error"), dict):
                    upstream_error = str(chunk["error"].get("message") or "Upstream stream error")
                if ttfb is None:
                    ttfb = ctx.elapsed_ms()
                found = extract_usage(chunk)
                if found is not None:
                    usage = found
                chars += delta_chars(chunk)
                if renderer is not None:
                    for piece in renderer.feed(chunk):
                        if piece:
                            yield piece.encode("utf-8")
                else:
                    if drop_usage_chunk and found is not None and not chunk.get("choices"):
                        continue
                    yield ("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode("utf-8")
            if upstream_error is None:
                if renderer is not None:
                    for piece in renderer.finish():
                        if piece:
                            yield piece.encode("utf-8")
                else:
                    yield b"data: [DONE]\n\n"
            completed = True
        except httpx.HTTPError as exc:
            upstream_error = f"stream interrupted: {type(exc).__name__}: {exc}"
            yield _stream_error_bytes(ctx.dialect, "Upstream stream interrupted.", ctx.opts, renderer)
        finally:
            # Runs on normal end, upstream failure and client disconnect (task cancellation).
            # Shielded so the accounting still completes when the request task is being cancelled.
            with anyio.CancelScope(shield=True):
                await _aclose(resp)
                note = upstream_error
                if note is None and not completed:
                    note = "client disconnected before the stream finished"
                await _finish_stream(channel, ctx, usage, chars, ttfb, upstream_error is None, note)

    return StreamingResponse(
        body_iter(),
        status_code=resp.status_code,
        media_type=_stream_media_type(ctx),
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            **_passthrough(resp),
            **_serving_headers(channel),
        },
    )


def _stream_response(resp: httpx.Response, channel: routing.ChannelView, ctx: Ctx, drop_usage_chunk: bool) -> StreamingResponse:
    async def body_iter() -> AsyncIterator[bytes]:
        ttfb: Optional[int] = None
        chars = 0
        usage: Optional[tuple[int, int]] = None
        upstream_error: Optional[str] = None
        completed = False
        skip_blank = False
        try:
            async for line in resp.aiter_lines():
                if ttfb is None:
                    ttfb = ctx.elapsed_ms()
                if line.startswith("data:"):
                    payload = line[5:].strip()
                    if payload and payload != "[DONE]":
                        obj = _loads(payload)
                        if isinstance(obj, dict):
                            found = extract_usage(obj)
                            if found is not None:
                                usage = found
                            chars += delta_chars(obj)
                            if drop_usage_chunk and found is not None and not obj.get("choices"):
                                skip_blank = True
                                continue
                elif line == "" and skip_blank:
                    skip_blank = False
                    continue
                yield (line + "\n").encode("utf-8")
            completed = True
        except httpx.HTTPError as exc:
            upstream_error = f"stream interrupted: {type(exc).__name__}: {exc}"
            event = {"error": {"message": "Upstream stream interrupted.", "type": "upstream_error", "code": "stream_interrupted"}}
            yield f"data: {json.dumps(event)}\n\n".encode("utf-8")
        finally:
            # Runs on normal end, upstream failure and client disconnect (task cancellation).
            # Shielded so the accounting still completes when the request task is being cancelled.
            with anyio.CancelScope(shield=True):
                await _aclose(resp)
                note = upstream_error
                if note is None and not completed:
                    note = "client disconnected before the stream finished"
                await _finish_stream(channel, ctx, usage, chars, ttfb, upstream_error is None, note)

    return StreamingResponse(
        body_iter(),
        status_code=resp.status_code,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            **_passthrough(resp),
            **_serving_headers(channel),
        },
    )


async def _finish_stream(
    channel: routing.ChannelView,
    ctx: Ctx,
    usage: Optional[tuple[int, int]],
    chars: int,
    ttfb: Optional[int],
    ok: bool,
    note: Optional[str],
) -> None:
    estimated = usage is None
    if usage is None:
        usage = (estimate_tokens(ctx.prompt_chars), estimate_tokens(chars))
    await _asafe(accounting.channel_result, channel.id, ok, not ok, note)
    await _asafe(
        accounting.record_request,
        accounting.RequestRecord(
            token_id=ctx.caller.token_id,
            token_name=ctx.caller.token_name,
            user_id=ctx.caller.user_id,
            channel_id=channel.id,
            channel_name=channel.name,
            endpoint=ctx.endpoint,
            model=ctx.model,
            upstream_model=channel.upstream_model,
            stream=True,
            status_code=200 if ok else 502,
            success=ok,
            prompt_tokens=usage[0],
            completion_tokens=usage[1],
            estimated=estimated,
            latency_ms=ctx.elapsed_ms(),
            ttfb_ms=ttfb,
            attempts=ctx.attempts,
            error=note,
            client_ip=ctx.caller.client_ip,
            pricing_model=channel.price_model or ctx.model,
            free=ctx.plan_free,
        ),
    )
