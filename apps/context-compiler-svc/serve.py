"""Image entrypoint: run the Headroom self-check in this process, then serve ``app:app``.

Warming Kompress here (not in a separate process) means the model is already loaded in
the uvicorn worker when the first request arrives. Keeps ``app.py`` free of image concerns.
"""

from __future__ import annotations

import os

import uvicorn

import headroom_selfcheck

if __name__ == "__main__":
    headroom_selfcheck.startup()
    uvicorn.run(
        "app:app",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8103")),
        log_level=os.environ.get("LOG_LEVEL", "info"),
    )
