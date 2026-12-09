"""FastMCP server exposing the California codes."""

from __future__ import annotations

import functools
import os
import threading

from fastmcp import FastMCP

from . import queries as q
from .db import connect, default_db_path

mcp = FastMCP(
    "calaw",
    instructions=(
        "Unofficial full text of the 29 California codes and the California Constitution, "
        "from the Legislative Counsel's PUBINFO data. Use lookup_section for a known "
        "citation, search_statutes to find sections by words, browse_code to walk a code's "
        "table of contents. Always give the user the source_url and the effective date, "
        "and tell them to verify on leginfo.legislature.ca.gov before relying on the text."
    ),
)

_local = threading.local()


def _conn():
    conn = getattr(_local, "conn", None)
    if conn is None:
        path = default_db_path()
        if not path.exists():
            raise RuntimeError(
                f"No database at {path}. Run `calaw-mcp build` first (downloads the "
                "California code data and builds it), or set CALAW_DB."
            )
        conn = connect(path, readonly=True)
        _local.conn = conn
    return conn


def _errors(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except q.LookupError_ as e:
            return {"error": str(e)}
    return wrapper


@mcp.tool
@_errors
def lookup_section(citation: str | None = None, code: str | None = None,
                   section: str | None = None, article: str | None = None,
                   as_of_date: str | None = None) -> dict:
    """Get the text of one California code section.

    Pass a citation ("Pen. Code § 187", "Penal Code section 187(a)", "Cal. Civ. Proc.
    Code § 425.16", "PEN 187", "Cal. Const., art. I, § 7"), or code + section
    (code may be a name or leginfo abbreviation like PEN, CCP, WIC; for the
    Constitution use code CONS and give article). as_of_date (YYYY-MM-DD) chooses among
    versions PUBINFO currently carries when one takes effect later.
    """
    return q.lookup_section(_conn(), citation, code, section, article, as_of_date)


@mcp.tool
@_errors
def search_statutes(query: str, code: str | None = None, limit: int = 20,
                    offset: int = 0) -> dict:
    """Full-text search across current California code sections.

    Plain words are ANDed together. SQLite FTS5 syntax also works: "exact phrase",
    OR, NOT, NEAR(a b, 5), prefix*. Optional code filter (e.g. "Penal Code" or PEN).
    """
    return q.search_statutes(_conn(), query, code, limit, offset)


@mcp.tool
@_errors
def list_codes() -> list[dict]:
    """List the California codes with their abbreviations and section counts."""
    return q.list_codes(_conn())


@mcp.tool
@_errors
def browse_code(code: str, treepath: str | None = None) -> dict:
    """Walk a code's table of contents.

    Without treepath, returns the top-level divisions/parts/titles. Pass a child's
    treepath to go deeper; nodes that hold sections list their section numbers.
    """
    return q.browse_code(_conn(), code, treepath)


@mcp.tool
@_errors
def get_section_context(citation: str | None = None, code: str | None = None,
                        section: str | None = None, before: int = 2,
                        after: int = 2) -> dict:
    """A section plus its neighbors in the same chapter/article (useful for definitions)."""
    return q.section_context(_conn(), citation, code, section, before, after)


@mcp.tool
@_errors
def get_section_history(citation: str | None = None, code: str | None = None,
                        section: str | None = None, article: str | None = None) -> dict:
    """Every version of a section this database has recorded, including repealed ones."""
    return q.section_history(_conn(), citation, code, section, article)


@mcp.tool
@_errors
def find_references_to(citation: str | None = None, code: str | None = None,
                       section: str | None = None, limit: int = 50) -> dict:
    """Find code sections whose text refers to the given section."""
    return q.find_references(_conn(), citation, code, section, limit)


@mcp.tool
@_errors
def get_database_stats() -> dict:
    """When the data was last updated and how many sections it holds."""
    return q.stats(_conn())


def main() -> None:
    transport = os.environ.get("CALAW_TRANSPORT", "stdio")
    if transport == "http":
        mcp.run(transport="http", host=os.environ.get("CALAW_HOST", "127.0.0.1"),
                port=int(os.environ.get("CALAW_PORT", "8000")))
    else:
        mcp.run()


if __name__ == "__main__":
    main()
