"""Stable OpenAPI export, so the committed schema only changes when the API does."""

import json

from fastapi import FastAPI


def render_openapi(app: FastAPI) -> str:
    """Sorted keys, two-space indent, trailing newline: identical across runs and machines."""
    return json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
