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

## Install

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/kevin6715-png/Calwa-mcp.git calaw-mcp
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

## How it works

- `calaw_mcp/pubinfo.py` reads the four code tables (`CODES_TBL`, `LAW_TOC_TBL`,
  `LAW_TOC_SECTIONS_TBL`, `LAW_SECTION_TBL` plus its `.lob` text files) straight out
  of the zip.
- `calaw_mcp/caml.py` turns the Legislative Counsel's CAML XML into readable text.
- `calaw_mcp/db.py` builds a SQLite database with an FTS5 index.
- `calaw_mcp/cites.py` parses California citations (Style Manual, Bluebook, plain names,
  leginfo abbreviations).
- `calaw_mcp/server.py` exposes the tools with FastMCP.

See `NOTICE.md` for sources and credits.

## Tests

```bash
uv run --group dev pytest
```
