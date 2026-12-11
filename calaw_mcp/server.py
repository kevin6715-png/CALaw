"""FastMCP server exposing the California codes."""

from __future__ import annotations

import functools
import os
import threading

from fastmcp import FastMCP

from . import queries as q
from . import cases_queries as cq
from . import regs_queries as rq
from .cases import connect as connect_cases
from .cases import default_cases_db_path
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
        "verify regulations on govt.westlaw.com/calregs. "
        "California Supreme Court and Court of Appeal opinions (1850 to the latest quarterly "
        "CourtListener dump) are available through the *_case(s) tools; "
        "find_cases_citing_statute finds decisions that cite a code section. Give users the "
        "case citation and CourtListener link, and remind them to check that a case is still "
        "good law before relying on it."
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


def _cases_conn():
    conn = getattr(_local, "cases_conn", None)
    if conn is None:
        path = default_cases_db_path()
        if not path.exists():
            raise q.LookupError_(
                f"No case law database at {path}. Run `calaw-mcp fetch-db --cases` to download "
                "it, or set CALAW_CASES_DB."
            )
        conn = connect_cases(path, readonly=True)
        _local.cases_conn = conn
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


@mcp.tool
@_errors
def lookup_case(citation: str | None = None, case_id: int | None = None,
                include_text: bool = True, max_chars: int = 20000, offset: int = 0) -> dict:
    """Get a California Supreme Court or Court of Appeal decision and its opinion text.

    Pass a reporter citation ("60 Cal.4th 1", "1 Cal.App.5th 100", "17 Cal.3d 425",
    "180 Cal.Rptr.3d 1"), a case name ("Tarasoff v. Regents"), or a case_id from another
    tool. Long opinions come back in pieces of max_chars characters; pass next_offset as
    offset to read on. include_text=false returns only the details.
    """
    return cq.lookup_case(_cases_conn(), citation, case_id, include_text, max_chars, offset)


@mcp.tool
@_errors
def search_cases(query: str, court: str | None = None, date_from: str | None = None,
                 date_to: str | None = None, published_only: bool = False, limit: int = 10,
                 offset: int = 0) -> dict:
    """Full-text search of California appellate opinions, or find a case by name.

    Plain words are ANDed; FTS5 syntax ("exact phrase", OR, NOT, NEAR(a b, 10), prefix*)
    also works. A query like "People v. Anderson" also matches case names. court is
    'supreme', 'appeal' or 'appellate division'; dates are YYYY or YYYY-MM-DD.
    """
    return cq.search_cases(_cases_conn(), query, court, date_from, date_to, published_only,
                           limit, offset)


@mcp.tool
@_errors
def find_cases_citing_statute(citation: str | None = None, code: str | None = None,
                              section: str | None = None, article: str | None = None,
                              court: str | None = None, date_from: str | None = None,
                              date_to: str | None = None, published_only: bool = False,
                              sort: str = "cited_by", limit: int = 25, offset: int = 0) -> dict:
    """California decisions that cite a code section or a section of the Constitution.

    Pass a citation ("Pen. Code § 187", "Code Civ. Proc. § 425.16", "Cal. Const., art. I,
    § 7") or code + section. sort: cited_by (most-cited cases first, the default), newest,
    oldest, or mentions (cases that discuss the section most).
    """
    return cq.cases_citing_statute(_cases_conn(), citation, code, section, article, court,
                                   date_from, date_to, published_only, sort, limit, offset)


@mcp.tool
@_errors
def find_cases_citing_regulation(citation: str | None = None, title: str | None = None,
                                 section: str | None = None, court: str | None = None,
                                 date_from: str | None = None, date_to: str | None = None,
                                 sort: str = "cited_by", limit: int = 25, offset: int = 0) -> dict:
    """California decisions that cite a California Code of Regulations section
    ("Cal. Code Regs., tit. 8, § 3203", "8 CCR 3203", or title + section)."""
    return cq.cases_citing_regulation(_cases_conn(), citation, title, section, court,
                                      date_from, date_to, sort, limit, offset)


@mcp.tool
@_errors
def get_case_citations(citation: str | None = None, case_id: int | None = None,
                       direction: str = "cited_by", court: str | None = None,
                       sort: str = "cited_by", limit: int = 25, offset: int = 0) -> dict:
    """Which California decisions cite a case (direction="cited_by"), or which ones it
    cites (direction="cites"). sort: cited_by, newest, oldest, or mentions."""
    return cq.case_citations(_cases_conn(), citation, case_id, direction, court, sort, limit, offset)


@mcp.tool
@_errors
def get_cases_stats() -> dict:
    """Which CourtListener dump the case law comes from, and how many decisions per court."""
    return cq.cases_stats(_cases_conn())


def main() -> None:
    transport = os.environ.get("CALAW_TRANSPORT", "stdio")
    if transport == "http":
        mcp.run(transport="http", host=os.environ.get("CALAW_HOST", "127.0.0.1"),
                port=int(os.environ.get("CALAW_PORT", "8000")))
    else:
        mcp.run()


if __name__ == "__main__":
    main()
