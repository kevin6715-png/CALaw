"""California case law database, built from CourtListener's bulk data.

CourtListener (Free Law Project) publishes quarterly CSV dumps of its whole database on a
public S3 bucket. They include Harvard's Caselaw Access Project, so the official
California Reports back to 1850 are in there, plus the opinions CourtListener has
collected from the courts' websites since. This module streams the dumps (the opinions
file alone is ~55 GB compressed, too big to keep on disk), keeps the California Supreme
Court, Courts of Appeal and Appellate Division opinions, and writes them to a separate
SQLite file, calcases.db:

  cases           one row per decision (a CourtListener "cluster"): name, court, date,
                  docket number, reporter citations, judges, status
  case_cites      reporter citations ("60 Cal.4th 1", "180 Cal.Rptr.3d 1") for lookup
  opinions        the text of each opinion in a decision (majority, concurrence, dissent)
  opinions_fts    full-text index of the opinions
  statute_cites   California code and Constitution sections each decision cites
  reg_cites       California Code of Regulations sections each decision cites
  case_links      which California decisions cite which (from CourtListener's citation map)

The CSVs are PostgreSQL exports with backslash-escaped quotes. A build always starts
fresh from one dump date; each quarter's dump has everything.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from platformdirs import user_data_dir

from .cases_text import html_to_text, norm_reporter, plain_to_text, reg_cites, statute_cites

SCHEMA_VERSION = "1"
BUCKET = "https://com-courtlistener-storage.s3-us-west-2.amazonaws.com"
PREFIX = "bulk-data/"
FILES = ("courts", "dockets", "opinion-clusters", "citations", "opinions", "citation-map")

# California appellate courts in CourtListener. "calctapp1d".."calctapp6d" exist but are
# rarely used (most Court of Appeal opinions are filed under "calctapp").
CA_COURTS = ("cal", "calctapp", "calappdeptsuper")
CA_COURT_PREFIXES = ("calctapp",)

STATUS = {"Published": "published", "Unpublished": "unpublished", "Errata": "errata",
          "Separate": "separate", "In-chambers": "in-chambers", "Relating-to": "relating-to",
          "Unknown": "unknown"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS case_meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS courts (
    id TEXT PRIMARY KEY, name TEXT, short_name TEXT, citation_string TEXT
);

CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY,          -- CourtListener cluster id
    court TEXT NOT NULL,
    date_filed TEXT,
    date_approximate INTEGER,
    case_name TEXT,
    case_name_full TEXT,
    docket_number TEXT,
    citations TEXT,                  -- display string, e.g. "60 Cal.4th 1; 180 Cal.Rptr.3d 1"
    status TEXT,                     -- published / unpublished / ...
    judges TEXT,
    disposition TEXT,
    summary TEXT,                    -- syllabus / summary / headnotes where the source has them
    cited_by_count INTEGER,          -- CourtListener's count, all courts
    source TEXT,
    slug TEXT
);
CREATE INDEX IF NOT EXISTS idx_cases_court_date ON cases(court, date_filed);
CREATE INDEX IF NOT EXISTS idx_cases_date ON cases(date_filed);

CREATE TABLE IF NOT EXISTS case_cites (
    case_id INTEGER NOT NULL,
    volume INTEGER, reporter TEXT, page TEXT,
    type INTEGER,                    -- CourtListener: 2 official state, 3 regional, 6 LEXIS, 7 West, 8 neutral
    reporter_norm TEXT
);
CREATE INDEX IF NOT EXISTS idx_case_cites ON case_cites(reporter_norm, volume, page);
CREATE INDEX IF NOT EXISTS idx_case_cites_case ON case_cites(case_id);

CREATE TABLE IF NOT EXISTS opinions (
    id INTEGER PRIMARY KEY,          -- CourtListener opinion id
    case_id INTEGER NOT NULL,
    type TEXT,                       -- lead, concurrence, dissent, combined, ...
    author TEXT,
    joined_by TEXT,
    text TEXT
);
CREATE INDEX IF NOT EXISTS idx_opinions_case ON opinions(case_id);

CREATE TABLE IF NOT EXISTS statute_cites (
    case_id INTEGER NOT NULL,
    code TEXT NOT NULL,
    article TEXT NOT NULL,           -- Constitution article; '' for codes
    section TEXT NOT NULL,
    mentions INTEGER,
    PRIMARY KEY (code, article, section, case_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS reg_cites (
    case_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    section TEXT NOT NULL,
    mentions INTEGER,
    PRIMARY KEY (title, section, case_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS case_links (
    citing INTEGER NOT NULL,
    cited INTEGER NOT NULL,
    depth INTEGER,                   -- how many times the citing decision cites it
    PRIMARY KEY (cited, citing)
) WITHOUT ROWID;
"""

FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS opinions_fts USING fts5(
    text, content='opinions', content_rowid='id', tokenize='porter unicode61'
);
CREATE VIRTUAL TABLE IF NOT EXISTS cases_name_fts USING fts5(
    case_name, case_name_full, content='cases', content_rowid='id', tokenize='unicode61'
);
"""


def default_cases_db_path() -> Path:
    env = os.environ.get("CALAW_CASES_DB")
    if env:
        return Path(env).expanduser()
    return Path(user_data_dir("calaw-mcp", appauthor=False)) / "calcases.db"


def connect(path: Path | None = None, readonly: bool = False) -> sqlite3.Connection:
    path = Path(path or default_cases_db_path())
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.executescript(SCHEMA)
    conn.row_factory = sqlite3.Row
    return conn


def is_ca_court(court_id: str) -> bool:
    return court_id in CA_COURTS or court_id.startswith(CA_COURT_PREFIXES)


# --- the bulk files -----------------------------------------------------------

def list_dumps() -> list[str]:
    """Dump dates (YYYY-MM-DD) for which every file we need is on S3, oldest first."""
    found: dict[str, set[str]] = {}
    for name in FILES:
        token = None
        while True:
            url = f"{BUCKET}/?list-type=2&prefix={PREFIX}{name}-20"
            if token:
                url += "&continuation-token=" + urllib.request.quote(token, safe="")
            with urllib.request.urlopen(url, timeout=60) as r:
                body = r.read().decode()
            for key, size in re.findall(r"<Key>([^<]+)</Key>.*?<Size>(\d+)</Size>", body):
                m = re.fullmatch(rf"{PREFIX}{re.escape(name)}-(\d{{4}}-\d\d-\d\d)\.csv\.bz2", key)
                if m and int(size) > 1000:
                    found.setdefault(m.group(1), set()).add(name)
            m = re.search(r"<NextContinuationToken>([^<]+)<", body)
            if not m:
                break
            token = m.group(1)
    return sorted(d for d, names in found.items() if len(names) == len(FILES))


def _decompressor() -> list[str]:
    for tool in ("lbzip2", "pbzip2"):
        if shutil.which(tool):
            return [tool, "-dc"]
    return ["bzip2", "-dc"]


class _Stream:
    """Iterate the rows of one bulk CSV as dicts, streaming from S3 or a local .csv.bz2/.csv."""

    def __init__(self, name: str, date: str, source: str | None = None):
        self.name = name
        if source and Path(source).is_dir():
            base = Path(source) / f"{name}-{date}.csv"
            path = base if base.exists() else base.with_suffix(".csv.bz2")
            if path.suffix == ".csv":
                self.proc = None
                self.fh = open(path, "rb")
            else:
                self.proc = subprocess.Popen(_decompressor() + [str(path)], stdout=subprocess.PIPE)
                self.fh = self.proc.stdout
        else:
            url = f"{source or BUCKET}/{PREFIX}{name}-{date}.csv.bz2"
            cmd = (f"set -o pipefail; curl -sSfL --retry 5 --retry-all-errors '{url}' | "
                   + " ".join(_decompressor()))
            self.proc = subprocess.Popen(["bash", "-c", cmd], stdout=subprocess.PIPE)
            self.fh = self.proc.stdout

    def rows(self, *cols: str):
        """Yield just the named columns of each row, as tuples (fast path for big files)."""
        text = io.TextIOWrapper(self.fh, encoding="utf-8", errors="replace", newline="")
        reader = csv.reader(text, escapechar="\\", doublequote=False)
        header = next(reader)
        n = len(header)
        idx = [header.index(c) for c in cols]
        for row in reader:
            if len(row) == n:
                yield tuple(row[i] for i in idx)
        text.close()
        if self.proc and self.proc.wait() != 0:
            raise RuntimeError(f"Reading {self.name} failed (exit {self.proc.returncode}).")

    def __iter__(self):
        text = io.TextIOWrapper(self.fh, encoding="utf-8", errors="replace", newline="")
        reader = csv.reader(text, escapechar="\\", doublequote=False)
        header = next(reader)
        n = len(header)
        for row in reader:
            if len(row) != n:
                continue
            yield dict(zip(header, row))
        text.close()
        if self.proc and self.proc.wait() != 0:
            raise RuntimeError(f"Reading {self.name} failed (exit {self.proc.returncode}).")


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# --- building --------------------------------------------------------------------

def _opinion_text(row: dict) -> str:
    """Best text CourtListener has for an opinion."""
    for col in ("html_with_citations", "xml_harvard", "html_columbia", "html_lawbox", "html",
                "html_anon_2020"):
        if row.get(col, "").strip():
            t = html_to_text(row[col])
            if len(t) > 40:
                return t
    if row.get("plain_text", "").strip():
        return plain_to_text(row["plain_text"])
    return ""


def _clean_type(t: str) -> str:
    # "010combined", "020lead", "030concurrence", "040dissent", ...
    return re.sub(r"^\d+", "", t or "") or "unknown"


def build(date: str | None = None, db_path: Path | None = None, source: str | None = None,
          log=print, only_ids: set[int] | None = None) -> dict:
    """Build calcases.db from one CourtListener dump. Writes to a temp file and swaps it in."""
    started = time.time()
    if not date:
        dumps = list_dumps()
        if not dumps:
            raise RuntimeError("No complete CourtListener dump found.")
        date = dumps[-1]
    db_path = Path(db_path or default_cases_db_path())
    tmp = db_path.with_suffix(".db.building")
    tmp.unlink(missing_ok=True)
    conn = connect(tmp)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA cache_size=-500000")
    stats: dict = {"dump": date}

    def stage(msg):
        log(f"[{(time.time() - started) / 60:6.1f} min] {msg}")

    # 1. courts
    stage("courts")
    for r in _Stream("courts", date, source):
        if is_ca_court(r["id"]):
            conn.execute("INSERT OR REPLACE INTO courts VALUES (?,?,?,?)",
                         (r["id"], r["full_name"], r["short_name"], r["citation_string"]))
    courts = {r[0] for r in conn.execute("SELECT id FROM courts")}

    # 2. dockets: which belong to California courts
    stage("dockets")
    dockets: dict[int, tuple[str, str]] = {}
    for did, court, num in _Stream("dockets", date, source).rows("id", "court_id", "docket_number"):
        if court in courts:
            dockets[int(did)] = (court, num)
    stats["dockets"] = len(dockets)
    stage(f"  {len(dockets):,} California dockets")

    # 3. clusters = decisions
    stage("opinion-clusters")
    n = 0
    for r in _Stream("opinion-clusters", date, source):
        d = dockets.get(_int(r["docket_id"]) or -1)
        if not d:
            continue
        cid = int(r["id"])
        if only_ids is not None and cid not in only_ids:
            continue
        summary = next((html_to_text(r[c]) for c in ("syllabus", "summary", "headnotes")
                        if r.get(c, "").strip()), None)
        conn.execute(
            "INSERT INTO cases (id, court, date_filed, date_approximate, case_name, case_name_full,"
            " docket_number, status, judges, disposition, summary, cited_by_count, source, slug)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, d[0], r["date_filed"] or None, 1 if r["date_filed_is_approximate"] == "t" else 0,
             r["case_name"] or r["case_name_short"] or None, r["case_name_full"] or None, d[1] or None,
             STATUS.get(r["precedential_status"], r["precedential_status"].lower() or None),
             r["judges"] or None, html_to_text(r["disposition"]) or None,
             summary[:20000] if summary else None, _int(r["citation_count"]), r["source"] or None,
             r["slug"] or None))
        n += 1
    del dockets
    conn.commit()
    clusters = {r[0] for r in conn.execute("SELECT id FROM cases")}
    stats["cases"] = n
    stage(f"  {n:,} California decisions")

    # 4. reporter citations
    stage("citations")
    for cid, vol, rep, page, typ in _Stream("citations", date, source).rows(
            "cluster_id", "volume", "reporter", "page", "type"):
        cid = _int(cid)
        if cid in clusters:
            conn.execute("INSERT INTO case_cites VALUES (?,?,?,?,?,?)",
                         (cid, _int(vol), rep, page, _int(typ), norm_reporter(rep)))
    # Display string: official California reports first, then regional and West, LEXIS last.
    rows = conn.execute(
        "SELECT case_id, group_concat(volume || ' ' || replace(reporter, '. ', '.') || ' ' || page, '; ')"
        " FROM (SELECT * FROM case_cites ORDER BY case_id, CASE WHEN type=2 AND reporter LIKE 'Cal.%'"
        " AND reporter NOT LIKE '%LEXIS%' AND reporter NOT LIKE '%Daily%' THEN 0 WHEN type IN (2, 3) THEN 1 WHEN type=8 THEN 2"
        " WHEN type=7 THEN 3 ELSE 4 END, reporter) GROUP BY case_id").fetchall()
    conn.executemany("UPDATE cases SET citations=? WHERE id=?", [(c, i) for i, c in rows])
    conn.commit()

    # 5. opinions: text, plus the statutes and regulations each decision cites
    stage("opinions (the big one)")
    ops: dict[int, int] = {}
    scites: dict[int, dict] = {}
    rcites: dict[int, dict] = {}
    n = 0
    for r in _Stream("opinions", date, source):
        cid = _int(r["cluster_id"])
        if cid not in clusters:
            continue
        oid = int(r["id"])
        text = _opinion_text(r)
        conn.execute("INSERT OR REPLACE INTO opinions VALUES (?,?,?,?,?,?)",
                     (oid, cid, _clean_type(r["type"]), r["author_str"] or None,
                      r["joined_by_str"] or None, text))
        ops[oid] = cid
        for k, v in statute_cites(text).items():
            scites.setdefault(cid, {}).setdefault(k, 0)
            scites[cid][k] += v
        for k, v in reg_cites(text).items():
            rcites.setdefault(cid, {}).setdefault(k, 0)
            rcites[cid][k] += v
        n += 1
        if n % 50000 == 0:
            conn.commit()
            stage(f"  {n:,} opinions")
    conn.executemany("INSERT INTO statute_cites VALUES (?,?,?,?,?)",
                     [(cid, c, a, s, m) for cid, d in scites.items() for (c, a, s), m in d.items()])
    conn.executemany("INSERT INTO reg_cites VALUES (?,?,?,?)",
                     [(cid, t, s, m) for cid, d in rcites.items() for (t, s), m in d.items()])
    conn.commit()
    stats["opinions"] = n
    stats["statute_cites"] = sum(len(d) for d in scites.values())
    stats["reg_cites"] = sum(len(d) for d in rcites.values())
    del scites, rcites
    stage(f"  {n:,} opinions")

    # 6. which California decisions cite which
    stage("citation-map")
    links: dict[tuple[int, int], int] = {}
    for citing, cited, depth in _Stream("citation-map", date, source).rows(
            "citing_opinion_id", "cited_opinion_id", "depth"):
        a = ops.get(_int(citing) or -1)
        if a is None:
            continue
        b = ops.get(_int(cited) or -1)
        if b is None or a == b:
            continue
        links[(b, a)] = links.get((b, a), 0) + (_int(depth) or 1)
    conn.executemany("INSERT INTO case_links VALUES (?,?,?)", [(a, b, d) for (b, a), d in links.items()])
    stats["case_links"] = len(links)
    del links, ops
    conn.commit()

    # 7. full-text indexes
    stage("full-text index")
    conn.executescript(FTS)
    conn.execute("INSERT INTO opinions_fts(opinions_fts) VALUES ('rebuild')")
    conn.execute("INSERT INTO cases_name_fts(cases_name_fts) VALUES ('rebuild')")
    conn.execute("INSERT INTO opinions_fts(opinions_fts) VALUES ('optimize')")
    for k, v in {"schema_version": SCHEMA_VERSION, "dump": date,
                 "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                 "source": "CourtListener bulk data (Free Law Project), including the Caselaw Access Project",
                 "stats": json.dumps(stats)}.items():
        conn.execute("INSERT OR REPLACE INTO case_meta VALUES (?,?)", (k, v))
    conn.commit()
    conn.execute("ANALYZE")
    conn.close()
    tmp.replace(db_path)
    stats["minutes"] = round((time.time() - started) / 60, 1)
    stage(f"done: {db_path}")
    return stats


if __name__ == "__main__":  # pragma: no cover
    print(json.dumps(build(*sys.argv[1:2]), indent=2))
