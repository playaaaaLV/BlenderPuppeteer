# SPDX-License-Identifier: GPL-3.0-or-later
"""Saves the server address in AI clients, each through its own command."""

import os
import shutil
import subprocess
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


# Name, how to find its command, and the calls that save the address.
CLIENTS = {
    "CLAUDE_CODE": ("Claude Code", _claude_code, lambda address: [
        ["mcp", "remove", "--scope", "user", SERVER_NAME],  # it refuses to replace an earlier address
        ["mcp", "add", "--scope", "user", "--transport", "http", SERVER_NAME, address],
    ]),
    "CODEX": ("Codex", _codex, lambda address: [
        ["mcp", "add", SERVER_NAME, "--url", address],
    ]),
}


def add(client, address):
    """Save `address` for all of the user's projects. Returns an error or ""."""
    name, find, calls = CLIENTS[client]
    command = find()
    if command is None:
        return f"{name} was not found on this computer. Copy the address instead"
    try:
        for arguments in calls(address):
            done = subprocess.run([command, *arguments], capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=30, stdin=subprocess.DEVNULL, cwd=Path.home(),
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Could not run {name}: {exc}"
    if done.returncode:
        return (done.stderr or done.stdout).strip() or f"{name} refused the address"
    return ""
