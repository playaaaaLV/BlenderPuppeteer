# SPDX-License-Identifier: GPL-3.0-or-later
"""MCP over Streamable HTTP, on the standard library alone. Knows nothing about bpy.

Every request stands on its own (no sessions), so a client keeps working after
Blender restarts. Both protocol eras are served: 2026-07-28, where each request
names its version in `_meta`, and the older ones that open with `initialize`.
"""

import hmac
import json
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
STATELESS_VERSIONS = ("2026-07-28",)
HANDSHAKE_VERSIONS = ("2025-11-25", "2025-06-18")
SUPPORTED_VERSIONS = STATELESS_VERSIONS + HANDSHAKE_VERSIONS

META = "io.modelcontextprotocol/"
MAX_BODY = 32 * 1024 * 1024
READ_TIMEOUT = 30
KEEPALIVE_INTERVAL = 10
START_TIMEOUT = 60  # how long a call may wait for Blender's main thread

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022

BUSY_MESSAGE = (
    f"Blender did not start this call within {START_TIMEOUT} seconds, so it was dropped and changed "
    "nothing. Blender is busy: rendering, running an earlier call, or showing a dialog. "
    "Ask the user to check the Blender window, then try again."
)


class RpcError(Exception):
    def __init__(self, code, message, status=200, data=None):
        super().__init__(message)
        self.status = status
        self.error = {"code": code, "message": message}
        if data is not None:
            self.error["data"] = data


def text_result(text, is_error=False):
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


class McpServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR would let a second Blender share the port silently.
    allow_reuse_address = False

    def __init__(self, port, token, info, instructions, tools, call_tool):
        """`call_tool(name, arguments)` returns a job with wait, started, cancel and result."""
        self.token = token
        self.info = info
        self.instructions = instructions
        self.tools = tools
        self.tool_names = {tool["name"] for tool in tools}
        self.call_tool = call_tool
        self.client = None  # the last client that called, for the panel
        super().__init__((HOST, port), _Handler)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # Not HTTPServer.server_bind: its getfqdn lookup can stall for seconds.
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address

    def handle_error(self, request, client_address):
        pass  # a client that hung up

    @property
    def path(self):
        return f"/mcp/{self.token}"

    @property
    def address(self):
        return f"http://{HOST}:{self.server_port}{self.path}"

    def start(self):
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.1},
                         name="Blender Puppeteer", daemon=True).start()

    def stop(self):
        self.shutdown()
        self.server_close()

    def dispatch(self, method, params, stateless):
        """Answer everything except tools/call, which streams."""
        if method == "server/discover":
            return self._cacheable({
                "supportedVersions": list(SUPPORTED_VERSIONS),
                "capabilities": {"tools": {}},
                "instructions": self.instructions,
            })
        if method == "tools/list":
            result = {"tools": self.tools}
            return self._cacheable(result) if stateless else result
        if not stateless:
            if method == "initialize":
                requested = params.get("protocolVersion")
                return {
                    "protocolVersion": requested if requested in HANDSHAKE_VERSIONS else HANDSHAKE_VERSIONS[0],
                    "capabilities": {"tools": {}},
                    "serverInfo": self.info,
                    "instructions": self.instructions,
                }
            if method == "ping":
                return {}
        raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}", status=404 if stateless else 200)

    @staticmethod
    def _cacheable(result):
        return {**result, "ttlMs": 0, "cacheScope": "private"}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = READ_TIMEOUT

    def log_message(self, format, *args):
        pass

    def do_POST(self):
        body = self._read_body()
        if body is None or not self._allowed():
            return
        if self.headers.get_content_type() != "application/json":
            self._send(415)
            return

        request_id = None
        try:
            try:
                message = json.loads(body)
            except ValueError as exc:
                raise RpcError(PARSE_ERROR, "The body is not valid JSON", status=400) from exc
            if not isinstance(message, dict) or not isinstance(message.get("method"), str):
                raise RpcError(INVALID_REQUEST, "Expected one JSON-RPC request", status=400)
            request_id = message.get("id")
            if request_id is None:
                self._send(202)
                return
            self._answer(request_id, message["method"], message.get("params") or {})
        except RpcError as exc:
            self._send_json(exc.status, {"jsonrpc": "2.0", "id": request_id, "error": exc.error})

    def do_GET(self):
        # No stream to listen on and no session to end.
        if self._allowed():
            self._send(405, {"Allow": "POST"})

    do_DELETE = do_GET

    def _answer(self, request_id, method, params):
        if not isinstance(params, dict):
            raise RpcError(INVALID_PARAMS, "params must be an object")
        meta = params.get("_meta")
        meta = meta if isinstance(meta, dict) else {}
        stateless = (META + "protocolVersion" in meta
                     or self.headers.get("MCP-Protocol-Version") in STATELESS_VERSIONS)
        self._check_version(method, params, meta, stateless)

        client = meta.get(META + "clientInfo") or (params.get("clientInfo") if method == "initialize" else None)
        if isinstance(client, dict):
            self.server.client = f"{client.get('name', 'Client')} {client.get('version', '')}".strip()

        def reply(result):
            if stateless:
                result = {"resultType": "complete", "_meta": {META + "serverInfo": self.server.info}, **result}
            return {"jsonrpc": "2.0", "id": request_id, "result": result}

        if method == "tools/call":
            name, arguments = params.get("name"), params.get("arguments") or {}
            if name not in self.server.tool_names:
                raise RpcError(INVALID_PARAMS, f"Unknown tool: {name}")
            if not isinstance(arguments, dict):
                raise RpcError(INVALID_PARAMS, "arguments must be an object")
            self._stream(self.server.call_tool(name, arguments), reply)
        else:
            self._send_json(200, reply(self.server.dispatch(method, params, stateless)))

    def _check_version(self, method, params, meta, stateless):
        header = self.headers.get("MCP-Protocol-Version")
        if stateless:
            version = meta.get(META + "protocolVersion")
            expected = {"MCP-Protocol-Version": version, "Mcp-Method": method}
            if method == "tools/call":
                expected["Mcp-Name"] = params.get("name")
            for name, value in expected.items():
                if self.headers.get(name) != value:
                    raise RpcError(HEADER_MISMATCH, f"The {name} header does not match the request", status=400)
            supported = STATELESS_VERSIONS
        else:
            version = header
            supported = HANDSHAKE_VERSIONS
            if version is None or method == "initialize":
                return
        if version not in supported:
            raise RpcError(UNSUPPORTED_VERSION, "Unsupported protocol version", status=400,
                           data={"supported": list(SUPPORTED_VERSIONS), "requested": version})

    def _stream(self, job, reply):
        """Send the job's result as an event stream, kept alive while Blender works."""
        self._headers(200, {"Content-Type": "text/event-stream", "Cache-Control": "no-store"})
        started = last_write = time.monotonic()
        while not job.wait(0.25):
            now = time.monotonic()
            if self._client_gone():
                job.cancel()
                return
            if not job.started and now - started > START_TIMEOUT:
                job.cancel(text_result(BUSY_MESSAGE, is_error=True))
            elif now - last_write > KEEPALIVE_INTERVAL:
                self._write(b": working\n\n")
                last_write = now
        self._write(b"event: message\ndata: " + _encode(reply(job.result)) + b"\n\n")

    def _allowed(self):
        """Only programs on this computer that know the address may in.

        A web page can send requests to 127.0.0.1 too. Browsers mark those with
        Origin, and a page that points its own domain at 127.0.0.1 shows in Host.
        """
        if self.headers.get("Origin") is not None:
            self._send(403)
        elif self.headers.get("Host") not in {f"{name}:{self.server.server_port}" for name in (HOST, "localhost")}:
            self._send(403)
        elif not hmac.compare_digest(self.path.encode(), self.server.path.encode()):
            # Not 401, which would make clients look for an OAuth login.
            self._send(404)
        else:
            return True
        return False

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send(411)
            return None
        if not 0 <= length <= MAX_BODY:
            self._send(413)
            return None
        return self.rfile.read(length)

    def _client_gone(self):
        try:
            readable, _, _ = select.select([self.connection], [], [], 0)
            return bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

    def _headers(self, status, headers):
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        # One request per connection: nothing idles, so Disconnect is immediate.
        self.send_header("Connection", "close")
        self.end_headers()

    def _write(self, data):
        self.wfile.write(data)
        self.wfile.flush()

    def _send(self, status, headers=None, body=b""):
        self._headers(status, {**(headers or {}), "Content-Length": str(len(body))})
        self._write(body)

    def _send_json(self, status, payload):
        self._send(status, {"Content-Type": "application/json"}, _encode(payload))


def _encode(payload):
    return json.dumps(payload).encode("ascii")
