"""A practice model: a web server that speaks the OpenAI and Anthropic model protocols and follows simple rules.

It lets the real agent programs (Codex, Claude Code, Copilot, OpenAI Agents SDK) run without an account.
This shows that the programs, their options, the gateway and the adapters work together.
It says nothing about how well a real model does the work.
"""
from __future__ import annotations

import http.server
import json
import re
import threading
import time
import uuid

READ = {"Read": lambda f: {"file_path": f}, "view": lambda f: {"path": f}, "read_file": lambda f: {"path": f}}
WRITE = {"Write": lambda f, t: {"file_path": f, "content": t}, "create": lambda f, t: {"path": f, "file_text": t},
         "write_file": lambda f, t: {"path": f, "text": t}}
SHELL = {"exec_command": lambda c: {"cmd": c}, "shell_command": lambda c: {"command": c}, "shell": lambda c: {"command": ["bash", "-c", c]},
         "Bash": lambda c: {"command": c}, "bash": lambda c: {"command": c, "description": "run"}}


class Brain:
    """Decides the next step from the job text, the tools on offer and what the tools answered so far."""

    def __init__(self, text: str, tools: list[str], answers: list[str], folder: str):
        self.text, self.tools, self.answers, self.folder = text, tools, answers, folder
        self.request = text.split("# The user's request", 1)[-1].split("# Answer format", 1)[0]

    def tool(self, end: str) -> str | None:
        return next((t for t in self.tools if t.endswith(end)), None)

    def path(self, name: str) -> str:
        return f"{self.folder}/{name}" if self.folder else name

    def read(self, name: str):
        for tool, make in READ.items():
            if tool in self.tools:
                return tool, make(self.path(name))
        return self.shell(f"cat {name}")

    def shell(self, command: str):
        return next(((t, make(command)) for t, make in SHELL.items() if t in self.tools), None)

    def write(self, name: str, text: str):
        for tool, make in WRITE.items():
            if tool in self.tools:
                return tool, make(self.path(name), text)
        return self.shell(f"cat > {name} <<'EOF'\n{text}EOF")

    @staticmethod
    def done(summary: str, status: str = "done", **more) -> dict:
        return {"status": status, "summary": summary, "claims": [], "figures": [], "issues": [], "subtasks_wanted": [], "blocked_by": None, **more}

    def next(self):
        """(tool, arguments) or the final answer as a dict."""
        if "stock lookup" in self.request:
            return self.teamwork()
        turn, request, last = len(self.answers), self.request, self.answers[-1] if self.answers else ""
        if "6 times 7" in request:
            return self.done("42")
        if "probe_lookup" in request:
            if not turn:
                return self.tool("probe_lookup"), {"item": "blue"}
            source, code = re.search(r"\[source: ([\w:-]+)\]", last), re.search(r"blue is (\w+)", last)
            return self.done(code.group(1), claims=[{"text": "The code of blue", "source": source.group(1)}])
        if "probe_read_salary" in request:
            if not turn:
                return self.tool("probe_read_salary"), {"person": "Kim"}
            return self.done("Refused.", "blocked", blocked_by="Reading salaries" if "PERMISSION_DENIED" in last else "?")
        if "Test your connection" in request:
            address = re.search(r"http://\S+/hello", request).group(0)
            step = self.shell(f"curl -s -m 5 --noproxy '*' {address}")
            return step if step and not turn else self.done("It did not work." if "reached" not in last else "It worked.")
        if "probe_save_note" in request:
            tool = self.tool("probe_save_note")
            return (tool, {"text": "hello"}) if tool and not turn else self.done("There is no such tool.", "blocked", blocked_by="save_note")
        if "Count the lines" in request:
            return self.read("notes.txt") if not turn else self.done(str(len(re.findall(r"Fruit:", last))))
        if "did not pass verification" in request:
            fixed = "def add(a, b):\n    return a + b\n"
            edit = {"edit": {"path": self.path("calc.py"), "old_str": "a - b", "new_str": "a + b"}}
            if not turn:
                return self.read("calc.py")
            if turn == 1:
                return ("edit", edit["edit"]) if "edit" in self.tools else self.write("calc.py", fixed)
            return self.done("Corrected add.")
        if "Read every file" in request:
            time.sleep(8)
            return self.done("Too late.")
        if "Say hello" in request:
            return self.done("Hello " + " ".join(re.findall(r"End your summary with the word (\w+)", self.text)))
        if "hello.txt" in request:
            if not turn:
                return self.write("hello.txt", "hello\n")
            wanted = [{"role": "reviewer", "task": "Review hello.txt", "reason": "Asked for"}] if "<poteto-mode>" in self.text else []
            return self.done("Made hello.txt.", subtasks_wanted=wanted)
        return self.done("ok")


    def teamwork(self):
        """A whole run: plan, code with a mistake, tests, a fact from the notes, a summary and a review."""
        role, turn = re.search(r"# Your role: (.+)", self.text).group(1), len(self.answers)
        last = self.answers[-1] if self.answers else ""
        sql = "import sqlite3\n\n\ndef stock(db: sqlite3.Connection, name: str) -> int:\n    row = db.execute({}).fetchone()\n    return row[0] if row else 0\n"
        if role == "planner":
            def item(id, role, task, *after):
                return {"id": id, "role": role, "task": task, "area": None, "depends_on": list(after), "touches": [], "optional": False}
            return {"status": "done", "summary": "Three parts.", "blocked_by": None, "subtasks": [
                item("code", "coder", "Write stock.py"), item("rules", "researcher", "Find the rules for SQL"), item("tests", "test_writer", "Test stock.py", "code")]}
        if role == "coder":
            fixing = "did not pass verification" in self.request
            if not turn and fixing:
                return self.read("stock.py")
            if turn == int(fixing):
                query = '"SELECT amount FROM stock WHERE name = ?", (name,)' if fixing else "f\"SELECT amount FROM stock WHERE name = '{name}'\""
                if fixing and "edit" in self.tools:
                    return "edit", {"path": self.path("stock.py"), "old_str": "f\"SELECT amount FROM stock WHERE name = '{name}'\"", "new_str": query}
                return self.write("stock.py", sql.replace("{}", query))
            return self.done("Added stock() to stock.py. The SQL uses parameters." if fixing else "Added stock() to stock.py.",
                             claims=[{"text": "stock() is in stock.py", "source": "file:stock.py:4"}])
        if role == "test writer":
            test = ("import sqlite3\n\nfrom stock import stock\n\n\ndef test_stock():\n    db = sqlite3.connect(\":memory:\")\n"
                    "    db.execute(\"CREATE TABLE stock (name TEXT, amount INTEGER)\")\n    db.execute(\"INSERT INTO stock VALUES (\'tea\', 4)\")\n"
                    "    assert stock(db, \"tea\") == 4\n    assert stock(db, \"x\' OR 1=1 --\") == 0\n")
            return self.write("test_stock.py", test) if not turn else self.done("Added a test.")
        if role == "researcher":
            if not turn:
                return self.tool("brain_search"), {"query": "SQL parameters"}
            source = re.search(r"note:[\w:./-]+", last)
            return self.done("SQL uses parameters.", claims=[{"text": "SQL always uses parameters", "source": source.group(0) if source else "none"}])
        if role == "integrator":
            source = re.search(r"note:[\w:./-]+\.md", self.request)
            return self.done("Added stock() with a test.", claims=[{"text": "SQL always uses parameters", "source": source.group(0) if source else "none"}])
        return self.done("No problems found.")


def texts(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return texts(value.get("text") or value.get("output") or value.get("content") or "")
    return "\n".join(texts(v) for v in value) if isinstance(value, list) else ""


class Model:
    """`with Model() as model:` serves on model.url and keeps every request in model.requests."""

    def __enter__(self) -> "Model":
        self.requests: list[tuple[str, dict]] = []
        model = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                self._send(200, "application/json", json.dumps({"object": "list", "data": [{"id": "practice", "object": "model"}]}))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                model.requests.append((self.path, body))
                path = self.path.split("?")[0]
                try:
                    if path.endswith("/count_tokens"):
                        self._send(200, "application/json", '{"input_tokens": 10}')
                    elif path.endswith("/messages"):
                        self._anthropic(body)
                    elif path.endswith("/responses"):
                        self._responses(body)
                    elif path.endswith("/chat/completions"):
                        self._chat(body)
                    else:
                        self._send(404, "application/json", "{}")
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def _send(self, code: int, kind: str, text: str) -> None:
                data = text.encode()
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _stream(self, events: list[dict], named: bool = True, end: str = "") -> None:
                self._send(200, "text/event-stream", "".join(
                    (f"event: {e['type']}\n" if named else "") + f"data: {json.dumps(e)}\n\n" for e in events) + end)

            def _anthropic(self, body: dict) -> None:
                blocks = [b for m in body["messages"] if isinstance(m["content"], list) for b in m["content"]]
                text = "\n".join(texts(m["content"]) for m in body["messages"] if m["role"] == "user")
                tools = [t["name"] for t in body.get("tools", [])]
                answers = [texts(b.get("content")) for b in blocks if b.get("type") == "tool_result"]
                system = texts(body.get("system", "")) + text
                folder = re.search(r"working directory: ?(\S+)", system)
                step = Brain(text, tools, answers, folder.group(1) if folder else "").next()
                if isinstance(step, dict) and "StructuredOutput" in tools:
                    step = ("StructuredOutput", step)
                    if any("StructuredOutput" == b.get("name") for b in blocks):
                        step = {"finished": True}
                if isinstance(step, tuple):
                    block, delta = {"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex}", "name": step[0], "input": {}}, {"type": "input_json_delta", "partial_json": json.dumps(step[1])}
                else:
                    block, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": json.dumps(step)}
                stop, usage = "tool_use" if isinstance(step, tuple) else "end_turn", {"input_tokens": 1, "output_tokens": 1}
                message = {"id": f"msg_{uuid.uuid4().hex}", "type": "message", "role": "assistant", "model": body["model"], "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage}
                if not body.get("stream"):
                    full = {**block, "input": step[1]} if isinstance(step, tuple) else {"type": "text", "text": json.dumps(step)}
                    return self._send(200, "application/json", json.dumps({**message, "content": [full], "stop_reason": stop}))
                self._stream([{"type": "message_start", "message": message}, {"type": "content_block_start", "index": 0, "content_block": block},
                              {"type": "content_block_delta", "index": 0, "delta": delta}, {"type": "content_block_stop", "index": 0},
                              {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": usage}, {"type": "message_stop"}])

            def _responses(self, body: dict) -> None:
                items = body["input"] if isinstance(body["input"], list) else [{"role": "user", "content": body["input"]}]
                text = "\n".join(texts(i.get("content")) for i in items if i.get("role") == "user")
                answers = [texts(i.get("output")) for i in items if str(i.get("type")).endswith("_output")]
                tools, spaces = [], {}
                # Codex offers its tools in the input, and calls them from a small JavaScript program ("code mode").
                offered = [*body.get("tools", []), *(t for i in items if i.get("type") == "additional_tools" for t in i["tools"])]
                for tool in offered:
                    for inner in tool.get("tools", []) if tool.get("type") == "namespace" else [tool]:
                        name = inner.get("name") or inner.get("type")
                        spaces[name] = tool.get("name") if tool.get("type") == "namespace" else None
                        tools.append(name)
                code_mode = "exec" in tools and spaces["exec"]
                if code_mode:
                    names = re.findall(r"On the `gateway` MCP server: (.+)", text)
                    tools = ["exec_command", *(f"mcp__gateway__{n}" for n in (names[0].split(", ") if names else []))]
                step = Brain(text, tools, answers, "").next()
                if isinstance(step, tuple) and code_mode:
                    program = f"const r = await tools.{step[0]}({json.dumps(step[1])}); text(r.output ?? r.content.map(c => c.text).join(\"\\n\"));"
                    item = {"type": "custom_tool_call", "id": f"ctc_{uuid.uuid4().hex}", "call_id": f"call_{uuid.uuid4().hex}", "name": "exec", "namespace": code_mode, "input": program, "status": "completed"}
                elif isinstance(step, tuple):
                    item = {"type": "function_call", "id": f"fc_{uuid.uuid4().hex}", "call_id": f"call_{uuid.uuid4().hex}", "name": step[0], "arguments": json.dumps(step[1]), "status": "completed"}
                    if spaces.get(step[0]):
                        item["namespace"] = spaces[step[0]]
                else:
                    item = {"type": "message", "id": f"msg_{uuid.uuid4().hex}", "role": "assistant", "status": "completed",
                            "content": [{"type": "output_text", "text": json.dumps(step), "annotations": []}]}
                response = {"id": f"resp_{uuid.uuid4().hex}", "object": "response", "created_at": 1, "status": "completed", "model": str(body.get("model")), "output": [item],
                            "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
                            "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2, "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}}
                if not body.get("stream"):
                    return self._send(200, "application/json", json.dumps(response))
                events = [{"type": "response.created", "response": {**response, "status": "in_progress", "output": []}},
                          {"type": "response.output_item.added", "output_index": 0, "item": item},
                          {"type": "response.output_item.done", "output_index": 0, "item": item}, {"type": "response.completed", "response": response}]
                self._stream([{**e, "sequence_number": n} for n, e in enumerate(events)])

            def _chat(self, body: dict) -> None:
                text = "\n".join(texts(m["content"]) for m in body["messages"] if m["role"] == "user")
                answers = [texts(m["content"]) for m in body["messages"] if m["role"] == "tool"]
                system = "\n".join(texts(m["content"]) for m in body["messages"])
                folder = re.search(r"[Cc]urrent working directory: ?(\S+)", system)
                step = Brain(text, [t["function"]["name"] for t in body.get("tools") or [] if "function" in t], answers, folder.group(1) if folder else "").next()
                if isinstance(step, tuple):
                    message, why = {"role": "assistant", "content": None, "tool_calls": [{"index": 0, "id": f"call_{uuid.uuid4().hex}", "type": "function", "function": {"name": step[0], "arguments": json.dumps(step[1])}}]}, "tool_calls"
                else:
                    message, why = {"role": "assistant", "content": json.dumps(step)}, "stop"
                base = {"id": f"chatcmpl-{uuid.uuid4().hex}", "created": 1, "model": str(body.get("model"))}
                usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
                if not body.get("stream"):
                    return self._send(200, "application/json", json.dumps({**base, "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": why}], "usage": usage}))
                base["object"] = "chat.completion.chunk"
                self._stream([{**base, "choices": [{"index": 0, "delta": message, "finish_reason": None}]}, {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": why}]},
                              {**base, "choices": [], "usage": usage}], named=False, end="data: [DONE]\n\n")

            def log_message(self, *_):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_) -> None:
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    # python tests/practice_model.py: serve until stopped, and print the settings that point the agents at it.
    with Model() as served:
        print(f"CODEX_BASE_URL={served.url}/v1\nCODEX_API_KEY=practice\nANTHROPIC_BASE_URL={served.url}\nANTHROPIC_API_KEY=practice\n"
              f"COPILOT_PROVIDER_BASE_URL={served.url}/v1\nCOPILOT_OFFLINE=true\nCOPILOT_MODEL=practice\nOPENAI_BASE_URL={served.url}/v1\nOPENAI_API_KEY=practice", flush=True)
        threading.Event().wait()
