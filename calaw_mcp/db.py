"""SQLite schema and the PUBINFO -> SQLite build.

Every section version PUBINFO has ever shown us is kept. A version is identified by
its PUBINFO row id plus a hash of its text; ``first_seen``/``last_seen`` record the
snapshots it appeared in, and ``removed_on`` is set on the first snapshot where it
no longer appears. Rebuilding on top of an existing database therefore accumulates
history from the first build onward (PUBINFO itself only carries current law).
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from pathlib import Path

from platformdirs import user_data_dir

from .caml import caml_to_text
from .cites import normalize_section
from .pubinfo import PubinfoZip

SCHEMA_VERSION = "1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS codes (
    code TEXT PRIMARY KEY,
    title TEXT
);

CREATE TABLE IF NOT EXISTS toc_nodes (
    law_code TEXT NOT NULL,
    treepath TEXT NOT NULL,
    node_level INTEGER,
    node_sequence INTEGER,
    division TEXT, title TEXT, part TEXT, chapter TEXT, article TEXT,
    heading TEXT,
    history_note TEXT,
    contains_sections INTEGER,
    PRIMARY KEY (law_code, treepath)
);

CREATE TABLE IF NOT EXISTS toc_sections (
    law_code TEXT NOT NULL,
    treepath TEXT NOT NULL,
    section_num TEXT NOT NULL,
    section_key TEXT NOT NULL,
    section_order INTEGER,
    version_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_tocsec_node ON toc_sections(law_code, treepath, section_order);
CREATE INDEX IF NOT EXISTS idx_tocsec_key ON toc_sections(law_code, section_key);

CREATE TABLE IF NOT EXISTS section_versions (
    rowid INTEGER PRIMARY KEY,
    src_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    law_code TEXT NOT NULL,
    section_num TEXT NOT NULL,
    section_key TEXT NOT NULL,      -- normalized; Constitution: '<article>-<section>'
    version_id TEXT,
    effective_date TEXT,
    op_statutes TEXT, op_chapter TEXT, op_section TEXT,
    division TEXT, title TEXT, part TEXT, chapter TEXT, article TEXT,
    history TEXT,
    text TEXT NOT NULL,
    active_flg TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    removed_on TEXT,
    UNIQUE (src_id, content_hash)
);
CREATE INDEX IF NOT EXISTS idx_sv_key ON section_versions(law_code, section_key);
CREATE INDEX IF NOT EXISTS idx_sv_current ON section_versions(removed_on);

CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5(
    text, history,
    content='section_versions', content_rowid='rowid',
    tokenize='porter unicode61'
);
"""


def default_db_path() -> Path:
    env = os.environ.get("CALAW_DB")
    if env:
        return Path(env).expanduser()
    return Path(user_data_dir("calaw-mcp", appauthor=False)) / "calaw.db"


def connect(path: Path | None = None, readonly: bool = False) -> sqlite3.Connection:
    path = Path(path or default_db_path())
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.executescript(SCHEMA)
    conn.row_factory = sqlite3.Row
    return conn


def section_key(law_code: str, section_num: str, article: str | None) -> str:
    key = normalize_section(section_num or "")
    if law_code == "CONS":
        return f"{(article or '').upper()}-{key}"
    return key


def _int(v):
    try:
        return int(float(v)) if v is not None else None
    except ValueError:
        return None


def build(zip_path: Path, db_path: Path | None = None, log=print, snapshot: str | None = None) -> dict:
    """Load a PUBINFO zip into the database. Returns a summary dict."""
    pz = PubinfoZip(zip_path)
    if not pz.has("LAW_SECTION_TBL"):
        raise SystemExit(f"{zip_path} has no LAW_SECTION_TBL.dat; is it a PUBINFO session zip?")
    snap = snapshot or pz.snapshot_date()
    conn = connect(db_path)
    cur = conn.cursor()
    stats = {"snapshot": snap}

    with conn:
        cur.execute("DELETE FROM codes")
        cur.executemany(
            "INSERT OR REPLACE INTO codes(code, title) VALUES (?, ?)",
            [(r["code"], r["title"]) for r in pz.rows("CODES_TBL") if r["code"]],
        )
        cur.execute("DELETE FROM toc_nodes")
        cur.executemany(
            "INSERT OR REPLACE INTO toc_nodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    r["law_code"], r["node_treepath"], _int(r["node_level"]),
                    _int(r["node_sequence"]), r["division"], r["title"], r["part"],
                    r["chapter"], r["article"], r["heading"], r["history_note"],
                    1 if r["contains_law_sections"] == "Y" else 0,
                )
                for r in pz.rows("LAW_TOC_TBL")
                if r["law_code"] and r["node_treepath"] and r["active_flg"] != "N"
            ],
        )
        cur.execute("DELETE FROM toc_sections")
        toc_rows = []
        for r in pz.rows("LAW_TOC_SECTIONS_TBL"):
            if not (r["law_code"] and r["section_num"]):
                continue
            toc_rows.append((
                r["law_code"], r["node_treepath"] or "", r["section_num"],
                normalize_section(r["section_num"]), _int(r["section_order"]),
                r["law_section_version_id"],
            ))
        cur.executemany("INSERT INTO toc_sections VALUES (?,?,?,?,?,?)", toc_rows)
        stats["toc_nodes"] = cur.execute("SELECT COUNT(*) FROM toc_nodes").fetchone()[0]
        stats["toc_sections"] = len(toc_rows)

        added = unchanged = 0
        for i, r in enumerate(pz.rows("LAW_SECTION_TBL"), 1):
            if not (r["id"] and r["law_code"] and r["section_num"]):
                continue
            xml = pz.lob(r["content_xml"])
            text = caml_to_text(xml)
            h = hashlib.sha256((xml or "").encode()).hexdigest()[:16]
            hit = cur.execute(
                "UPDATE section_versions SET last_seen=?, removed_on=NULL, active_flg=?, history=? "
                "WHERE src_id=? AND content_hash=?",
                (snap, r["active_flg"], r["history"], r["id"], h),
            ).rowcount
            if hit:
                unchanged += 1
            else:
                cur.execute(
                    "INSERT INTO section_versions (src_id, content_hash, law_code, section_num, section_key,"
                    " version_id, effective_date, op_statutes, op_chapter, op_section, division, title,"
                    " part, chapter, article, history, text, active_flg, first_seen, last_seen)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        r["id"], h, r["law_code"], r["section_num"],
                        section_key(r["law_code"], r["section_num"], r["article"]),
                        r["law_section_version_id"], (r["effective_date"] or "")[:10] or None,
                        r["op_statues"], r["op_chapter"], r["op_section"], r["division"],
                        r["title"], r["part"], r["chapter"], r["article"], r["history"],
                        text, r["active_flg"], snap, snap,
                    ),
                )
                added += 1
            if i % 20000 == 0:
                log(f"  {i:,} sections read")
        removed = cur.execute(
            "UPDATE section_versions SET removed_on=? WHERE last_seen < ? AND removed_on IS NULL",
            (snap, snap),
        ).rowcount
        stats.update(new_versions=added, unchanged=unchanged, removed=removed)

        cur.execute("INSERT INTO sections_fts(sections_fts) VALUES('rebuild')")
        for k, v in {
            "schema_version": SCHEMA_VERSION,
            "snapshot": snap,
            "source": str(Path(zip_path).name),
        }.items():
            cur.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, v))
        first = cur.execute("SELECT value FROM meta WHERE key='first_snapshot'").fetchone()
        if not first:
            cur.execute("INSERT INTO meta VALUES ('first_snapshot', ?)", (snap,))
    cur.execute("PRAGMA optimize")
    conn.close()
    pz.close()
    return stats
