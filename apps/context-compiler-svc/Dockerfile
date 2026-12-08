# RunLedger Context Compiler with the Headroom stage (W4).
#
# Everything Headroom would fetch on first use is baked at build time, pinned by revision
# and checked by SHA-256 (docker/bake_models.py), so the running container needs no
# network: tiktoken BPE files, the Kompress INT8 ONNX model and the ModernBERT tokenizer.
# The runtime env below turns off every Headroom/Hugging Face network path the spike found.
# Upgrade policy: docs/optimization/headroom.mdx.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TIKTOKEN_CACHE_DIR=/opt/runledger/tiktoken \
    HF_HOME=/opt/runledger/hf \
    HEADROOM_WORKSPACE_DIR=/tmp/headroom \
    TRANSFORMERS_VERBOSITY=error

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && find /usr/local/lib/python3.13 -name '__pycache__' -prune -exec rm -rf {} + \
 && find /usr/local/lib/python3.13/site-packages -path '*/tests/*' -name '*.py' -delete

COPY docker/bake_models.py /tmp/bake_models.py
# Bake and verify (revisions and SHA-256 pins live in bake_models.py and match
# headroom-ai 0.45.0's onnx_runtime._PINNED_REVISIONS), then prove the cache is
# enough: load Kompress with downloads refused.
RUN HEADROOM_TELEMETRY=off HEADROOM_BEACON=off DO_NOT_TRACK=1 \
    python /tmp/bake_models.py \
 && HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HEADROOM_OFFLINE=1 HEADROOM_TELEMETRY=off \
    python -c "from headroom.transforms.kompress_compressor import warm_kompress_model as w; assert w(allow_download=False), 'Kompress did not load from the baked cache'" \
 && rm -rf /tmp/bake_models.py /tmp/headroom /root/.cache "$HF_HOME/xet" \
 && find "$HF_HOME" -name '*.lock' -delete \
 && chmod -R a+rX /opt/runledger

# Runtime: no egress. Keep in step with headroom_selfcheck.OFFLINE_ENV, docker-compose.yml
# and the Helm values (optimizationServices.context-compiler.env).
ENV HEADROOM_OFFLINE=1 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HEADROOM_TELEMETRY=off \
    HEADROOM_BEACON=off \
    DO_NOT_TRACK=1

# All top-level modules (app.py and its stage modules, the self-check, the entrypoint).
COPY *.py THIRD_PARTY_LICENSES.md ./

# Non-root, matching the Helm podSecurityContext (uid 1000).
RUN useradd --uid 1000 --no-create-home --home-dir /tmp runledger
USER 1000

EXPOSE 8103

CMD ["python", "serve.py"]
