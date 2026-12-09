"""Command line: `calaw-mcp [serve|build|lookup|search|stats]`."""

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
    f.add_argument("--repo", default=os.environ.get("CALAW_REPO", "kevin6715-png/Calwa-mcp"))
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
        dest = default_db_path()
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(["gh", "release", "download", "--repo", args.repo,
                            "--pattern", "calaw.db.gz", "--dir", td], check=True)
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".db.new")
            with gzip.open(Path(td) / "calaw.db.gz", "rb") as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            tmp.replace(dest)
        print(f"Installed {dest}", file=sys.stderr)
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
