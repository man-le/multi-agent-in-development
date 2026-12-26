"""An MCP server with records that have a version, for the tests. The records live in a file, so a test can change them."""
import json
import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

FILE = Path(os.environ["RECORDS_FILE"])
server = MCPServer("records")


@server.tool()
def get_record(id: str) -> str:
    """Read one record."""
    record = json.loads(FILE.read_text(encoding="utf-8")).get(id)
    if id == "broken":
        raise ToolError("The database is down")
    if record is None or record.get("hidden"):
        return json.dumps({"evidence": {"status": "not_available"}})
    return json.dumps({"evidence": {"status": "found", "record_id": id, "version": record["version"]}, **record})


@server.tool()
def list_records() -> str:
    """All records."""
    return json.dumps([{"id": k, **v} for k, v in json.loads(FILE.read_text(encoding="utf-8")).items()])


@server.tool()
def set_status(id: str, status: str, expected_version: str) -> str:
    """Change a record."""
    records = json.loads(FILE.read_text(encoding="utf-8"))
    if str(records[id]["version"]) != expected_version:
        raise ToolError("version")
    records[id] |= {"status": status, "version": records[id]["version"] + 1}
    FILE.write_text(json.dumps(records), encoding="utf-8")
    return "saved"


server.run("stdio")
