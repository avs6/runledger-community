"""One pagination standard for list endpoints (review: pagination audit).

Every collection endpoint takes ``?limit=&offset=`` (default 200, max 1000) so no list
grows without bound, and reports the full size in response headers:

    X-Total-Count: <rows matching the filters>
    X-Has-More:    true | false

Response bodies are unchanged, so existing clients keep working; clients that page read
the headers (``apps/web/lib/api.ts`` → ``apiFetchPage``).

Usage in a router::

    @router.get("/things")
    async def list_things(page: PageDep, response: Response, db: DbDep):
        stmt = select(Thing).where(...).order_by(Thing.created_at.desc(), Thing.id)
        rows = await paginate(db, stmt, page, response)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

DEFAULT_LIMIT = 200
MAX_LIMIT = 1000


@dataclass(frozen=True)
class PageParams:
    limit: int
    offset: int


def page_params(
    limit: Annotated[
        int, Query(ge=1, le=MAX_LIMIT, description="Max rows to return")
    ] = DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0, description="Rows to skip")] = 0,
) -> PageParams:
    return PageParams(limit=limit, offset=offset)


PageDep = Annotated[PageParams, Depends(page_params)]


def set_page_headers(response: Response, total: int, page: PageParams, returned: int) -> None:
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Has-More"] = "true" if page.offset + returned < total else "false"


async def paginate(
    db: AsyncSession, stmt: Any, page: PageParams, response: Response | None = None
) -> list[Any]:
    """Run ``stmt`` (an ORM select) for one page; set the total headers when given."""
    total = (
        await db.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))
    ).scalar_one()
    rows = list((await db.execute(stmt.limit(page.limit).offset(page.offset))).scalars().all())
    if response is not None:
        set_page_headers(response, int(total), page, len(rows))
    return rows


def paginate_list(
    items: list[Any], page: PageParams, response: Response | None = None
) -> list[Any]:
    """Page an already-built list (aggregations, merged sources)."""
    chunk = items[page.offset : page.offset + page.limit]
    if response is not None:
        set_page_headers(response, len(items), page, len(chunk))
    return chunk


# ── Sort and search (review Wave 3.5 #30) ─────────────────────────────────────
#
# Lists that the dashboard's DataTable pages on the server also take
# ``?sort=<key>&dir=asc|desc`` (an unknown key is a 422 naming the allowed ones) and,
# where the rows can be searched, ``?q=``. Each router keeps its own ``<THING>_SORTS``
# map of public sort key → column, so the API never sorts by an arbitrary column.

SortDirQuery = Annotated[str, Query(alias="dir", pattern="^(asc|desc)$")]


def sort_order(
    sort: str | None,
    direction: str,
    sorts: dict[str, Any],
    default: list[Any],
    tiebreak: Any,
) -> list[Any]:
    """ORDER BY clauses for ``sort``/``dir``: ``default`` when no sort is asked for,
    otherwise the mapped column (nulls last) then ``tiebreak`` so pages are stable."""
    if sort is None:
        return default
    if sort not in sorts:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unknown sort {sort!r}; allowed: {', '.join(sorts)}",
        )
    col = sorts[sort]
    primary = col.asc().nulls_last() if direction == "asc" else col.desc().nulls_last()
    return [primary, tiebreak]


def check_sort(sort: str | None, allowed: Any) -> None:
    """422 for a sort key outside ``allowed`` (for lists sorted in Python)."""
    if sort is not None and sort not in allowed:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unknown sort {sort!r}; allowed: {', '.join(allowed)}",
        )


def sort_help(sorts: Any) -> str:
    return "Sort key: " + ", ".join(sorts)


def like_pattern(text: str) -> str:
    """``%text%`` with LIKE wildcards escaped; use with ``.ilike(p, escape=LIKE_ESCAPE)``."""
    escaped = (
        text.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", LIKE_ESCAPE + "%")
        .replace("_", LIKE_ESCAPE + "_")
    )
    return f"%{escaped}%"


LIKE_ESCAPE = chr(92)  # a single backslash


def ilike_any(q: str | None, *cols: Any) -> Any | None:
    """``col1 ILIKE %q% OR col2 ILIKE %q% …`` for a non-blank ``q``, else None."""
    if not q or not q.strip():
        return None
    pattern = like_pattern(q.strip())
    return or_(*(c.ilike(pattern, escape=LIKE_ESCAPE) for c in cols))
