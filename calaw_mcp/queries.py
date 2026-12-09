"""Query layer behind the MCP tools. Each function takes a sqlite3 connection."""

from __future__ import annotations

import datetime as dt
import re
import sqlite3

from .cites import CODES, Citation, leginfo_url, normalize_section, parse_citation, resolve_code
from .db import section_key

DISCLAIMER = (
    "Unofficial text from the Legislative Counsel's PUBINFO data. Verify against "
    "leginfo.legislature.ca.gov before relying on it."
)


class LookupError_(ValueError):
    pass


def _resolve(citation: str | None, code: str | None, section: str | None,
             article: str | None = None) -> Citation:
    if code and section:
        c = resolve_code(code)
        if not c:
            raise LookupError_(f"Unknown code {code!r}. Use list_codes for valid codes.")
        return Citation(code=c, section=normalize_section(section),
                        article=article.upper() if article else None)
    if citation:
        cit = parse_citation(citation)
        if not cit:
            raise LookupError_(
                f"Could not parse {citation!r}. Try forms like 'Pen. Code § 187', "
                "'Penal Code section 187', 'PEN 187', or 'Cal. Const. art. I, § 7'."
            )
        if article and cit.code == "CONS":
            cit.article = article.upper()
        return cit
    raise LookupError_("Give a citation, or both code and section.")


def _meta(conn) -> dict:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}


def _hierarchy(row) -> dict:
    return {k: row[k] for k in ("division", "title", "part", "chapter", "article") if row[k]}


_DATE = r"((?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, \d{4})"
_OP_START = re.compile(r"\boperative\s+(?:on\s+(?:or\s+after\s+)?)?" + _DATE, re.I)
_OP_END = re.compile(r"\b(?:Repealed as of|Inoperative)\s+" + _DATE, re.I)


def _iso(d: str) -> str | None:
    try:
        return dt.datetime.strptime(d, "%B %d, %Y").date().isoformat()
    except ValueError:
        return None


def operative_window(row) -> tuple[str | None, str | None]:
    """(operative_from, operative_until) from effective date and the history line."""
    hist = row["history"] or ""
    start = row["effective_date"]
    m = _OP_START.search(hist)
    if m and (d := _iso(m.group(1))) and (not start or d > start):
        start = d
    m = _OP_END.search(hist)
    end = _iso(m.group(1)) if m else None
    return start, end


def _version_payload(row, include_text: bool = True) -> dict:
    op_from, op_until = operative_window(row)
    out = {
        "effective_date": row["effective_date"],
        "operative_from": op_from,
        "operative_until": op_until,
        "history": row["history"],
        "enacted_or_amended_by": " ".join(
            x for x in (
                f"Stats. {row['op_statutes']}" if row["op_statutes"] else "",
                f"ch. {row['op_chapter']}" if row["op_chapter"] else "",
                f"§ {row['op_section']}" if row["op_section"] else "",
            ) if x
        ) or None,
        "first_seen": row["first_seen"],
        "removed_on": row["removed_on"],
    }
    if include_text:
        out["text"] = row["text"]
    return out


def _current_rows(conn, cit: Citation) -> list[sqlite3.Row]:
    if cit.code == "CONS" and not cit.article:
        rows = conn.execute(
            "SELECT * FROM section_versions WHERE law_code='CONS' AND section_key LIKE ? "
            "AND removed_on IS NULL ORDER BY article, effective_date",
            (f"%-{cit.section}",),
        ).fetchall()
        return rows
    key = section_key(cit.code, cit.section, cit.article)
    return conn.execute(
        "SELECT * FROM section_versions WHERE law_code=? AND section_key=? "
        "AND removed_on IS NULL ORDER BY effective_date",
        (cit.code, key),
    ).fetchall()


def _heading_for(conn, code: str, version_id: str | None) -> dict | None:
    row = conn.execute(
        "SELECT n.* FROM toc_sections s JOIN toc_nodes n "
        "ON n.law_code=s.law_code AND n.treepath=s.treepath "
        "WHERE s.version_id=? LIMIT 1",
        (version_id,),
    ).fetchone()
    if not row:
        return None
    path = [row]
    tp = row["treepath"]
    while "." in tp:
        tp = tp.rsplit(".", 1)[0]
        parent = conn.execute(
            "SELECT * FROM toc_nodes WHERE law_code=? AND treepath=?", (code, tp)
        ).fetchone()
        if parent:
            path.insert(0, parent)
    return {"treepath": row["treepath"], "path": [p["heading"] for p in path]}


def lookup_section(conn, citation=None, code=None, section=None, article=None,
                   as_of_date=None) -> dict:
    cit = _resolve(citation, code, section, article)
    rows = _current_rows(conn, cit)
    if not rows:
        hist = conn.execute(
            "SELECT * FROM section_versions WHERE law_code=? AND section_key=? "
            "ORDER BY last_seen DESC LIMIT 1",
            (cit.code, section_key(cit.code, cit.section, cit.article)),
        ).fetchone()
        out = {"found": False, "citation": cit.display(),
               "message": "No current section with that number."}
        if hist:
            out["message"] = (f"This section is no longer in the code; it was last seen on "
                              f"{hist['last_seen']} (removed by {hist['removed_on']}).")
            out["last_version"] = _version_payload(hist)
        return out

    if cit.code == "CONS" and not cit.article and len({r["article"] for r in rows}) > 1:
        return {
            "found": False,
            "citation": cit.display(),
            "message": "The Constitution numbers sections within each article. Give an article.",
            "candidates": [f"Cal. Const., art. {r['article']}, § {cit.section}" for r in rows],
        }

    as_of = as_of_date or dt.date.today().isoformat()
    windows = {id(r): operative_window(r) for r in rows}
    in_force = [r for r in rows
                if (not windows[id(r)][0] or windows[id(r)][0] <= as_of)
                and (not windows[id(r)][1] or as_of < windows[id(r)][1])]
    future = [r for r in rows if windows[id(r)][0] and windows[id(r)][0] > as_of]
    if in_force:
        primary = max(in_force, key=lambda r: windows[id(r)][0] or "")
    else:
        primary = min(rows, key=lambda r: windows[id(r)][0] or "")
    others = [r for r in rows if r is not primary]

    out = {
        "found": True,
        "citation": cit.display() if cit.code != "CONS" else
        Citation("CONS", cit.section, primary["article"]).display(),
        "code_name": CODES.get(cit.code, (cit.code,))[0],
        "law_code": cit.code,
        "section": primary["section_num"],
        "pinpoint_requested": cit.pinpoint,
        "hierarchy": _hierarchy(primary),
        "toc": _heading_for(conn, cit.code, primary["version_id"]),
        **_version_payload(primary),
        "source_url": leginfo_url(cit.code, primary["section_num"], primary["article"]),
        "data_as_of": _meta(conn).get("snapshot"),
        "notice": DISCLAIMER,
    }
    if len(in_force) > 1:
        out["warning"] = (
            "PUBINFO lists more than one version of this section as current. California "
            "often carries alternate versions (for example one operative until a date and "
            "one operative after it). Read each version's history line."
        )
    if others:
        out["other_versions"] = [_version_payload(r) for r in others]
    if future and primary not in future:
        out["warning"] = (out.get("warning", "") + " A version that becomes operative later "
                          "exists; see other_versions.").strip()
    return out


_FTS_SYNTAX = re.compile(r'["*()]|\b(AND|OR|NOT|NEAR)\b')


def _fts_query(q: str) -> str:
    if _FTS_SYNTAX.search(q):
        return q
    words = re.findall(r"[\w']+", q)
    return " ".join(f'"{w}"' for w in words)


def search_statutes(conn, query: str, code: str | None = None, limit: int = 20,
                    offset: int = 0) -> dict:
    fts = _fts_query(query)
    if not fts.strip():
        raise LookupError_("Empty query.")
    params: list = [fts]
    where = "sections_fts MATCH ? AND v.removed_on IS NULL"
    if code:
        c = resolve_code(code)
        if not c:
            raise LookupError_(f"Unknown code {code!r}.")
        where += " AND v.law_code = ?"
        params.append(c)
    limit = max(1, min(int(limit), 100))
    total = conn.execute(
        f"SELECT COUNT(*) FROM sections_fts JOIN section_versions v ON v.rowid = sections_fts.rowid WHERE {where}",
        params,
    ).fetchone()[0]
    rows = conn.execute(
        f"SELECT v.law_code, v.section_num, v.article, v.effective_date, "
        f"snippet(sections_fts, 0, '[', ']', ' … ', 24) AS snip "
        f"FROM sections_fts JOIN section_versions v ON v.rowid = sections_fts.rowid "
        f"WHERE {where} ORDER BY bm25(sections_fts) LIMIT ? OFFSET ?",
        params + [limit, int(offset)],
    ).fetchall()
    return {
        "query": query,
        "fts_query": fts,
        "total": total,
        "results": [
            {
                "citation": Citation(r["law_code"], r["section_num"], r["article"]).display(),
                "law_code": r["law_code"],
                "section": r["section_num"],
                "effective_date": r["effective_date"],
                "snippet": r["snip"],
            }
            for r in rows
        ],
    }


def list_codes(conn) -> list[dict]:
    counts = dict(conn.execute(
        "SELECT law_code, COUNT(DISTINCT section_key) FROM section_versions "
        "WHERE removed_on IS NULL GROUP BY law_code"
    ).fetchall())
    titles = dict(conn.execute("SELECT code, title FROM codes").fetchall())
    out = []
    for code in sorted(set(titles) | set(counts) | set(CODES)):
        if code not in titles and code not in counts:
            continue
        out.append({
            "law_code": code,
            "name": titles.get(code) or CODES.get(code, (code,))[0],
            "citation_form": CODES[code][1] if code in CODES else None,
            "sections": counts.get(code, 0),
        })
    return out


def browse_code(conn, code: str, treepath: str | None = None) -> dict:
    c = resolve_code(code)
    if not c:
        raise LookupError_(f"Unknown code {code!r}.")
    if treepath:
        node = conn.execute("SELECT * FROM toc_nodes WHERE law_code=? AND treepath=?",
                            (c, treepath)).fetchone()
        if not node:
            raise LookupError_(f"No node {treepath!r} in {c}.")
        children = conn.execute(
            "SELECT treepath, heading, contains_sections FROM toc_nodes WHERE law_code=? "
            "AND treepath LIKE ? AND treepath NOT LIKE ? ORDER BY node_sequence",
            (c, f"{treepath}.%", f"{treepath}.%.%"),
        ).fetchall()
    else:
        node = None
        children = conn.execute(
            "SELECT treepath, heading, contains_sections FROM toc_nodes WHERE law_code=? "
            "AND treepath NOT LIKE '%.%' ORDER BY node_sequence",
            (c,),
        ).fetchall()
    out = {
        "law_code": c,
        "node": {"treepath": node["treepath"], "heading": node["heading"],
                 "history_note": node["history_note"]} if node else None,
        "children": [{"treepath": r["treepath"], "heading": r["heading"]} for r in children],
    }
    if treepath:
        secs = conn.execute(
            "SELECT section_num FROM toc_sections WHERE law_code=? AND treepath=? "
            "ORDER BY section_order",
            (c, treepath),
        ).fetchall()
        out["sections"] = [r["section_num"] for r in secs]
    return out


def section_context(conn, citation=None, code=None, section=None, before: int = 2,
                    after: int = 2) -> dict:
    cit = _resolve(citation, code, section)
    cur_rows = _current_rows(conn, cit)
    here = conn.execute(
        "SELECT treepath, section_order FROM toc_sections WHERE version_id=? LIMIT 1",
        (cur_rows[-1]["version_id"],),
    ).fetchone() if cur_rows else None
    if not here:
        return {"found": False, "message": "Section not in the table of contents.",
                "section": lookup_section(conn, code=cit.code, section=cit.section)}
    rows = conn.execute(
        "SELECT s.section_num, s.section_order, v.article FROM toc_sections s "
        "LEFT JOIN section_versions v ON v.version_id = s.version_id AND v.removed_on IS NULL "
        "WHERE s.law_code=? AND s.treepath=? ORDER BY s.section_order",
        (cit.code, here["treepath"]),
    ).fetchall()
    idx = next(i for i, r in enumerate(rows) if r["section_order"] == here["section_order"])
    picked = rows[max(0, idx - before): idx + after + 1]
    node = conn.execute("SELECT heading FROM toc_nodes WHERE law_code=? AND treepath=?",
                        (cit.code, here["treepath"])).fetchone()
    return {
        "law_code": cit.code,
        "toc_heading": node["heading"] if node else None,
        "treepath": here["treepath"],
        "sections": [
            {k: v for k, v in lookup_section(conn, code=cit.code, section=r["section_num"],
                                             article=r["article"]).items()
             if k in ("citation", "section", "effective_date", "history", "text", "found")}
            for r in picked
        ],
    }


def section_history(conn, citation=None, code=None, section=None, article=None) -> dict:
    cit = _resolve(citation, code, section, article)
    rows = conn.execute(
        "SELECT * FROM section_versions WHERE law_code=? AND section_key=? "
        "ORDER BY first_seen, effective_date",
        (cit.code, section_key(cit.code, cit.section, cit.article)),
    ).fetchall()
    meta = _meta(conn)
    return {
        "citation": cit.display(),
        "tracking_since": meta.get("first_snapshot"),
        "note": ("Versions are those seen in PUBINFO snapshots since tracking began. The "
                 "history line on each version is the Legislature's own amendment record."),
        "versions": [_version_payload(r) for r in rows],
    }


_CODE_PHRASE = {c: n[0] for c, n in CODES.items()}


def find_references(conn, citation=None, code=None, section=None, limit: int = 50) -> dict:
    """Sections whose text refers to the given section.

    Same-code references are found as "Section N" in that code's text; references from
    other codes as "Section N of the <Code name>". Lists ("Sections 186 and 187") are
    caught when N appears in a "Section(s) ..." run.
    """
    cit = _resolve(citation, code, section)
    sec = cit.section
    tokens = re.findall(r"\w+", sec)
    phrase = '"' + " ".join(tokens) + '"'
    name = _CODE_PHRASE.get(cit.code, "")
    num = re.escape(sec)
    # Number not followed by more digits or ".digit"; preceded by Section(s) run.
    run = rf"\bSections?\s+(?:[\w.]+(?:,\s*|\s+(?:and|or|to|through)\s+))*{num}(?![\d]|\.\d)"
    same_re = re.compile(run, re.I)
    other_re = re.compile(run + rf"[^.;]{{0,80}}?\bof\s+the\s+{re.escape(name)}", re.I) if name else None

    rows = conn.execute(
        "SELECT v.law_code, v.section_num, v.article, v.text FROM sections_fts "
        "JOIN section_versions v ON v.rowid = sections_fts.rowid "
        "WHERE sections_fts MATCH ? AND v.removed_on IS NULL LIMIT 20000",
        (f"text:{phrase}",),
    ).fetchall()
    hits = []
    for r in rows:
        if r["law_code"] == cit.code and normalize_section(r["section_num"]) == sec:
            continue
        if r["law_code"] == cit.code:
            m = same_re.search(r["text"])
            # Exclude "Section N of the <Other> Code"
            if m and re.match(r"[^.;]{0,80}?\bof\s+the\s+[A-Z][\w ]+Code", r["text"][m.end():]):
                m = None
        else:
            m = other_re.search(r["text"]) if other_re else None
        if m:
            s = max(0, m.start() - 120)
            hits.append({
                "citation": Citation(r["law_code"], r["section_num"], r["article"]).display(),
                "law_code": r["law_code"],
                "section": r["section_num"],
                "context": "…" + r["text"][s: m.end() + 120].replace("\n", " ") + "…",
            })
        if len(hits) >= limit:
            break
    return {"cited": cit.display(), "count": len(hits), "results": hits,
            "note": "Text-pattern matching; may miss references phrased unusually."}


def stats(conn) -> dict:
    meta = _meta(conn)
    return {
        "data_as_of": meta.get("snapshot"),
        "tracking_since": meta.get("first_snapshot"),
        "source": meta.get("source"),
        "current_sections": conn.execute(
            "SELECT COUNT(*) FROM section_versions WHERE removed_on IS NULL").fetchone()[0],
        "all_versions": conn.execute("SELECT COUNT(*) FROM section_versions").fetchone()[0],
        "codes": len(list_codes(conn)),
        "notice": DISCLAIMER,
    }
