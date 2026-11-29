#!/usr/bin/env python3
"""Bundle the Active Epistemic Tomography Explorer into a single standalone HTML file.

Reads explorer/index.html, theme.css, styles.css, and the 5 classic JS modules
in CONTRACT.md load order, safely inlining all local assets into:
  ../active_epistemic_tomography.html
so it works offline via file:// or http:// with zero local asset fetches.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path


CSS_FILES = [
    "theme.css",
    "styles.css",
]

JS_FILES = [
    "data/content-data.js",
    "js/viz-3d-engine.js",
    "js/simulators.js",
    "js/sections-render.js",
    "js/app.js",
]


def escape_closing_tag(content: str, tag_name: str) -> str:
    """Prevent embedded CSS/JS from prematurely closing <style> or <script> tags."""
    pattern = re.compile(rf"</({re.escape(tag_name)})", re.IGNORECASE)
    return pattern.sub(lambda m: f"<\\/{m.group(1)}", content)


def inline_stylesheet(html_text: str, rel_path: str, css_text: str) -> str:
    """Replace the matching local <link rel="stylesheet"> tag with an inline <style> block."""
    pattern = re.compile(
        rf'<link\b[^>]*href=["\']{re.escape(rel_path)}["\'][^>]*>',
        re.IGNORECASE,
    )
    safe_css = escape_closing_tag(css_text, "style")
    replacement = f'<style data-source="{rel_path}">\n{safe_css}\n  </style>'
    updated, count = pattern.subn(lambda _m: replacement, html_text, count=1)
    if count != 1:
        raise ValueError(f"Expected 1 stylesheet link for '{rel_path}', found {count}.")
    return updated


def inline_script(html_text: str, rel_path: str, js_text: str) -> str:
    """Replace the matching <script src="..."> tag with an inline <script> block."""
    pattern = re.compile(
        rf'<script\b[^>]*\bsrc=["\']{re.escape(rel_path)}["\'][^>]*>\s*</script>',
        re.IGNORECASE,
    )
    safe_js = escape_closing_tag(js_text, "script")
    replacement = f'<script data-source="{rel_path}">\n{safe_js}\n  </script>'
    updated, count = pattern.subn(lambda _m: replacement, html_text, count=1)
    if count != 1:
        raise ValueError(f"Expected 1 script tag for '{rel_path}', found {count}.")
    return updated


def build_standalone(explorer_dir: Path | None = None, output_path: Path | None = None) -> Path:
    """Build the self-contained standalone HTML bundle and return its output path."""
    base_dir = explorer_dir or Path(__file__).resolve().parent
    out_file = output_path or (base_dir.parent / "active_epistemic_tomography.html")

    index_path = base_dir / "index.html"
    if not index_path.is_file():
        raise FileNotFoundError(f"Missing entry HTML: {index_path}")

    bundled_html = index_path.read_text(encoding="utf-8")

    for css_rel in CSS_FILES:
        css_path = base_dir / css_rel
        if not css_path.is_file():
            raise FileNotFoundError(f"Missing CSS file: {css_path}")
        bundled_html = inline_stylesheet(
            bundled_html,
            css_rel,
            css_path.read_text(encoding="utf-8"),
        )

    for js_rel in JS_FILES:
        js_path = base_dir / js_rel
        if not js_path.is_file():
            raise FileNotFoundError(f"Missing JS file: {js_path}")
        bundled_html = inline_script(
            bundled_html,
            js_rel,
            js_path.read_text(encoding="utf-8"),
        )

    remaining_local_scripts = re.findall(
        r'<script\b[^>]*\bsrc=["\'](?!(?:https?:)?//)([^"\']+)["\']',
        bundled_html,
        flags=re.IGNORECASE,
    )
    if remaining_local_scripts:
        raise RuntimeError(f"Uninlined local script tags remain: {remaining_local_scripts}")

    remaining_local_css = re.findall(
        r'<link\b[^>]*\brel=["\']stylesheet["\'][^>]*\bhref=["\'](?!(?:https?:)?//)([^"\']+)["\']',
        bundled_html,
        flags=re.IGNORECASE,
    )
    if remaining_local_css:
        raise RuntimeError(f"Uninlined local stylesheet links remain: {remaining_local_css}")

    out_file.write_text(bundled_html, encoding="utf-8", newline="\n")
    return out_file


def main() -> int:
    try:
        out_path = build_standalone()
    except Exception as exc:  # noqa: BLE001
        print(f"[build_standalone] ERROR: {exc}", file=sys.stderr)
        return 1

    size_bytes = out_path.stat().st_size
    print(f"[build_standalone] Wrote {out_path} ({size_bytes:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
