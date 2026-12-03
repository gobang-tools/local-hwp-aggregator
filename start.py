"""Cross-platform zero-dependency launcher for local-hwp-aggregator (Windows / macOS / Linux)."""
from __future__ import annotations

import os
import threading
import time
import webbrowser

from hwp_aggregator.server import main as run_server


def _open_browser_soon(port: int) -> None:
    time.sleep(0.9)
    try:
        webbrowser.open(f"http://127.0.0.1:{port}")
    except Exception:
        pass


def main() -> None:
    port = int(os.environ.get("HWP_AGG_PORT", "8040"))
    threading.Thread(target=_open_browser_soon, args=(port,), daemon=True).start()
    run_server()


if __name__ == "__main__":
    main()
