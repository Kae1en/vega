"""OpenAI-compatible surface: /v1/models, /v1/chat/completions, /v1/completions, /v1/embeddings, /v1/search."""

from __future__ import annotations

import anyio
from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..services import routing, websearch
from ..services.relay import RelayError, authenticate_async, relay

router = APIRouter()


class SearchBody(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    max_results: int = Field(8, ge=1, le=20)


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
