"""Layer 2: FastAPI Gateway synchronizing Talker, Reasoner, Redis, and PostgreSQL."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import Settings, configure_json_logging, get_settings
from app.db import Database
from app.reasoner import Reasoner
from app.state import StateStore

logger = logging.getLogger("video_ai_agent.gateway")
FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"


class SessionRequest(BaseModel):
    user_id: str = Field(default="guest", min_length=1, max_length=120)
    provider: Literal["nuplex", "livekit"] | None = None


class SessionResponse(BaseModel):
    session_id: str
    provider: Literal["nuplex", "livekit"]
    session_token: str
    expires_in: int
    endpoint_url: str


class ToolCallWebhookRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=120)
    user_task: str = Field(min_length=1, max_length=2000)
    tool_name: str | None = Field(default=None, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    confirmed: bool = False


class ToolCallWebhookResponse(BaseModel):
    session_id: str
    status: str
    spoken_summary: str
    requires_confirmation: bool = False
    tools_called: list[str] = Field(default_factory=list)
    latency_ms: float


class HealthResponse(BaseModel):
    status: str
    checks: dict[str, Any]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_json_logging(settings.log_level)

    state_store = StateStore(
        settings.redis_url,
        context_ttl_seconds=settings.session_context_ttl_seconds,
        max_turns=settings.session_context_max_turns,
        lock_ttl_seconds=settings.session_lock_ttl_seconds,
    )
    db = Database(settings.database_url)
    reasoner = Reasoner(
        api_key=settings.anthropic_api_key,
        model=settings.anthropic_model,
    )

    app.state.state_store = state_store
    app.state.db = db
    app.state.reasoner = reasoner

    if await db.ping():
        await db.init_models()

    yield

    await state_store.close()
    await db.close()


app = FastAPI(
    title="Dual-LLM Video AI Agent Gateway",
    description="Talker-Reasoner FastAPI gateway with Claude Sonnet 5.6 + MCP + Redis + PostgreSQL.",
    version="1.0.0",
    lifespan=lifespan,
)

settings_boot = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings_boot.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_logging_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    started = time.perf_counter()
    response = await call_next(request)
    latency_ms = round((time.perf_counter() - started) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "%s %s -> %s",
        request.method,
        request.url.path,
        response.status_code,
        extra={"request_id": request_id, "latency_ms": latency_ms},
    )
    return response


def get_state_store(request: Request) -> StateStore:
    return request.app.state.state_store


def get_database(request: Request) -> Database:
    return request.app.state.db


def get_reasoner(request: Request) -> Reasoner:
    return request.app.state.reasoner


def verify_webhook_secret(
    x_webhook_secret: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    if not settings.webhook_secret:
        return
    if x_webhook_secret != settings.webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook secret.",
        )


@app.post("/auth/session", response_model=SessionResponse)
def create_session(
    payload: SessionRequest,
    settings: Settings = Depends(get_settings),
) -> SessionResponse:
    provider = payload.provider or settings.talker_provider
    session_id = str(uuid.uuid4())
    now = int(time.time())
    exp = now + settings.session_token_ttl_seconds
    token = jwt.encode(
        {
            "sub": payload.user_id,
            "sid": session_id,
            "provider": provider,
            "iat": now,
            "exp": exp,
        },
        settings.gateway_secret,
        algorithm="HS256",
    )
    endpoint_url = (
        settings.nuplex_api_url if provider == "nuplex" else settings.livekit_url
    )
    return SessionResponse(
        session_id=session_id,
        provider=provider,
        session_token=token,
        expires_in=settings.session_token_ttl_seconds,
        endpoint_url=endpoint_url,
    )


@app.post(
    "/webhook/tool-call",
    response_model=ToolCallWebhookResponse,
    dependencies=[Depends(verify_webhook_secret)],
)
async def webhook_tool_call(
    payload: ToolCallWebhookRequest,
    settings: Settings = Depends(get_settings),
    state_store: StateStore = Depends(get_state_store),
    db: Database = Depends(get_database),
    reasoner: Reasoner = Depends(get_reasoner),
) -> ToolCallWebhookResponse:
    started = time.perf_counter()
    lock_token = await state_store.acquire_lock(payload.session_id)
    if lock_token is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another reasoning job is already active for this session.",
        )

    tool_label = payload.tool_name or "reasoner_auto"
    await state_store.set_job_status(
        payload.session_id,
        {"status": "running", "tool_name": tool_label},
    )

    try:
        context = await state_store.get_context(payload.session_id)
        await state_store.append_turn(payload.session_id, "user", payload.user_task)

        result = await asyncio.wait_for(
            reasoner.run(
                user_task=payload.user_task,
                context=context,
                tool_name=payload.tool_name,
                arguments=payload.arguments,
                confirmed=payload.confirmed,
            ),
            timeout=settings.reasoner_timeout_seconds,
        )

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        await state_store.append_turn(
            payload.session_id, "assistant", result.spoken_summary
        )
        await state_store.set_job_status(
            payload.session_id,
            {"status": result.status, "tool_name": tool_label, "latency_ms": latency_ms},
        )
        await db.record_turn(payload.session_id, "user", payload.user_task)
        await db.record_turn(payload.session_id, "assistant", result.spoken_summary)
        await db.record_tool_audit(
            session_id=payload.session_id,
            tool_name=",".join(result.tools_called) or tool_label,
            status=result.status,
            latency_ms=latency_ms,
            summary=result.spoken_summary,
        )

        logger.info(
            "Reasoner tool call completed",
            extra={
                "session_id": payload.session_id,
                "tool_name": tool_label,
                "status": result.status,
                "latency_ms": latency_ms,
            },
        )
        return ToolCallWebhookResponse(
            session_id=payload.session_id,
            status=result.status,
            spoken_summary=result.spoken_summary,
            requires_confirmation=result.requires_confirmation,
            tools_called=result.tools_called,
            latency_ms=latency_ms,
        )
    except TimeoutError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        await db.record_tool_audit(
            session_id=payload.session_id,
            tool_name=tool_label,
            status="timeout",
            latency_ms=latency_ms,
            summary="Reasoner timed out.",
        )
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Reasoner timed out while executing the background task.",
        ) from exc
    finally:
        await state_store.release_lock(payload.session_id, lock_token)


@app.get("/health", response_model=HealthResponse)
async def health(
    settings: Settings = Depends(get_settings),
    state_store: StateStore = Depends(get_state_store),
    db: Database = Depends(get_database),
) -> HealthResponse:
    redis_ok = await state_store.ping()
    postgres_ok = await db.ping()
    anthropic_configured = bool(settings.anthropic_api_key.strip())
    all_ok = redis_ok and postgres_ok and anthropic_configured
    return HealthResponse(
        status="ok" if all_ok else "degraded",
        checks={
            "redis": "ok" if redis_ok else "unreachable",
            "postgres": "ok" if postgres_ok else "unreachable",
            "anthropic": "configured" if anthropic_configured else "missing_api_key",
            "model": settings.anthropic_model,
        },
    )


if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
