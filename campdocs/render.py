"""Markdown (the subset our documents use) -> HTML, then PDF / PNG through headless Chromium."""
from __future__ import annotations

import re
from html import escape
from pathlib import Path

from .config import TOOLS


def _inline(text: str) -> str:
    out = []
    pos = 0
    for m in re.finditer(r"`([^`]+)`", text):
        out.append(_inline_basic(text[pos:m.start()]))
        out.append(f"<code>{escape(m.group(1))}</code>")
        pos = m.end()
    out.append(_inline_basic(text[pos:]))
    return "".join(out)


def _inline_basic(t: str) -> str:
    t = escape(t, quote=False)
    # only our own bundle images; anything else (file://, remote) stays text so nothing outside the bundle is embedded
    t = re.sub(r"!\[([^\]]*)\]\((images/[\w.-]+)\)", lambda m: f'<img src="{m.group(2)}" alt="{m.group(1)}">', t)
    t = re.sub(r"\[([^\]]+)\]\(((?:https?://|#|\./|images/)[^)\s]*)\)", r'<a href="\2">\1</a>', t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<![\w*])\*([^*\s][^*]*)\*(?![\w*])", r"<em>\1</em>", t)
    return t


def md_to_html(md: str) -> str:
    lines = md.split("\n")
    html, i = [], 0
    para: list[str] = []

    def flush():
        if para:
            html.append("<p>" + "<br>".join(_inline(x) for x in para) + "</p>")
            para.clear()

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("```"):
            flush()
            j = i + 1
            buf = []
            while j < len(lines) and not lines[j].strip().startswith("```"):
                buf.append(lines[j])
                j += 1
            html.append("<pre><code>" + escape("\n".join(buf)) + "</code></pre>")
            i = j + 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            flush()
            lvl = len(m.group(1))
            html.append(f"<h{lvl}>{_inline(m.group(2))}</h{lvl}>")
            i += 1
            continue
        if s in ("---", "***"):
            flush()
            html.append("<hr>")
            i += 1
            continue
        if s.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip()):
            flush()
            head = [c.strip() for c in s.strip("|").split("|")]
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                rows.append([c.strip() for c in lines[j].strip().strip("|").split("|")])
                j += 1
            t = ["<table><thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr></thead><tbody>"]
            for r in rows:
                t.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>")
            t.append("</tbody></table>")
            html.append("".join(t))
            i = j
            continue
        if s.startswith(">"):
            flush()
            buf = []
            j = i
            while j < len(lines) and lines[j].strip().startswith(">"):
                buf.append(lines[j].strip()[1:].strip())
                j += 1
            html.append("<blockquote>" + "<br>".join(_inline(x) for x in buf) + "</blockquote>")
            i = j
            continue
        if re.match(r"^\s*([-*]|\d+\.)\s+", line):
            flush()
            ordered = bool(re.match(r"^\s*\d+\.", line))
            tag = "ol" if ordered else "ul"
            items = []
            j = i
            while j < len(lines) and re.match(r"^\s*([-*]|\d+\.)\s+", lines[j]):
                depth = (len(lines[j]) - len(lines[j].lstrip())) // 2
                items.append((depth, re.sub(r"^\s*([-*]|\d+\.)\s+", "", lines[j])))
                j += 1
            out = [f"<{tag}>"]
            cur = 0
            for depth, text in items:
                while depth > cur:
                    out.append("<ul>")
                    cur += 1
                while depth < cur:
                    out.append("</ul>")
                    cur -= 1
                out.append(f"<li>{_inline(text)}</li>")
            while cur > 0:
                out.append("</ul>")
                cur -= 1
            out.append(f"</{tag}>")
            html.append("".join(out))
            i = j
            continue
        if not s:
            flush()
            i += 1
            continue
        para.append(s)
        i += 1
    flush()
    return "\n".join(html)


def _font_face() -> str:
    f = TOOLS / "fonts" / "NotoSansKR.ttf"
    if f.exists():
        return f"@font-face {{ font-family: 'Noto Sans KR'; src: url('{f.as_uri()}'); font-weight: 100 900; }}"
    return ""


CSS = """
body { font-family: 'Noto Sans KR', 'WenQuanYi Zen Hei', 'Noto Sans CJK KR', sans-serif; color: #1f2328;
       font-size: 10.5pt; line-height: 1.6; }
h1 { font-size: 20pt; border-bottom: 2px solid #3b5bdb; padding-bottom: 4px; margin-top: 0; }
h2 { font-size: 14pt; margin-top: 22px; border-bottom: 1px solid #dee2e6; padding-bottom: 2px; }
h3 { font-size: 12pt; margin-top: 16px; }
table { border-collapse: collapse; width: 100%; margin: 8px 0; font-size: 9pt; }
th, td { border: 1px solid #ced4da; padding: 4px 6px; text-align: left; vertical-align: top; word-break: break-word; }
th { background: #f1f3f5; }
img { page-break-inside: avoid; max-width: 100%; max-height: 200mm; border: 1px solid #dee2e6; margin: 6px 0; }
blockquote { border-left: 4px solid #f59f00; background: #fff9db; margin: 8px 0; padding: 6px 10px; }
code { background: #f1f3f5; padding: 0 3px; border-radius: 3px; font-size: 9pt; }
pre { background: #f8f9fa; padding: 8px; white-space: pre-wrap; font-size: 8.5pt; }
.doc { page-break-after: always; }
.doc:last-child { page-break-after: auto; }
.cover { text-align: center; padding-top: 60mm; }
.summary { font-size: 10pt; line-height: 1.5; }
.summary h1 { font-size: 17pt; }
.cover h1 { border: none; font-size: 26pt; }
"""


def html_page(body: str, title: str) -> str:
    return (f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><title>{escape(title)}</title>"
            f"<style>{_font_face()}{CSS}</style></head><body>{body}</body></html>")


def render_pdf(page, html_path: Path, pdf_path: Path):
    page.goto(html_path.as_uri(), wait_until="load")
    page.evaluate("document.fonts.ready")
    page.wait_for_timeout(300)
    page.pdf(path=str(pdf_path), format="A4", print_background=True,
             margin={"top": "16mm", "bottom": "16mm", "left": "14mm", "right": "14mm"},
             display_header_footer=True, header_template="<span></span>",
             footer_template="<div style='font-size:8px;width:100%;text-align:center;color:#888'>"
                             "<span class='pageNumber'></span> / <span class='totalPages'></span></div>")
