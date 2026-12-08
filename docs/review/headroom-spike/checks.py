"""W4 spike checks: message formats, prefix-cache stability, fail-open, CCR store.

Run inside the spike image (offline, Linux):
  docker run --rm --network none -v <this dir>:/spike w4spike/cc-hrk python /spike/checks.py all

  formats   OpenAI and Anthropic request shapes survive compress(): roles, tool-call ids and
            pairing, content-block types, cache_control markers; savings per format
  cache     an 8-turn agent session, OpenAI and Anthropic shapes. For each strategy: tokens
            forwarded, and the byte-identical prefix shared with the previous turn's forwarded
            request (what a provider prefix cache can hit). Billed input is estimated with
            Anthropic's prompt-cache multipliers (read 0.1x, 5-minute write 1.25x).
  failopen  malformed inputs: no exception escapes, output is the input or a valid request
  ccr       what the CCR store keeps for a compressed request, and how retrieval is keyed
"""

from __future__ import annotations

import copy
import json
import os
import random
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bench import count_messages  # noqa: E402

from headroom import compress  # noqa: E402

MODEL = "gpt-4o"
OUT: dict = {}


def rows(n: int, seed: int) -> list[dict]:
    r = random.Random(seed)
    return [{"id": f"A-{seed}{i:04d}", "status": r.choice(["ok", "ok", "ok", "late"]),
             "amount": round(r.uniform(5, 500), 2), "region": r.choice(["eu", "us", "apac"])}
            for i in range(n)]


def log(n: int, seed: int) -> str:
    r = random.Random(seed)
    return "\n".join(f"2026-12-02T09:{i // 60 % 60:02d}:{i % 60:02d}Z INFO svc-{r.randint(1, 4)} "
                     f"req={r.randint(10**6, 10**7)} status=200 ms={r.randint(5, 90)}" for i in range(n))


# ── formats ──────────────────────────────────────────────────────────────────
def openai_req() -> list[dict]:
    return [
        {"role": "system", "content": "You are an ops agent."},
        {"role": "user", "content": "Find late orders."},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "orders", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "call_1", "content": json.dumps(rows(300, 1))},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_2", "type": "function", "function": {"name": "logs", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "call_2", "content": log(600, 2)},
        {"role": "user", "content": "Which orders are late?"},
    ]


def anthropic_req() -> list[dict]:
    return [
        {"role": "user", "content": [{"type": "text", "text": "Find late orders."}]},
        {"role": "assistant", "content": [{"type": "text", "text": "Checking."},
                                          {"type": "tool_use", "id": "toolu_1", "name": "orders", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1",
                                      "content": json.dumps(rows(300, 1))}]},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_2", "name": "logs", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_2",
                                      "content": [{"type": "text", "text": log(600, 2)}],
                                      "cache_control": {"type": "ephemeral"}},
                                     {"type": "text", "text": "Which orders are late?"}]},
    ]


def shape(msgs: list[dict]) -> list:
    out = []
    for m in msgs:
        c = m.get("content")
        blocks = ([(b.get("type"), b.get("id") or b.get("tool_use_id"), "cache_control" in b) for b in c]
                  if isinstance(c, list) else type(c).__name__)
        out.append((m.get("role"), m.get("tool_call_id"),
                    [t["id"] for t in m.get("tool_calls") or []], blocks))
    return out


def check_formats() -> None:
    res = {}
    for name, req in (("openai", openai_req()), ("anthropic", anthropic_req())):
        for mode, kw in (("token", {}), ("agent", {"mode": "agent"})):
            r = compress(copy.deepcopy(req), model=MODEL, **kw)
            res[f"{name}/{mode}"] = {
                "shape_preserved": shape(r.messages) == shape(req),
                "tokens_before": r.tokens_before, "tokens_after": r.tokens_after,
                "saved_pct": round(100 * r.tokens_saved / max(1, r.tokens_before), 1),
                "transforms": r.transforms_applied, "lossless": r.lossless,
            }
    OUT["formats"] = res


# ── cache stability ──────────────────────────────────────────────────────────
def session(fmt: str, turns: int = 8) -> list[list[dict]]:
    """Requests of a growing agent session: each turn adds a tool call and its result."""
    reqs = []
    if fmt == "openai":
        msgs = [{"role": "system", "content": "You are an ops agent."},
                {"role": "user", "content": "Investigate the late orders and the log errors."}]
        for t in range(turns):
            payload = json.dumps(rows(150, 10 + t)) if t % 2 == 0 else log(400, 10 + t)
            msgs = msgs + [
                {"role": "assistant", "content": None, "tool_calls": [
                    {"id": f"call_{t}", "type": "function", "function": {"name": "fetch", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": f"call_{t}", "content": payload}]
            reqs.append(copy.deepcopy(msgs))
    else:
        msgs = [{"role": "user", "content": "Investigate the late orders and the log errors."}]
        for t in range(turns):
            payload = json.dumps(rows(150, 10 + t)) if t % 2 == 0 else log(400, 10 + t)
            msgs = msgs + [
                {"role": "assistant", "content": [{"type": "tool_use", "id": f"toolu_{t}", "name": "fetch", "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"toolu_{t}", "content": payload}]}]
            reqs.append(copy.deepcopy(msgs))
    return reqs


QUESTIONS = ["Which orders are late?", "Any errors from svc-3?", "Total amount for region eu?",
             "Which requests took over 80 ms?", "List apac orders over 400.", "Slowest request id?",
             "Any orders from A-16 late?", "How many requests did svc-1 serve?"]


def chat_session(fmt: str, turns: int = 8) -> list[list[dict]]:
    """A chat agent: every turn the user asks a NEW question, then a tool call answers it.
    SmartCrusher scores items against the latest user question, so this tests whether
    earlier tool outputs re-compress to the same bytes when the question changes."""
    reqs: list[list[dict]] = []
    msgs: list[dict] = ([{"role": "system", "content": "You are an ops agent."}] if fmt == "openai" else [])
    for t in range(turns):
        payload = json.dumps(rows(150, 10 + t)) if t % 2 == 0 else log(400, 10 + t)
        if t:
            msgs = msgs + [{"role": "assistant", "content": f"Answer {t}."}]
        if fmt == "openai":
            msgs = msgs + [{"role": "user", "content": QUESTIONS[t]},
                           {"role": "assistant", "content": None, "tool_calls": [
                               {"id": f"call_{t}", "type": "function", "function": {"name": "fetch", "arguments": "{}"}}]},
                           {"role": "tool", "tool_call_id": f"call_{t}", "content": payload}]
        else:
            msgs = msgs + [{"role": "user", "content": QUESTIONS[t]},
                           {"role": "assistant", "content": [{"type": "tool_use", "id": f"toolu_{t}", "name": "fetch", "input": {}}]},
                           {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"toolu_{t}", "content": payload}]}]
        reqs.append(copy.deepcopy(msgs))
    return reqs


def common_prefix_msgs(a: list[dict], b: list[dict]) -> int:
    n = 0
    for x, y in zip(a, b):
        if json.dumps(x, sort_keys=True) != json.dumps(y, sort_keys=True):
            break
        n += 1
    return n


def frozen_for(msgs: list[dict]) -> int:
    """HEADROOM_MODE=cache's per-request rule (_strict_previous_turn_frozen_count)."""
    return len(msgs) - 1 if msgs and msgs[-1].get("role") == "user" else len(msgs)


def run_strategy(name: str, reqs: list[list[dict]]) -> dict:
    forwarded: list[list[dict]] = []
    prev_fwd: list[dict] | None = None
    raw_total = fwd_total = billed = 0.0
    stable_turns = 0
    for msgs in reqs:
        if name == "none":
            fwd = msgs
        elif name == "token":
            fwd = compress(copy.deepcopy(msgs), model=MODEL, compress_user_messages=True).messages
        elif name == "agent":
            fwd = compress(copy.deepcopy(msgs), model=MODEL, mode="agent", compress_user_messages=True).messages
        elif name == "cache_stateless":
            fwd = compress(copy.deepcopy(msgs), model=MODEL, compress_user_messages=True,
                           frozen_message_count=frozen_for(msgs)).messages
        elif name == "cache_replay":
            # What the proxy does with its per-session store: replay the previous turn's
            # forwarded bytes for the prefix, compress only the messages added since.
            k = len(prev_fwd) if prev_fwd is not None else 0
            out = compress(copy.deepcopy(msgs), model=MODEL, compress_user_messages=True,
                           frozen_message_count=k).messages
            fwd = (prev_fwd or []) + out[k:]
        else:
            raise ValueError(name)
        raw = count_messages(msgs)
        tok = count_messages(fwd)
        cp = common_prefix_msgs(prev_fwd, fwd) if prev_fwd is not None else 0
        cached = count_messages(fwd[:cp]) if cp else 0
        if prev_fwd is not None and cp == len(prev_fwd):
            stable_turns += 1
        # Billed input units: cached prefix at 0.1x, the rest written to cache at 1.25x.
        billed += 0.1 * cached + 1.25 * (tok - cached)
        raw_total += raw
        fwd_total += tok
        prev_fwd = fwd
        forwarded.append(fwd)
    return {"raw_tokens": int(raw_total), "forwarded_tokens": int(fwd_total),
            "saved_pct": round(100 * (raw_total - fwd_total) / raw_total, 1),
            "prefix_stable_turns": f"{stable_turns}/{len(reqs) - 1}",
            "billed_units": round(billed), "deterministic": determinism(name, reqs)}


def determinism(name: str, reqs: list[list[dict]]) -> bool | None:
    if name in ("none", "cache_replay"):
        return None
    msgs = reqs[-1]
    kw = {"compress_user_messages": True}
    if name == "agent":
        kw["mode"] = "agent"
    if name == "cache_stateless":
        kw["frozen_message_count"] = frozen_for(msgs)
    a = compress(copy.deepcopy(msgs), model=MODEL, **kw).messages
    b = compress(copy.deepcopy(msgs), model=MODEL, **kw).messages
    return json.dumps(a) == json.dumps(b)


def check_cache() -> None:
    res = {}
    for fmt in ("openai", "anthropic", "openai_chat", "anthropic_chat"):
        reqs = session(fmt) if "_" not in fmt else chat_session(fmt.split("_")[0])
        res[fmt] = {s: run_strategy(s, reqs) for s in ("none", "token", "agent", "cache_stateless", "cache_replay")}
        base = res[fmt]["none"]["billed_units"]
        for s in res[fmt].values():
            s["billed_vs_none_pct"] = round(100 * (s["billed_units"] - base) / base, 1)
    OUT["cache"] = res


# ── fail-open ────────────────────────────────────────────────────────────────
FAILOPEN_TIMEOUT_S = 60


def _failopen_child(msgs: list, q) -> None:
    t = time.perf_counter()
    try:
        r = compress(copy.deepcopy(msgs), model=MODEL, compress_user_messages=True)
        q.put({"raised": None, "hung": False, "ms": round((time.perf_counter() - t) * 1000, 1),
               "unchanged": r.messages == msgs, "saved": r.tokens_saved,
               "transforms": r.transforms_applied[:3]})
    except Exception as exc:  # what we are checking for
        q.put({"raised": f"{type(exc).__name__}: {str(exc)[:120]}", "hung": False,
               "ms": round((time.perf_counter() - t) * 1000, 1)})


def check_failopen() -> None:
    big = "x" * 2_000_000
    cases = {
        "content_none": [{"role": "user", "content": None}],
        "content_int": [{"role": "user", "content": 42}],
        "unknown_role": [{"role": "wizard", "content": log(300, 1)}],
        "missing_role": [{"content": log(300, 1)}],
        "non_dict_message": ["just a string", {"role": "user", "content": "hi"}],
        "tool_without_call": [{"role": "tool", "tool_call_id": "nope", "content": json.dumps(rows(200, 1))}],
        "bad_tool_calls": [{"role": "assistant", "content": None, "tool_calls": "oops"},
                           {"role": "tool", "content": json.dumps(rows(200, 2))}],
        "truncated_json": [{"role": "tool", "tool_call_id": "c", "content": json.dumps(rows(300, 3))[:-40]}],
        "binary_like": [{"role": "tool", "tool_call_id": "c", "content": bytes(range(256)).decode("latin-1") * 200}],
        "image_block": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 50000}},
                                                     {"type": "text", "text": "what is this?"}]}],
        "huge_single_line": [{"role": "user", "content": big}],
        "deep_nesting": [{"role": "tool", "tool_call_id": "c", "content": "[" * 5000 + "]" * 5000}],
        "empty_list": [],
    }
    res = {}
    import multiprocessing as mp
    only = os.environ.get("FAILOPEN_ONLY")
    for name, msgs in cases.items():
        if only and name != only:
            continue
        # Each case runs in a child process with a hard timeout, so a hang is a result.
        q: mp.Queue = mp.Queue()
        p = mp.Process(target=_failopen_child, args=(msgs, q))
        t = time.perf_counter()
        p.start()
        p.join(FAILOPEN_TIMEOUT_S)
        if p.is_alive():
            p.kill()
            res[name] = {"raised": None, "hung": True, "ms": round((time.perf_counter() - t) * 1000)}
        else:
            res[name] = q.get() if not q.empty() else {"raised": f"child exit {p.exitcode}"}
        print(f"failopen {name}: {res[name]}", file=sys.stderr, flush=True)
    OUT["failopen"] = res


# ── CCR ──────────────────────────────────────────────────────────────────────
def check_ccr() -> None:
    from headroom.cache import compression_store as cs
    msgs = openai_req()
    r = compress(copy.deepcopy(msgs), model=MODEL, compress_user_messages=True)
    markers = [m["content"][-160:] for m in r.messages if isinstance(m.get("content"), str)
               and ("hash=" in m["content"] or "<<ccr:" in m["content"])]
    db = Path(os.environ.get("HEADROOM_WORKSPACE_DIR", "")) / "ccr_store.db"
    info: dict = {"markers_sample": markers[:2], "db_path": str(db), "db_exists": db.exists()}
    if db.exists():
        con = sqlite3.connect(db)
        info["columns"] = [c[1] for c in con.execute("pragma table_info(ccr_entries)")]
        row = con.execute("select hash, entry_json, ttl from ccr_entries limit 1").fetchone()
        if row:
            entry = json.loads(row[1])
            info["entry_fields"] = list(entry)
            info["original_stored_plaintext"] = isinstance(entry.get("original_content"), str) and len(entry["original_content"]) > 0
            info["ttl_s"] = row[2]
            import hashlib
            info["hash_is_sha256_prefix_of_original"] = (
                hashlib.sha256(entry["original_content"].encode()).hexdigest()[:24] == row[0])
        info["file_mode"] = oct(db.stat().st_mode & 0o777)
    info["request_scoped_store_hook"] = hasattr(cs, "set_request_compression_store")
    OUT["ccr"] = info


def main() -> None:
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    for name, fn in (("formats", check_formats), ("cache", check_cache), ("failopen", check_failopen),
                     ("ccr", check_ccr)):
        if what == "all" or name in what.split(","):
            fn()
    text = json.dumps(OUT, indent=1, default=str)
    print(text)
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
