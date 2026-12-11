"""Command line: `calaw-mcp [serve|build|lookup|search|stats|fetch-db|crawl-regs|regs-*]`."""

from __future__ import annotations

import argparse
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
from pathlib import Path

from . import queries as q
from .db import build, connect, default_db_path
from .pubinfo import download, session_year, session_zip_url
from .regs import connect as connect_regs
from .regs import crawl as crawl_regs
from .regs import default_regs_db_path
from .cases import default_cases_db_path

REGS_RELEASE_TAG = "regs-latest"
CASES_RELEASE_TAG = "cases-latest"


def _fetch_release(repo: str, tag: str | None, asset: str, dest: Path) -> None:
    """Download a gzipped database asset from a GitHub release and install it at dest."""
    with tempfile.TemporaryDirectory() as td:
        cmd = ["gh", "release", "download"] + ([tag] if tag else []) + [
            "--repo", repo, "--pattern", asset, "--dir", td]
        subprocess.run(cmd, check=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".db.new")
        with gzip.open(Path(td) / asset, "rb") as src, open(tmp, "wb") as out:
            shutil.copyfileobj(src, out, 1 << 20)
        tmp.replace(dest)
    print(f"Installed {dest}", file=sys.stderr)


def _fetch_split_release(repo: str, tag: str, asset: str, dest: Path) -> None:
    """Like _fetch_release, for a database too big for one release file: it is uploaded
    as asset.part000, asset.part001, ... (GitHub caps a release file at 2 GB)."""
    with tempfile.TemporaryDirectory(dir=dest.parent if dest.parent.exists() else None) as td:
        subprocess.run(["gh", "release", "download", tag, "--repo", repo,
                        "--pattern", f"{asset}.part*", "--dir", td], check=True)
        parts = sorted(Path(td).glob(f"{asset}.part*"))
        if not parts:
            raise SystemExit(f"No {asset} parts in release {tag}.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".db.new")

        class _Cat:
            def __init__(self, files):
                self.files = iter(files)
                self.fh = None

            def read(self, n=-1):
                while True:
                    if self.fh is None:
                        nxt = next(self.files, None)
                        if nxt is None:
                            return b""
                        self.fh = open(nxt, "rb")
                    b = self.fh.read(n)
                    if b:
                        return b
                    self.fh.close()
                    self.fh = None

        with gzip.GzipFile(fileobj=_Cat(parts)) as src, open(tmp, "wb") as out:
            shutil.copyfileobj(src, out, 1 << 20)
        tmp.replace(dest)
    print(f"Installed {dest}", file=sys.stderr)


def _fetch_zip(dest_dir: Path) -> Path:
    """Download the current session's PUBINFO zip, falling back to the previous session."""
    year = session_year()
    for y in (year, year - 2):
        url = session_zip_url(y)
        dest = dest_dir / f"pubinfo_{y}.zip"
        print(f"Downloading {url}", file=sys.stderr)
        try:
            return download(url, dest)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            print(f"  not published yet ({e.code})", file=sys.stderr)
    raise SystemExit("No PUBINFO session zip found.")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="calaw-mcp")
    p.add_argument("--db", type=Path, help=f"database path (default {default_db_path()})")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="run the MCP server over stdio (default)")
    b = sub.add_parser("build", help="download PUBINFO and build or update the database")
    b.add_argument("--zip", type=Path, help="use an already-downloaded pubinfo_YYYY.zip")
    b.add_argument("--keep-zip", action="store_true", help="keep the downloaded zip")
    b.add_argument("--work-dir", type=Path, help="where to put the download")
    lk = sub.add_parser("lookup", help="print a section")
    lk.add_argument("citation", nargs="+")
    s = sub.add_parser("search", help="full-text search")
    s.add_argument("query", nargs="+")
    s.add_argument("--code")
    sub.add_parser("stats")
    f = sub.add_parser("fetch-db", help="download the latest prebuilt database from a GitHub release (needs gh)")
    f.add_argument("--repo", default=os.environ.get("CALAW_REPO", "kevin6715-png/CALaw"))
    f.add_argument("--regs", action="store_true", help="also download the regulations database")
    f.add_argument("--cases", action="store_true", help="also download the case law database (several GB)")
    bc = sub.add_parser("build-cases", help="build the case law database from CourtListener's bulk data")
    bc.add_argument("--dump", help="dump date YYYY-MM-DD (default: the latest complete one)")
    bc.add_argument("--source", help="folder of already-downloaded bulk files, or another base URL")
    bc.add_argument("--list-dumps", action="store_true", help="just print the dump dates available")
    cl = sub.add_parser("case-lookup", help="print a case")
    cl.add_argument("citation", nargs="+")
    cs = sub.add_parser("case-search", help="full-text search of the opinions")
    cs.add_argument("query", nargs="+")
    cc = sub.add_parser("cases-citing", help="cases that cite a statute section")
    cc.add_argument("citation", nargs="+")
    sub.add_parser("cases-stats")
    cr = sub.add_parser("crawl-regs", help="crawl Cornell LII's California Code of Regulations (resumable)")
    cr.add_argument("--max-minutes", type=float, default=330, help="stop after this long (default 330)")
    cr.add_argument("--max-pages", type=int, help="stop after this many pages")
    cr.add_argument("--delay", type=float, default=10.0, help="seconds between requests (never below robots.txt)")
    cr.add_argument("--refresh-days", type=int, default=90, help="start a new round this long after the last one finished")
    cr.add_argument("--state-out", type=Path, help="also write the crawl state as JSON here")
    rl = sub.add_parser("regs-lookup", help="print a regulation section")
    rl.add_argument("citation", nargs="+")
    rs = sub.add_parser("regs-search", help="full-text search of the regulations")
    rs.add_argument("query", nargs="+")
    rs.add_argument("--title")
    sub.add_parser("regs-stats")
    args = p.parse_args(argv)

    if args.db:
        os.environ["CALAW_DB"] = str(args.db)

    if args.cmd in (None, "serve"):
        from .server import main as serve
        serve()
        return

    if args.cmd == "build":
        zip_path = args.zip
        downloaded = False
        if not zip_path:
            work = args.work_dir or default_db_path().parent / "downloads"
            zip_path = _fetch_zip(work)
            downloaded = True
        print(f"Building {default_db_path()} from {zip_path}", file=sys.stderr)
        stats = build(zip_path, default_db_path(), log=lambda m: print(m, file=sys.stderr))
        print(json.dumps(stats, indent=2))
        if downloaded and not args.keep_zip:
            zip_path.unlink(missing_ok=True)
        return

    if args.cmd == "fetch-db":
        _fetch_release(args.repo, None, "calaw.db.gz", default_db_path())
        if args.regs:
            _fetch_release(args.repo, REGS_RELEASE_TAG, "calregs.db.gz", default_regs_db_path())
        if args.cases:
            _fetch_split_release(args.repo, CASES_RELEASE_TAG, "calcases.db.gz", default_cases_db_path())
        return

    if args.cmd == "build-cases":
        from .cases import build as build_cases
        from .cases import list_dumps
        if args.list_dumps:
            print("\n".join(list_dumps()))
            return
        out = build_cases(args.dump, default_cases_db_path(), args.source,
                          log=lambda m: print(m, file=sys.stderr, flush=True))
        print(json.dumps(out, indent=2))
        return

    if args.cmd in ("case-lookup", "case-search", "cases-citing", "cases-stats"):
        from . import cases_queries as cq
        from .cases import connect as connect_cases
        conn = connect_cases(default_cases_db_path(), readonly=True)
        try:
            if args.cmd == "case-lookup":
                out = cq.lookup_case(conn, " ".join(args.citation), max_chars=4000)
            elif args.cmd == "case-search":
                out = cq.search_cases(conn, " ".join(args.query))
            elif args.cmd == "cases-citing":
                out = cq.cases_citing_statute(conn, " ".join(args.citation))
            else:
                out = cq.cases_stats(conn)
        except q.LookupError_ as e:
            raise SystemExit(str(e))
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return

    if args.cmd == "crawl-regs":
        out = crawl_regs(max_minutes=args.max_minutes, max_pages=args.max_pages, delay=args.delay,
                         refresh_days=args.refresh_days, log=lambda m: print(m, file=sys.stderr))
        text = json.dumps(out, indent=2)
        if args.state_out:
            args.state_out.write_text(text)
        print(text)
        return

    if args.cmd in ("regs-lookup", "regs-search", "regs-stats"):
        from . import regs_queries as rq
        conn = connect_regs(default_regs_db_path(), readonly=True)
        try:
            if args.cmd == "regs-lookup":
                out = rq.lookup_regulation(conn, " ".join(args.citation))
            elif args.cmd == "regs-search":
                out = rq.search_regulations(conn, " ".join(args.query), args.title)
            else:
                out = rq.regs_stats(conn)
        except q.LookupError_ as e:
            raise SystemExit(str(e))
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return

    conn = connect(default_db_path(), readonly=True)
    try:
        if args.cmd == "lookup":
            out = q.lookup_section(conn, " ".join(args.citation))
        elif args.cmd == "search":
            out = q.search_statutes(conn, " ".join(args.query), args.code)
        else:
            out = q.stats(conn)
    except q.LookupError_ as e:
        raise SystemExit(str(e))
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
