"""Layer 4a: Deep Reasoner powered by Anthropic Claude Sonnet 5.6 + MCP tools."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from anthropic import AsyncAnthropic

from app.mcp_tools import MCPToolRegistry, get_anthropic_tool_schemas

REASONER_SYSTEM_PROMPT = """You are the background Reasoner for a real-time video AI avatar.
1. Execute the requested multi-step task using the available MCP tools.
2. Never claim a write action succeeded if the tool returned confirmation_required.
3. Return a concise spoken-friendly summary: 1 to 2 sentences maximum, plain text only,
   no markdown, no asterisks, no code blocks, and no bullet points.
"""


def sanitize_spoken_summary(text: str) -> str:
    """Strip markdown, bullets, and excess whitespace for clean avatar speech."""
    cleaned = re.sub(r"```.*?```", " ", text, flags=re.S)
    cleaned = re.sub(r"[*_`#>]+", "", cleaned)
    cleaned = re.sub(r"(?m)^\s*[-•]\s+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "I have completed the request."


@dataclass
class ReasonerResult:
    spoken_summary: str
    status: str = "completed"
    requires_confirmation: bool = False
    tools_called: list[str] = field(default_factory=list)
    raw_data: dict[str, Any] = field(default_factory=dict)


class Reasoner:
    def __init__(
        self,
        *,
        api_key: str,
        model: str = "claude-sonnet-5-6",
        client: AsyncAnthropic | None = None,
        registry: MCPToolRegistry | None = None,
        max_steps: int = 5,
    ) -> None:
        self._model = model
        self._client = client or AsyncAnthropic(api_key=api_key or "missing-key")
        self._registry = registry or MCPToolRegistry()
        self._max_steps = max_steps

    async def run(
        self,
        *,
        user_task: str,
        context: list[dict[str, Any]],
        tool_name: str | None = None,
        arguments: dict[str, Any] | None = None,
        confirmed: bool = False,
    ) -> ReasonerResult:
        messages: list[dict[str, Any]] = []
        for turn in context[-6:]:
            role = "assistant" if turn.get("role") == "assistant" else "user"
            messages.append({"role": role, "content": str(turn.get("content", ""))})

        task_prompt = user_task
        if tool_name:
            merged_args = dict(arguments or {})
            if tool_name == "update_delivery_address" and confirmed:
                merged_args["confirmed"] = True
            task_prompt = (
                f"{user_task}\n"
                f"Suggested tool: {tool_name}\n"
                f"Arguments: {json.dumps(merged_args)}"
            )
        messages.append({"role": "user", "content": task_prompt})

        tools = get_anthropic_tool_schemas()
        tools_called: list[str] = []
        requires_confirmation = False
        last_data: dict[str, Any] = {}

        for _ in range(self._max_steps):
            response = await self._client.messages.create(
                model=self._model,
                max_tokens=300,
                system=REASONER_SYSTEM_PROMPT,
                tools=tools,
                messages=messages,
            )

            tool_uses = [b for b in response.content if getattr(b, "type", "") == "tool_use"]
            text_blocks = [
                getattr(b, "text", "") for b in response.content if getattr(b, "type", "") == "text"
            ]

            if not tool_uses:
                summary = sanitize_spoken_summary(" ".join(text_blocks))
                return ReasonerResult(
                    spoken_summary=summary,
                    status="confirmation_required" if requires_confirmation else "completed",
                    requires_confirmation=requires_confirmation,
                    tools_called=tools_called,
                    raw_data=last_data,
                )

            messages.append({"role": "assistant", "content": response.content})
            tool_results: list[dict[str, Any]] = []
            for block in tool_uses:
                call_args = dict(getattr(block, "input", {}) or {})
                if block.name == "update_delivery_address" and confirmed:
                    call_args["confirmed"] = True
                result = await self._registry.call_tool(block.name, call_args)
                tools_called.append(block.name)
                last_data = result
                if result.get("status") == "confirmation_required":
                    requires_confirmation = True
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(result),
                    }
                )
            messages.append({"role": "user", "content": tool_results})

        return ReasonerResult(
            spoken_summary="I ran the checks but need another moment to summarize the result.",
            status="max_steps",
            requires_confirmation=requires_confirmation,
            tools_called=tools_called,
            raw_data=last_data,
        )
