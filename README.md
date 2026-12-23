# PDF Spread Viewer MCP Server

A simple MCP (Model Context Protocol) server that converts PDF double-page spreads into single images with black borders, perfect for reviewing book layouts.

## Features

- Save two consecutive PDF pages as one side-by-side image with a black gutter and border
- Check text/background contrast of a page range against WCAG thresholds
- Report every text region in a whole book that misses a WCAG level, and the pages that could not be checked
- stdio MCP server, no web server

## Installation

Needs Python 3.10+ and Poppler (used to render spreads):

```bash
brew install poppler                  # macOS
sudo apt-get install poppler-utils    # Debian/Ubuntu
# Windows: https://github.com/oschwartz10612/poppler-windows/releases
```

`server.py` declares its Python dependencies inline, so [uv](https://docs.astral.sh/uv/) needs no install step:

```bash
git clone https://github.com/maroun2/pdf-spread-viewer.git
uv run pdf-spread-viewer/server.py
```

Without uv, `pip install ./pdf-spread-viewer` installs a `pdf-spread-viewer` command.

## MCP client configuration

```json
{
  "mcpServers": {
    "pdf-spread-viewer": {
      "command": "uv",
      "args": ["run", "/absolute/path/to/pdf-spread-viewer/server.py"]
    }
  }
}
```

Then ask, for example: *Save pages 14-15 of /path/book.pdf as a spread and check its contrast.*

## Tools

Page numbers start at 1. `quality` scales the render resolution (percent of 200 DPI, default 50).

### `save_spread(pdf_path, left_page, right_page, output_path, border_width=2, quality=50)`

Writes a PNG of two consecutive pages (`right_page` = `left_page` + 1). `output_path` must be
absolute (`~` is expanded) and end in `.png`; parent directories are created and an existing
PNG is overwritten.

### `analyze_contrast(pdf_path, left_page, right_page, quality=50)`

Text summary and JSON with the contrast ratio of each text span against the dominant colour behind it.

### `get_wcag_report(pdf_path, start_page=1, quality=50)`

JSON of every region below a WCAG AA or AAA threshold from `start_page` to the end. Read
`failed_pages` first: pages listed there were not checked. Text that is part of an image
is not analyzed.

## Logs

stderr, and `~/.cache/pdf-spread-viewer/pdf-spread-viewer.log`
(override the directory with `PDF_SPREAD_VIEWER_LOG_DIR`).

## Development

```bash
uv venv && uv pip install -e '.[dev]'
.venv/bin/pytest
.venv/bin/ruff check .
```

The spread rendering test is skipped when Poppler is missing.

## License

[MIT](LICENSE)
