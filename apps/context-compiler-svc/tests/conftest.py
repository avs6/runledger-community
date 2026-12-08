"""Context Compiler tests run in a venv with the compiler's requirements (headroom-ai
pinned) plus pytest, pytest-asyncio and fakeredis:

    python -m pytest apps/context-compiler-svc/tests
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

SVC = Path(__file__).resolve().parents[1]
if str(SVC) not in sys.path:
    sys.path.insert(0, str(SVC))

os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "test-internal-token")
os.environ.setdefault("HEADROOM_WARMUP", "0")
# Unreachable sidecars: rerank / compaction fail open in these tests.
os.environ.setdefault("RERANKER_SVC_URL", "http://127.0.0.1:9")
os.environ.setdefault("OLLAMA_BASE_URL", "http://127.0.0.1:9/v1")
