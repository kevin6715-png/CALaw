# calaw-mcp

An MCP server that gives Claude (or any MCP client) the full text of all 29
California codes and the California Constitution, with search, table-of-contents
browsing, and version tracking.

> **Unofficial.** Text comes from the Legislative Counsel's bulk PUBINFO data. It is
> not an official publication. Verify on
> [leginfo.legislature.ca.gov](https://leginfo.legislature.ca.gov/) before relying on it.

## Tools

| Tool | What it does |
|---|---|
| `lookup_section` | Text of a section by citation (`Pen. Code § 187`, `Penal Code section 187(a)`, `Cal. Civ. Proc. Code § 425.16`, `PEN 187`, `Cal. Const., art. I, § 7`), with history line, effective date, table-of-contents path and leginfo link. Shows alternate versions when California carries more than one (for example, one operative until a date and one after). |
| `search_statutes` | Full-text search (SQLite FTS5) with an optional code filter. Plain words are ANDed; `"phrases"`, `OR`, `NOT`, `NEAR()`, `prefix*` also work. |
| `browse_code` | Walk a code's table of contents, down to the sections in a chapter or article. |
| `get_section_context` | A section plus its neighbors in the same chapter/article. |
| `get_section_history` | Every version this database has recorded, including repealed ones. |
| `find_references_to` | Sections whose text refers to a given section. |
| `list_codes` | The codes, their citation abbreviations and section counts. |
| `get_database_stats` | Data date and counts. |

### Regulations (California Code of Regulations)

| Tool | What it does |
|---|---|
| `lookup_regulation` | Text of a CCR section by citation (`Cal. Code Regs., tit. 8, § 3203`, `8 CCR 3203`, `Title 22, section 70751`), with the Authority/Reference note, history note, table-of-contents path and source link. |
| `search_regulations` | Full-text search of headings, text and notes, with an optional title filter. |
| `browse_regulations` | Walk the CCR table of contents from the titles down to sections. |
| `get_regulation_history` | Every version of a section this database has seen. |
| `find_regulations_implementing` | Regulations whose Authority or Reference note cites a statute (e.g. Labor Code § 6401.7). |
| `get_regulations_stats` | Crawl date, progress and counts. |

> The CCR has no free official bulk download (the official site, govt.westlaw.com/calregs,
> blocks automated access), so the regulations come from Cornell LII's free mirror,
> which LII updates quarterly. Title 24 (the Building Standards Code, mostly copyrighted
> model codes adopted by reference) is left out. Verify on the official site before relying on them.

### Case law (California Supreme Court and Courts of Appeal)

| Tool | What it does |
|---|---|
| `lookup_case` | A decision by reporter citation (`17 Cal.3d 425`, `60 Cal.4th 1`, `1 Cal.App.5th 100`, `551 P.2d 334`) or case name, with court, date, docket number, all its citations and the opinion text (majority, concurrences, dissents), in pages for long opinions. |
| `search_cases` | Full-text search of the opinions, with court, date range and published-only filters. Case names (`People v. Anderson`) work too. |
| `find_cases_citing_statute` | Decisions that cite a code section or a section of the Constitution (`Pen. Code § 187`, `Code Civ. Proc. § 425.16`, `Cal. Const., art. I, § 7`), most-cited first. |
| `find_cases_citing_regulation` | Decisions that cite a CCR section (`8 CCR 3203`). |
| `get_case_citations` | Later California decisions that cite a case, or the cases it cites. |
| `get_cases_stats` | Which data dump the cases come from and counts by court. |

> Opinions come from [CourtListener](https://www.courtlistener.com/)'s free quarterly bulk
> data (Free Law Project), which includes Harvard's Caselaw Access Project scans of the
> official reports back to 1850. Older opinions are OCR text and may have errors.
> Statute citations are found by pattern matching and count only citations that name the
> code ("Pen. Code, § 187", "section 187 of the Penal Code"). Always check that a case
> is still good law.

## Install

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/kevin6715-png/CALaw.git calaw-mcp
cd calaw-mcp
uv sync

# Either build the database yourself (downloads ~1.2 GB from leginfo, takes a while)
uv run calaw-mcp build

# or download the prebuilt one from this repo's releases (needs the gh CLI, logged in)
uv run calaw-mcp fetch-db

uv run calaw-mcp lookup "Pen. Code § 187"     # check it works
```

The database goes to your user data folder (`calaw-mcp --help` prints the path).
Set `CALAW_DB` to put it elsewhere.

### Claude Desktop

Add to `claude_desktop_config.json` (Settings → Developer → Edit Config):

```json
{
  "mcpServers": {
    "calaw": {
      "command": "uv",
      "args": ["--directory", "/full/path/to/calaw-mcp", "run", "calaw-mcp", "serve"]
    }
  }
}
```

### Claude Code

```bash
claude mcp add calaw -- uv --directory /full/path/to/calaw-mcp run calaw-mcp serve
```

### HTTP

`CALAW_TRANSPORT=http CALAW_PORT=8000 uv run calaw-mcp serve` serves streamable HTTP
on 127.0.0.1:8000.

## Keeping it current

The Legislature republishes the session file (`pubinfo_YYYY.zip`) weekly.
`calaw-mcp build` applies the new file on top of the existing database: new and
amended sections are added as new versions, and sections that disappear are marked
removed. History therefore accumulates from the first build onward.

The GitHub Actions workflow `.github/workflows/update-db.yml` does this every Monday
and publishes `calaw.db.gz` as a release; `calaw-mcp fetch-db` installs the latest.

### Regulations

`uv run calaw-mcp fetch-db --regs` installs both databases. The regulations database
is built by `.github/workflows/crawl-regs.yml`, which runs every six hours, crawls LII
for up to ~5.5 hours at LII's requested 10 seconds per page, and saves its progress to
the `regs-latest` release. A full pass (a "round") takes about a week and a half;
after it finishes, runs skip until the next round is due 90 days later. You can also
run `uv run calaw-mcp crawl-regs` yourself; it resumes where it left off. Set
`CALAW_REGS_DB` to put the database elsewhere.

### Case law

`uv run calaw-mcp fetch-db --cases` downloads the case law database (several GB; it is
split into parts in the `cases-latest` release and joined on download). It is built by
`.github/workflows/build-cases.yml`, which checks every Wednesday for a new
CourtListener dump (they come out quarterly) and rebuilds from scratch when there is
one. `uv run calaw-mcp build-cases` does the same on your own machine, but it streams
about 70 GB of compressed data and takes hours. Set `CALAW_CASES_DB` to put the
database elsewhere.

## How it works

- `calaw_mcp/pubinfo.py` reads the four code tables (`CODES_TBL`, `LAW_TOC_TBL`,
  `LAW_TOC_SECTIONS_TBL`, `LAW_SECTION_TBL` plus its `.lob` text files) straight out
  of the zip.
- `calaw_mcp/caml.py` turns the Legislative Counsel's CAML XML into readable text.
- `calaw_mcp/db.py` builds a SQLite database with an FTS5 index.
- `calaw_mcp/cites.py` parses California citations (Style Manual, Bluebook, plain names,
  leginfo abbreviations).
- `calaw_mcp/regs_parse.py` and `calaw_mcp/regs.py` parse LII's CCR pages and run the
  resumable crawl; `calaw_mcp/regs_queries.py` backs the regulation tools.
- `calaw_mcp/cases.py` streams CourtListener's bulk CSVs and keeps the California
  appellate decisions; `calaw_mcp/cases_text.py` cleans opinion text and finds statute
  and regulation citations in it; `calaw_mcp/cases_queries.py` backs the case tools.
- `calaw_mcp/server.py` exposes the tools with FastMCP.

See `NOTICE.md` for sources and credits.

## Tests

```bash
uv run --group dev pytest
```
