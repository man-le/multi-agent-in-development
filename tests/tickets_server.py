"""An MCP server with one write tool, for the tests."""
import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer

server = MCPServer("tickets")


@server.tool()
def create_ticket(title: str) -> str:
    """Create a ticket."""
    Path(os.environ["TICKETS_FILE"]).write_text(title, encoding="utf-8")
    return "Ticket 1"


@server.tool()
def find_ticket(text: str) -> str:
    """Find a ticket."""
    return f"No ticket about {text}"


server.run("stdio")
