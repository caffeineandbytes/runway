"""Acceptance test 3: the finance.core boundary is enforced by import-linter and Ruff."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BIN = Path(sys.executable).parent
IGNORED = shutil.ignore_patterns(
    ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".import_linter_cache", "*.egg-info"
)

IMPORT_FORMS = {
    "import_as": "import sqlalchemy as sa\n\nENGINE = sa\n",
    "from_submodule": "from sqlalchemy.orm import Session\n\nSESSION = Session\n",
    "relative_parent": "from ..db import engine\n\nENGINE = engine\n",
    "inside_function": "def connect() -> object:\n    import psycopg\n\n    return psycopg\n",
    "stdlib_io": "import os\n\nENV = os.environ\n",
    "pydantic": "from pydantic import BaseModel\n\nMODEL = BaseModel\n",
}

CLOCK_CALLS = {
    "date_today": "from datetime import date\n\nTODAY = date.today()\n",
    "datetime_now": "import datetime as dt\n\nNOW = dt.datetime.now(dt.UTC)\n",
    "time_time": "from time import time\n\nNOW = time()\n",
}


@pytest.fixture
def backend_copy(backend_dir: Path, tmp_path: Path) -> Path:
    copy = tmp_path / "backend"
    shutil.copytree(backend_dir, copy, ignore=IGNORED)
    return copy


def lint_imports(backend: Path) -> subprocess.CompletedProcess[str]:
    # PYTHONPATH puts the copy ahead of the editable install of the real package.
    return subprocess.run(
        [str(BIN / "lint-imports"), "--no-cache"],
        cwd=backend,
        env={"PYTHONPATH": str(backend / "src"), "PATH": str(BIN)},
        capture_output=True,
        text=True,
        check=False,
    )


def ruff_check(backend: Path, target: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(BIN / "ruff"), "check", "--no-cache", "--select", "TID251", str(target)],
        cwd=backend,
        capture_output=True,
        text=True,
        check=False,
    )


def test_unchanged_copy_passes(backend_copy: Path) -> None:
    result = lint_imports(backend_copy)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("source", IMPORT_FORMS.values(), ids=IMPORT_FORMS.keys())
def test_forbidden_import_in_core_fails(backend_copy: Path, source: str) -> None:
    (backend_copy / "src/finance/core/leak.py").write_text(source)
    result = lint_imports(backend_copy)
    assert result.returncode != 0
    assert "finance.core imports no I/O" in result.stdout
    assert "BROKEN" in result.stdout


def test_indirect_import_through_another_module_fails(backend_copy: Path) -> None:
    (backend_copy / "src/finance/helper.py").write_text("import sqlalchemy\n\nSA = sqlalchemy\n")
    (backend_copy / "src/finance/core/leak.py").write_text(
        "from finance import helper\n\nHELPER = helper\n"
    )
    result = lint_imports(backend_copy)
    assert result.returncode != 0
    assert "finance.core.leak -> finance.helper" in result.stdout


def test_lower_layer_importing_higher_layer_fails(backend_copy: Path) -> None:
    (backend_copy / "src/finance/db/leak.py").write_text(
        "from finance import services\n\nSERVICES = services\n"
    )
    result = lint_imports(backend_copy)
    assert result.returncode != 0
    assert "Layers" in result.stdout


@pytest.mark.parametrize("source", CLOCK_CALLS.values(), ids=CLOCK_CALLS.keys())
def test_clock_call_in_core_fails_ruff(backend_copy: Path, source: str) -> None:
    target = backend_copy / "src/finance/core/clock.py"
    target.write_text(source)
    result = ruff_check(backend_copy, target)
    assert result.returncode != 0
    assert "TID251" in result.stdout


def test_clock_call_outside_core_is_allowed(backend_copy: Path) -> None:
    target = backend_copy / "src/finance/services/clock.py"
    target.write_text(CLOCK_CALLS["date_today"])
    result = ruff_check(backend_copy, target)
    assert result.returncode == 0, result.stdout


def basedpyright(backend: Path, target: Path) -> subprocess.CompletedProcess[str]:
    # The config names .venv, so the copy borrows the real one.
    (backend / ".venv").symlink_to(BIN.parent, target_is_directory=True)
    return subprocess.run(
        [str(BIN / "basedpyright"), str(target)],
        cwd=backend,
        capture_output=True,
        text=True,
        check=False,
    )


ANY_SOURCE = "from typing import Any\n\n\ndef parse(raw: Any) -> int:\n    return int(raw)\n"


@pytest.mark.parametrize("package", ["core", "services"])
def test_any_in_core_and_services_fails_type_check(backend_copy: Path, package: str) -> None:
    target = backend_copy / f"src/finance/{package}/loose.py"
    target.write_text(ANY_SOURCE)
    result = basedpyright(backend_copy, target)
    assert result.returncode != 0
    assert "reportExplicitAny" in result.stdout


def test_any_elsewhere_is_allowed(backend_copy: Path) -> None:
    target = backend_copy / "src/finance/api/loose.py"
    target.write_text(ANY_SOURCE)
    result = basedpyright(backend_copy, target)
    assert result.returncode == 0, result.stdout
