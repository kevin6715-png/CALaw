"""Query layer for the California Code of Regulations database."""

from __future__ import annotations

import json
import re

from .cites import CODES, normalize_section, resolve_code
from .queries import LookupError_, _fts_query
from .regs import section_key
from .regs_parse import BASE, ROOT_PATH, parse_reg_citation

DISCLAIMER = (
    "Unofficial text of the California Code of Regulations, copied from Cornell LII's "
    "mirror (updated quarterly). The official version is at "
    "https://govt.westlaw.com/calregs. Verify there before relying on it."
)


def _cite(title: str, section: str) -> str:
    return f"Cal. Code Regs., tit. {title}, § {section}"


def _meta(conn) -> dict:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM reg_meta")}


def _resolve(citation, title, section) -> tuple[str, str, str | None]:
    if title and section:
        return str(title).strip().upper().removeprefix("TITLE").strip(), section.strip(), None
    if citation:
        c = parse_reg_citation(citation)
        if c:
            return c
        raise LookupError_(
            f"Could not parse {citation!r}. Try 'Cal. Code Regs., tit. 8, § 3203', "
            "'8 CCR 3203', or give title and section."
        )
    raise LookupError_("Give a citation, or both title and section.")


def _breadcrumbs(conn, section_path: str) -> list[str]:
    r = conn.execute(
        "SELECT node_path FROM reg_toc_sections WHERE section_path=? LIMIT 1", (section_path,)
    ).fetchone()
    crumbs = []
    path = r["node_path"] if r else None
    while path and path != ROOT_PATH:
        n = conn.execute("SELECT parent, label, heading FROM reg_nodes WHERE path=?", (path,)).fetchone()
        if not n:
            break
        crumbs.append(n["heading"] or n["label"] or path)
        path = n["parent"]
    return list(reversed(crumbs))


def _payload(conn, r, include_text=True) -> dict:
    out = {
        "citation": _cite(r["title"], r["section"]),
        "title": r["title"],
        "section": r["section"],
        "heading": r["heading"],
        "status": r["status"],
        "toc_path": _breadcrumbs(conn, r["path"]),
        "source_url": BASE + r["path"],
        "first_seen": r["first_seen"],
        "last_seen": r["last_seen"],
    }
    if r["removed_on"]:
        out["removed_on"] = r["removed_on"]
    if include_text:
        out["text"] = r["text"]
        out["authority_and_reference"] = r["note"]
        out["history"] = r["history"]
    if r["operative_dates"]:
        out["operative_dates"] = json.loads(r["operative_dates"])
    return out


def lookup_regulation(conn, citation=None, title=None, section=None) -> dict:
    t, s, pin = _resolve(citation, title, section)
    rows = conn.execute(
        "SELECT * FROM reg_versions WHERE title=? AND section_key=? AND removed_on IS NULL "
        "ORDER BY status IS NOT NULL, path",
        (t, section_key(s)),
    ).fetchall()
    if not rows:
        old = conn.execute(
            "SELECT * FROM reg_versions WHERE title=? AND section_key=? ORDER BY last_seen DESC LIMIT 1",
            (t, section_key(s)),
        ).fetchone()
        if old:
            return {"found": False, "message": f"{_cite(t, s)} is no longer listed (removed {old['removed_on']}).",
                    "last_version": _payload(conn, old), "disclaimer": DISCLAIMER}
        return {"found": False, "message": f"No section {_cite(t, s)} in this database.",
                "data_snapshot": _meta(conn).get("snapshot"), "disclaimer": DISCLAIMER}
    out = {"found": True, **_payload(conn, rows[0])}
    if pin:
        out["pinpoint"] = pin
    if len(rows) > 1:
        out["other_versions"] = [_payload(conn, r) for r in rows[1:]]
    m = _meta(conn)
    out["data_snapshot"] = m.get("snapshot") or m.get("round")
    out["disclaimer"] = DISCLAIMER
    return out


def search_regulations(conn, query: str, title: str | None = None, limit: int = 20,
                       offset: int = 0) -> dict:
    fts = _fts_query(query)
    if not fts.strip():
        raise LookupError_("Empty query.")
    where = "reg_fts MATCH ? AND v.removed_on IS NULL"
    params: list = [fts]
    if title:
        where += " AND v.title = ?"
        params.append(str(title).strip().upper().removeprefix("TITLE").strip())
    limit = max(1, min(int(limit), 100))
    join = "FROM reg_fts JOIN reg_versions v ON v.rowid = reg_fts.rowid"
    total = conn.execute(f"SELECT COUNT(*) {join} WHERE {where}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT v.title, v.section, v.heading, v.status, v.path, "
        f"snippet(reg_fts, 1, '[', ']', ' … ', 24) AS snip {join} "
        f"WHERE {where} ORDER BY bm25(reg_fts, 4.0, 1.0, 0.5) LIMIT ? OFFSET ?",
        params + [limit, int(offset)],
    ).fetchall()
    return {
        "query": query,
        "fts_query": fts,
        "total": total,
        "results": [
            {"citation": _cite(r["title"], r["section"]), "heading": r["heading"],
             "status": r["status"], "snippet": r["snip"], "source_url": BASE + r["path"]}
            for r in rows
        ],
        "disclaimer": DISCLAIMER,
    }


def list_titles(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT n.path, n.title, COALESCE(n.heading, n.label) AS name, "
        " (SELECT COUNT(*) FROM reg_versions v WHERE v.title = n.title AND v.removed_on IS NULL) AS n "
        "FROM reg_nodes n WHERE n.depth = 1 ORDER BY n.ord"
    ).fetchall()
    return [{"title": r["title"], "name": r["name"], "sections": r["n"], "path": r["path"]} for r in rows]


def browse_regulations(conn, title: str | None = None, path: str | None = None) -> dict:
    if not path:
        if not title:
            return {"titles": list_titles(conn)}
        path = f"{ROOT_PATH}/title-{str(title).strip().lower().removeprefix('title').strip()}"
    path = path.replace(BASE, "").rstrip("/")
    node = conn.execute("SELECT * FROM reg_nodes WHERE path=?", (path,)).fetchone()
    if not node:
        raise LookupError_(f"No table-of-contents node {path!r}. Use browse_regulations with no arguments to list titles.")
    kids = conn.execute(
        "SELECT path, COALESCE(label, heading) AS name FROM reg_nodes WHERE parent=? ORDER BY ord", (path,)
    ).fetchall()
    secs = conn.execute(
        "SELECT t.section_path, t.label FROM reg_toc_sections t WHERE t.node_path=? ORDER BY t.ord", (path,)
    ).fetchall()
    return {
        "path": path,
        "heading": node["heading"] or node["label"],
        "parent": node["parent"],
        "children": [{"path": k["path"], "name": k["name"]} for k in kids],
        "sections": [{"label": s["label"], "path": s["section_path"]} for s in secs],
    }


def regulation_history(conn, citation=None, title=None, section=None) -> dict:
    t, s, _ = _resolve(citation, title, section)
    rows = conn.execute(
        "SELECT * FROM reg_versions WHERE title=? AND section_key=? ORDER BY first_seen, rowid",
        (t, section_key(s)),
    ).fetchall()
    return {"citation": _cite(t, s), "versions": [_payload(conn, r) for r in rows],
            "note": "Versions are those this database has seen since its first crawl; the "
                    "history field lists the official amendment history."}


_REF_CLAUSE = re.compile(
    r"Sections?\s+(?P<nums>[0-9](?:[^.;:]|\.(?=\w))*?),?\s+(?P<code>[A-Z][A-Za-z&' ]*?Code)\b", re.S)


def regulations_implementing(conn, code: str, section: str, limit: int = 50) -> dict:
    """Regulations whose Authority/Reference note cites a statute section."""
    c = resolve_code(code)
    if not c:
        raise LookupError_(f"Unknown code {code!r}.")
    name = CODES[c][0]
    want = normalize_section(section)
    words = [w for w in re.findall(r"\w+", name) if w.lower() not in ("and", "code")]
    fts = "note:" + " AND note:".join(f'"{w}"' for w in words + [want])
    rows = conn.execute(
        "SELECT v.* FROM reg_fts JOIN reg_versions v ON v.rowid = reg_fts.rowid "
        "WHERE reg_fts MATCH ? AND v.removed_on IS NULL LIMIT 5000", (fts,),
    ).fetchall()
    hits = []
    for r in rows:
        roles = set()
        auth, _, ref = (r["note"] or "").partition("Reference:")
        for part, role in ((auth, "authority"), (ref, "reference")):
            for m in _REF_CLAUSE.finditer(part):
                if resolve_code(m.group("code")) != c:
                    continue
                nums = {normalize_section(n) for n in re.findall(r"\d[\w.\-]*", m.group("nums"))}
                if want in nums:
                    roles.add(role)
        if roles:
            hits.append({"citation": _cite(r["title"], r["section"]), "heading": r["heading"],
                         "cited_as": sorted(roles), "source_url": BASE + r["path"]})
    hits.sort(key=lambda h: (int(re.match(r"\d+", h["citation"].split("tit. ")[1]).group()), h["citation"]))
    return {"statute": f"{CODES[c][1]}, § {want}", "total": len(hits), "results": hits[: max(1, int(limit))],
            "disclaimer": DISCLAIMER}


def regs_stats(conn) -> dict:
    from .regs import round_state
    m = _meta(conn)
    return {
        **round_state(conn),
        "first_snapshot": m.get("first_snapshot"),
        "last_crawl": m.get("last_crawl"),
        "titles": conn.execute("SELECT COUNT(*) FROM reg_nodes WHERE depth=1").fetchone()[0],
        "source": m.get("source"),
        "disclaimer": DISCLAIMER,
    }
