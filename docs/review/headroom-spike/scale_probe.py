"""How compress() latency scales with one long single-line message (W4 spike fail-open check)."""
import json, random, sys, time
from headroom import compress
r = random.Random(1)
words = "alpha beta gamma delta order refund status shipped late error ok".split()
for kind in sys.argv[1].split(","):
    for kb in (50, 200, 500, 1000):
        n = kb * 1000
        if kind == "repeat":
            s = "x" * n
        elif kind == "base64":
            import base64
            s = base64.b64encode(r.randbytes(n * 3 // 4)).decode()[:n]
        elif kind == "rule":  # a log with long separator lines (100-char "=" rules every 5 lines)
            s = "\n".join(("=" * 100) if i % 5 == 0 else f"line {i} status ok" for i in range(n // 40))[:n]
        elif kind == "words":
            s = " ".join(r.choice(words) for _ in range(n // 6))[:n]
        else:  # minified JSON array on one line
            s = json.dumps([{"id": i, "v": r.choice(words)} for i in range(n // 25)], separators=(",", ":"))[:n]
        t = time.perf_counter()
        res = compress([{"role": "user", "content": s}], model="gpt-4o", compress_user_messages=True)
        print(f"{kind:7s} {kb:5d} KB  {1000 * (time.perf_counter() - t):9.0f} ms  saved={res.tokens_saved}", flush=True)
