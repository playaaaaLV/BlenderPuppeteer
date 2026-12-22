# SPDX-License-Identifier: GPL-3.0-or-later
"""The one server of this Blender: connect, disconnect, and its address."""

import secrets
import tomllib
from pathlib import Path

import bpy

from . import main_thread, tools
from .server import HOST, McpServer, text_result

# EADDRINUSE, and what Windows reports for a port another program holds exclusively.
PORT_TAKEN = {98, 48, 10048, 10013}

_server = None
error = ""


def _version():
    with open(Path(__file__).with_name("blender_manifest.toml"), "rb") as file:
        return tomllib.load(file)["version"]


def _token():
    """The secret part of the address. Kept, so clients need the address only once."""
    path = Path(bpy.utils.extension_path_user(__package__, create=True)) / "token.txt"
    try:
        token = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        token = ""
    if not token:
        token = secrets.token_hex(16)
        path.write_text(token, encoding="ascii")
    return token


def is_connected():
    return _server is not None


def client():
    """The last program that called, or None."""
    return _server.client if _server else None


def address(port):
    return f"http://{HOST}:{port}/mcp/{_token()}"


def connect(port):
    """Start serving. Returns False and sets `error` if the port is taken."""
    global _server, error
    if _server:
        return True
    try:
        _server = McpServer(port, _token(), {"name": "blender-puppeteer", "title": "Blender Puppeteer", "version": _version()},
                            tools.INSTRUCTIONS, tools.DEFINITIONS, tools.call)
    except OSError as exc:
        error = f"Port {port} is in use" if exc.errno in PORT_TAKEN else str(exc)
        return False
    error = ""
    main_thread.start()
    _server.start()
    return True


def disconnect():
    global _server
    if _server is None:
        return
    _server.stop()
    _server = None
    main_thread.stop(text_result("The user disconnected Blender Puppeteer before this call ran.", is_error=True))
