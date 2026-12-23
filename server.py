#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "mcp>=1.10,<2",
#   "pdf2image",
#   "Pillow",
#   "PyMuPDF",
#   "kontrasto",
# ]
# ///
"""
PDF Spread Viewer MCP Server
Converts PDF double-page spreads into single images with borders
"""

import json
import logging
import logging.handlers
import math
import os
import sys
from io import BytesIO
from pathlib import Path

import pymupdf
from kontrasto import wcag_2
from kontrasto.contrast import get_dominant_color
from kontrasto.convert import to_hex
from mcp.server.fastmcp import FastMCP
from pdf2image import convert_from_path
from PIL import Image


def _log_handlers() -> list:
    """stderr always, plus a rotating file when the log directory is writable. Never stdout."""
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
    handlers: list = [stderr_handler]
    default_dir = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "pdf-spread-viewer"
    log_dir = Path(os.environ.get("PDF_SPREAD_VIEWER_LOG_DIR") or default_dir)
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            log_dir / "pdf-spread-viewer.log", maxBytes=2 * 1024 * 1024, backupCount=3
        )
    except OSError as e:
        print(f"pdf-spread-viewer: no log file: {e}", file=sys.stderr)
    else:
        file_handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(name)s - %(message)s"))
        handlers.append(file_handler)
    return handlers


logging.basicConfig(level=logging.INFO, handlers=_log_handlers())
logger = logging.getLogger(__name__)
logger.info("PDF Spread Viewer MCP server starting")

mcp = FastMCP("pdf-spread-viewer")


def _color_int_to_rgb(color_value) -> tuple[int, int, int]:
    """Convert PyMuPDF span color integers to RGB tuples."""
    if hasattr(color_value, "to_rgb_tuple"):
        color_value = color_value.to_rgb_tuple()
    elif hasattr(color_value, "rgb"):
        rgb_attr = color_value.rgb
        color_value = rgb_attr() if callable(rgb_attr) else rgb_attr

    if isinstance(color_value, (tuple, list)):
        components = []
        for channel in list(color_value)[:3]:
            if isinstance(channel, float) and 0.0 <= channel <= 1.0:
                components.append(int(round(channel * 255)))
            else:
                try:
                    components.append(int(channel))
                except (TypeError, ValueError):
                    components.append(0)
        while len(components) < 3:
            components.append(0)
        return tuple(max(0, min(255, c)) for c in components[:3])

    try:
        color_int = int(color_value)
    except (TypeError, ValueError):
        color_int = 0

    if color_int < 0:
        color_int = 0

    r = (color_int >> 16) & 0xFF
    g = (color_int >> 8) & 0xFF
    b = color_int & 0xFF
    return (r, g, b)


def analyze_page_contrast(pdf_path: str, left_page: int, right_page: int, quality: int = 50):
    """Analyze contrast for individual text regions extracted directly from the PDF."""
    if left_page > right_page:
        raise ValueError("left_page cannot be greater than right_page")

    base_dpi = 200
    dpi = max(int(base_dpi * (quality / 100)), 72)
    scale = dpi / 72.0

    results = {"pages": []}

    with pymupdf.open(pdf_path) as document:
        num_pages = document.page_count
        if left_page < 1 or right_page > num_pages:
            raise IndexError(f"Page range {left_page}-{right_page} is outside document (1-{num_pages})")

        for page_number in range(left_page, right_page + 1):
            page = document[page_number - 1]
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            page_image = Image.open(BytesIO(pixmap.tobytes("png"))).convert("RGB")
            page_dict = page.get_text("dict")

            regions = []
            region_counter = 0

            for block in page_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        text_content = span.get("text", "")
                        if not text_content.strip():
                            continue

                        bbox = span.get("bbox")
                        if not bbox or len(bbox) != 4:
                            continue

                        x0, y0, x1, y1 = bbox
                        width = x1 - x0
                        height = y1 - y0
                        if width <= 0 or height <= 0:
                            continue

                        padding_points = max(1.5, min(6.0, 0.15 * height))
                        padded_bbox = (
                            x0 - padding_points,
                            y0 - padding_points,
                            x1 + padding_points,
                            y1 + padding_points
                        )

                        left = max(int(math.floor(padded_bbox[0] * scale)), 0)
                        top = max(int(math.floor(padded_bbox[1] * scale)), 0)
                        right = min(int(math.ceil(padded_bbox[2] * scale)), page_image.width)
                        bottom = min(int(math.ceil(padded_bbox[3] * scale)), page_image.height)

                        if right - left < 2 or bottom - top < 2:
                            continue

                        region_image = page_image.crop((left, top, right, bottom))
                        dominant_rgb = _color_int_to_rgb(get_dominant_color(region_image))
                        region_image.close()
                        dominant_hex = to_hex(dominant_rgb)

                        text_rgb = _color_int_to_rgb(span.get("color"))
                        text_hex = to_hex(text_rgb)

                        contrast_ratio = wcag_2.wcag2_contrast(text_hex, dominant_hex)

                        wcag_compliance = {
                            "aa_normal_text": contrast_ratio >= 4.5,
                            "aa_large_text": contrast_ratio >= 3.0,
                            "aaa_normal_text": contrast_ratio >= 7.0,
                            "aaa_large_text": contrast_ratio >= 4.5
                        }

                        region_counter += 1
                        regions.append({
                            "region_index": region_counter,
                            "text": text_content.strip(),
                            "bbox_pdf_points": {
                                "x0": round(x0, 2),
                                "y0": round(y0, 2),
                                "x1": round(x1, 2),
                                "y1": round(y1, 2)
                            },
                            "bbox_pixels": {
                                "left": left,
                                "top": top,
                                "right": right,
                                "bottom": bottom
                            },
                            "text_color": {
                                "hex": text_hex,
                                "rgb": list(text_rgb)
                            },
                            "background_color": {
                                "hex": dominant_hex,
                                "rgb": list(dominant_rgb)
                            },
                            "contrast_ratio": round(contrast_ratio, 2),
                            "wcag_compliance": wcag_compliance
                        })

            results["pages"].append({
                "page_number": page_number,
                "image_dimensions": {
                    "width": page_image.width,
                    "height": page_image.height,
                    "dpi": dpi
                },
                "regions_analyzed": len(regions),
                "regions": regions
            })

            page_image.close()

    return results


def create_spread_image(pdf_path: str, left_page: int, right_page: int, border_width: int = 2, quality: int = 50) -> bytes:
    """Convert two PDF pages into a single side-by-side image with a black border."""
    if left_page < 1 or right_page != left_page + 1:
        raise ValueError(
            f"Pages must be consecutive and start at 1 or later, got {left_page} and {right_page}"
        )

    if quality > 400:
        # Far above this poppler silently returns a thumbnail-sized page.
        raise ValueError(f"quality must be at most 400, got {quality}")

    base_dpi = 200
    dpi = max(int(base_dpi * (quality / 100)), 50)

    pages = convert_from_path(
        pdf_path,
        first_page=left_page,
        last_page=right_page,
        dpi=dpi
    )

    if len(pages) < 2:
        raise ValueError(f"Could not extract both pages {left_page} and {right_page}")

    left_img = pages[0]
    right_img = pages[1]

    left_width, left_height = left_img.size
    right_width, right_height = right_img.size

    max_height = max(left_height, right_height)
    total_width = left_width + border_width + right_width

    outer_border = border_width
    canvas_width = total_width + (outer_border * 2)
    canvas_height = max_height + (outer_border * 2)

    combined = Image.new('RGB', (canvas_width, canvas_height), color='black')
    combined.paste(left_img, (outer_border, outer_border))
    combined.paste(right_img, (outer_border + left_width + border_width, outer_border))

    output = BytesIO()
    combined.save(output, format='PNG')
    return output.getvalue()


def _process_spread_params(params: dict):
    """Internal function to validate and process spread parameters"""
    pdf_path = params.get("pdf_path")
    left_page = params.get("left_page")
    right_page = params.get("right_page")
    border_width = params.get("border_width", 2)
    quality = params.get("quality", 50)

    if not pdf_path or left_page is None or right_page is None:
        raise ValueError("Missing required parameters: pdf_path, left_page, right_page")

    pdf_file = Path(pdf_path).expanduser()
    if not pdf_file.exists():
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")

    image_data = create_spread_image(str(pdf_file), left_page, right_page, border_width, quality)

    return image_data, left_page, right_page


@mcp.tool()
def save_spread(pdf_path: str, left_page: int, right_page: int, output_path: str, border_width: int = 2, quality: int = 50) -> str:
    """Save two consecutive PDF pages as a single side-by-side image with black borders to a file. output_path MUST be an absolute path ending in .png."""
    output_file = Path(output_path).expanduser()
    if not output_file.is_absolute():
        raise ValueError(f"output_path must be an absolute path, got relative: '{output_path}'. Use a full path like '/home/user/spreads/spread.png'")
    # The output is always PNG. Refusing other names, also behind a symlink, keeps a
    # wrong argument from destroying the source PDF or a config file.
    if output_file.suffix.lower() != ".png" or output_file.resolve().suffix.lower() != ".png":
        raise ValueError(f"output_path must name a .png file, got '{output_path}'")
    image_data, left_page, right_page = _process_spread_params({
        "pdf_path": pdf_path, "left_page": left_page, "right_page": right_page,
        "border_width": border_width, "quality": quality
    })
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(image_data)
    return f"Saved spread (pages {left_page}-{right_page}) to: {output_file}"


@mcp.tool()
def analyze_contrast(pdf_path: str, left_page: int, right_page: int, quality: int = 50) -> str:
    """Analyze overall page contrast using dominant color extraction and WCAG standards"""
    pdf_file = Path(pdf_path).expanduser()
    if not pdf_file.exists():
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")

    results = analyze_page_contrast(str(pdf_file), left_page, right_page, quality)

    summary_parts = []
    for page_data in results["pages"]:
        page_num = page_data["page_number"]
        regions = page_data["regions"]

        if not regions:
            summary_parts.append(f"Page {page_num}: No text regions detected.")
            continue

        summary_parts.append(f"Page {page_num}: analyzed {len(regions)} text regions.")

        for region in regions[:5]:
            snippet = " ".join(region["text"].split())
            if len(snippet) > 80:
                snippet = snippet[:77] + "..."
            summary_parts.append(
                f'  Region {region["region_index"]}: "{snippet}" '
                f'contrast {region["contrast_ratio"]}:1 '
                f'({region["text_color"]["hex"]} text vs {region["background_color"]["hex"]})'
            )

        if len(regions) > 5:
            summary_parts.append(f"  ... {len(regions) - 5} more regions on page {page_num}")

    summary_text = "\n".join(summary_parts)
    detailed = json.dumps(results, indent=2)
    return f"Contrast Analysis (Pages {left_page}-{right_page}):\n\n{summary_text}\n\nDetailed results:\n{detailed}"


@mcp.tool()
def get_wcag_report(pdf_path: str, start_page: int = 1, quality: int = 50) -> str:
    """Get a JSON report of all non-compliant WCAG contrast regions in the PDF, grouped by page"""
    pdf_file = Path(pdf_path).expanduser()
    if not pdf_file.exists():
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")

    with pymupdf.open(str(pdf_file)) as doc:
        total_pages = doc.page_count

    if not 1 <= start_page <= total_pages:
        raise ValueError(f"start_page must be between 1 and {total_pages}, got {start_page}")

    report = {
        "pdf_path": str(pdf_file),
        "total_pages": total_pages,
        "start_page": start_page,
        "pages_analyzed": 0,
        "non_compliant_regions_count": 0,
        "pages_with_issues": [],
        # Pages listed here were NOT checked: an empty pages_with_issues says nothing about them.
        "failed_pages": []
    }

    for lp in range(start_page, total_pages + 1, 2):
        rp = min(lp + 1, total_pages)

        try:
            results = analyze_page_contrast(str(pdf_file), lp, rp, quality)
            report["pages_analyzed"] += (rp - lp + 1)

            for page_data in results["pages"]:
                page_num = page_data["page_number"]
                non_compliant_regions = []

                for region in page_data.get("regions", []):
                    wcag = region.get("wcag_compliance", {})

                    fails_aa_normal = not wcag.get("aa_normal_text", True)
                    fails_aa_large = not wcag.get("aa_large_text", True)
                    fails_aaa_normal = not wcag.get("aaa_normal_text", True)
                    fails_aaa_large = not wcag.get("aaa_large_text", True)

                    if fails_aa_normal or fails_aa_large or fails_aaa_normal or fails_aaa_large:
                        non_compliant_regions.append({
                            "region_index": region["region_index"],
                            "text": region["text"].strip(),
                            "contrast_ratio": round(region["contrast_ratio"], 2),
                            "text_color": region["text_color"],
                            "background_color": region["background_color"],
                            "wcag_failures": {
                                "aa_normal_text": fails_aa_normal,
                                "aa_large_text": fails_aa_large,
                                "aaa_normal_text": fails_aaa_normal,
                                "aaa_large_text": fails_aaa_large
                            },
                            "bbox_pdf_points": region["bbox_pdf_points"],
                            "bbox_pixels": region["bbox_pixels"]
                        })

                if non_compliant_regions:
                    report["pages_with_issues"].append({
                        "page_number": page_num,
                        "regions_count": len(non_compliant_regions),
                        "regions": non_compliant_regions
                    })
                    report["non_compliant_regions_count"] += len(non_compliant_regions)

        except Exception as e:
            logger.exception("Contrast analysis failed for pages %s-%s", lp, rp)
            report["failed_pages"].extend(
                {"page_number": n, "error": f"{type(e).__name__}: {e}"} for n in range(lp, rp + 1)
            )

    report["pages_with_issues"].sort(key=lambda x: x["page_number"])
    return json.dumps(report, indent=2)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
