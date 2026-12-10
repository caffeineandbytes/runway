"""Acceptance test 4: gitleaks catches a planted secret, and nothing in our code is exempt."""

import re
import secrets
import shutil
import string
import subprocess
import tomllib
from pathlib import Path

import pytest

SAMPLE_PATHS = [
    "backend/src/finance/core/money.py",
    "backend/tests/test_settings.py",
    "frontend/src/App.tsx",
    "frontend/e2e/health.spec.ts",
]


def fake_github_token() -> str:
    # Built at runtime so no file in the repo ever holds a secret-shaped string.
    alphabet = string.ascii_letters + string.digits
    return "gh" + "p_" + "".join(secrets.choice(alphabet) for _ in range(36))


def test_gitleaks_finds_a_planted_secret(repo_root: Path, tmp_path: Path) -> None:
    gitleaks = shutil.which("gitleaks")
    if gitleaks is None:
        pytest.fail("gitleaks is not on PATH. Run through `mise exec --` (make check does).")
    (tmp_path / "config.py").write_text(f'GITHUB_TOKEN = "{fake_github_token()}"\n')
    result = subprocess.run(
        [
            gitleaks,
            "dir",
            str(tmp_path),
            "--config",
            str(repo_root / ".gitleaks.toml"),
            "--no-banner",
            "--redact",
            "--exit-code",
            "1",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "leaks found" in result.stderr


def allowlisted_paths(config: dict[str, object]) -> list[str]:
    """Every path regex in any allowlist: global (old and new style) or per rule."""
    tables: list[object] = [config.get("allowlist"), *_as_list(config.get("allowlists"))]
    for rule in _as_list(config.get("rules")):
        if isinstance(rule, dict):
            tables.extend([rule.get("allowlist"), *_as_list(rule.get("allowlists"))])  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    paths: list[str] = []
    for table in tables:
        if isinstance(table, dict):
            paths.extend(str(p) for p in _as_list(table.get("paths")))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    return paths


def _as_list(value: object) -> list[object]:
    return list(value) if isinstance(value, list) else []  # pyright: ignore[reportUnknownArgumentType]


def test_gitleaks_config_does_not_allowlist_our_code(repo_root: Path) -> None:
    config = tomllib.loads((repo_root / ".gitleaks.toml").read_text())
    for pattern in allowlisted_paths(config):
        assert "backend" not in pattern
        assert "frontend" not in pattern
        for path in SAMPLE_PATHS:
            assert not re.search(pattern, path), f"{pattern!r} allowlists {path}"


def test_allowlist_parser_sees_a_bad_allowlist() -> None:
    config = tomllib.loads('[[allowlists]]\npaths = ["^backend/"]\n')
    assert allowlisted_paths(config) == ["^backend/"]
