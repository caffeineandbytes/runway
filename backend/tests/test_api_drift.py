"""Acceptance test 5: an API change without regenerated types is detected."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI

from finance.api.app import create_app
from finance.api.openapi import render_openapi


def generate_types(repo_root: Path, schema: Path, out: Path) -> str:
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        pytest.fail("pnpm is not on PATH. Run through `mise exec --` (make check does).")
    subprocess.run(
        [pnpm, "exec", "openapi-typescript", str(schema), "--output", str(out)],
        cwd=repo_root / "frontend",
        capture_output=True,
        check=True,
    )
    return out.read_text()


def app_with_extra_route() -> FastAPI:
    app = create_app()

    @app.get("/api/drift-probe")
    def drift_probe() -> dict[str, int]:  # pyright: ignore[reportUnusedFunction]
        return {"probe": 1}

    return app


def test_new_route_changes_schema_and_types(repo_root: Path, tmp_path: Path) -> None:
    committed_schema = (repo_root / "frontend/openapi.json").read_text()
    committed_types = (repo_root / "frontend/src/api/schema.d.ts").read_text()

    schema = tmp_path / "openapi.json"
    schema.write_text(render_openapi(app_with_extra_route()))
    types = generate_types(repo_root, schema, tmp_path / "schema.d.ts")

    assert schema.read_text() != committed_schema
    assert types != committed_types
    assert "/api/drift-probe" in types


def test_committed_files_match_the_real_app(repo_root: Path, tmp_path: Path) -> None:
    schema = tmp_path / "openapi.json"
    schema.write_text(render_openapi(create_app()))
    assert schema.read_text() == (repo_root / "frontend/openapi.json").read_text()
    types = generate_types(repo_root, schema, tmp_path / "schema.d.ts")
    assert types == (repo_root / "frontend/src/api/schema.d.ts").read_text()


def test_export_is_byte_identical_across_runs(backend_dir: Path, tmp_path: Path) -> None:
    outputs: list[bytes] = []
    for seed in ("1", "2"):
        out = tmp_path / f"openapi-{seed}.json"
        subprocess.run(
            [sys.executable, "scripts/export_openapi.py", "--out", str(out)],
            cwd=backend_dir,
            env={**os.environ, "PYTHONHASHSEED": seed},
            check=True,
        )
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]
    assert outputs[0].endswith(b"}\n")
    assert not outputs[0].endswith(b"\n\n")
