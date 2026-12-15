"""Railway 24/7 production entrypoint for the VICE-5 5-Minute Market Analysis & Signal Bot."""

from __future__ import annotations

import os

from bot.app.main import cli_main


def main() -> int:
    mode = os.environ.get("ENGINE_MODE", "analysis").strip().lower()
    if mode not in ("analysis", "paper", "live"):
        mode = "analysis"
    return cli_main(["run", "--mode", mode])


if __name__ == "__main__":
    raise SystemExit(main())
