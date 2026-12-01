"""Contract: every API path the web app calls exists in the backend's OpenAPI (Wave 3.5 item 27).

Scans ``apps/web/lib/api/*.ts`` for calls to ``apiFetch``, ``apiFetchPage``, ``apiRequest`` and
``fetch(`${API_URL}...`)``, takes the path (string or template literal) and the HTTP method
(``method: 'POST'`` in the call, GET otherwise), and checks each against ``app.openapi()``.
A ``${...}`` that fills a whole path segment matches any path parameter; a ``${...}`` glued
to the end of the path (``/plugins${qs}``) is a query string and is dropped.

It would have caught ``/policies/dry-run-report`` and ``/policies/promote`` (item 9), which the
Dry Run tab called for months while the API never served them. Runs in the API test job.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WEB_API = Path(__file__).resolve().parents[2] / "web" / "lib" / "api"
CALL = re.compile(r"\b(apiFetchPage|apiFetch|apiRequest|fetch)\b(?=\s*[<(])")
METHOD_VALUE = re.compile(r"\bmethod\s*:\s*([^,\n}]+)")
METHOD_NAME = re.compile(r"""['"`](GET|POST|PUT|PATCH|DELETE)['"`]""")
# ``const providerPath: Record<ProviderKind, string> = { oauth2: '/security/...', ... }``
PATH_TABLE = re.compile(r"const\s+(\w+)\s*:\s*Record<[^>]+>\s*=\s*\{([^}]*)\}", re.S)
# ``function monitoringPath(feed: 'a' | 'b', q) { return `/analytics/monitoring/${feed}...` }``
PATH_HELPER = re.compile(r"function\s+(\w+)\((\w+)\s*:[^{]*\{\s*return\s+(`[^`]*`)\s*\}")

# Calls whose path is a variable passed in, not a literal: (file, path expression) → why.
DYNAMIC_OK: dict[tuple[str, str], str] = {
    ("client.ts", "path"): "apiFetch / apiFetchPage pass their own path argument through",
}

# Live UI calls to endpoints that were removed (Community Edition extraction, a828fd3) and
# not yet rewired. Each entry fails the test once the API serves it or nothing calls it,
# so the list only shrinks. Don't add to this list to make the test pass.
KNOWN_GAPS: dict[tuple[str, str], str] = {
    ("GET", "/gateway/recommendations/*"): (
        "Gateway › Policies 'Analyze' (getRoutingRecommendation): the per-alias "
        "recommendation endpoint was replaced by /gateway/flywheel/recommendations; the panel "
        "needs rewiring to the Flywheel or removing (Wave 3.5 follow-up, gateway UI)."
    ),
    ("GET", "/analytics/model-score-trends"): (
        "Model Usage › Scorecards trend chart (getModelScoreTrends): no backend; needs a "
        "daily per-model trend endpoint or the chart removed (Wave 3.5 follow-up, observe)."
    ),
}


def _skip_template_expr(text: str, i: int) -> int:
    """``text[i:]`` starts with ``${``: index just past its closing ``}`` (nesting-aware)."""
    j, braces, quote = i + 2, 1, None
    while j < len(text) and braces:
        ch = text[j]
        if quote:
            if ch == "\\":
                j += 2
                continue
            if ch == quote:
                quote = None
            elif quote == "`" and text.startswith("${", j):
                j = _skip_template_expr(text, j)
                continue
        elif ch in "'\"`":
            quote = ch
        elif ch == "{":
            braces += 1
        elif ch == "}":
            braces -= 1
        j += 1
    return j


def _scan(src: str, start: int, stop_at: str) -> int:
    """Index of the first top-level character in ``stop_at`` from ``start``, skipping
    strings, template expressions and bracketed groups."""
    depth, quote, i = 0, None, start
    while i < len(src):
        ch = src[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
            elif quote == "`" and src.startswith("${", i):
                i = _skip_template_expr(src, i)
                continue
        elif ch in "'\"`":
            quote = ch
        elif depth == 0 and ch in stop_at:
            return i
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        i += 1
    return len(src)


def _template_pieces(literal: str) -> list[str | None]:
    """A string/template literal as text pieces, with ``None`` for each ``${...}``."""
    body, out, i, buf = literal[1:-1], [], 0, ""
    if literal[0] != "`":
        return [body]
    while i < len(body):
        if body.startswith("${", i):
            end = _skip_template_expr(body, i)
            expr = body[i + 2 : end - 1].strip()
            if buf:
                out.append(buf)
                buf = ""
            out.append(None if expr != "API_URL" else "")
            i = end
            continue
        buf += body[i]
        i += 1
    if buf:
        out.append(buf)
    return out


def _segments(literal: str) -> list[str] | None:
    """``/runs/${id}/spans?x=1`` → ``['runs', '*', 'spans']``; None if not checkable."""
    pieces = _template_pieces(literal)
    # Everything from a '?' on is the query string.
    for idx, piece in enumerate(pieces):
        if piece is not None and "?" in piece:
            pieces = pieces[:idx] + [piece.split("?", 1)[0]]
            break
    # A trailing ${...} glued to text (``/plugins${qs}``) is a query string too.
    while len(pieces) > 1 and pieces[-1] is None and not (pieces[-2] or "").endswith("/"):
        pieces.pop()
    text = "".join("\x00" if p is None else p for p in pieces)
    if not text.startswith("/"):
        return None
    segments = []
    for seg in text.strip("/").split("/"):
        if seg == "\x00":
            segments.append("*")
        elif "\x00" in seg:
            return None  # a template inside a segment: can't check statically
        else:
            segments.append(seg)
    return segments


def _path_tables(src: str) -> dict[str, list[str]]:
    tables = {}
    for m in PATH_TABLE.finditer(src):
        values = re.findall(r"""['"](/[^'"]*)['"]""", m.group(2))
        if values:
            tables[m.group(1)] = values
    return tables


def _path_helpers(src: str) -> dict[str, tuple[str, str]]:
    return {m.group(1): (m.group(2), m.group(3)) for m in PATH_HELPER.finditer(src)}


def _expand(
    expr: str, tables: dict[str, list[str]], helpers: dict[str, tuple[str, str]] | None = None
) -> list[str]:
    """Literal alternatives for a path expression: ``a ? b : c`` gives both branches and
    ``table[key]`` (inside a template too) every value of a const path table."""
    expr = expr.strip()
    q = _scan(expr, 0, "?")
    if q < len(expr):
        colon = _scan(expr, q + 1, ":")
        return _expand(expr[q + 1 : colon], tables, helpers) + _expand(
            expr[colon + 1 :], tables, helpers
        )
    for name, (param, template) in (helpers or {}).items():
        call = re.match(rf"{name}\(\s*['\"]([^'\"]+)['\"]", expr)
        if call:
            return [template.replace("${" + param + "}", call.group(1))]
    for name, values in tables.items():
        whole = re.fullmatch(rf"{name}\[[^\]]+\]", expr)
        if whole:
            return [f"'{v}'" for v in values]
        inner = re.search(rf"\$\{{{name}\[[^\]]+\]\}}", expr)
        if inner:
            return [expr[: inner.start()] + v + expr[inner.end() :] for v in values]
    return [expr]


def web_calls() -> list[tuple[str, list[str], str, list[str] | None]]:
    """(file, methods, path source, segments or None) for every API call in lib/api."""
    calls = []
    for ts in sorted(WEB_API.glob("*.ts")):
        src = ts.read_text(encoding="utf-8")
        tables = _path_tables(src)
        helpers = _path_helpers(src)
        for m in CALL.finditer(src):
            name = m.group(1)
            line_start = src.rfind("\n", 0, m.start()) + 1
            prefix = src[line_start : m.start()]
            if "function" in prefix or prefix.lstrip().startswith(("//", "*", "/*")):
                continue  # a definition or a comment
            i = m.end()
            while src[i].isspace():
                i += 1
            if src[i] == "<":  # generic type argument
                depth = 0
                while True:
                    depth += {"<": 1, ">": -1}.get(src[i], 0)
                    if depth == 0:
                        break
                    i += 1
                i = src.index("(", i)
            close = _scan(src, i + 1, ")")
            args = src[i + 1 : close]
            first = args[: _scan(args, 0, ",")].strip()
            if name == "fetch" and ("API_URL" not in first or first == "`${API_URL}${path}`"):
                continue  # client.ts's generic fetch, or not an API call
            mv = METHOD_VALUE.search(args)
            methods = METHOD_NAME.findall(mv.group(1)) if mv else []
            for alt in _expand(first, tables, helpers):
                segs = None
                if alt[:1] in "'\"`" and alt[-1:] == alt[:1]:
                    segs = _segments(alt)
                calls.append((ts.name, methods or ["GET"], alt, segs))
    return calls


def _openapi_routes() -> list[tuple[str, list[str]]]:
    from runledger_api.main import app

    routes = []
    for path, item in app.openapi()["paths"].items():
        segs = ["*" if re.fullmatch(r"\{[^}]+\}", s) else s for s in path.strip("/").split("/")]
        for method in item:
            if method in {"get", "post", "put", "patch", "delete"}:
                routes.append((method.upper(), segs))
    return routes


def _served(method: str, segments: list[str], routes: list[tuple[str, list[str]]]) -> bool:
    for r_method, r_segs in routes:
        if r_method != method or len(r_segs) != len(segments):
            continue
        if all(a == b or "*" in (a, b) for a, b in zip(r_segs, segments, strict=True)):
            return True
    return False


def test_extractor_finds_the_calls():
    calls = web_calls()
    assert len(calls) > 250, f"only {len(calls)} calls found: the extractor broke"
    by_path = {c[2]: c for c in calls}
    assert by_path["'/policies/check'"][1] == ["POST"]
    # Nested template query strings and const path tables are understood.
    assert _segments("`/billing/x${qs.toString() ? `?${qs}` : ''}`") == ["billing", "x"]
    assert _segments("`/runs/${id}/spans${qs}`") == ["runs", "*", "spans"]
    assert "'/security/ldap-providers'" in by_path
    assert any(c[3] == ["analytics", "monitoring", "alerts"] for c in calls)


@pytest.fixture(scope="module")
def routes():
    return _openapi_routes()


def test_every_web_api_call_exists_in_openapi(routes):
    missing, dynamic = [], []
    for file, methods, source, segments in web_calls():
        if segments is None:
            if (file, source) not in DYNAMIC_OK:
                dynamic.append(f"{file}: {'/'.join(methods)} {source}")
            continue
        path = "/" + "/".join(segments)
        if all((m, path) in KNOWN_GAPS for m in methods):
            continue
        # With a conditional method (``id ? 'PUT' : 'POST'``) one of them must serve the path.
        if not any(_served(m, segments, routes) for m in methods):
            missing.append(f"{file}: {'/'.join(methods)} {path}  (from {source})")
    assert not missing, "web calls with no API operation:\n  " + "\n  ".join(missing)
    assert not dynamic, (
        "web calls whose path can't be checked statically (use a literal or add to "
        "DYNAMIC_OK with a reason):\n  " + "\n  ".join(dynamic)
    )


def test_known_gaps_are_still_gaps(routes):
    """Remove an entry from KNOWN_GAPS once its endpoint exists (or its caller is gone)."""
    called = {
        (m, "/" + "/".join(seg)) for _f, ms, _s, seg in web_calls() if seg is not None for m in ms
    }
    for method, path in KNOWN_GAPS:
        assert (method, path) in called, f"{method} {path}: no longer called; drop it"
        assert not _served(method, path.strip("/").split("/"), routes), (
            f"{method} {path} is served now; drop it from KNOWN_GAPS"
        )


def test_matcher_rejects_an_unserved_path(routes):
    assert not _served("GET", ["policies", "dry-run-report"], routes)
    assert not _served("POST", ["policies", "promote"], routes)
    assert _served("POST", ["policies", "check"], routes)
    assert _served("GET", ["plugins", "*", "executions"], routes)
