"""California Code of Regulations: database and a polite, resumable crawler of Cornell LII.

The CCR has no free official bulk download (the official text is on a Westlaw site
behind bot protection), so this crawls LII's free mirror. LII's robots.txt asks for
10 seconds between requests, so a full pass takes days. The crawl therefore works in
*rounds*: a round starts at the root table of contents and walks every page LII links
to; each run fetches pages until its time budget is spent, commits, and stops. The
next run picks up where it left off. When a round has no pages left, it is complete;
sections not seen in it are marked removed, and a new round starts after
``refresh_days`` (LII updates its CCR quarterly).

Every section version is kept: a changed text gets a new row and the old row gets
``removed_on``, as with the statutes database.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
import urllib.robotparser
from pathlib import Path

from platformdirs import user_data_dir

from .regs_parse import BASE, ROOT_PATH, parse_section, parse_toc, section_path_info

SCHEMA_VERSION = "1"
# Title 24 (Building Standards Code) is mostly privately copyrighted model codes (ICC, NFPA)
# that California adopts by reference; leave it out of a database that may be published.
DEFAULT_SKIP_TITLES = ("24",)
USER_AGENT = "calaw-mcp/0.1 (personal research; +https://github.com/kevin6715-png/Calwa-mcp)"

SCHEMA = """
CREATE TABLE IF NOT EXISTS reg_meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS reg_nodes (
    path TEXT PRIMARY KEY,
    parent TEXT,
    title TEXT,
    label TEXT,
    heading TEXT,
    depth INTEGER,
    ord INTEGER,
    last_seen TEXT
);
CREATE INDEX IF NOT EXISTS idx_regnodes_parent ON reg_nodes(parent, ord);

CREATE TABLE IF NOT EXISTS reg_toc_sections (
    node_path TEXT NOT NULL,
    section_path TEXT NOT NULL,
    label TEXT,
    ord INTEGER,
    PRIMARY KEY (node_path, section_path)
);
CREATE INDEX IF NOT EXISTS idx_regtoc_sec ON reg_toc_sections(section_path);

CREATE TABLE IF NOT EXISTS reg_versions (
    rowid INTEGER PRIMARY KEY,
    path TEXT NOT NULL,
    title TEXT NOT NULL,
    section TEXT NOT NULL,
    section_key TEXT NOT NULL,
    heading TEXT,
    status TEXT,
    text TEXT NOT NULL,
    note TEXT,
    history TEXT,
    operative_dates TEXT,
    content_hash TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    removed_on TEXT,
    UNIQUE (path, content_hash)
);
CREATE INDEX IF NOT EXISTS idx_regv_key ON reg_versions(title, section_key);
CREATE INDEX IF NOT EXISTS idx_regv_path ON reg_versions(path);
CREATE INDEX IF NOT EXISTS idx_regv_current ON reg_versions(removed_on);

CREATE VIRTUAL TABLE IF NOT EXISTS reg_fts USING fts5(
    heading, text, note,
    content='reg_versions', content_rowid='rowid',
    tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS reg_versions_ai AFTER INSERT ON reg_versions BEGIN
    INSERT INTO reg_fts(rowid, heading, text, note) VALUES (new.rowid, new.heading, new.text, new.note);
END;
CREATE TRIGGER IF NOT EXISTS reg_versions_ad AFTER DELETE ON reg_versions BEGIN
    INSERT INTO reg_fts(reg_fts, rowid, heading, text, note)
    VALUES ('delete', old.rowid, old.heading, old.text, old.note);
END;

-- Crawl state. A page is due when discovered in the current round and not yet fetched in it.
CREATE TABLE IF NOT EXISTS reg_queue (
    path TEXT PRIMARY KEY,
    kind TEXT NOT NULL,             -- 'toc' or 'section'
    parent TEXT,
    seq INTEGER NOT NULL,           -- discovery order
    discovered_round TEXT,
    fetched_round TEXT,
    failures INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_regq_due ON reg_queue(discovered_round, fetched_round, seq);
"""


def default_regs_db_path() -> Path:
    env = os.environ.get("CALAW_REGS_DB")
    if env:
        return Path(env).expanduser()
    return Path(user_data_dir("calaw-mcp", appauthor=False)) / "calregs.db"


def connect(path: Path | None = None, readonly: bool = False) -> sqlite3.Connection:
    path = Path(path or default_regs_db_path())
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.executescript(SCHEMA)
    conn.row_factory = sqlite3.Row
    return conn


def section_key(section: str) -> str:
    return section.strip().rstrip(".").lower()


def _meta_get(conn, key, default=None):
    r = conn.execute("SELECT value FROM reg_meta WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def _meta_set(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO reg_meta VALUES (?,?)", (key, None if value is None else str(value)))


def _today() -> str:
    return dt.datetime.now(dt.timezone.utc).date().isoformat()


# --- storing parsed pages ------------------------------------------------------

def _enqueue(conn, path: str, kind: str, parent: str | None, rnd: str) -> None:
    seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM reg_queue").fetchone()[0]
    conn.execute(
        "INSERT INTO reg_queue(path, kind, parent, seq, discovered_round) VALUES (?,?,?,?,?) "
        "ON CONFLICT(path) DO UPDATE SET discovered_round=excluded.discovered_round, "
        "parent=excluded.parent, kind=excluded.kind",
        (path, kind, parent, seq, rnd),
    )


def store_toc(conn, path: str, page: str, rnd: str, parent: str | None = None) -> int:
    """Record a TOC page and queue its children. Returns the number of links found."""
    toc = parse_toc(path, page)
    depth = 0 if path == ROOT_PATH else path[len(ROOT_PATH):].count("/")
    title = path[len(ROOT_PATH):].split("/")[1].removeprefix("title-") if depth else None
    conn.execute(
        "INSERT INTO reg_nodes(path, parent, title, heading, depth, last_seen) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(path) DO UPDATE SET heading=excluded.heading, last_seen=excluded.last_seen, "
        "depth=excluded.depth, title=excluded.title",
        (path, parent, title, toc.heading, depth, rnd),
    )
    for i, (child, label) in enumerate(toc.children):
        conn.execute(
            "INSERT INTO reg_nodes(path, parent, title, label, depth, ord, last_seen) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(path) DO UPDATE SET parent=excluded.parent, label=excluded.label, "
            "ord=excluded.ord, last_seen=excluded.last_seen",
            (child, path, child[len(ROOT_PATH):].split("/")[1].removeprefix("title-"),
             label, depth + 1, i, rnd),
        )
        _enqueue(conn, child, "toc", path, rnd)
    conn.execute("DELETE FROM reg_toc_sections WHERE node_path=?", (path,))
    for i, (sec, label) in enumerate(toc.sections):
        conn.execute("INSERT OR REPLACE INTO reg_toc_sections VALUES (?,?,?,?)", (path, sec, label, i))
        _enqueue(conn, sec, "section", path, rnd)
    return len(toc.children) + len(toc.sections)


def store_section(conn, path: str, page: str, rnd: str) -> str:
    """Record a section page. Returns 'new', 'changed', 'unchanged' or 'unparsed'."""
    s = parse_section(path, page)
    if not s or not (s.text or s.history):
        return "unparsed"
    payload = json.dumps([s.heading, s.status, s.text, s.note, s.history], ensure_ascii=False)
    h = hashlib.sha256(payload.encode()).hexdigest()[:16]
    hit = conn.execute(
        "UPDATE reg_versions SET last_seen=?, removed_on=NULL WHERE path=? AND content_hash=?",
        (rnd, path, h),
    ).rowcount
    if hit:
        return "unchanged"
    prior = conn.execute(
        "UPDATE reg_versions SET removed_on=? WHERE path=? AND removed_on IS NULL", (rnd, path)
    ).rowcount
    conn.execute(
        "INSERT INTO reg_versions(path, title, section, section_key, heading, status, text, note,"
        " history, operative_dates, content_hash, first_seen, last_seen)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (path, s.title, s.section, section_key(s.section), s.heading, s.status, s.text, s.note,
         s.history, json.dumps(s.operative_dates) if s.operative_dates else None, h, rnd, rnd),
    )
    return "changed" if prior else "new"


# --- the crawl ------------------------------------------------------------------

class Fetcher:
    """Fetch LII pages no faster than robots.txt's Crawl-delay (and never under ``delay``)."""

    def __init__(self, delay: float = 10.0, user_agent: str = USER_AGENT, log=print):
        self.ua = user_agent
        self.log = log
        self.delay = delay
        self._last = 0.0
        rp = urllib.robotparser.RobotFileParser()
        rp.set_url(BASE + "/robots.txt")
        try:
            rp.read()
            cd = rp.crawl_delay(self.ua)
            if cd:
                self.delay = max(self.delay, float(cd))
            self.robots = rp
        except Exception as e:  # pragma: no cover - network
            log(f"robots.txt unreadable ({e}); using delay {self.delay}s")
            self.robots = None

    def allowed(self, path: str) -> bool:
        return self.robots is None or self.robots.can_fetch(self.ua, BASE + path)

    def get(self, path: str) -> tuple[int, str]:
        wait = self._last + self.delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        req = urllib.request.Request(BASE + path, headers={"User-Agent": self.ua})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, ""
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            self.log(f"  network error on {path}: {e}")
            return 0, ""


def round_state(conn, refresh_days: int = 90) -> dict:
    rnd = _meta_get(conn, "round")
    done = _meta_get(conn, "round_complete")
    due = conn.execute(
        "SELECT COUNT(*) FROM reg_queue WHERE discovered_round=? AND fetched_round IS NOT ?",
        (rnd, rnd),
    ).fetchone()[0] if rnd else 0
    nxt = None
    if done:
        nxt = (dt.date.fromisoformat(done) + dt.timedelta(days=refresh_days)).isoformat()
    return {
        "round": rnd,
        "round_complete": done,
        "next_round_after": nxt,
        "pages_due": due,
        "pages_fetched_this_round": conn.execute(
            "SELECT COUNT(*) FROM reg_queue WHERE fetched_round=?", (rnd,)).fetchone()[0] if rnd else 0,
        "current_sections": conn.execute(
            "SELECT COUNT(*) FROM reg_versions WHERE removed_on IS NULL").fetchone()[0],
    }


def _finish_round(conn, rnd: str, log) -> None:
    removed = conn.execute(
        "UPDATE reg_versions SET removed_on=? WHERE removed_on IS NULL AND last_seen < ?", (rnd, rnd)
    ).rowcount
    conn.execute("DELETE FROM reg_nodes WHERE last_seen IS NOT NULL AND last_seen < ?", (rnd,))
    conn.execute(
        "DELETE FROM reg_toc_sections WHERE node_path NOT IN (SELECT path FROM reg_nodes)")
    conn.execute("DELETE FROM reg_queue WHERE discovered_round IS NOT ?", (rnd,))
    _meta_set(conn, "round_complete", _today())
    _meta_set(conn, "snapshot", rnd)
    first = _meta_get(conn, "first_snapshot")
    if not first:
        _meta_set(conn, "first_snapshot", rnd)
    log(f"Round {rnd} complete; {removed} sections no longer listed were marked removed.")


def crawl(db_path: Path | None = None, max_minutes: float = 330, max_pages: int | None = None,
          delay: float = 10.0, refresh_days: int = 90, fetcher: Fetcher | None = None,
          skip_titles: tuple[str, ...] = DEFAULT_SKIP_TITLES, log=print) -> dict:
    """Run the crawl until the time or page budget is spent. Safe to stop at any point."""
    conn = connect(db_path)
    _meta_set(conn, "schema_version", SCHEMA_VERSION)
    _meta_set(conn, "source", BASE + ROOT_PATH)
    state = round_state(conn, refresh_days)
    if state["round"] is None or (
        state["round_complete"] and _today() >= state["next_round_after"]
    ):
        rnd = _today()
        log(f"Starting round {rnd}")
        with conn:
            _meta_set(conn, "round", rnd)
            _meta_set(conn, "round_complete", None)
            _enqueue(conn, ROOT_PATH, "toc", None, rnd)
    elif state["round_complete"]:
        log(f"Round {state['round']} is complete; next round after {state['next_round_after']}.")
        conn.close()
        return state
    rnd = _meta_get(conn, "round")

    fetcher = fetcher or Fetcher(delay=delay, log=log)
    deadline = time.monotonic() + max_minutes * 60
    counts = {"pages": 0, "new": 0, "changed": 0, "unchanged": 0, "unparsed": 0, "errors": 0}
    consecutive_errors = 0
    while time.monotonic() < deadline and (max_pages is None or counts["pages"] < max_pages):
        row = conn.execute(
            "SELECT path, kind, parent, failures FROM reg_queue "
            "WHERE discovered_round=? AND fetched_round IS NOT ? ORDER BY seq LIMIT 1",
            (rnd, rnd),
        ).fetchone()
        if row is None:
            with conn:
                _finish_round(conn, rnd, log)
            break
        path, kind = row["path"], row["kind"]
        info = section_path_info(path)
        t = info[0] if info else (path[len(ROOT_PATH):].split("/")[1].removeprefix("title-")
                                   if path != ROOT_PATH else None)
        if t in skip_titles or not fetcher.allowed(path):
            with conn:
                conn.execute("UPDATE reg_queue SET fetched_round=? WHERE path=?", (rnd, path))
            continue
        status, page = fetcher.get(path)
        counts["pages"] += 1
        with conn:
            if status == 200:
                consecutive_errors = 0
                if kind == "toc":
                    store_toc(conn, path, page, rnd, row["parent"])
                else:
                    counts[store_section(conn, path, page, rnd)] += 1
                conn.execute("UPDATE reg_queue SET fetched_round=?, failures=0 WHERE path=?", (rnd, path))
            elif status == 404 or row["failures"] >= 3:
                conn.execute("UPDATE reg_queue SET fetched_round=? WHERE path=?", (rnd, path))
                counts["errors"] += 1
                log(f"  giving up on {path} (HTTP {status})")
            else:
                consecutive_errors += 1
                counts["errors"] += 1
                conn.execute("UPDATE reg_queue SET failures=failures+1 WHERE path=?", (path,))
                # move it to the back of the queue
                conn.execute("UPDATE reg_queue SET seq=(SELECT MAX(seq)+1 FROM reg_queue) WHERE path=?", (path,))
                log(f"  HTTP {status} on {path}; backing off")
                if consecutive_errors >= 5:
                    log("Too many errors in a row; stopping this run.")
                    break
                time.sleep(min(600, 30 * 2 ** consecutive_errors))
        if counts["pages"] % 200 == 0:
            log(f"  {counts['pages']} pages this run; {round_state(conn, refresh_days)['pages_due']} due")
    with conn:
        _meta_set(conn, "last_crawl", dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
    out = {**round_state(conn, refresh_days), "this_run": counts}
    conn.execute("PRAGMA optimize")
    conn.close()
    return out
