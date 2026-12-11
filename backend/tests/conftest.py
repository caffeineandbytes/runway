from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent


@pytest.fixture
def backend_dir() -> Path:
    return BACKEND_DIR


@pytest.fixture
def repo_root() -> Path:
    return REPO_ROOT
