# SPDX-License-Identifier: GPL-3.0-or-later
"""Saves the server address in AI clients, each through its own command."""

import json
import os
import shutil
import subprocess
import tomllib
from pathlib import Path

SERVER_NAME = "blender-puppeteer"  # how the clients list it


def _find(name, folders):
    return shutil.which(name) or shutil.which(name, path=os.pathsep.join(map(str, folders)))


def _claude_code():
    home = Path.home()
    return _find("claude", [
        home / ".local/bin",
        home / "AppData/Local/Microsoft/WinGet/Links",
        home / "AppData/Roaming/npm",
        "/opt/homebrew/bin",
        "/usr/local/bin",
    ])


def _codex():
    home = Path.home()
    # The desktop app keeps its command in a folder that is renamed by every update.
    versions = sorted((home / "AppData/Local/OpenAI/Codex/bin").glob("*/codex.exe"),
                      key=lambda path: path.stat().st_mtime, reverse=True)
    return _find("codex", [
        *(path.parent for path in versions),
        home / "AppData/Roaming/npm",
        "/opt/homebrew/bin",
        "/usr/local/bin",
    ])


class _Client:
    def __init__(self, name, find, config, servers_key, add, remove):
        self.name, self.find, self.config, self.servers_key = name, find, config, servers_key
        self.add, self.remove = add, remove
        self.seen = None  # the config file and address `has_address` is about
        self.has_address = False


_CLAUDE_REMOVE = ["mcp", "remove", "--scope", "user", SERVER_NAME]

CLIENTS = {
    "CLAUDE_CODE": _Client(
        "Claude Code", _claude_code,
        lambda: Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()) / ".claude.json", "mcpServers",
        lambda address: [
            _CLAUDE_REMOVE,  # it refuses to replace an earlier address
            ["mcp", "add", "--scope", "user", "--transport", "http", SERVER_NAME, address],
        ],
        [_CLAUDE_REMOVE]),
    "CODEX": _Client(
        "Codex", _codex,
        lambda: Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml", "mcp_servers",
        lambda address: [["mcp", "add", SERVER_NAME, "--url", address]],
        [["mcp", "remove", SERVER_NAME]]),
}


def _read_address(client):
    text = client.config().read_text(encoding="utf-8")
    if SERVER_NAME not in text:
        return None
    settings = json.loads(text) if client.config().suffix == ".json" else tomllib.loads(text)
    return settings.get(client.servers_key, {}).get(SERVER_NAME, {}).get("url")


def refresh(address):
    """Update `has_address` of every client whose settings changed."""
    for client in CLIENTS.values():
        try:
            seen = client.config().stat().st_mtime_ns, address
            if seen == client.seen:
                continue
            client.has_address = _read_address(client) == address
            client.seen = seen
        except FileNotFoundError:
            client.has_address, client.seen = False, None
        except (OSError, ValueError):
            pass  # being written; the next refresh reads it


def add(key, address):
    """Save `address` for all of the user's projects. Returns an error or ""."""
    return _run(CLIENTS[key], CLIENTS[key].add(address))


def remove(key):
    """Forget the address. Returns an error or ""."""
    return _run(CLIENTS[key], CLIENTS[key].remove)


def _run(client, calls):
    name = client.name
    command = client.find()
    if command is None:
        return f"{name} was not found on this computer. Copy the address instead"
    try:
        for arguments in calls:
            done = subprocess.run([command, *arguments], capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=30, stdin=subprocess.DEVNULL, cwd=Path.home(),
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Could not run {name}: {exc}"
    if done.returncode:
        return (done.stderr or done.stdout).strip() or f"{name} refused the change"
    return ""
