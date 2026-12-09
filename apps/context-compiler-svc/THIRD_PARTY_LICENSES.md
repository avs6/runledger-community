# Context Compiler image: third-party inventory

Dependency inventory (a hand-readable SBOM) for `abijith13/runledger-context-compiler`,
built from `apps/context-compiler-svc/Dockerfile`. RunLedger itself is Apache-2.0; see
[`NOTICE`](../../NOTICE) at the repository root for attributions.

Regenerate after any change to `requirements.txt` or the baked models: build the image,
then list `importlib.metadata.distributions()` inside it (name, version, and the
`License-Expression` field or the `License ::` classifiers). The licence column is what
each package declares; check the package itself before relying on it.

boto3, botocore and s3transfer (headroom-ai dependencies the compiler never imports) are removed at
build time. The lite image (`HEADROOM_KOMPRESS=0`) also leaves out onnxruntime and the baked Kompress
and ModernBERT files; everything else below is the same.

headroom-ai also ships a CycloneDX SBOM of its Rust core in the wheel, inside the image at
`/usr/local/lib/python3.13/site-packages/headroom_ai-0.45.0.dist-info/sboms/headroom-py.cyclonedx.json`.

## Baked model artifacts (no runtime download)

| Artifact | Revision | SHA-256 | Licence |
|---|---|---|---|
| `chopratejas/kompress-v2-base` `onnx/kompress-int8-wo.onnx` (Headroom's Kompress model, INT8 ONNX) | `b1563631b35bfdcee37587ad530147497d820d4c` | `c47ddd764dec5cf91fd1f10cf69e5538dd2a49d913828da7f6a993931cc7904f` | Apache-2.0 (model card) |
| `answerdotai/ModernBERT-base` `tokenizer.json` | `8949b909ec900327062f0ebf497f51aef5e6f0c8` | `9fd55248d51d33976b324fc11592e28071da7d41e0e9401dfb7082e30574b7b1` | Apache-2.0 |
| `answerdotai/ModernBERT-base` `tokenizer_config.json` | same | `3cd2017ff46d0a527e5d39cae39272eccfa1f19bb9f89b05d166aab2e38354e2` | Apache-2.0 |
| `answerdotai/ModernBERT-base` `special_tokens_map.json` | same | `ea97ecdbcc73713039d8d64dbb05e3689495c96657fbd9a18f5bed381be81049` | Apache-2.0 |
| `answerdotai/ModernBERT-base` `config.json` | same | `1609d59e627c33eaed524b4f01e546d42e84190a079a5a5ded84b212c41c324f` | Apache-2.0 |
| tiktoken `o200k_base` BPE | tiktoken 0.14.0 | `446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d` | MIT (tiktoken) |
| tiktoken `cl100k_base` BPE | tiktoken 0.14.0 | `223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7` | MIT (tiktoken) |

## Python packages

110 distributions in the image (base: `python:3.13-slim`). **Bold** = pinned directly
in `requirements.txt`.

| Package | Version | Declared licence |
|---|---|---|
| agent-detector | 2.0.0 | MIT |
| aiohappyeyeballs | 2.7.1 | Python Software Foundation License |
| aiohttp | 3.14.5 | Apache-2.0 AND MIT |
| aiosignal | 1.4.0 | Apache Software License |
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| ast-grep-cli | 0.51.3 | MIT License |
| attrs | 26.1.0 | MIT |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.3 | MIT |
| click | 8.5.1 | BSD-3-Clause |
| **cryptography** | 46.0.5 | Apache-2.0 OR BSD-3-Clause |
| detect-installer | 0.2.1 | 0BSD |
| dnspython | 2.9.2 | ISC |
| email-validator | 2.4.0 | The Unlicense (Unlicense) |
| **fastapi** | 0.165.2 | MIT |
| fastapi-cli | 0.0.34 | MIT |
| fastapi-cloud-cli | 0.29.0 | MIT License |
| fastar | 0.12.0 | MIT |
| fastuuid | 0.14.0 | BSD License |
| filelock | 4.3.3 | MIT |
| flatbuffers | 25.12.19 | Apache Software License |
| frozenlist | 1.8.0 | Apache-2.0 |
| fsspec | 2026.9.0 | BSD-3-Clause |
| googleapis-common-protos | 1.76.0 | Apache-2.0 |
| h11 | 0.16.0 | MIT License |
| h2 | 4.4.1 | MIT |
| **headroom-ai** | 0.45.0 | Apache-2.0 |
| hf-xet | 1.8.0 | Apache-2.0 |
| hpack | 4.2.0 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.18.1 | BSD-3-Clause |
| httptools | 0.9.0 | MIT |
| **httpx** | 0.29.0 | BSD-3-Clause |
| httpx2 | 2.18.1 | BSD-3-Clause |
| **huggingface_hub** | 2.6.0 | Apache Software License |
| hyperframe | 6.1.0 | MIT License |
| idna | 3.21 | BSD-3-Clause |
| importlib_metadata | 8.9.0 | Apache-2.0 |
| Jinja2 | 3.1.6 | BSD License |
| jiter | 0.19.0 | MIT |
| jmespath | 1.1.0 | MIT License |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| kernels | 0.19.1 | Apache-2.0 |
| **litellm** | 1.112.3 | MIT |
| markdown-it-py | 4.3.0 | MIT License |
| MarkupSafe | 3.0.4 | BSD-3-Clause |
| mdurl | 0.1.2 | MIT License |
| multidict | 7.2.1 | Apache-2.0 |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| **onnxruntime** | 1.32.0 | MIT License |
| openai | 3.66.0 | Apache-2.0 |
| opentelemetry-api | 1.46.1 | Apache-2.0 |
| opentelemetry-exporter-http-transport | 0.67b1 | Apache-2.0 |
| opentelemetry-exporter-otlp-common | 0.67b1 | Apache-2.0 |
| opentelemetry-exporter-otlp-proto-common | 1.46.1 | Apache-2.0 |
| opentelemetry-exporter-otlp-proto-http | 1.46.1 | Apache-2.0 |
| opentelemetry-proto | 1.46.1 | Apache-2.0 |
| opentelemetry-sdk | 1.46.1 | Apache-2.0 |
| opentelemetry-semantic-conventions | 0.67b1 | Apache-2.0 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pip | 26.2.2 | MIT |
| propcache | 0.5.4 | Apache-2.0 |
| protobuf | 7.36.2 | 3-Clause BSD License |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-extra-types | 2.11.1 | MIT |
| pydantic-settings | 2.16.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| Pygments | 2.21.0 | BSD-2-Clause |
| python-dateutil | 2.9.0.post0 | BSD License; Apache Software License |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| python-multipart | 0.0.34 | Apache-2.0 |
| PyYAML | 6.0.4 | MIT License |
| **redis** | 6.4.0 | MIT |
| referencing | 0.37.0 | MIT |
| regex | 2026.12.6 | Apache-2.0 AND CNRI-Python |
| requests | 2.34.2 | Apache Software License |
| rich | 15.0.0 | MIT License |
| rich-toolkit | 0.20.6 | MIT |
| rignore | 0.8.1 | MIT |
| rpds-py | 2026.9.1 | MIT |
| safetensors | 0.8.0 | Apache Software License |
| sentry-sdk | 3.0.2 | MIT |
| shellingham | 1.5.4 | ISC License (ISCL) |
| six | 1.17.0 | MIT License |
| sniffio | 1.3.1 | MIT License; Apache Software License |
| starlette | 1.10.0 | BSD-3-Clause |
| **tiktoken** | 0.14.0 | MIT License |
| **tokenizers** | 0.23.3 | Apache Software License |
| tomlkit | 0.15.3 | MIT |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| **transformers** | 5.27.0 | Apache 2.0 License |
| truststore | 0.10.5 | MIT |
| typer | 0.29.3 | MIT |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| urllib3 | 2.8.0 | MIT |
| uvicorn | 0.56.0 | BSD-3-Clause |
| uvloop | 0.23.0 | Apache Software License; MIT License |
| watchfiles | 1.3.0 | MIT License |
| websockets | 17.4 | BSD-3-Clause |
| yarl | 1.25.1 | Apache-2.0 |
| zipp | 4.1.2 | MIT |

Weak-copyleft entries (MPL-2.0: `certifi`, `tqdm`) are used unmodified as installed
wheels. No GPL or AGPL packages are present.
