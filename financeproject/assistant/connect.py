"""How an assistant's program is told about the server: what it starts, and the lines to give it."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from financeproject import config

NAME = "finance"
"""The server's name in the assistant's program."""
PACKAGE = "mcp>=2.4,<3"
"""Also in ``pyproject.toml``."""


def installed() -> bool:
    """Whether the package the server is made with is there, in a version that will do."""
    try:
        major, minor = metadata.version("mcp").split(".")[:2]
    except metadata.PackageNotFoundError:
        return False
    return major == "2" and int(minor) >= 4


def shell_line(parts: list[str]) -> str:
    """The parts as one line to paste, quoted where this system's shell needs it."""
    return subprocess.list2cmdline(parts) if sys.platform.startswith("win") else shlex.join(parts)


def install_command() -> str:
    return shell_line([sys.executable, "-m", "pip", "install", PACKAGE])


def command(db: Path | None = None) -> list[str]:
    """What the assistant's program starts: this Python with this program, so that it works from any folder; ``db`` when
    the ledger is not the default one."""
    return [sys.executable, "-m", "financeproject", *(["--db", str(db)] if db else []), "mcp"]


def environment() -> dict[str, str]:
    """The variables set here that say where the ledger and the settings are; the assistant's program has its own."""
    names = (config.ENV_DATA_DIR, config.ENV_CONFIG_DIR, config.ENV_DB)
    return {name: os.environ[name] for name in names if os.environ.get(name)}


def claude_code(db: Path | None = None) -> str:
    """The command that tells Claude Code about the server, for the folder it is given in."""
    variables = [part for name, value in environment().items() for part in ("-e", f"{name}={value}")]
    return shell_line(["claude", "mcp", "add", NAME, *variables, "--", *command(db)])


def settings(db: Path | None = None) -> str:
    """The entry most other programs take in their settings file (Claude Desktop, Cursor and others)."""
    program, *arguments = command(db)
    entry = {"command": program, "args": arguments}
    if variables := environment():
        entry["env"] = variables
    return json.dumps({"mcpServers": {NAME: entry}}, indent=2, ensure_ascii=False)
