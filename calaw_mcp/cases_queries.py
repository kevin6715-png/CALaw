"""Query layer for the case law tools. Each function takes a calcases.db connection."""

from __future__ import annotations

import json
import re

from .cases_text import parse_case_citation
from .cites import CODES, normalize_section, parse_citation, resolve_code
from .queries import LookupError_
from .regs_parse import parse_reg_citation

DISCLAIMER = (
    "Unofficial text from CourtListener (Free Law Project), which includes Harvard's Caselaw "
    "Access Project. Opinions may have OCR errors and may have been modified, depublished, "
    "or overruled; check the official reporter and a citator before relying on one."
)

COURTS = {"cal": "Cal. Supreme Ct.", "calctapp": "Cal. Ct. App.",
          "calappdeptsuper": "App. Div. Super. Ct."}
_COURT_ALIASES = {
    "supreme": "cal", "supreme court": "cal", "cal": "cal", "csc": "cal", "california supreme court": "cal",
    "appeal": "calctapp", "court of appeal": "calctapp", "court of appeals": "calctapp",
    "ctapp": "calctapp", "calctapp": "calctapp", "app": "calctapp",
    "appellate division": "calappdeptsuper", "superior": "calappdeptsuper",
    "calappdeptsuper": "calappdeptsuper",
}


def _court_filter(court: str | None) -> tuple[str, list]:
    if not court:
        return "", []
    c = _COURT_ALIASES.get(court.strip().lower())
    if not c:
        raise LookupError_(f"Unknown court {court!r}. Use 'supreme', 'appeal' or 'appellate division'.")
    if c == "calctapp":
        return " AND c.court LIKE 'calctapp%'", []
    return " AND c.court = ?", [c]


def _filters(court=None, date_from=None, date_to=None, published_only=False) -> tuple[str, list]:
    sql, args = _court_filter(court)
    for v, op in ((date_from, ">="), (date_to, "<=")):
        if v:
            if not re.fullmatch(r"\d{4}(-\d\d(-\d\d)?)?", v):
                raise LookupError_(f"Dates look like 2020 or 2020-06-30, not {v!r}.")
            if op == "<=" and len(v) < 10:
                v = v + ("-12-31" if len(v) == 4 else "-31")
            sql += f" AND c.date_filed {op} ?"
            args.append(v)
    if published_only:
        sql += " AND c.status = 'published'"
    return sql, args


def _court_name(court: str) -> str:
    if court.startswith("calctapp"):
        return COURTS["calctapp"]
    return COURTS.get(court, court)


def _summary(r) -> dict:
    out = {
        "case_id": r["id"],
        "name": r["case_name"],
        "citation": r["citations"],
        "court": _court_name(r["court"]),
        "date_filed": r["date_filed"],
        "status": r["status"],
        "cited_by_count": r["cited_by_count"],
        "url": f"https://www.courtlistener.com/opinion/{r['id']}/{r['slug'] or 'x'}/",
    }
    return {k: v for k, v in out.items() if v not in (None, "")}


def _find_case(conn, citation: str | None = None, case_id: int | None = None):
    if case_id:
        r = conn.execute("SELECT * FROM cases WHERE id=?", (int(case_id),)).fetchone()
        if not r:
            raise LookupError_(f"No case with id {case_id}.")
        return r
    if not citation:
        raise LookupError_("Give a citation (e.g. '60 Cal.4th 1') or a case_id.")
    p = parse_case_citation(citation)
    if p:
        vol, rep, page = p
        rows = conn.execute(
            "SELECT c.* FROM case_cites k JOIN cases c ON c.id = k.case_id "
            "WHERE k.reporter_norm=? AND k.volume=? AND k.page=?", (rep, vol, page)).fetchall()
        if rows:
            return rows[0]
        raise LookupError_(f"No California case at {citation!r} in this database. Try search_cases "
                           "with the case name.")
    # Treat it as a case name.
    rows = _name_matches(conn, citation, 2)
    if rows:
        return rows[0]
    raise LookupError_(f"Could not find {citation!r}. Give a reporter citation like '60 Cal.4th 1' "
                       "or use search_cases.")


def _name_matches(conn, name: str, limit: int):
    words = [w for w in re.findall(r"[A-Za-z0-9']+", name) if w.lower() not in ("v", "vs", "in", "re", "the", "of")]
    if not words:
        return []
    q = " AND ".join(f'"{w}"' for w in words)
    return conn.execute(
        "SELECT c.* FROM cases_name_fts f JOIN cases c ON c.id = f.rowid WHERE cases_name_fts MATCH ? "
        "ORDER BY (c.status='published') DESC, c.cited_by_count DESC LIMIT ?", (q, limit)).fetchall()


def lookup_case(conn, citation: str | None = None, case_id: int | None = None,
                include_text: bool = True, max_chars: int = 20000, offset: int = 0) -> dict:
    r = _find_case(conn, citation, case_id)
    out = _summary(r)
    out.update({k: r[k] for k in ("case_name_full", "docket_number", "judges", "disposition")
                if r[k]})
    if r["summary"]:
        out["summary"] = r["summary"][:3000]
    ops = conn.execute("SELECT * FROM opinions WHERE case_id=? ORDER BY id", (r["id"],)).fetchall()
    # CourtListener sometimes keeps a "combined" copy next to the separate majority,
    # concurrence and dissent; show the separate ones and skip the duplicate.
    if len(ops) > 1 and any(o["type"] != "combined" for o in ops):
        ops = [o for o in ops if o["type"] != "combined"]
    out["opinions"] = [{"type": o["type"], "author": o["author"], "length": len(o["text"] or "")}
                       for o in ops]
    if include_text:
        full = "\n\n".join(
            (f"=== {o['type'].upper()} OPINION" + (f" ({o['author']})" if o["author"] else "") + " ===\n"
             if len(ops) > 1 else "") + (o["text"] or "") for o in ops)
        offset = max(0, int(offset))
        max_chars = max(1000, int(max_chars))
        out["text"] = full[offset: offset + max_chars]
        if offset + max_chars < len(full):
            out["text_truncated"] = True
            out["next_offset"] = offset + max_chars
            out["total_chars"] = len(full)
    out["disclaimer"] = DISCLAIMER
    return out


def _fts_query(q: str) -> str:
    if re.search(r'["()*]|\b(?:AND|OR|NOT|NEAR)\b', q):
        return q
    return " ".join(f'"{w}"' for w in re.findall(r"[\w'.§-]+", q))


def search_cases(conn, query: str, court: str | None = None, date_from: str | None = None,
                 date_to: str | None = None, published_only: bool = False, limit: int = 10,
                 offset: int = 0) -> dict:
    if not query or not query.strip():
        raise LookupError_("Give some words to search for.")
    where, args = _filters(court, date_from, date_to, published_only)
    limit = max(1, min(int(limit), 50))
    # A case name ("People v. Anderson")?
    name_hits = []
    if re.search(r"\bv\.?\s|\bin re\b|\bestate of\b", query, re.I):
        words = [w for w in re.findall(r"[A-Za-z0-9']+", query)
                 if w.lower() not in ("v", "vs", "in", "re", "the", "of")]
        if words:
            name_hits = conn.execute(
                "SELECT c.* FROM cases_name_fts f JOIN cases c ON c.id=f.rowid WHERE cases_name_fts MATCH ?"
                + where + " ORDER BY (c.status='published') DESC, c.cited_by_count DESC LIMIT ?",
                [" AND ".join(f'"{w}"' for w in words), *args, limit]).fetchall()
    try:
        rows = conn.execute(
            "SELECT c.*, snippet(opinions_fts, 0, '[', ']', ' … ', 40) AS snip "
            "FROM opinions_fts JOIN opinions o ON o.id = opinions_fts.rowid JOIN cases c ON c.id = o.case_id "
            "WHERE opinions_fts MATCH ?" + where + " ORDER BY bm25(opinions_fts) LIMIT ? OFFSET ?",
            [_fts_query(query), *args, limit * 3, max(0, int(offset))]).fetchall()
    except Exception as e:  # bad FTS syntax
        raise LookupError_(f"Search syntax problem: {e}") from e
    seen, results = set(), []
    for r in list(name_hits) + list(rows):
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        d = _summary(r)
        if "snip" in r.keys() and r["snip"]:
            d["snippet"] = r["snip"]
        else:
            d["matched"] = "case name"
        results.append(d)
        if len(results) >= limit:
            break
    return {"query": query, "results": results, "disclaimer": DISCLAIMER}


_SORTS = {
    "cited_by": "c.cited_by_count DESC, c.date_filed DESC",
    "newest": "c.date_filed DESC",
    "oldest": "c.date_filed ASC",
    "mentions": "s.mentions DESC, c.cited_by_count DESC",
}


def _sort(sort: str) -> str:
    if sort not in _SORTS:
        raise LookupError_(f"sort must be one of {', '.join(_SORTS)}.")
    return _SORTS[sort]


def cases_citing_statute(conn, citation: str | None = None, code: str | None = None,
                         section: str | None = None, article: str | None = None,
                         court: str | None = None, date_from: str | None = None,
                         date_to: str | None = None, published_only: bool = False,
                         sort: str = "cited_by", limit: int = 25, offset: int = 0) -> dict:
    if code and section:
        c = resolve_code(code)
        if not c:
            raise LookupError_(f"Unknown code {code!r}.")
        sec, art = normalize_section(section), (article or "").upper().replace(" ", "")
    elif citation:
        cit = parse_citation(citation)
        if not cit:
            raise LookupError_(f"Could not parse {citation!r}. Try 'Pen. Code § 187' or 'Cal. Const., art. I, § 7'.")
        c, sec, art = cit.code, cit.section, (cit.article or "").replace(" ", "")
    else:
        raise LookupError_("Give a statute citation, or code and section.")
    if c == "CONS" and not art:
        raise LookupError_("For the Constitution, give the article too, e.g. 'Cal. Const., art. I, § 7'.")
    where, args = _filters(court, date_from, date_to, published_only)
    base = ("FROM statute_cites s JOIN cases c ON c.id = s.case_id "
            "WHERE s.code=? AND s.article=? AND s.section=?" + where)
    total = conn.execute("SELECT COUNT(*) " + base, [c, art, sec, *args]).fetchone()[0]
    rows = conn.execute(f"SELECT c.*, s.mentions {base} ORDER BY {_sort(sort)} LIMIT ? OFFSET ?",
                        [c, art, sec, *args, max(1, min(int(limit), 100)), max(0, int(offset))]).fetchall()
    disp = (f"Cal. Const., art. {art}, § {sec}" if c == "CONS" else f"{CODES[c][1]}, § {sec}")
    return {"statute": disp, "total": total,
            "results": [{**_summary(r), "mentions": r["mentions"]} for r in rows],
            "note": "Counts citations written out with the code name (e.g. 'Pen. Code, § 187' or "
                    "'section 187 of the Penal Code'). Opinions that only say 'section 187' after "
                    "naming the code once are found by search_cases instead.",
            "disclaimer": DISCLAIMER}


def cases_citing_regulation(conn, citation: str | None = None, title: str | None = None,
                            section: str | None = None, court: str | None = None,
                            date_from: str | None = None, date_to: str | None = None,
                            sort: str = "cited_by", limit: int = 25, offset: int = 0) -> dict:
    if title and section:
        t, sec = str(title).strip().lstrip("0"), section.strip().lower()
    elif citation:
        p = parse_reg_citation(citation)
        if not p:
            raise LookupError_(f"Could not parse {citation!r}. Try 'Cal. Code Regs., tit. 8, § 3203' or '8 CCR 3203'.")
        t, sec = p[0], p[1].lower()
    else:
        raise LookupError_("Give a regulation citation, or title and section.")
    where, args = _filters(court, date_from, date_to)
    base = "FROM reg_cites s JOIN cases c ON c.id = s.case_id WHERE s.title=? AND s.section=?" + where
    total = conn.execute("SELECT COUNT(*) " + base, [t, sec, *args]).fetchone()[0]
    rows = conn.execute(f"SELECT c.*, s.mentions {base} ORDER BY {_sort(sort)} LIMIT ? OFFSET ?",
                        [t, sec, *args, max(1, min(int(limit), 100)), max(0, int(offset))]).fetchall()
    return {"regulation": f"Cal. Code Regs., tit. {t}, § {sec}", "total": total,
            "results": [{**_summary(r), "mentions": r["mentions"]} for r in rows],
            "disclaimer": DISCLAIMER}


def case_citations(conn, citation: str | None = None, case_id: int | None = None,
                   direction: str = "cited_by", court: str | None = None,
                   sort: str = "cited_by", limit: int = 25, offset: int = 0) -> dict:
    r = _find_case(conn, citation, case_id)
    if direction not in ("cited_by", "cites"):
        raise LookupError_("direction is 'cited_by' (later cases citing it) or 'cites' (cases it cites).")
    a, b = ("cited", "citing") if direction == "cited_by" else ("citing", "cited")
    where, args = _filters(court)
    order = _sort(sort).replace("s.mentions", "l.depth")
    base = f"FROM case_links l JOIN cases c ON c.id = l.{b} WHERE l.{a}=?" + where
    total = conn.execute("SELECT COUNT(*) " + base, [r["id"], *args]).fetchone()[0]
    rows = conn.execute(f"SELECT c.*, l.depth {base} ORDER BY {order} LIMIT ? OFFSET ?",
                        [r["id"], *args, max(1, min(int(limit), 100)), max(0, int(offset))]).fetchall()
    return {"case": _summary(r), "direction": direction, "total": total,
            "results": [{**_summary(x), "times_cited": x["depth"]} for x in rows],
            "note": "Only California decisions in this database are listed.",
            "disclaimer": DISCLAIMER}


def cases_stats(conn) -> dict:
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM case_meta")}
    merged: dict[str, int] = {}
    for c, n in conn.execute("SELECT court, COUNT(*) FROM cases GROUP BY court"):
        merged[_court_name(c)] = merged.get(_court_name(c), 0) + n
    span = conn.execute("SELECT MIN(date_filed), MAX(date_filed) FROM cases").fetchone()
    return {"dump": meta.get("dump"), "built": meta.get("built"), "source": meta.get("source"),
            "cases_by_court": merged, "earliest": span[0], "latest": span[1],
            "build_stats": json.loads(meta.get("stats") or "{}"), "disclaimer": DISCLAIMER}
