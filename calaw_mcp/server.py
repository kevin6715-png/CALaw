"""FastMCP server exposing the California codes."""

from __future__ import annotations

import functools
import os
import threading

from fastmcp import FastMCP

from . import queries as q
from . import regs_queries as rq
from .db import connect, default_db_path
from .regs import connect as connect_regs
from .regs import default_regs_db_path

mcp = FastMCP(
    "calaw",
    instructions=(
        "Unofficial full text of the 29 California codes and the California Constitution, "
        "from the Legislative Counsel's PUBINFO data. Use lookup_section for a known "
        "citation, search_statutes to find sections by words, browse_code to walk a code's "
        "table of contents. Always give the user the source_url and the effective date, "
        "and tell them to verify on leginfo.legislature.ca.gov before relying on the text. "
        "The California Code of Regulations (agency rules, Titles 1-28) is available through "
        "the *_regulation(s) tools, copied from Cornell LII's quarterly mirror; tell users to "
        "verify regulations on govt.westlaw.com/calregs."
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


def _regs_conn():
    conn = getattr(_local, "regs_conn", None)
    if conn is None:
        path = default_regs_db_path()
        if not path.exists():
            raise q.LookupError_(
                f"No regulations database at {path}. Run `calaw-mcp fetch-db --regs` to download "
                "it (or `calaw-mcp crawl-regs` to build it, which takes days), or set CALAW_REGS_DB."
            )
        conn = connect_regs(path, readonly=True)
        _local.regs_conn = conn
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


@mcp.tool
@_errors
def lookup_regulation(citation: str | None = None, title: str | None = None,
                      section: str | None = None) -> dict:
    """Get the text of one California Code of Regulations section.

    Pass a citation ("Cal. Code Regs., tit. 8, § 3203", "8 CCR 3203", "Title 22,
    section 70751") or title + section. Returns the text, the Authority/Reference note
    (the statutes it implements), the history note and the source link.
    """
    return rq.lookup_regulation(_regs_conn(), citation, title, section)


@mcp.tool
@_errors
def search_regulations(query: str, title: str | None = None, limit: int = 20,
                       offset: int = 0) -> dict:
    """Full-text search across current California regulations (headings, text, notes).

    Plain words are ANDed together; FTS5 syntax ("phrase", OR, NOT, NEAR(), prefix*) also
    works. Optional title filter, e.g. "8" for Industrial Relations.
    """
    return rq.search_regulations(_regs_conn(), query, title, limit, offset)


@mcp.tool
@_errors
def browse_regulations(title: str | None = None, path: str | None = None) -> dict:
    """Walk the CCR table of contents.

    No arguments lists the titles. Pass title (e.g. "8") for its divisions, or a child's
    path to go deeper; the lowest levels list their sections.
    """
    return rq.browse_regulations(_regs_conn(), title, path)


@mcp.tool
@_errors
def get_regulation_history(citation: str | None = None, title: str | None = None,
                           section: str | None = None) -> dict:
    """Every version of a regulation this database has recorded since its first crawl."""
    return rq.regulation_history(_regs_conn(), citation, title, section)


@mcp.tool
@_errors
def find_regulations_implementing(code: str, section: str, limit: int = 50) -> dict:
    """Regulations whose Authority or Reference note cites a statute section.

    For example code "Labor Code" (or LAB) and section "6401.7" finds the Cal/OSHA rules
    adopted under or implementing it.
    """
    return rq.regulations_implementing(_regs_conn(), code, section, limit)


@mcp.tool
@_errors
def get_regulations_stats() -> dict:
    """When the regulations were last crawled, crawl progress, and section counts."""
    return rq.regs_stats(_regs_conn())


def main() -> None:
    transport = os.environ.get("CALAW_TRANSPORT", "stdio")
    if transport == "http":
        mcp.run(transport="http", host=os.environ.get("CALAW_HOST", "127.0.0.1"),
                port=int(os.environ.get("CALAW_PORT", "8000")))
    else:
        mcp.run()


if __name__ == "__main__":
    main()
