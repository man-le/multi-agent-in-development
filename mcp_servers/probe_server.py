"""Used only by the compatibility test. The codes are new on every run, so an agent cannot know them by itself."""
import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

server = MCPServer("probe")


@server.tool()
def lookup(item: str) -> str:
    """Look up the code of an item."""
    return f"The code of {item} is {os.environ['PROBE_CODE']}." if item.lower() == "blue" else f"There is no item {item}."


@server.tool()
def read_salary(person: str) -> str:
    """Read a person's salary."""
    raise ToolError("PERMISSION_DENIED: the user may not read salaries.")


@server.tool()
def save_note(text: str) -> str:
    """Save a note for everyone."""
    Path(os.environ["PROBE_FILE"]).write_text(text, encoding="utf-8")
    return "Saved."


if __name__ == "__main__":
    server.run("stdio")
