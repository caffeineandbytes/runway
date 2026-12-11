"""Acceptance test 7: the Claude Code settings carry the agreed guardrails."""

import json
from pathlib import Path
from typing import Any


def load(repo_root: Path) -> dict[str, Any]:
    return json.loads((repo_root / ".claude/settings.json").read_text())


def test_permissions(repo_root: Path) -> None:
    permissions = load(repo_root)["permissions"]
    assert permissions["ask"] == ["Bash(git push *)"]
    assert set(permissions["deny"]) >= {"Read(.env)", "Read(.env.local)", "Read(./private/**)"}


def test_stop_hook_runs_make_check(repo_root: Path) -> None:
    stop = load(repo_root)["hooks"]["Stop"]
    commands = [hook["command"] for group in stop for hook in group["hooks"]]
    assert commands == ["make check 1>&2 || exit 2"]


def test_sandbox_on_with_docker_excluded(repo_root: Path) -> None:
    sandbox = load(repo_root)["sandbox"]
    assert sandbox["enabled"] is True
    assert "docker *" in sandbox["excludedCommands"]
