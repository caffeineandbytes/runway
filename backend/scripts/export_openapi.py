"""Write the API's OpenAPI schema for the frontend's generated client.

Usage: python scripts/export_openapi.py [--out PATH]
"""

import argparse
from pathlib import Path

from finance.api.app import create_app
from finance.api.openapi import render_openapi

DEFAULT_OUT = Path(__file__).resolve().parents[2] / "frontend" / "openapi.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    out: Path = args.out
    out.write_text(render_openapi(create_app()), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
