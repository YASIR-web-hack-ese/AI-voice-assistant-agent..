from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import jwt
import pytest

from app import main as gateway
from app.config import Settings, get_settings
from app.reasoner import Reasoner, sanitize_spoken_summary


class FakeStateStore:
    def __init__(self, *, healthy: bool = True, lock_busy: bool = False) -> None:
        self.healthy = healthy
        self.lock_busy = lock_busy
        self.context: dict[str, list[dict[str, Any]]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.released: list[str] = []

    async def ping(self) -> bool:
        return self.healthy

    async def append_turn(self, session_id: str, role: str, content: str) -> None:
        turns = self.context.setdefault(session_id, [])
        turns.append({"role": role, "content": content})
        self.context[session_id] = turns[-10:]

    async def get_context(self, session_id: str) -> list[dict[str, Any]]:
        return list(self.context.get(session_id, []))

    async def acquire_lock(self, session_id: str, ttl: int | None = None) -> str | None:
        return None if self.lock_busy else "lock-tok-1"

    async def release_lock(self, session_id: str, token: str) -> None:
        self.released.append(f"{session_id}:{token}")

    async def set_job_status(self, session_id: str, status_payload: dict[str, Any]) -> None:
        self.jobs[session_id] = status_payload


class FakeDatabase:
    def __init__(self, *, healthy: bool = True) -> None:
        self.healthy = healthy
        self.turns: list[tuple[str, str, str]] = []
        self.audits: list[dict[str, Any]] = []

    async def ping(self) -> bool:
        return self.healthy

    async def record_turn(self, session_id: str, role: str, content: str) -> None:
        self.turns.append((session_id, role, content))

    async def record_tool_audit(self, **kwargs: Any) -> dict[str, Any]:
        self.audits.append(kwargs)
        return kwargs


class _FakeMessages:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self._responses.pop(0)


class _FakeAnthropic:
    def __init__(self, responses: list[Any]) -> None:
        self.messages = _FakeMessages(responses)


def _test_settings() -> Settings:
    return Settings(
        anthropic_api_key="test-anthropic-key",
        anthropic_model="claude-sonnet-5-6",
        gateway_secret="unit-test-secret",
        session_token_ttl_seconds=600,
    )


def _override_deps(state: FakeStateStore, db: FakeDatabase, reasoner: Reasoner) -> None:
    gateway.app.dependency_overrides[get_settings] = _test_settings
    gateway.app.dependency_overrides[gateway.get_state_store] = lambda: state
    gateway.app.dependency_overrides[gateway.get_database] = lambda: db
    gateway.app.dependency_overrides[gateway.get_reasoner] = lambda: reasoner


@pytest.fixture(autouse=True)
def clear_overrides() -> Any:
    yield
    gateway.app.dependency_overrides.clear()


async def test_health_ok_and_degraded() -> None:
    reasoner = Reasoner(api_key="k", client=_FakeAnthropic([]))  # type: ignore[arg-type]
    _override_deps(FakeStateStore(healthy=True), FakeDatabase(healthy=True), reasoner)
    transport = httpx.ASGITransport(app=gateway.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        ok_resp = await client.get("/health")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "ok"
    assert ok_resp.json()["checks"]["model"] == "claude-sonnet-5-6"

    _override_deps(FakeStateStore(healthy=False), FakeDatabase(healthy=True), reasoner)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        deg_resp = await client.get("/health")
    assert deg_resp.status_code == 200
    assert deg_resp.json()["status"] == "degraded"
    assert deg_resp.json()["checks"]["redis"] == "unreachable"


async def test_auth_session_mints_short_lived_jwt_without_api_keys() -> None:
    reasoner = Reasoner(api_key="k", client=_FakeAnthropic([]))  # type: ignore[arg-type]
    _override_deps(FakeStateStore(), FakeDatabase(), reasoner)
    transport = httpx.ASGITransport(app=gateway.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post("/auth/session", json={"user_id": "yasir", "provider": "livekit"})
    assert r.status_code == 200
    body = r.json()
    assert body["provider"] == "livekit"
    assert "test-anthropic-key" not in str(body)
    claims = jwt.decode(body["session_token"], "unit-test-secret", algorithms=["HS256"])
    assert claims["sub"] == "yasir"
    assert claims["sid"] == body["session_id"]


async def test_webhook_read_tool_flow_updates_redis_and_postgres() -> None:
    claude = _FakeAnthropic(
        [
            SimpleNamespace(
                content=[
                    SimpleNamespace(
                        type="tool_use",
                        id="tu_1",
                        name="lookup_order_status",
                        input={"order_id": "ORD-1001"},
                    )
                ]
            ),
            SimpleNamespace(
                content=[
                    SimpleNamespace(
                        type="text",
                        text="**Your order ORD-1001** is in transit and arrives tomorrow by 6 PM.",
                    )
                ]
            ),
        ]
    )
    state = FakeStateStore()
    db = FakeDatabase()
    reasoner = Reasoner(api_key="k", model="claude-sonnet-5-6", client=claude)  # type: ignore[arg-type]
    _override_deps(state, db, reasoner)

    transport = httpx.ASGITransport(app=gateway.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/webhook/tool-call",
            json={
                "session_id": "sess-1",
                "user_task": "Where is order ORD-1001?",
                "tool_name": "lookup_order_status",
                "arguments": {"order_id": "ORD-1001"},
            },
        )
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "completed"
    assert data["tools_called"] == ["lookup_order_status"]
    assert "*" not in data["spoken_summary"]
    assert "ORD-1001" in data["spoken_summary"]
    assert len(state.context["sess-1"]) == 2
    assert state.released == ["sess-1:lock-tok-1"]
    assert len(db.audits) == 1
    assert db.audits[0]["status"] == "completed"
    assert claude.messages.calls[0]["model"] == "claude-sonnet-5-6"


async def test_webhook_write_requires_confirmation_then_executes() -> None:
    def _write_claude(confirmed: bool) -> _FakeAnthropic:
        return _FakeAnthropic(
            [
                SimpleNamespace(
                    content=[
                        SimpleNamespace(
                            type="tool_use",
                            id="tu_w1",
                            name="update_delivery_address",
                            input={
                                "order_id": "ORD-2042",
                                "new_address": "99 Margalla Road",
                                "confirmed": confirmed,
                            },
                        )
                    ]
                ),
                SimpleNamespace(
                    content=[
                        SimpleNamespace(
                            type="text",
                            text=(
                                "Your address has been updated to 99 Margalla Road."
                                if confirmed
                                else "Please confirm changing the address for ORD-2042 to 99 Margalla Road."
                            ),
                        )
                    ]
                ),
            ]
        )

    state = FakeStateStore()
    db = FakeDatabase()
    transport = httpx.ASGITransport(app=gateway.app)

    _override_deps(state, db, Reasoner(api_key="k", client=_write_claude(False)))  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r1 = await client.post(
            "/webhook/tool-call",
            json={
                "session_id": "sess-2",
                "user_task": "Move ORD-2042 to 99 Margalla Road",
                "tool_name": "update_delivery_address",
                "arguments": {"order_id": "ORD-2042", "new_address": "99 Margalla Road"},
                "confirmed": False,
            },
        )
    assert r1.status_code == 200
    assert r1.json()["requires_confirmation"] is True
    assert r1.json()["status"] == "confirmation_required"

    _override_deps(state, db, Reasoner(api_key="k", client=_write_claude(True)))  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r2 = await client.post(
            "/webhook/tool-call",
            json={
                "session_id": "sess-2",
                "user_task": "Confirmed, move ORD-2042 to 99 Margalla Road",
                "tool_name": "update_delivery_address",
                "arguments": {"order_id": "ORD-2042", "new_address": "99 Margalla Road"},
                "confirmed": True,
            },
        )
    assert r2.status_code == 200
    assert r2.json()["requires_confirmation"] is False
    assert r2.json()["status"] == "completed"


async def test_webhook_returns_409_when_session_locked() -> None:
    reasoner = Reasoner(api_key="k", client=_FakeAnthropic([]))  # type: ignore[arg-type]
    _override_deps(FakeStateStore(lock_busy=True), FakeDatabase(), reasoner)
    transport = httpx.ASGITransport(app=gateway.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/webhook/tool-call",
            json={"session_id": "busy", "user_task": "Check ORD-1001"},
        )
    assert r.status_code == 409


def test_sanitize_spoken_summary_strips_markdown() -> None:
    raw = "## Result\n- **Order** `ORD-1001` is *ready*!\n```json\n{}\n```"
    clean = sanitize_spoken_summary(raw)
    assert "*" not in clean and "`" not in clean and "#" not in clean
    assert "Order ORD-1001 is ready!" in clean
