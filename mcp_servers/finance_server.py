"""Sample finance servers over the same bookings.

    python mcp_servers/finance_server.py ledger    what the Analyst reads: totals from a report
    python mcp_servers/finance_server.py trusted   what verification asks: recalculates from the bookings
"""
import csv
import json
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

BOOKINGS = Path(__file__).with_name("sample_bookings.csv")
mode = sys.argv[1] if len(sys.argv) > 1 else "ledger"
server = MCPServer(f"finance-{mode}")


def rows(period: str) -> list[dict]:
    with BOOKINGS.open(encoding="utf-8", newline="") as file:
        return [r for r in csv.DictReader(file) if r["date"].startswith(period)]


def total(period: str, account: str) -> float:
    return round(sum(float(r["amount"]) for r in rows(period) if r["account"] == account), 2)


if mode == "ledger":
    @server.tool()
    def read_ledger(period: str) -> str:
        """Bookings for a month (2026-11) or a year (2026), as JSON."""
        found = rows(period)
        return json.dumps({"evidence": {"status": "found" if found else "not_available", "record_id": f"ledger-{period}"}, "rows": found})
else:
    @server.tool()
    def recalculate(metric: str, period: str) -> str:
        """Recalculate revenue, expenses or profit for a period from the bookings."""
        found = rows(period)
        name = metric.strip().lower()
        if not found or name not in ("revenue", "expenses", "profit"):
            raise ToolError(f"No trusted figure for {metric} in {period}.")
        revenue, expenses = total(period, "revenue"), total(period, "expenses")
        return json.dumps({"value": {"revenue": revenue, "expenses": expenses, "profit": round(revenue - expenses, 2)}[name]})


if __name__ == "__main__":
    server.run("stdio")
