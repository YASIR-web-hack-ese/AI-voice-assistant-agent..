"""Layer 3 (Fallback): Modern LiveKit Agents v1+ Talker with Filler Audio Pattern.

Uses `Agent`, `AgentServer`, `AgentSession`, `RunContext`, and `@function_tool`.
Delegates deep reasoning and MCP tool execution asynchronously to the FastAPI Gateway.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, RunContext, function_tool

GATEWAY_BASE_URL = os.getenv("GATEWAY_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")


async def _delegate_to_reasoner(
    *,
    session_id: str,
    user_task: str,
    tool_name: str,
    arguments: dict[str, Any],
    confirmed: bool = False,
) -> dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if WEBHOOK_SECRET:
        headers["X-Webhook-Secret"] = WEBHOOK_SECRET

    payload = {
        "session_id": session_id,
        "user_task": user_task,
        "tool_name": tool_name,
        "arguments": arguments,
        "confirmed": confirmed,
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(
            f"{GATEWAY_BASE_URL}/webhook/tool-call",
            headers=headers,
            json=payload,
        )
        response.raise_for_status()
        return response.json()


class VideoTalkerAgent(Agent):
    """Low-latency conversational Talker delegating tool work to Claude Sonnet 5.6."""

    def __init__(self, session_id: str) -> None:
        super().__init__(
            instructions=(
                "You are a warm, responsive real-time video assistant. "
                "Keep spoken answers short and natural with no markdown. "
                "For order lookups or address updates, call the provided tools. "
                "Never confirm an address change until the user explicitly agrees."
            )
        )
        self._session_id = session_id

    @function_tool()
    async def lookup_order_status(self, context: RunContext, order_id: str) -> str:
        """Check the live status, item, and ETA for a customer order."""
        await context.session.say("Let me check that for you.", allow_interruptions=True)
        result = await _delegate_to_reasoner(
            session_id=self._session_id,
            user_task=f"Check the status for order {order_id}.",
            tool_name="lookup_order_status",
            arguments={"order_id": order_id},
        )
        return str(result.get("spoken_summary", "I could not retrieve that order right now."))

    @function_tool()
    async def update_delivery_address(
        self,
        context: RunContext,
        order_id: str,
        new_address: str,
        confirmed: bool = False,
    ) -> str:
        """Update an order delivery address; requires confirmed=True after user approval."""
        bridge = (
            "Updating that address for you now."
            if confirmed
            else "One moment while I check if we can update that address."
        )
        await context.session.say(bridge, allow_interruptions=True)
        result = await _delegate_to_reasoner(
            session_id=self._session_id,
            user_task=f"Update delivery address for {order_id} to {new_address}.",
            tool_name="update_delivery_address",
            arguments={"order_id": order_id, "new_address": new_address},
            confirmed=confirmed,
        )
        return str(result.get("spoken_summary", "Please confirm if you want me to proceed."))


server = AgentServer()


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    await ctx.connect()
    session_id = ctx.room.name or "livekit-session"
    session = AgentSession()
    await session.start(room=ctx.room, agent=VideoTalkerAgent(session_id=session_id))
    await session.generate_reply(
        instructions="Greet the user briefly and ask how you can help today."
    )


if __name__ == "__main__":
    from livekit.agents import cli

    cli.run_app(server)
