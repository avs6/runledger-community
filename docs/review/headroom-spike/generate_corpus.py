"""Build the W4 spike corpus: synthetic requests in RunLedger gateway traffic shapes.

Five content families, six cases each (30 eval items). Every case is an
OpenAI-format `messages` list whose final user turn asks a question whose
answer is a "needle" placed in the bulk of the context (never only at the head
or tail, which is where head+tail truncation keeps text). Nothing is copied
from a real stack; shapes follow examples/ (support agent with order/refund
tools, SRE log triage, coding agent diffs, planning chats, policy docs).

  tool_json   role=tool JSON outputs from agent runs (arrays of records, nested objects)
  search_logs search results, app/nginx/CI logs, grep output
  diff_html   unified diffs and HTML pages
  long_chat   long multi-turn chats, some with interleaved tool calls
  prose       long natural-language documents

Filler prose for `prose` and `long_chat` is written once by a local Ollama
model and cached in corpus/prose_cache.json (committed), so the corpus is
reproducible without Ollama. Everything else is generated from a fixed seed.

Usage:
  python generate_corpus.py                 # writes corpus/corpus.json
  python generate_corpus.py --refresh-prose # regenerate the prose cache via Ollama
"""

from __future__ import annotations

import json
import random
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "corpus"
PROSE_CACHE = OUT / "prose_cache.json"
OLLAMA = "http://localhost:11434/api/generate"
PROSE_MODEL = "llama3.2:3b"

SYSTEM_SUPPORT = (
    "You are the support agent for Acme Outfitters. Use the tools to look up orders, "
    "refunds and shipments. Answer briefly and only from tool results and the conversation."
)
SYSTEM_SRE = "You are an SRE assistant. Answer from the logs and tool output provided. Be precise."
SYSTEM_CODE = "You are a coding assistant reviewing changes in the runledger repository."
SYSTEM_GENERIC = "You are a helpful assistant. Answer from the provided context."

PROSE_TOPICS = {
    "refund_policy": "an internal customer refund and returns policy for an outdoor retailer",
    "meeting_notes": "weekly engineering sync meeting notes about an API gateway project",
    "design_doc": "a design document for storing and retaining audit logs in a SaaS platform",
    "contract": "a master services agreement between a software vendor and an enterprise customer",
    "research": "a summary of a user research study about how developers debug AI agents",
    "postmortem": "an incident postmortem for a payment service outage",
    "support_chat": "a customer support conversation about a delayed hiking gear order",
    "pairing_chat": "a pair-programming conversation about adding a job queue to a Python web service",
    "planning_chat": "a planning conversation about monthly AI spend and budgets for several workflows",
}


# ── prose cache ───────────────────────────────────────────────────────────────
def _ollama(prompt: str, seed: int) -> str:
    body = json.dumps({"model": PROSE_MODEL, "prompt": prompt, "stream": False,
                       "options": {"temperature": 0.8, "seed": seed, "num_predict": 900}}).encode()
    req = urllib.request.Request(OLLAMA, data=body, headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())["response"].strip()


def refresh_prose() -> None:
    cache: dict[str, list[str]] = {}
    for key, topic in PROSE_TOPICS.items():
        paras: list[str] = []
        for i in range(10):
            text = _ollama(
                f"Write four detailed, realistic paragraphs of {topic}. Section {i + 1} of 10. "
                "Use concrete but invented names, numbers and dates. No headings, no lists, "
                "no preamble, just the paragraphs.", seed=1000 + i)
            paras += [p.strip() for p in text.split("\n") if len(p.strip()) > 120]
        cache[key] = paras
        print(f"  {key}: {len(paras)} paragraphs", file=sys.stderr)
    OUT.mkdir(exist_ok=True)
    PROSE_CACHE.write_text(json.dumps(cache, indent=1), encoding="utf-8")


def prose(key: str, n: int, rng: random.Random) -> list[str]:
    paras = json.loads(PROSE_CACHE.read_text(encoding="utf-8"))[key]
    out = list(paras)
    rng.shuffle(out)
    while len(out) < n:
        out += out
    return out[:n]


def mid_insert(parts: list[str], needle: str, rng: random.Random) -> list[str]:
    i = rng.randint(int(len(parts) * 0.35), int(len(parts) * 0.65))
    return parts[:i] + [needle] + parts[i:]


def case(cid: str, family: str, messages: list[dict], question: str, answers: list[str],
         reference: str, tools: list | None = None) -> dict:
    messages = messages + [{"role": "user", "content": question}]
    return {"id": cid, "family": family, "messages": messages, "tools": tools,
            "question": question, "answers": answers, "reference": reference}


def tool_turn(call_id: str, name: str, args: dict, payload) -> list[dict]:
    return [
        {"role": "assistant", "content": None, "tool_calls": [{"id": call_id, "type": "function",
         "function": {"name": name, "arguments": json.dumps(args)}}]},
        {"role": "tool", "tool_call_id": call_id,
         "content": payload if isinstance(payload, str) else json.dumps(payload, indent=1)},
    ]


TOOLS = [{"type": "function", "function": {"name": n, "description": d, "parameters": {"type": "object"}}}
         for n, d in [("list_orders", "List orders"), ("get_shipments", "Shipments for orders"),
                      ("get_invoices", "Invoices"), ("get_tickets", "Support tickets"),
                      ("query_metrics", "Time series metrics"), ("kubectl", "Run kubectl"),
                      ("search_issues", "Search issues"), ("get_flags", "Feature flags"),
                      ("sql", "Run a read-only SQL query"), ("web_search", "Search the web"),
                      ("read_logs", "Read logs"), ("grep", "Search the codebase"),
                      ("git_diff", "Show a diff"), ("fetch_url", "Fetch a web page")]]

FIRST = ["Ava", "Liam", "Noah", "Mia", "Zoe", "Ethan", "Ivy", "Owen", "Ruby", "Leo", "Nora", "Kai"]
LAST = ["Patel", "Nguyen", "Garcia", "Kim", "Okafor", "Silva", "Novak", "Haddad", "Larsen", "Ito"]
CITIES = ["Denver", "Austin", "Leeds", "Lyon", "Porto", "Osaka", "Turin", "Graz", "Dublin", "Quito"]
PRODUCTS = ["trail runner shoes", "2-person tent", "down jacket", "trekking poles", "headlamp",
            "rain shell", "sleeping bag", "water filter", "day pack", "camp stove"]


# ── tool_json ─────────────────────────────────────────────────────────────────
def tool_json(rng: random.Random) -> list[dict]:
    cases = []
    # 1 orders with one chargeback
    orders = [{"order_id": f"A-{2000 + i}", "customer": f"{rng.choice(FIRST)} {rng.choice(LAST)}",
               "status": rng.choice(["delivered", "shipped", "processing", "delivered"]),
               "total_usd": round(rng.uniform(20, 400), 2), "items": rng.randint(1, 5),
               "created_at": f"2026-11-{rng.randint(1, 28):02d}T{rng.randint(0, 23):02d}:00:00Z"}
              for i in range(260)]
    k = rng.randint(100, 160)
    orders[k]["status"] = "chargeback"
    orders[k]["total_usd"] = 318.45
    cid = orders[k]["order_id"]
    cases.append(case("tj-orders-chargeback", "tool_json",
                      [{"role": "system", "content": SYSTEM_SUPPORT},
                       {"role": "user", "content": "Pull this month's orders and flag anything unusual."},
                       *tool_turn("c1", "list_orders", {"month": "2026-11"}, orders)],
                      "Which order is in chargeback status, and what is its total?",
                      [cid, "318.45"], f"Order {cid} is in chargeback, total $318.45.", TOOLS))
    # 2 multi-tool agent run, needle = tracking number
    oid = f"A-{rng.randint(3000, 3999)}"
    invoices = [{"invoice": f"INV-{9000 + i}", "order_id": f"A-{3000 + rng.randint(0, 999)}",
                 "amount": round(rng.uniform(10, 300), 2), "paid": rng.random() > 0.1} for i in range(120)]
    ships = [{"order_id": f"A-{3000 + rng.randint(0, 999)}", "carrier": rng.choice(["UPS", "DHL", "USPS"]),
              "tracking": f"1Z{rng.randint(10**9, 10**10 - 1)}", "eta": f"2026-12-{rng.randint(1, 20):02d}"}
             for _ in range(150)]
    ships.insert(rng.randint(60, 90), {"order_id": oid, "carrier": "DHL", "tracking": "JD014600007731948",
                                       "eta": "2026-12-09"})
    tickets = [{"ticket": f"T-{500 + i}", "subject": rng.choice(["Late delivery", "Wrong size", "Refund?",
               "Damaged box"]), "order_id": f"A-{3000 + rng.randint(0, 999)}"} for i in range(60)]
    cases.append(case("tj-agent-tracking", "tool_json",
                      [{"role": "system", "content": SYSTEM_SUPPORT},
                       {"role": "user", "content": f"Customer asks where order {oid} is. Investigate."},
                       *tool_turn("c1", "get_invoices", {"days": 30}, invoices),
                       *tool_turn("c2", "get_shipments", {"days": 30}, ships),
                       *tool_turn("c3", "get_tickets", {"days": 30}, tickets)],
                      f"What is the carrier and tracking number for order {oid}?",
                      ["JD014600007731948"], f"DHL, tracking JD014600007731948 (ETA 2026-12-09).", TOOLS))
    # 3 metrics spike
    pts = [{"ts": f"2026-12-01T{h:02d}:{m:02d}:00Z", "p50_ms": rng.randint(40, 60),
            "p99_ms": rng.randint(180, 260), "rps": rng.randint(800, 1100)}
           for h in range(0, 10) for m in range(0, 60, 2)]
    s = rng.randint(120, 180)
    pts[s]["p99_ms"] = 2875
    spike_ts = pts[s]["ts"]
    cases.append(case("tj-metrics-spike", "tool_json",
                      [{"role": "system", "content": SYSTEM_SRE},
                       {"role": "user", "content": "Get gateway latency for this morning."},
                       *tool_turn("c1", "query_metrics", {"metric": "gateway_latency"}, {"series": pts})],
                      "At what timestamp did p99 latency peak, and what was the value?",
                      [spike_ts, "2875"], f"p99 peaked at 2875 ms at {spike_ts}.", TOOLS))
    # 4 k8s pods, one crashloop
    pods = {"apiVersion": "v1", "kind": "PodList", "items": [
        {"metadata": {"name": f"worker-{rng.randint(10000, 99999)}-{i}", "namespace": "prod",
                      "labels": {"app": "worker", "tier": "backend"}},
         "status": {"phase": "Running", "restartCount": rng.randint(0, 2),
                    "containerStatuses": [{"name": "worker", "ready": True, "state": {"running": {}}}]}}
        for i in range(80)]}
    j = rng.randint(30, 50)
    pods["items"][j]["status"] = {"phase": "Running", "restartCount": 47, "containerStatuses": [
        {"name": "worker", "ready": False, "state": {"waiting": {"reason": "CrashLoopBackOff"}}}]}
    pname = pods["items"][j]["metadata"]["name"]
    cases.append(case("tj-k8s-crashloop", "tool_json",
                      [{"role": "system", "content": SYSTEM_SRE},
                       {"role": "user", "content": "List the prod worker pods."},
                       *tool_turn("c1", "kubectl", {"cmd": "get pods -n prod -o json"}, pods)],
                      "Which pod is in CrashLoopBackOff and how many restarts does it have?",
                      [pname, "47"], f"{pname}, 47 restarts.", TOOLS))
    # 5 issues, one security label
    issues = [{"number": 4100 + i, "title": rng.choice(["Docs typo", "Flaky test", "Add dark mode",
               "Slow dashboard", "Bump deps"]) + f" ({i})", "labels": [rng.choice(["bug", "docs", "enhancement"])],
               "user": rng.choice(FIRST).lower(), "comments": rng.randint(0, 9)} for i in range(100)]
    q = rng.randint(40, 60)
    issues[q] = {"number": 4100 + q, "title": "API keys visible in request explorer export",
                 "labels": ["security", "bug"], "user": "nora", "comments": 3}
    cases.append(case("tj-issues-security", "tool_json",
                      [{"role": "system", "content": SYSTEM_CODE},
                       {"role": "user", "content": "Search open issues."},
                       *tool_turn("c1", "search_issues", {"state": "open"}, issues)],
                      "Which issue has the security label? Give its number and title.",
                      [str(4100 + q)], f"#{4100 + q}: API keys visible in request explorer export.", TOOLS))
    # 6 aggregation over rows
    rows = [{"user_id": 10000 + i, "plan": rng.choice(["free", "pro", "team", "enterprise"]),
             "country": rng.choice(["US", "DE", "FR", "IN", "BR"]), "seats": rng.randint(1, 50)}
            for i in range(200)]
    n = sum(1 for r in rows if r["plan"] == "enterprise" and r["country"] == "DE")
    cases.append(case("tj-sql-aggregate", "tool_json",
                      [{"role": "system", "content": SYSTEM_GENERIC},
                       {"role": "user", "content": "Run the accounts query."},
                       *tool_turn("c1", "sql", {"q": "select * from accounts"}, rows)],
                      "How many accounts are on the enterprise plan in country DE? Give just the number.",
                      [str(n)], f"{n}.", TOOLS))
    return cases


# ── search_logs ───────────────────────────────────────────────────────────────
def search_logs(rng: random.Random) -> list[dict]:
    cases = []
    # 1 web search results
    res = [{"rank": i + 1, "title": f"{rng.choice(['Guide', 'Review', 'Notes', 'FAQ'])}: {rng.choice(PRODUCTS)}",
            "url": f"https://example.org/{rng.randint(1000, 9999)}",
            "snippet": "Our team tested it over several weekends. " + rng.choice(
                ["Comfort was good.", "Weight is average.", "Price is fair.", "Durability is fine."]) * 3}
           for i in range(30)]
    res[13]["snippet"] = ("Lab results: the Northfork 2 tent held a 74 km/h wind gust before the pole "
                          "flexed; the rainfly stayed dry for 9 hours of continuous rain.")
    cases.append(case("sl-web-search", "search_logs",
                      [{"role": "system", "content": SYSTEM_GENERIC},
                       *tool_turn("c1", "web_search", {"q": "tent wind test"}, {"results": res})],
                      "According to the search results, what wind gust did the Northfork 2 tent survive?",
                      ["74"], "A 74 km/h gust.", TOOLS))
    # 2 app log single error
    lines = [f"2026-12-02T08:{(i // 60) % 60:02d}:{i % 60:02d}.{rng.randint(100, 999)}Z INFO "
             f"api-{rng.randint(1, 6)} request_id=req_{rng.randint(10**7, 10**8)} route=/gateway/chat "
             f"status=200 latency_ms={rng.randint(30, 400)}" for i in range(1400)]
    e = rng.randint(500, 900)
    lines[e] = (f"2026-12-02T08:{(e // 60) % 60:02d}:{e % 60:02d}.512Z ERROR api-4 request_id=req_55120931 "
                "route=/gateway/chat status=500 error=\"psycopg.OperationalError: connection pool exhausted "
                "(size=20)\"")
    cases.append(case("sl-app-log-error", "search_logs",
                      [{"role": "system", "content": SYSTEM_SRE},
                       *tool_turn("c1", "read_logs", {"service": "api", "since": "1h"}, "\n".join(lines))],
                      "What error appears in the logs, and on which host?",
                      ["pool exhausted", "api-4"], "psycopg OperationalError: connection pool exhausted (size=20) on api-4.",
                      TOOLS))
    # 3 nginx 503 from one IP
    ips = [f"10.{rng.randint(0, 9)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}" for _ in range(40)]
    acc = [f'{rng.choice(ips)} - - [02/Dec/2026:09:{i // 60 % 60:02d}:{i % 60:02d} +0000] "GET /v1/{rng.choice(["models", "chat", "runs"])} '
           f'HTTP/1.1" {rng.choice([200, 200, 200, 304, 404])} {rng.randint(200, 9000)} "-" "python-httpx/0.28"'
           for i in range(1200)]
    for t in rng.sample(range(400, 800), 3):
        acc[t] = f'203.0.113.77 - - [02/Dec/2026:09:{t // 60 % 60:02d}:{t % 60:02d} +0000] "POST /v1/chat HTTP/1.1" 503 0 "-" "curl/8.5"'
    cases.append(case("sl-nginx-503", "search_logs",
                      [{"role": "system", "content": SYSTEM_SRE},
                       {"role": "user", "content": "Here is the access log from the edge:\n" + "\n".join(acc)}],
                      "Which client IP received HTTP 503 responses?",
                      ["203.0.113.77"], "203.0.113.77.", None))
    # 4 stack trace among warnings
    warn = [f"2026-12-02 10:{i // 60 % 60:02d}:{i % 60:02d} WARNING worker DeprecationWarning: utcnow() is deprecated"
            for i in range(500)]
    trace = ("2026-12-02 10:05:13 ERROR worker Task billing.close_period failed\nTraceback (most recent call last):\n"
             '  File "/app/apps/api/services/billing.py", line 412, in close_period\n    total = ledger.sum(period)\n'
             '  File "/app/apps/api/services/ledger.py", line 88, in sum\n    return Decimal(row.amount) / row.fx_rate\n'
             "decimal.DivisionByZero: [<class 'decimal.DivisionByZero'>]")
    warn.insert(rng.randint(200, 300), trace)
    cases.append(case("sl-stacktrace", "search_logs",
                      [{"role": "system", "content": SYSTEM_SRE},
                       *tool_turn("c1", "read_logs", {"service": "worker"}, "\n".join(warn))],
                      "What exception did the billing task raise, and at which file and line did it originate?",
                      ["DivisionByZero", "ledger.py"], "decimal.DivisionByZero in services/ledger.py line 88 (called from billing.py:412).",
                      TOOLS))
    # 5 grep output
    files = [f"apps/api/{rng.choice(['services', 'routers', 'models'])}/{rng.choice(['orders', 'refunds', 'billing', 'ledger', 'runs'])}_{i}.py"
             for i in range(60)]
    g = [f"{rng.choice(files)}:{rng.randint(1, 900)}:    refund = compute_refund_window(order, policy)"
         for _ in range(280)]
    g.insert(rng.randint(100, 180), "apps/api/services/refund_rules.py:57:def compute_refund_window(order: Order, policy: Policy) -> timedelta:")
    cases.append(case("sl-grep", "search_logs",
                      [{"role": "system", "content": SYSTEM_CODE},
                       *tool_turn("c1", "grep", {"pattern": "compute_refund_window"}, "\n".join(g))],
                      "Which file defines the function compute_refund_window, and on which line?",
                      ["refund_rules.py"], "apps/api/services/refund_rules.py, line 57.", TOOLS))
    # 6 CI log failing test
    ci = []
    for i in range(700):
        ci.append(f"tests/e2e/test_{rng.choice(['budgets', 'routes', 'runs', 'billing'])}.py::test_case_{i} PASSED [{i * 100 // 760:3d}%]")
    ci.insert(rng.randint(300, 450), "tests/e2e/test_guardrails.py::test_pii_redaction_in_stream FAILED [ 52%]")
    ci += ["", "=========================== short test summary info ============================",
           "FAILED tests/e2e/test_guardrails.py::test_pii_redaction_in_stream - AssertionError: 'jo@example.com' found in chunk 3",
           "======================= 1 failed, 700 passed in 312.4s ======================="]
    cases.append(case("sl-ci-failure", "search_logs",
                      [{"role": "system", "content": SYSTEM_CODE},
                       {"role": "user", "content": "CI is red. Log:\n" + "\n".join(ci)}],
                      "Which test failed and what was the assertion message?",
                      ["test_pii_redaction_in_stream"], "tests/e2e/test_guardrails.py::test_pii_redaction_in_stream; 'jo@example.com' found in chunk 3.",
                      None))
    return cases


# ── diff_html ─────────────────────────────────────────────────────────────────
def _hunk(path: str, rng: random.Random, n: int) -> str:
    body = []
    for i in range(n):
        v = rng.randint(1, 999)
        body.append(f" def helper_{i}(x):\n-    return x * {v}\n+    return x * {v} + 1\n")
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,{n * 3} +1,{n * 3} @@\n" + "".join(body)


def diff_html(rng: random.Random) -> list[dict]:
    cases = []
    paths = [f"apps/api/services/{p}.py" for p in ["orders", "ledger", "budgets", "routes", "runs", "alerts"]]
    hunks = [_hunk(p, rng, 25) for p in paths]
    cfg = ("diff --git a/apps/api/core/config.py b/apps/api/core/config.py\n--- a/apps/api/core/config.py\n"
           "+++ b/apps/api/core/config.py\n@@ -40,7 +40,7 @@ class Settings(BaseSettings):\n"
           "     provider_retries: int = 2\n-    provider_timeout_seconds: float = 30.0\n"
           "+    provider_timeout_seconds: float = 45.0\n     stream_idle_timeout: float = 120.0\n")
    hunks.insert(3, cfg)
    cases.append(case("dh-diff-timeout", "diff_html",
                      [{"role": "system", "content": SYSTEM_CODE},
                       *tool_turn("c1", "git_diff", {"ref": "HEAD~1"}, "\n".join(hunks))],
                      "In this diff, what did provider_timeout_seconds change from and to?",
                      ["45"], "From 30.0 to 45.0 seconds.", TOOLS))
    hunks2 = [_hunk(p, rng, 20) for p in paths[:5]]
    ren = ("diff --git a/apps/api/services/billing.py b/apps/api/services/billing.py\n--- a/apps/api/services/billing.py\n"
           "+++ b/apps/api/services/billing.py\n@@ -120,6 +120,6 @@\n-def parse_invoice(raw: bytes) -> Invoice:\n"
           "+def decode_invoice_payload(raw: bytes) -> Invoice:\n     data = json.loads(raw)\n")
    hunks2.insert(2, ren)
    cases.append(case("dh-diff-rename", "diff_html",
                      [{"role": "system", "content": SYSTEM_CODE},
                       {"role": "user", "content": "Review this patch:\n" + "\n".join(hunks2)}],
                      "What was the function parse_invoice renamed to?",
                      ["decode_invoice_payload"], "decode_invoice_payload.", None))
    nav = "".join(f'<li class="nav-item"><a href="/docs/{i}" class="nav-link">Section {i}</a></li>' for i in range(120))
    foot = "".join(f'<a href="/legal/{i}" class="footer-link">Link {i}</a> ' for i in range(80))

    def page(title: str, body: str) -> str:
        filler = "".join(f"<p class=\"lead\">{p}</p>" for p in prose("design_doc", 6, rng))
        return (f"<!DOCTYPE html><html><head><title>{title}</title><script src=\"/static/app.{rng.randint(10**6, 10**7)}.js\"></script>"
                f"<style>.nav-link{{color:#333}}.lead{{font-size:1.1rem}}</style></head><body><nav><ul>{nav}</ul></nav>"
                f"<main><h1>{title}</h1>{filler[:len(filler) // 2]}{body}{filler[len(filler) // 2:]}</main><footer>{foot}</footer></body></html>")
    cases.append(case("dh-html-ratelimit", "diff_html",
                      [{"role": "system", "content": SYSTEM_GENERIC},
                       *tool_turn("c1", "fetch_url", {"url": "https://docs.example.com/limits"},
                                  page("API limits", "<h2>Rate limits</h2><p>The Batch endpoint accepts at most "
                                       "<strong>1,800 requests per minute</strong> per workspace; bursts above that return 429.</p>"))],
                      "What is the Batch endpoint rate limit per workspace?",
                      ["1,800", "1800"], "1,800 requests per minute per workspace.", TOOLS))
    rows = "".join(f"<tr><td>SKU-{1000 + i}</td><td>{rng.choice(PRODUCTS)}</td><td>${rng.randint(20, 400)}.00</td></tr>" for i in range(150))
    k = rows.find("<tr><td>SKU-1077</td>")
    end = rows.find("</tr>", k) + 5
    rows = rows[:k] + "<tr><td>SKU-1077</td><td>alpine bivy sack</td><td>$289.00</td></tr>" + rows[end:]
    cases.append(case("dh-html-table", "diff_html",
                      [{"role": "system", "content": SYSTEM_GENERIC},
                       *tool_turn("c1", "fetch_url", {"url": "https://shop.example.com/catalog"},
                                  f"<html><body><nav>{nav}</nav><table><tr><th>SKU</th><th>Name</th><th>Price</th></tr>{rows}</table><footer>{foot}</footer></body></html>")],
                      "What is the price of SKU-1077 and what is the product?",
                      ["289"], "$289.00, alpine bivy sack.", TOOLS))
    cases.append(case("dh-html-status", "diff_html",
                      [{"role": "system", "content": SYSTEM_SRE},
                       *tool_turn("c1", "fetch_url", {"url": "https://status.example.com/incidents/812"},
                                  page("Incident 812: elevated errors", "<h2>Update</h2><p>Resolved at "
                                       "<time>2026-11-29 17:42 UTC</time> after the connection pool size was raised from 20 to 60.</p>"))],
                      "When was incident 812 resolved, and what fixed it?",
                      ["17:42"], "2026-11-29 17:42 UTC; raising the connection pool from 20 to 60.", TOOLS))
    return cases


# ── long_chat ─────────────────────────────────────────────────────────────────
def chat_turns(key: str, n: int, rng: random.Random) -> list[dict]:
    paras = prose(key, n, rng)
    out = []
    for i, p in enumerate(paras):
        out.append({"role": "user" if i % 2 == 0 else "assistant", "content": p})
    return out


def long_chat(rng: random.Random) -> list[dict]:
    cases = []
    t = chat_turns("support_chat", 44, rng)
    t.insert(3, {"role": "user", "content": "For reference my order number is A-77812 and I'd prefer store credit over a card refund."})
    cases.append(case("lc-support-order", "long_chat", [{"role": "system", "content": SYSTEM_SUPPORT}, *t],
                      "Remind me: what's my order number, and did I want store credit or a card refund?",
                      ["A-77812", "store credit"], "A-77812; store credit.", None))
    t = chat_turns("pairing_chat", 40, rng)
    t.insert(9, {"role": "assistant", "content": "Agreed: we'll use Postgres advisory locks (pg_try_advisory_lock keyed on job id) instead of Redis locks, so we don't add a dependency."})
    cases.append(case("lc-pairing-decision", "long_chat", [{"role": "system", "content": SYSTEM_CODE}, *t],
                      "Which locking approach did we agree on for the job queue, and why?",
                      ["advisory"], "Postgres advisory locks (pg_try_advisory_lock), to avoid adding a Redis dependency.", None))
    t = chat_turns("planning_chat", 40, rng)
    t = mid_insert(t, {"role": "user", "content": "Decision: cap the invoice-triage workflow at $450 per month, hard stop, and alert at 80%."}, rng)
    cases.append(case("lc-planning-budget", "long_chat", [{"role": "system", "content": SYSTEM_GENERIC}, *t],
                      "What monthly cap did we set for the invoice-triage workflow, and when does it alert?",
                      ["450"], "$450/month hard stop, alert at 80%.", None))
    t = chat_turns("planning_chat", 36, rng)
    t.insert(5, {"role": "user", "content": "The migration deadline is Friday 12 December."})
    t.insert(26, {"role": "user", "content": "Update: legal moved it, the migration deadline is now Tuesday 16 December."})
    cases.append(case("lc-deadline-correction", "long_chat", [{"role": "system", "content": SYSTEM_GENERIC}, *t],
                      "What is the current migration deadline?",
                      ["16 December", "Tuesday"], "Tuesday 16 December (moved from Friday 12 December).", None))
    # agent loop resending the same context block (dedup target)
    ctx = "\n".join(prose("design_doc", 5, rng))
    msgs = [{"role": "system", "content": SYSTEM_CODE}]
    for i in range(6):
        msgs.append({"role": "user", "content": f"Context:\n{ctx}\n\nStep {i + 1}: continue the review."})
        msgs += tool_turn(f"c{i}", "read_logs", {"step": i}, "\n".join(
            f"step {i} check {j}: ok" for j in range(rng.randint(40, 80))))
        msgs.append({"role": "assistant", "content": f"Step {i + 1} looks fine."})
    msgs.insert(9, {"role": "assistant", "content": "Note: the audit table partition key must be (workspace_id, created_month); do not use created_at alone."})
    cases.append(case("lc-agent-loop-dedup", "long_chat", msgs,
                      "What partition key did you say the audit table must use?",
                      ["workspace_id", "created_month"], "(workspace_id, created_month).", TOOLS))
    t = chat_turns("pairing_chat", 34, rng)
    t.insert(2, {"role": "user", "content": "Here is our worker config:\n```yaml\nqueue:\n  concurrency: 12\n  visibility_timeout_s: 900\n  max_retries: 7\n  dead_letter: jobs_dlq\n```"})
    cases.append(case("lc-config-recall", "long_chat", [{"role": "system", "content": SYSTEM_CODE}, *t],
                      "In the worker config I pasted, what are max_retries and visibility_timeout_s?",
                      ["7", "900"], "max_retries 7, visibility_timeout_s 900.", None))
    return cases


# ── prose ─────────────────────────────────────────────────────────────────────
def prose_cases(rng: random.Random) -> list[dict]:
    spec = [
        ("pr-refund-threshold", "refund_policy", "Refunds above $750 require written approval from a regional finance lead before they are issued.",
         "Above what amount does a refund need written approval, and from whom?", ["750"], "$750; a regional finance lead."),
        ("pr-meeting-owner", "meeting_notes", "Action item: Priya Raman owns the gateway load test and will report results by 18 December.",
         "Who owns the gateway load test action item, and by when?", ["Priya"], "Priya Raman, by 18 December."),
        ("pr-design-retention", "design_doc", "We will retain raw audit events for 400 days in hot storage, then move them to cold storage for a further six years.",
         "How long are raw audit events kept in hot storage?", ["400"], "400 days."),
        ("pr-contract-notice", "contract", "Either party may terminate for convenience with 63 days' written notice delivered to the addresses in Schedule C.",
         "How many days' notice are needed to terminate for convenience?", ["63"], "63 days' written notice."),
        ("pr-research-sample", "research", "The study interviewed 37 developers across 14 companies over five weeks.",
         "How many developers did the study interview, across how many companies?", ["37"], "37 developers across 14 companies."),
        ("pr-postmortem-cause", "postmortem", "Root cause: a certificate rotation job replaced the intermediate CA bundle with an expired copy, so the payment service rejected TLS handshakes from the card processor.",
         "What was the root cause of the outage?", ["certificate", "expired"], "A cert rotation job installed an expired intermediate CA bundle, breaking TLS to the card processor."),
    ]
    cases = []
    for cid, key, needle, q, ans, ref in spec:
        doc = "\n\n".join(mid_insert(prose(key, 34, rng), needle, rng))
        cases.append(case(cid, "prose", [{"role": "system", "content": SYSTEM_GENERIC},
                                         {"role": "user", "content": f"Here is the document:\n\n{doc}"},
                                         {"role": "assistant", "content": "Thanks, I've read the document. What would you like to know?"}],
                          q, ans, ref, None))
    return cases


def main() -> None:
    if "--refresh-prose" in sys.argv or not PROSE_CACHE.exists():
        refresh_prose()
    rng = random.Random(4242)
    cases = tool_json(rng) + search_logs(rng) + diff_html(rng) + long_chat(rng) + prose_cases(rng)
    OUT.mkdir(exist_ok=True)
    (OUT / "corpus.json").write_text(json.dumps(cases), encoding="utf-8")
    for c in cases:
        chars = sum(len(json.dumps(m)) for m in c["messages"])
        print(f"{c['id']:26s} {c['family']:12s} msgs={len(c['messages']):3d} ~tok={chars // 4}")
    print(f"{len(cases)} cases -> {OUT / 'corpus.json'}")


if __name__ == "__main__":
    main()
