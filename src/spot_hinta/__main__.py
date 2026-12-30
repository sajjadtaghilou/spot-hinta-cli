"""Allow ``python3 -m spot_hinta``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
