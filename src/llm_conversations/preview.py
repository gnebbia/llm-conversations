from __future__ import annotations

import argparse

from .config import DEFAULT_GLOW_STYLE
from .runtime import preview_conversation


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cid", required=True)
    parser.add_argument("--style", default=DEFAULT_GLOW_STYLE)
    args = parser.parse_args()
    return preview_conversation(args.cid, args.style)


if __name__ == "__main__":
    raise SystemExit(main())
