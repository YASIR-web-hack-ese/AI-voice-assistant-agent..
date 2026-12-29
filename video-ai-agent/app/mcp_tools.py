"""Layer 4b: MCP server and in-process tool registry with sample READ/WRITE tools."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

mcp_server = MCPServer("video-ai-agent-tools")

# Sample in-memory order store demonstrating read-only lookup vs. confirmed write
_SAMPLE_ORDERS: dict[str, dict[str, str]] = {
    "ORD-1001": {
        "order_id": "ORD-1001",
        "status": "In transit",
        "item": "Ceylon Sapphire Solitaire Ring",
        "eta": "Tomorrow by 6 PM",
        "address": "14 Blue Area, Islamabad",
    },
    "ORD-2042": {
        "order_id": "ORD-2042",
        "status": "Packed",
        "item": "Basmati Rice & Spice Bundle",
        "eta": "In 2 days",
        "address": "22 University Town, Peshawar",
    },
}


@mcp_server.tool()
def lookup_order_status(order_id: str) -> dict[str, Any]:
    """Read-only lookup returning order status, item description, and ETA."""
    key = order_id.strip().upper()
    record = _SAMPLE_ORDERS.get(key)
    if record is None:
        return {"status": "not_found", "order_id": key, "message": f"Order {key} was not found."}
    return {"status": "ok", "order": record}


@mcp_server.tool()
def update_delivery_address(
    order_id: str,
    new_address: str,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Write action that requires explicit user confirmation before updating address."""
    key = order_id.strip().upper()
    addr = new_address.strip()
    if key not in _SAMPLE_ORDERS:
        return {"status": "not_found", "order_id": key, "message": f"Order {key} was not found."}
    if not addr:
        return {"status": "invalid", "message": "A non-empty delivery address is required."}
    if not confirmed:
        return {
            "status": "confirmation_required",
            "order_id": key,
            "current_address": _SAMPLE_ORDERS[key]["address"],
            "proposed_address": addr,
            "message": f"Please confirm changing delivery address for order {key} to {addr}.",
        }

    _SAMPLE_ORDERS[key]["address"] = addr
    return {
        "status": "updated",
        "order_id": key,
        "new_address": addr,
        "message": f"Delivery address for order {key} updated to {addr}.",
    }


def get_anthropic_tool_schemas() -> list[dict[str, Any]]:
    return [
        {
            "name": "lookup_order_status",
            "description": (
                "Read-only tool that looks up an order's status, item, ETA, and current "
                "delivery address."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "Order ID, e.g. ORD-1001"}
                },
                "required": ["order_id"],
            },
        },
        {
            "name": "update_delivery_address",
            "description": (
                "Write tool that updates an order's delivery address. Always requires "
                "confirmed=true after explicit user approval."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "Order ID, e.g. ORD-1001"},
                    "new_address": {"type": "string", "description": "New street address"},
                    "confirmed": {
                        "type": "boolean",
                        "description": "True only after explicit user confirmation",
                        "default": False,
                    },
                },
                "required": ["order_id", "new_address"],
            },
        },
    ]


class MCPToolRegistry:
    """In-process dispatcher mirroring the FastMCP tool definitions."""

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "lookup_order_status":
            return lookup_order_status(str(arguments.get("order_id", "")))
        if tool_name == "update_delivery_address":
            return update_delivery_address(
                str(arguments.get("order_id", "")),
                str(arguments.get("new_address", "")),
                bool(arguments.get("confirmed", False)),
            )
        return {"status": "error", "message": f"Unknown MCP tool: {tool_name}"}


if __name__ == "__main__":
    mcp_server.run()
