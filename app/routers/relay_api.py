"""Multi-protocol API surface: OpenAI, Anthropic Messages, Gemini and Ollama compatibility routes.

The canonical internal protocol is OpenAI chat/completions; inbound compatibility
requests are translated by relay.py and upstream channel protocols are handled by
upstream.py.
"""

from __future__ import annotations

import anyio
from typing import Optional
from urllib.parse import unquote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..models import ApiToken
from ..services import compat, routing, websearch
from ..services.relay import Caller, RelayError, authenticate_async, read_json_body, relay

router = APIRouter()


class SearchBody(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    max_results: int = Field(8, ge=1, le=20)


async def _authenticate(request: Request, dialect: str) -> tuple[Optional[tuple[Caller, ApiToken]], Optional[Response]]:
    try:
        caller, token = await authenticate_async(request)
    except RelayError as err:
        return None, err.response(dialect)
    return (caller, token), None


async def _json_object(request: Request, dialect: str) -> tuple[Optional[dict], Optional[Response]]:
    try:
        body = await read_json_body(request)
    except RelayError as err:
        return None, err.response(dialect)
    if not isinstance(body, dict):
        return None, RelayError(
            400, "Request body must be a JSON object.", "invalid_json", "invalid_request_error"
        ).response(dialect)
    return body, None


# ---------------------------------------------------------------- OpenAI-compatible


@router.get("/v1/models")
async def list_models(request: Request) -> dict:
    _, token = await authenticate_async(request)
    names = await anyio.to_thread.run_sync(routing.list_models, token)
    return {
        "object": "list",
        "data": [{"id": m, "object": "model", "created": 0, "owned_by": "gateway"} for m in names],
    }


@router.post("/v1/chat/completions")
async def chat_completions(request: Request) -> Response:
    caller, token = await authenticate_async(request)
    return await relay(request, "chat/completions", caller, token)


@router.post("/v1/completions")
async def completions(request: Request) -> Response:
    caller, token = await authenticate_async(request)
    return await relay(request, "completions", caller, token)


@router.post("/v1/embeddings")
async def embeddings(request: Request) -> Response:
    caller, token = await authenticate_async(request)
    return await relay(request, "embeddings", caller, token)


@router.post("/v1/search")
async def web_search(request: Request, payload: SearchBody) -> dict:
    await authenticate_async(request)
    try:
        results = await websearch.search(request.app.state.http, payload.query, payload.max_results)
    except Exception:
        raise RelayError(502, "Web search is unavailable right now.", "search_unavailable", "server_error")
    return {"object": "search", "query": payload.query, "results": results}


# ---------------------------------------------------------------- Anthropic Messages


@router.post("/v1/messages")
async def anthropic_messages(request: Request) -> Response:
    auth, error = await _authenticate(request, "anthropic")
    if error is not None:
        return error
    caller, token = auth  # type: ignore[misc]
    return await relay(request, "chat/completions", caller, token, dialect="anthropic")


@router.post("/v1/messages/count_tokens")
async def anthropic_count_tokens(request: Request) -> Response:
    auth, error = await _authenticate(request, "anthropic")
    if error is not None:
        return error
    _, token = auth  # type: ignore[misc]
    body, error = await _json_object(request, "anthropic")
    if error is not None:
        return error
    model = body.get("model")  # type: ignore[union-attr]
    if not isinstance(model, str) or not model.strip():
        return RelayError(
            400, "The 'model' field is required.", "missing_model", "invalid_request_error"
        ).response("anthropic")
    model = model.strip()
    if not routing.token_allows(token.allowed_models, model):  # type: ignore[union-attr]
        return RelayError(
            403, f"This API key may not use the model '{model}'.", "model_not_allowed", "permission_error"
        ).response("anthropic")
    canonical = compat.anthropic_to_openai_request(body, model)  # type: ignore[arg-type]
    return JSONResponse({"input_tokens": max(1, compat.estimate_prompt_tokens(canonical))})


# ---------------------------------------------------------------- Google Gemini


def _gemini_model(model: str) -> str:
    name = unquote(model or "").strip()
    if name.startswith("models/"):
        name = name[len("models/") :]
    return name


async def _gemini_relay(request: Request, model: str, stream: bool) -> Response:
    auth, error = await _authenticate(request, "gemini")
    if error is not None:
        return error
    caller, token = auth  # type: ignore[misc]
    opts: dict = {"model": _gemini_model(model), "stream": stream}
    if stream:
        opts["gemini_stream_mode"] = "sse" if request.query_params.get("alt") == "sse" else "array"
    return await relay(request, "chat/completions", caller, token, dialect="gemini", opts=opts)


@router.get("/v1beta/models")
async def gemini_list_models(request: Request) -> Response:
    auth, error = await _authenticate(request, "gemini")
    if error is not None:
        return error
    _, token = auth  # type: ignore[misc]
    names = await anyio.to_thread.run_sync(routing.list_models, token)
    return JSONResponse(
        {
            "models": [
                {
                    "name": f"models/{name}",
                    "displayName": name,
                    "supportedGenerationMethods": [
                        "generateContent",
                        "streamGenerateContent",
                        "countTokens",
                        "embedContent",
                        "batchEmbedContents",
                    ],
                }
                for name in names
            ]
        }
    )


@router.post("/v1beta/models/{model}:generateContent")
async def gemini_generate_content(request: Request, model: str) -> Response:
    return await _gemini_relay(request, model, stream=False)


@router.post("/v1beta/models/{model}:streamGenerateContent")
async def gemini_stream_generate_content(request: Request, model: str) -> Response:
    return await _gemini_relay(request, model, stream=True)


@router.post("/v1beta/models/{model}:countTokens")
async def gemini_count_tokens(request: Request, model: str) -> Response:
    auth, error = await _authenticate(request, "gemini")
    if error is not None:
        return error
    _, token = auth  # type: ignore[misc]
    body, error = await _json_object(request, "gemini")
    if error is not None:
        return error
    model_name = _gemini_model(model)
    if not model_name:
        return RelayError(
            400, "A model name is required in the path.", "missing_model", "invalid_request_error"
        ).response("gemini")
    if not routing.token_allows(token.allowed_models, model_name):  # type: ignore[union-attr]
        return RelayError(
            403, f"This API key may not use the model '{model_name}'.", "model_not_allowed", "permission_error"
        ).response("gemini")
    canonical = compat.gemini_to_openai_request(body, model_name, False)  # type: ignore[arg-type]
    return JSONResponse({"totalTokens": max(1, compat.estimate_prompt_tokens(canonical))})


@router.post("/v1beta/models/{model}:embedContent")
async def gemini_embed_content(request: Request, model: str) -> Response:
    auth, error = await _authenticate(request, "gemini")
    if error is not None:
        return error
    caller, token = auth  # type: ignore[misc]
    opts = {"model": _gemini_model(model), "embed": "single"}
    return await relay(request, "embeddings", caller, token, dialect="gemini", opts=opts)


@router.post("/v1beta/models/{model}:batchEmbedContents")
async def gemini_batch_embed_contents(request: Request, model: str) -> Response:
    auth, error = await _authenticate(request, "gemini")
    if error is not None:
        return error
    caller, token = auth  # type: ignore[misc]
    opts = {"model": _gemini_model(model), "embed": "batch"}
    return await relay(request, "embeddings", caller, token, dialect="gemini", opts=opts)


# ---------------------------------------------------------------- OpenAI Responses API


@router.post("/v1/responses")
async def openai_responses(request: Request) -> Response:
    auth, error = await _authenticate(request, "responses")
    if error is not None:
        return error
    caller, token = auth  # type: ignore[misc]
    return await relay(request, "chat/completions", caller, token, dialect="responses")


# ---------------------------------------------------------------- Ollama API


@router.get("/api/tags")
async def ollama_tags(request: Request) -> Response:
    auth, error = await _authenticate(request, "ollama")
    if error is not None:
        return error
    _, token = auth  # type: ignore[misc]
    names = await anyio.to_thread.run_sync(routing.list_models, token)
    return JSONResponse(
        {
            "models": [
                {
                    "name": name,
                    "model": name,
                    "modified_at": "1970-01-01T00:00:00Z",
                    "size": 0,
                    "digest": "",
                    "details": {"family": "gateway", "format": "gguf"},
                }
                for name in names
            ]
        }
    )


@router.post("/api/chat")
async def ollama_chat(request: Request) -> Response:
    auth, error = await _authenticate(request, "ollama")
    if error is not None:
        return error
    caller, token = auth  # type: ignore[misc]
    return await relay(
        request, "chat/completions", caller, token, dialect="ollama", opts={"ollama_endpoint": "chat"}
    )


@router.post("/api/generate")
async def ollama_generate(request: Request) -> Response:
    auth, error = await _authenticate(request, "ollama")
    if error is not None:
        return error
    caller, token = auth  # type: ignore[misc]
    return await relay(
        request, "chat/completions", caller, token, dialect="ollama", opts={"ollama_endpoint": "generate"}
    )


@router.post("/api/embeddings")
async def ollama_embeddings(request: Request) -> Response:
    auth, error = await _authenticate(request, "ollama")
    if error is not None:
        return error
    caller, token = auth  # type: ignore[misc]
    return await relay(
        request,
        "embeddings",
        caller,
        token,
        dialect="ollama",
        opts={"ollama_endpoint": "embeddings", "embed": "embeddings"},
    )


@router.post("/api/embed")
async def ollama_embed(request: Request) -> Response:
    auth, error = await _authenticate(request, "ollama")
    if error is not None:
        return error
    caller, token = auth  # type: ignore[misc]
    return await relay(
        request,
        "embeddings",
        caller,
        token,
        dialect="ollama",
        opts={"ollama_endpoint": "embed", "embed": "embed"},
    )
