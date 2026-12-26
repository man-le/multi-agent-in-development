"""Sample custom MCP server with its own permission check (layer 3).

It trusts only the signed identity from the gateway, never what the agent says about the user.
Copy it as the start of your own server: keep `who()`, replace the data and the tools.

Every answer carries `evidence`: a status (found, not_available, error), the record ID and the version of the record.
The gateway uses it to compare claims with the right record, and to see whether a record changed before a write.
"""
import json
import os

import jwt
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

ORDERS = {
    "1001": {"owner": "alice", "customer": "Lotus Trading", "total": 1250.0, "status": "packed", "version": 3},
    "1002": {"owner": "bob", "customer": "Mekong Foods", "total": 480.5, "status": "open", "version": 1},
}
server = MCPServer("orders")


def who(ctx: Context) -> dict:
    """The signed-in user, or a refusal."""
    token = (ctx.request_context.meta or {}).get("devtemplate/identity")
    try:
        return jwt.decode(token or "", os.environ["DEVTEMPLATE_IDENTITY_KEY"], algorithms=["HS256"],
                          audience=os.environ["DEVTEMPLATE_SERVER_NAME"], issuer="devtemplate",
                          options={"require": ["exp", "sub", "aud"]})
    except (jwt.PyJWTError, KeyError) as err:
        raise ToolError("PERMISSION_DENIED: no valid signed identity.") from err


def find(order_id: str, ctx: Context) -> dict:
    user, order = who(ctx), ORDERS.get(order_id)
    # The same answer for "not yours" and "does not exist", so a refusal reveals nothing.
    if order is None or (order["owner"] != user["sub"] and "orders:all" not in user["permissions"]):
        raise ToolError("PERMISSION_DENIED: no order with that number is available to you.")
    return order


def answer(order_id: str) -> str:
    order = ORDERS[order_id]
    return json.dumps({"evidence": {"status": "found", "record_id": order_id, "version": order["version"]}, "order_id": order_id, **order})


@server.tool()
def get_order(order_id: str, ctx: Context) -> str:
    """Read one order by its number."""
    find(order_id, ctx)
    return answer(order_id)


@server.tool()
def set_status(order_id: str, status: str, expected_version: str, ctx: Context) -> str:
    """Change the status of an order, if it still has the version you read."""
    order = find(order_id, ctx)
    if str(order["version"]) != expected_version:        # the last word, in the same step as the write
        raise ToolError(f"Order {order_id} changed. Nothing was written.")
    order |= {"status": status, "version": order["version"] + 1}
    return answer(order_id)


if __name__ == "__main__":
    server.run("stdio")
