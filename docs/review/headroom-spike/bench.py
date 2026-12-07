"""W4 spike benchmark: tokens saved, added latency, peak memory and answer quality.

Stages (each reads the previous stage's output from --work, a scratch directory):

  compress  run every method on every corpus case; record tiktoken o200k token counts
            before/after, per-call latency (warm, repeated) and the forwarded messages
  answer    ask a local Ollama model (default qwen3.5:9b, thinking off) the case's question
            over each method's forwarded messages
  judge     score each answer two ways: deterministic (every expected needle string present)
            and an LLM judge (default llama3.2:3b) against the reference answer
  memory    peak RSS of a fresh process that runs one method over the whole corpus
  report    aggregate into results/summary.json

Example:
  python bench.py compress --work $SCRATCH/out
  python bench.py answer   --work $SCRATCH/out
  python bench.py judge    --work $SCRATCH/out
  python bench.py report   --work $SCRATCH/out
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
CORPUS = HERE / "corpus" / "corpus.json"
RESULTS = HERE / "results"
OLLAMA = "http://localhost:11434"
PREFLIGHT_TIMEOUT_S = 5.0  # CONTEXT_COMPILER_TIMEOUT_SECONDS default in the API client

_enc = None


def tok_text(s: str) -> int:
    global _enc
    if _enc is None:
        import tiktoken
        _enc = tiktoken.get_encoding("o200k_base")
    return len(_enc.encode(s, disallowed_special=()))


def content_text(c) -> str:
    if c is None:
        return ""
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        out = []
        for b in c:
            if isinstance(b, dict):
                t = b.get("text") if isinstance(b.get("text"), str) else b.get("content")
                out.append(t if isinstance(t, str) else json.dumps(b))
            else:
                out.append(str(b))
        return "\n".join(out)
    return str(c)


def count_messages(msgs: list[dict]) -> int:
    n = 0
    for m in msgs:
        n += 4 + tok_text(content_text(m.get("content")))
        if m.get("tool_calls"):
            n += tok_text(json.dumps(m["tool_calls"]))
    return n


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def load_corpus() -> list[dict]:
    return json.loads(CORPUS.read_text(encoding="utf-8"))


# ── compress ─────────────────────────────────────────────────────────────────
def cmd_compress(a) -> None:
    import methods
    work = Path(a.work)
    cases = load_corpus()
    names = a.methods.split(",") if a.methods else methods.METHODS
    if any(n.startswith("hr_") for n in names):
        t = time.perf_counter()
        ok = methods.warm_kompress()
        print(f"kompress warm={ok} in {time.perf_counter() - t:.1f}s", flush=True)
    for name in names:
        fn = methods.make(name)
        reps = a.rl_reps if name.startswith("rl_") else a.reps
        (work / name).mkdir(parents=True, exist_ok=True)
        for c in cases:
            req = {"messages": c["messages"], "tools": c.get("tools")}
            if not name.startswith("rl_"):
                fn(req)  # warm-up call, not timed (first call per shape builds caches)
            lat, out, note = [], None, None
            for _ in range(reps):
                t = time.perf_counter()
                try:
                    out, note = fn(req)
                    err = None
                except Exception as exc:  # a method that raises is recorded, not fatal
                    out, note, err = c["messages"], {}, repr(exc)
                lat.append((time.perf_counter() - t) * 1000)
            before, after = count_messages(c["messages"]), count_messages(out)
            rec = {"id": c["id"], "family": c["family"], "method": name, "before": before,
                   "after": after, "latency_ms": lat, "note": note, "error": err, "messages": out}
            (work / name / f"{c['id']}.json").write_text(json.dumps(rec, default=str), encoding="utf-8")
            print(f"{name:17s} {c['id']:26s} {before:6d}->{after:6d} "
                  f"({100 * (before - after) / before:5.1f}%) p50={statistics.median(lat):8.1f}ms", flush=True)


# ── answer ───────────────────────────────────────────────────────────────────
def to_ollama(msgs: list[dict]) -> list[dict]:
    out = []
    for m in msgs:
        role = m.get("role")
        om = {"role": role if role in ("system", "user", "assistant", "tool") else "user",
              "content": content_text(m.get("content"))}
        if m.get("tool_calls"):
            calls = []
            for tc in m["tool_calls"]:
                fnc = tc.get("function", {})
                args = fnc.get("arguments") or "{}"
                try:
                    args = json.loads(args) if isinstance(args, str) else args
                except ValueError:
                    args = {"raw": args}
                calls.append({"function": {"name": fnc.get("name", ""), "arguments": args}})
            om["tool_calls"] = calls
        out.append(om)
    return out


def ollama_chat(model: str, msgs: list[dict], think: bool = False, num_ctx: int = 65536) -> str:
    body = {"model": model, "messages": msgs, "stream": False, "think": think,
            "options": {"temperature": 0, "seed": 7, "num_ctx": num_ctx, "num_predict": 200}}
    req = urllib.request.Request(f"{OLLAMA}/api/chat", data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read())["message"]["content"].strip()


def cmd_answer(a) -> None:
    work = Path(a.work)
    for mdir in sorted(p for p in work.iterdir() if p.is_dir()):
        if a.methods and mdir.name not in a.methods.split(","):
            continue
        for f in sorted(mdir.glob("*.json")):
            rec = json.loads(f.read_text(encoding="utf-8"))
            if rec.get("answer") is not None and not a.force:
                continue
            msgs = to_ollama(rec["messages"])
            msgs[-1]["content"] += "\n\n(Answer in one or two sentences, using only the conversation above.)"
            t = time.perf_counter()
            rec["answer"] = ollama_chat(a.answer_model, msgs)
            rec["answer_s"] = round(time.perf_counter() - t, 2)
            f.write_text(json.dumps(rec, default=str), encoding="utf-8")
            print(f"{rec['method']:17s} {rec['id']:26s} {rec['answer_s']:5.1f}s {rec['answer'][:90]!r}", flush=True)


# ── judge ────────────────────────────────────────────────────────────────────
JUDGE_PROMPT = """You are grading an answer against a reference answer.
Question: {q}
Reference answer: {ref}
Candidate answer: {ans}

Is the candidate answer correct, meaning it states the same key facts as the reference (wording may differ; extra detail is fine; missing or wrong key facts are not)?
Reply with exactly one word: CORRECT or INCORRECT."""


def norm(s: str) -> str:
    return " ".join(s.lower().replace(",", "").replace("$", "").split())


def cmd_judge(a) -> None:
    work = Path(a.work)
    cases = {c["id"]: c for c in load_corpus()}
    for mdir in sorted(p for p in work.iterdir() if p.is_dir()):
        for f in sorted(mdir.glob("*.json")):
            rec = json.loads(f.read_text(encoding="utf-8"))
            key = a.judge_key
            if rec.get("answer") is None or (rec.get(key) is not None and not a.force):
                continue
            c = cases[rec["id"]]
            ans = norm(rec["answer"])
            rec["exact"] = all(norm(x) in ans for x in c["answers"])
            body = {"model": a.judge_model, "stream": False, "think": False,
                    "options": {"temperature": 0, "seed": 1, "num_predict": 5},
                    "prompt": JUDGE_PROMPT.format(q=c["question"], ref=c["reference"], ans=rec["answer"])}
            req = urllib.request.Request(f"{OLLAMA}/api/generate", data=json.dumps(body).encode(),
                                         headers={"content-type": "application/json"})
            with urllib.request.urlopen(req, timeout=300) as r:
                verdict = json.loads(r.read())["response"].strip().upper()
            rec[key] = verdict.startswith("CORRECT")
            f.write_text(json.dumps(rec, default=str), encoding="utf-8")
            print(f"{rec['method']:17s} {rec['id']:26s} exact={rec['exact']!s:5s} {key}={rec[key]!s:5s}", flush=True)


# ── memory ───────────────────────────────────────────────────────────────────
def cmd_memory(a) -> None:
    if a.child:
        import gc
        import os

        try:
            import psutil
            proc = psutil.Process(os.getpid())

            def rss() -> int:
                return proc.memory_info().rss
        except ImportError:  # the Linux spike image has no psutil
            def rss() -> int:
                with open("/proc/self/statm") as f:
                    return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")

        def peak() -> int:
            if sys.platform == "win32":
                return proc.memory_info().peak_wset
            import resource
            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024

        import methods
        cases = load_corpus()
        count_messages(cases[0]["messages"])  # tiktoken loaded in the baseline
        base_rss = rss()
        fn = methods.make(a.child)
        if a.child.startswith("hr_") and a.child not in ("hr_nok", "hr_agent"):
            methods.warm_kompress()
        for c in cases:
            fn({"messages": c["messages"], "tools": c.get("tools")})
        gc.collect()
        print(json.dumps({"method": a.child, "baseline_rss_mb": round(base_rss / 2**20, 1),
                          "peak_mb": round(peak() / 2**20, 1),
                          "added_peak_mb": round((peak() - base_rss) / 2**20, 1)}))
        return
    names = a.methods.split(",") if a.methods else [m for m in __import__("methods").METHODS if m != "none"]
    out = []
    for n in names:
        r = subprocess.run([sys.executable, __file__, "memory", "--child", n], capture_output=True, text=True)
        line = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
        out.append(json.loads(line[-1]) if line else {"method": n, "error": r.stderr[-400:]})
        print(out[-1], flush=True)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"memory-{a.tag}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


# ── report ───────────────────────────────────────────────────────────────────
def cmd_report(a) -> None:
    work = Path(a.work)
    recs = [json.loads(f.read_text(encoding="utf-8")) for f in work.glob("*/*.json")]
    by_m: dict[str, list] = {}
    for r in recs:
        by_m.setdefault(r["method"], []).append(r)
    summary = {"methods": {}, "per_case": []}
    for m, rs in by_m.items():
        lat = [x for r in rs for x in r["latency_ms"]]
        before, after = sum(r["before"] for r in rs), sum(r["after"] for r in rs)
        fam: dict[str, dict] = {}
        for r in rs:
            f = fam.setdefault(r["family"], {"before": 0, "after": 0, "exact": 0, "judge": 0, "judge9b": 0,
                                             "n": 0, "lat": []})
            f["before"] += r["before"]
            f["after"] += r["after"]
            f["n"] += 1
            f["exact"] += int(bool(r.get("exact")))
            f["judge"] += int(bool(r.get("judge")))
            f["judge9b"] += int(bool(r.get("judge9b")))
            f["lat"] += r["latency_ms"]
        over = sum(1 for r in rs if statistics.median(r["latency_ms"]) > PREFLIGHT_TIMEOUT_S * 1000)
        # Savings that survive the API client's 5 s timeout (a slower compile fails open).
        eff_after = sum(r["before"] if statistics.median(r["latency_ms"]) > PREFLIGHT_TIMEOUT_S * 1000
                        else r["after"] for r in rs)
        summary["methods"][m] = {
            "cases": len(rs), "tokens_before": before, "tokens_after": after,
            "saved_pct": round(100 * (before - after) / before, 1),
            "mean_case_saved_pct": round(statistics.mean(100 * (r["before"] - r["after"]) / r["before"] for r in rs), 1),
            "saved_pct_within_5s": round(100 * (before - eff_after) / before, 1),
            "cases_over_5s": over,
            "p50_ms": round(pct(lat, 0.5), 2), "p99_ms": round(pct(lat, 0.99), 2),
            "max_ms": round(max(lat), 2), "samples": len(lat),
            "exact": sum(int(bool(r.get("exact"))) for r in rs),
            "judge": sum(int(bool(r.get("judge"))) for r in rs),
            "judge9b": sum(int(bool(r.get("judge9b"))) for r in rs),
            "errors": sum(1 for r in rs if r.get("error")),
            "families": {k: {"saved_pct": round(100 * (v["before"] - v["after"]) / v["before"], 1),
                             "exact": v["exact"], "judge": v["judge"], "judge9b": v["judge9b"], "n": v["n"],
                             "p50_ms": round(pct(v["lat"], 0.5), 2), "p99_ms": round(pct(v["lat"], 0.99), 2)}
                         for k, v in sorted(fam.items())},
        }
    for r in sorted(recs, key=lambda r: (r["id"], r["method"])):
        summary["per_case"].append({k: r.get(k) for k in ("id", "family", "method", "before", "after",
                                                           "exact", "judge", "judge9b", "answer", "error")}
                                   | {"p50_ms": round(statistics.median(r["latency_ms"]), 2),
                                      "transforms": (r.get("note") or {}).get("transforms"),
                                      "dropped": (r.get("note") or {}).get("dropped")})
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    hdr = f"{'method':17s} {'saved%':>7s} {'<=5s%':>6s} {'p50ms':>9s} {'p99ms':>9s} {'exact':>6s} {'judge':>6s} {'j9b':>6s}"
    print(hdr)
    for m in sorted(summary["methods"]):
        s = summary["methods"][m]
        print(f"{m:17s} {s['saved_pct']:7.1f} {s['saved_pct_within_5s']:6.1f} {s['p50_ms']:9.1f} {s['p99_ms']:9.1f} "
              f"{s['exact']:3d}/{s['cases']:<2d} {s['judge']:3d}/{s['cases']:<2d} {s['judge9b']:3d}/{s['cases']:<2d}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["compress", "answer", "judge", "memory", "report"])
    ap.add_argument("--work", default=str(HERE / "_work"))
    ap.add_argument("--methods", default="")
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--rl-reps", type=int, default=3)
    ap.add_argument("--answer-model", default="qwen3.5:9b")
    ap.add_argument("--judge-model", default="llama3.2:3b")
    ap.add_argument("--judge-key", default="judge", help="record field for this judge's verdict")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--child", default="")
    ap.add_argument("--tag", default="local")
    a = ap.parse_args()
    {"compress": cmd_compress, "answer": cmd_answer, "judge": cmd_judge,
     "memory": cmd_memory, "report": cmd_report}[a.stage](a)


if __name__ == "__main__":
    main()
