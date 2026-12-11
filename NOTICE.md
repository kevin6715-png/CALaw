# Notices

## Data

Statute text comes from the California Legislative Counsel's PUBINFO downloads
(https://downloads.leginfo.legislature.ca.gov/). This project is unofficial and is
not published or endorsed by the State of California. The official text is at
https://leginfo.legislature.ca.gov/. Verify there before relying on anything.

Regulation text (the California Code of Regulations) is copied from the Legal
Information Institute at Cornell Law School (https://www.law.cornell.edu/regulations/california).
The government text is in the public domain; LII's markup and navigation are
licensed CC BY-NC-SA 2.5, and this project strips them, keeping only the text. LII's
robots.txt crawl delay is honored. The official CCR is published by the Office of
Administrative Law at https://govt.westlaw.com/calregs. This project is not affiliated
with or endorsed by LII, Cornell, OAL or Thomson Reuters.

Case law comes from CourtListener's bulk data (https://www.courtlistener.com/help/api/bulk-data/),
published free by Free Law Project, a 501(c)(3) nonprofit. It includes the Caselaw
Access Project collection from the Harvard Law School Library, which Harvard released
without restriction in 2024. Court opinions are public domain. Thank you to Free Law
Project and Harvard; this project is not affiliated with or endorsed by either.

## Third-party code and design

- `calaw_mcp/caml.py` and the PUBINFO format notes in `calaw_mcp/pubinfo.py` are
  adapted from cal-coder (https://github.com/anseljh/cal-coder), used under the MIT
  License, reproduced below.
- The server design (SQLite FTS5 behind FastMCP, versioned provisions, prebuilt
  database shipped as a release asset) follows jet52/ndlaw
  (https://github.com/jet52/ndlaw), which is dedicated to the public domain under CC0.

### cal-coder license

MIT License

Copyright (c) 2026 Ansel Halliburton

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
