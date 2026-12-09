"""Build-time only: pre-bake everything Headroom would otherwise fetch at runtime.

Run by the Dockerfile with network access. The runtime image then needs none:

* tiktoken BPE files (o200k_base, cl100k_base) into $TIKTOKEN_CACHE_DIR. tiktoken is not
  covered by HEADROOM_OFFLINE and would download them on first use.
* the Kompress INT8 ONNX model and the ModernBERT tokenizer into $HF_HOME, each pinned by
  an immutable Hugging Face revision and checked against a SHA-256.

Any checksum mismatch fails the build. Change a pin only together with headroom-ai,
after re-running docs/review/headroom-spike/ (see docs/optimization/headroom.mdx).
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

# (repo, revision, filename, sha256)
HF_ARTIFACTS: list[tuple[str, str, str, str]] = [
    (
        "chopratejas/kompress-v2-base",
        "b1563631b35bfdcee37587ad530147497d820d4c",
        "onnx/kompress-int8-wo.onnx",
        "c47ddd764dec5cf91fd1f10cf69e5538dd2a49d913828da7f6a993931cc7904f",
    ),
    (
        "answerdotai/ModernBERT-base",
        "8949b909ec900327062f0ebf497f51aef5e6f0c8",
        "tokenizer.json",
        "9fd55248d51d33976b324fc11592e28071da7d41e0e9401dfb7082e30574b7b1",
    ),
    (
        "answerdotai/ModernBERT-base",
        "8949b909ec900327062f0ebf497f51aef5e6f0c8",
        "tokenizer_config.json",
        "3cd2017ff46d0a527e5d39cae39272eccfa1f19bb9f89b05d166aab2e38354e2",
    ),
    (
        "answerdotai/ModernBERT-base",
        "8949b909ec900327062f0ebf497f51aef5e6f0c8",
        "special_tokens_map.json",
        "ea97ecdbcc73713039d8d64dbb05e3689495c96657fbd9a18f5bed381be81049",
    ),
    (
        "answerdotai/ModernBERT-base",
        "8949b909ec900327062f0ebf497f51aef5e6f0c8",
        "config.json",
        "1609d59e627c33eaed524b4f01e546d42e84190a079a5a5ded84b212c41c324f",
    ),
]

# tiktoken encodings Headroom and the compiler count with, and the SHA-256 of each BPE file
# (tiktoken 0.14.0 also checks these against its own registry when it downloads them).
TIKTOKEN_ENCODINGS = ("o200k_base", "cl100k_base")
TIKTOKEN_SHA256 = {
    "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d",  # o200k_base
    "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7",  # cl100k_base
}


def _sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    import tiktoken
    from huggingface_hub import hf_hub_download

    failures: list[str] = []

    for name in TIKTOKEN_ENCODINGS:
        tiktoken.get_encoding(name)
    cache = Path(os.environ["TIKTOKEN_CACHE_DIR"])
    files = sorted(p for p in cache.iterdir() if p.is_file())
    if len(files) < len(TIKTOKEN_ENCODINGS):
        failures.append(
            f"tiktoken cache has {len(files)} files, expected {len(TIKTOKEN_ENCODINGS)}"
        )
    digests = {_sha256(p) for p in files}
    for p in files:
        print(f"bake: tiktoken {p.name} sha256={_sha256(p)}")
    if digests != TIKTOKEN_SHA256:
        failures.append(
            f"tiktoken BPE files {sorted(digests)} != expected {sorted(TIKTOKEN_SHA256)}"
        )

    # The lite image (HEADROOM_KOMPRESS=0) bakes only the tiktoken files.
    artifacts = HF_ARTIFACTS if os.environ.get("HEADROOM_KOMPRESS", "1") != "0" else []
    for repo, revision, filename, expected in artifacts:
        path = hf_hub_download(repo, filename, revision=revision)
        digest = _sha256(path)
        print(f"bake: {repo}@{revision[:8]} {filename} sha256={digest}")
        if digest != expected:
            failures.append(f"{repo}/{filename}: sha256 {digest} != expected {expected}")

    if failures:
        for f in failures:
            print(f"bake: FAIL {f}", file=sys.stderr)
        return 1
    print("bake: all artifacts verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
