"""Docs checks: navigation coverage, internal links, endpoint references, retired names.

    python docs/_tools/check_docs.py [--openapi docs/api-reference/openapi.json]

Fails (exit 1) when:
  * a page under docs/ is not in docs.json, or docs.json names a page that has no file;
  * a Markdown link or <Card href> to another docs page (or an anchor-less page path) has no file;
  * a docs.json redirect points at a page that does not exist;
  * a `METHOD /path` reference in a page matches no operation in the OpenAPI spec
    (gateway data-plane, sidecar and OTLP collector paths are listed in NON_API below);
  * a page uses a retired name or URL (pre-Wave-2 page names, run_demo.py, demo seeding).

docs/review/ (internal review reports) is excluded. Standard library only. Run Mintlify's own
checks too: `npx mint@4.3.102 validate` and `npx mint@4.3.102 broken-links` from docs/.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1]
EXCLUDE_DIRS = {"review", "_tools", "images", "api-reference", "logo"}
PAGE_SUFFIXES = (".md", ".mdx")

# Paths served by something other than the control-plane API (no OpenAPI entry).
NON_API = (
    "/gateway/chat/completions",  # gateway-rs data plane (8210)
    "/v1/",  # OpenAI-compatible data plane / OTLP collector / provider APIs
    "/health",
    "/metrics",
    "/mcp",  # mcp-gateway sidecar
    "/classify",
    "/compile",
    "/compress",
    "/memory",
    "/recall",
    "/entities",
    "/relations",
    "/neighbors",
    "/embed",
    "/rerank",
    "/cache/",
    "/skills",
    "/api/auth",  # NextAuth in the web app
    "/api/proxy",  # web BFF
)

# Retired names and URLs (Wave 2 navigation, Wave 3 demo/script clean-up). Each entry is
# (regex, hint). Lines that mention the old name on purpose (redirect tables) carry
# "{/* legacy-ok */}" or sit in reference/navigation.mdx.
RETIRED = [
    (r"Request Explorer", "Runs › Requests (/runs?tab=requests)"),
    (r"(?<!analytics)/request-explorer", "/runs?tab=requests"),
    (r"\bAI Hub\b", "Gateway › Model Catalog"),
    (r"/ai-hub\b", "/gateway?tab=catalog"),
    (r"Provider Profiles", "Gateway › Providers & Pricing"),
    (r"/provider-profiles", "/gateway?tab=providers"),
    (r"/global-dashboard", "/analytics?scope=platform"),
    (r"Global Dashboard", "Runs › Overview (/analytics?scope=platform)"),
    (r"(?<!analytics)/model-scorecards", "/model-usage?tab=scorecards"),
    (r"Model Scorecards", "Model Usage › Scorecards"),
    (r"/team-models", "retired (gateway routes)"),
    (r"/org-settings", "/organization"),
    (r"run_demo\.py", "tests/e2e (make verify)"),
    (r"full_simulate", "the external runledger-demo repo"),
    (r"seed_demo", "the external runledger-demo repo"),
    (r"make simulate", "the external runledger-demo repo"),
    (r"scripts/core/", "tests/e2e or scripts/ops"),
    (r"scripts/labs/", "the external runledger-demo repo"),
    (r"scripts/localai/", "scripts/ops/backup.py"),
    (r"scripts/configs/", "scripts/ops/"),
    (r"[Dd]emo [Mm]ode", "removed in Wave 3"),
    (r"demo admin", "development admin"),
    (r"demo-seed|demo-status|demo-reset", "removed in Wave 3"),
]

LEGACY_OK_PAGES = {
    "reference/navigation.mdx",
    "reference/endpoints.mdx",
}  # redirect map; generated from the API

# Pages another stream owns (docs/accessibility: W2-B). Style and retired-name findings there are
# printed as warnings, not failures.
NOT_OWNED = ("accessibility/",)

# Lines that describe a rename or removal may name the old thing.
HISTORY_WORDS = (
    "redirect",
    "removed",
    "are gone",
    "used to be",
    "was called",
    "renamed",
    "legacy-ok",
)

METHOD_RE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+`?(/[A-Za-z0-9_{}\-./:]*)")
LINK_RE = re.compile(r"\]\((/[^)\s#?]*)(?:[#?][^)]*)?\)|href=\"(/[^\"#?]*)")
REL_LINK_RE = re.compile(r"\]\((\.{0,2}/?[A-Za-z0-9_\-./]+\.mdx?)(?:#[^)]*)?\)")
REPO_RE = re.compile(r"github\.com/avs6/runledger-community/(?:blob|tree)/master/([^)\s\"#?]+)")
IMG_RE = re.compile(r"(?:src=\"|\]\()(/(?:images|logo)/[^\")\s]+)")


def pages() -> dict[str, Path]:
    out: dict[str, Path] = {}
    for p in DOCS.rglob("*"):
        if p.suffix not in PAGE_SUFFIXES or not p.is_file():
            continue
        rel = p.relative_to(DOCS)
        if rel.parts[0] in EXCLUDE_DIRS:
            continue
        out[rel.with_suffix("").as_posix()] = p
    return out


def nav_pages(mint: dict) -> list[str]:
    found: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, str):
            found.append(node)
        elif isinstance(node, dict):
            for key in ("pages", "navigation", "groups", "anchors", "tabs"):
                if key in node:
                    walk(node[key])
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(mint.get("navigation", []))
    return found


def spec_matchers(spec: dict) -> list[tuple[str, re.Pattern[str]]]:
    out = []
    for path, item in spec.get("paths", {}).items():
        rx = re.compile("^" + re.sub(r"\\\{[^}]+\\\}", r"[^/]+", re.escape(path)) + "/?$")
        for method in item:
            if method in ("get", "post", "put", "patch", "delete"):
                out.append((method.upper(), rx))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--openapi", default=str(DOCS / "api-reference" / "openapi.json"))
    args = ap.parse_args()

    errors: list[str] = []
    all_pages = pages()
    mint = json.loads((DOCS / "docs.json").read_text(encoding="utf-8"))
    nav = nav_pages(mint)

    # 1. Navigation coverage.
    for slug in sorted(set(all_pages) - set(nav)):
        errors.append(f"nav: {slug} is not in docs.json")
    for slug in nav:
        if slug not in all_pages:
            errors.append(f"nav: docs.json names {slug}, which has no file")
    dupes = {s for s in nav if nav.count(s) > 1}
    for slug in sorted(dupes):
        errors.append(f"nav: {slug} is listed more than once")
    for r in mint.get("redirects", []):
        dest = r["destination"].lstrip("/").split("#")[0]
        if dest not in all_pages:
            errors.append(f"redirect: {r['source']} -> {r['destination']} has no page")

    # 2. Internal links. Dashboard routes (/runs, /gateway?tab=...) are written in backticks,
    # so a bare markdown link to "/x" must be a docs page.
    for slug, path in all_pages.items():
        text = path.read_text(encoding="utf-8")
        for m in LINK_RE.finditer(text):
            target = (m.group(1) or m.group(2) or "").rstrip("/").lstrip("/")
            if not target or target.startswith(("images/", "logo/")):
                continue
            if target.split(".")[0] not in all_pages:
                errors.append(f"link: {slug} -> /{target} has no page")
        for m in REL_LINK_RE.finditer(text):
            if m.group(1).startswith(("http", "/")):
                continue
            dest = (path.parent / m.group(1)).resolve()
            try:
                rel = dest.relative_to(DOCS)
            except ValueError:
                errors.append(
                    f"link: {slug} -> {m.group(1)} points outside docs/ (use a GitHub URL)"
                )
                continue
            if not dest.exists():
                errors.append(f"link: {slug} -> {m.group(1)} has no file")
            else:
                errors.append(
                    f"link: {slug} -> {m.group(1)} is a file link; use /{rel.with_suffix('').as_posix()}"
                )
        for m in IMG_RE.finditer(text):
            if not (DOCS / m.group(1).lstrip("/")).exists():
                errors.append(f"image: {slug} -> {m.group(1)} does not exist")
        for m in re.finditer(r"\]\((\.\.?/[^)\s#]+)", text):
            target = m.group(1)
            if not target.endswith((".md", ".mdx")):
                errors.append(
                    f"link: {slug} -> {target} is a relative link to a non-page; use a GitHub URL"
                )
        for m in REPO_RE.finditer(text):
            if not (DOCS.parent / m.group(1)).exists():
                errors.append(f"repo-link: {slug} -> {m.group(1)} does not exist in this checkout")
        if "<!--" in text:
            errors.append(
                f"mdx: {slug} has an HTML comment; Mintlify parses pages as MDX, use {{/* */}}"
            )
        if not text.startswith("---") or not re.search(
            r"^title:", text.split("---")[1] if text.startswith("---") else "", re.M
        ):
            errors.append(f"frontmatter: {slug} has no title")

    # 3. Endpoint references against the OpenAPI spec.
    spec_path = Path(args.openapi)
    if spec_path.exists():
        matchers = spec_matchers(json.loads(spec_path.read_text(encoding="utf-8")))
        for slug, path in all_pages.items():
            for line in path.read_text(encoding="utf-8").splitlines():
                if any(w in line.lower() for w in HISTORY_WORDS):
                    continue
                for method, ref in METHOD_RE.findall(line):
                    ref = ref.rstrip(".:,`")
                    ref = ref.split("?")[0]
                    if not ref or ref == "/" or any(ref.startswith(p) for p in NON_API):
                        continue
                    if "localhost" in line and "/v1/" in line:
                        continue
                    if not any(m == method and rx.match(ref) for m, rx in matchers):
                        errors.append(
                            f"endpoint: {slug}: {method} {ref} is not in the OpenAPI spec"
                        )
    else:
        print(f"(skipping endpoint check: {spec_path} not found)")

    # 4. Retired names.
    for slug, path in all_pages.items():
        if f"{slug}{path.suffix}" in LEGACY_OK_PAGES:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "legacy-ok" in line or any(w in line.lower() for w in HISTORY_WORDS):
                continue
            for rx, hint in RETIRED:
                if re.search(rx, line):
                    errors.append(f"retired: {slug}:{n}: '{rx}' -> {hint}")

    warnings = [
        e
        for e in errors
        if any(f": {p}" in e or f" {p}" in e.split("->")[0] for p in NOT_OWNED)
        and not e.startswith(("nav", "link: accessibility"))
        or ("file link" in e and any(p in e.split("->")[0] for p in NOT_OWNED))
    ]
    errors = [e for e in errors if e not in warnings]
    for w in warnings:
        print(f"warning (not owned): {w}")
    for e in errors:
        print(e)
    print(
        f"{len(all_pages)} pages, {len(nav)} nav entries, {len(errors)} problems, {len(warnings)} warnings"
    )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
