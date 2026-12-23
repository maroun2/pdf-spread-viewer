import asyncio
import json
import shutil
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

import server

needs_poppler = pytest.mark.skipif(shutil.which("pdftoppm") is None, reason="poppler not installed")


@pytest.fixture
def pdf(tmp_path):
    """Three pages: black text, pale grey text, black text."""
    doc = pymupdf.open()
    for colour in ((0, 0, 0), (0.85, 0.85, 0.85), (0, 0, 0)):
        page = doc.new_page(width=300, height=400)
        page.insert_text((40, 100), "Hello readers", fontsize=24, color=colour)
    path = tmp_path / "book.pdf"
    doc.save(path)
    doc.close()
    return str(path)


def test_report_flags_low_contrast_and_covers_every_page(pdf):
    report = json.loads(server.get_wcag_report(pdf, quality=50))
    assert report["pages_analyzed"] == report["total_pages"] == 3
    assert report["failed_pages"] == []
    assert [p["page_number"] for p in report["pages_with_issues"]] == [2]


def test_report_lists_pages_it_could_not_check(pdf, monkeypatch):
    real = server.analyze_page_contrast

    def flaky(path, left, right, quality):
        if left == 1:
            raise RuntimeError("boom")
        return real(path, left, right, quality)

    monkeypatch.setattr(server, "analyze_page_contrast", flaky)
    report = json.loads(server.get_wcag_report(pdf))
    assert report["pages_analyzed"] == 1
    assert [p["page_number"] for p in report["failed_pages"]] == [1, 2]
    assert report["failed_pages"][0]["error"] == "RuntimeError: boom"


@pytest.mark.parametrize("start_page", [0, -1, 4])
def test_report_rejects_start_page_outside_document(pdf, start_page):
    with pytest.raises(ValueError, match="start_page"):
        server.get_wcag_report(pdf, start_page=start_page)


def test_analyze_contrast_summary_and_bad_range(pdf):
    assert "Page 1: analyzed 1 text regions." in server.analyze_contrast(pdf, 1, 2)
    with pytest.raises(IndexError):
        server.analyze_contrast(pdf, 3, 4)
    with pytest.raises(FileNotFoundError):
        server.analyze_contrast("/nope.pdf", 1, 2)


@pytest.mark.parametrize("left,right", [(1, 3), (2, 1), (0, 1), (2, 2)])
def test_spread_needs_consecutive_pages(pdf, tmp_path, left, right):
    with pytest.raises(ValueError, match="consecutive"):
        server.save_spread(pdf, left, right, str(tmp_path / "out.png"))


def test_save_spread_rejects_relative_output(pdf):
    with pytest.raises(ValueError, match="absolute"):
        server.save_spread(pdf, 1, 2, "out.png")


def test_save_spread_never_overwrites_a_file_that_is_not_a_png(pdf, tmp_path):
    before = Path(pdf).read_bytes()
    link = tmp_path / "innocent.png"
    link.symlink_to(pdf)
    for target in (pdf, str(link), str(tmp_path / ".bashrc")):
        with pytest.raises(ValueError, match=".png"):
            server.save_spread(pdf, 1, 2, target)
    assert Path(pdf).read_bytes() == before


def test_spread_rejects_quality_that_poppler_cannot_render(pdf, tmp_path):
    with pytest.raises(ValueError, match="quality"):
        server.save_spread(pdf, 1, 2, str(tmp_path / "out.png"), quality=100000)


@needs_poppler
def test_save_spread_writes_both_pages_with_borders(pdf, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    message = server.save_spread(pdf, 1, 2, "~/spreads/out.png", border_width=4)
    out = tmp_path / "spreads" / "out.png"
    assert str(out) in message
    with Image.open(out) as img:
        # 300x400 pt pages at 100 dpi, plus two outer borders and the gutter.
        assert img.size[0] == 2 * 417 + 3 * 4
        assert img.getpixel((0, 0)) == (0, 0, 0)


def test_server_exposes_the_documented_tools():
    names = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    assert names == {"save_spread", "analyze_contrast", "get_wcag_report"}
