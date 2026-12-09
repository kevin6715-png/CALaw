"""Read the code tables out of a Legislative Counsel PUBINFO zip.

PUBINFO is a MySQL export published at https://downloads.leginfo.legislature.ca.gov/.
Each table is a tab-delimited ``.dat`` file with optional backtick quoting and the
bare word ``NULL`` for nulls. In ``LAW_SECTION_TBL.dat`` the content column holds
the name of a ``.lob`` sidecar file with the section's CAML XML. Hierarchy and
section-number columns carry a trailing period ("187."), which we strip.
(Format notes confirmed against capublic.sql and anseljh/cal-coder.)
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Iterator

BASE_URL = "https://downloads.leginfo.legislature.ca.gov"

COLUMNS = {
    "CODES_TBL": ["code", "title"],
    "LAW_TOC_TBL": [
        "law_code", "division", "title", "part", "chapter", "article", "heading",
        "active_flg", "trans_uid", "trans_update", "node_sequence", "node_level",
        "node_position", "node_treepath", "contains_law_sections", "history_note",
        "op_statues", "op_chapter", "op_section",
    ],
    "LAW_TOC_SECTIONS_TBL": [
        "id", "law_code", "node_treepath", "section_num", "section_order", "title",
        "op_statues", "op_chapter", "op_section", "trans_uid", "trans_update",
        "law_section_version_id", "seq_num",
    ],
    "LAW_SECTION_TBL": [
        "id", "law_code", "section_num", "op_statues", "op_chapter", "op_section",
        "effective_date", "law_section_version_id", "division", "title", "part",
        "chapter", "article", "history", "content_xml", "active_flg", "trans_uid",
        "trans_update",
    ],
}

_STRIP = {"division", "title", "part", "chapter", "article", "section_num"}

csv.field_size_limit(min(sys.maxsize, 2**31 - 1))


def session_year(today: dt.date | None = None) -> int:
    """First year of the current two-year session (odd year; a session starts in December of the even year)."""
    today = today or dt.date.today()
    y = today.year
    if y % 2 == 0:
        return y + 1 if today.month == 12 else y - 1
    return y


def session_zip_url(year: int | None = None) -> str:
    return f"{BASE_URL}/pubinfo_{year or session_year()}.zip"


def download(url: str, dest: Path, quiet: bool = False) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "calaw-mcp"})
    with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            if not quiet and total:
                print(f"\r  {done >> 20} / {total >> 20} MB", end="", file=sys.stderr)
    if not quiet:
        print(file=sys.stderr)
    tmp.replace(dest)
    return dest


def _clean(col: str, val: str) -> str | None:
    val = val.rstrip()
    if val in ("", "NULL", "\\N"):
        return None
    if col in _STRIP:
        val = val.rstrip(". ") or None
    return val


class PubinfoZip:
    """Random access to the code tables inside a PUBINFO zip."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.zf = zipfile.ZipFile(self.path)
        self._names = {Path(n).name.upper(): n for n in self.zf.namelist()}

    def close(self) -> None:
        self.zf.close()

    def has(self, table: str) -> bool:
        return f"{table}.DAT" in self._names

    def snapshot_date(self) -> str:
        """Date the LAW_SECTION_TBL extract was written (zip member timestamp)."""
        name = self._names.get("LAW_SECTION_TBL.DAT")
        if not name:
            return dt.date.today().isoformat()
        y, m, d, *_ = self.zf.getinfo(name).date_time
        return dt.date(y, m, d).isoformat()

    def rows(self, table: str) -> Iterator[dict]:
        cols = COLUMNS[table]
        name = self._names.get(f"{table}.DAT")
        if not name:
            return
        with self.zf.open(name) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline="")
            for row in csv.reader(text, delimiter="\t", quotechar="`"):
                if not row:
                    continue
                row = row + [""] * (len(cols) - len(row))
                yield {c: _clean(c, v) for c, v in zip(cols, row)}

    def lob(self, filename: str | None) -> str | None:
        if not filename:
            return None
        name = self._names.get(Path(filename).name.upper())
        if not name:
            return None
        return self.zf.read(name).decode("utf-8", errors="replace")
