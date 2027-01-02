"""Diagrams -> PNG, the chosen Markdown files, images, one combined PDF, one ZIP; relative links are verified.

Layout: without README every document sits at the bundle root next to images/ (V1); with README the bundle is
README.md + docs/ + images/, ready to be committed to a GitHub repository."""
from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path

from . import catalog, diagrams, docs, erd, render
from .config import TOOLS

LINK = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)\)")


def _png(page, svg: str, path: Path):
    tmp = path.with_suffix(".html")
    tmp.write_text(render.html_page(f"<div id='d' style='display:inline-block'>{svg}</div>", "diagram")
                   .replace("<body>", "<body style='margin:0'>"), encoding="utf-8")
    page.set_viewport_size({"width": 1600, "height": 1000})
    page.goto(tmp.as_uri(), wait_until="load")
    page.evaluate("document.fonts.ready")
    page.locator("#d").screenshot(path=str(path))
    tmp.unlink(missing_ok=True)


def diagram_svgs(model: dict, selection: list[str]) -> dict:
    """name -> svg for the diagrams the selection shows (also used by the explore screen)."""
    sel = set(selection)
    out = {}
    if sel & {"erd", "db"} and model["tables"]:
        r = erd.erd_svg(model["tables"], model["relations"])
        if r:
            out["erd"], out["erd_info"] = r
    screens = model["screens"]
    if "ia" in sel and screens:
        nodes = [{"id": s["id"], "label": f"D{s.get('depth')} {s['name']}"[:32],
                  "parent": s.get("parent")} for s in screens]
        svg = diagrams.tree_svg(nodes)
        if svg:
            out["ia"] = svg
    if sel & {"userflow"} and screens and model["flows"]:
        depth = {}
        for s in screens:
            depth.setdefault(s.get("depth") or 0, []).append({"id": s["id"], "label": f"{s['id']} {s['name']}", "style": "screen"})
        cols = [(f"Depth {d}", depth[d]) for d in sorted(depth)]
        edges = [{"from": f["from"], "to": f["to"], "label": f["action"], "dashed": not f["observed"]} for f in model["flows"]]
        svg = diagrams.layered_svg(cols, edges)
        if svg:
            out["userflow"] = svg
    if "dataflow" in sel:
        used_s = [s for s in screens if s["api_ids"]]
        aids = {a for s in used_s for a in s["api_ids"]}
        apis = [a for a in model["apis"] if a["id"] in aids or a["table_ids"]]
        tids = {t for a in apis for t in a["table_ids"]}
        tables = [t for t in model["tables"] if t["id"] in tids]
        if apis:
            cols = [("화면", [{"id": s["id"], "label": f"{s['id']} {s['name']}", "style": "screen"} for s in used_s[:20]]),
                    ("API·외부 서비스", [{"id": a["id"], "label": f"{a['id']} {a['method']} {a['target']}",
                                      "style": "api" if a["owner"] == "self" else "ext"} for a in apis[:30]]),
                    ("DB 테이블", [{"id": t["id"], "label": f"{t['id']} {t['name']}", "style": "table"} for t in tables[:25]])]
            edges = [{"from": s["id"], "to": a, "label": ""} for s in used_s for a in s["api_ids"]]
            edges += [{"from": a["id"], "to": t, "label": ""} for a in apis for t in a["table_ids"]]
            svg = diagrams.layered_svg(cols, edges, node_w=210)
            if svg:
                out["dataflow"] = svg
    if "arch" in sel and model["components"]:
        comps = model["components"]
        cols = [("화면·앱", [c for c in comps if c["kind"] in ("frontend", "app")]),
                ("서버·외부 서비스", [c for c in comps if c["kind"] in ("backend", "external")]),
                ("데이터", [c for c in comps if c["kind"] == "db"])]
        cols = [(t, [{"id": c["id"], "label": c["name"], "style": "db" if c["kind"] == "db" else ("ext" if c["kind"] == "external" else "comp")}
                     for c in cs]) for t, cs in cols]
        edges = [{"from": x["from"], "to": x["to"], "label": x["label"], "dashed": x["evidence"]["kind"] == "estimated"}
                 for x in model["connections"]]
        svg = diagrams.layered_svg(cols, edges, node_w=220)
        if svg:
            out["arch"] = svg
    return out


def check_links(bundle_dir: Path, files: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """Every relative link/image must point at a file inside the bundle; broken ones become plain text."""
    problems = []
    fixed = {}
    names = set(files)
    for rel, md in files.items():
        base = (bundle_dir / rel).parent

        def repl(m):
            bang, text, target = m.groups()
            if re.match(r"^(https?:|mailto:|#)", target):
                return m.group(0)
            path = (base / target.split("#")[0]).resolve()
            try:
                path.relative_to(bundle_dir.resolve())
                inside = True
            except ValueError:
                inside = False
            if inside and (path.is_file() or path.relative_to(bundle_dir.resolve()).as_posix() in names):
                return m.group(0)
            problems.append(f"{rel}: {target}")
            return text if not bang else f"(이미지 없음: {text})"
        fixed[rel] = LINK.sub(repl, md)
    return fixed, problems


def write_bundle(model: dict, selection: list[str], jd: Path, assets: Path, *, offline: bool = False) -> dict:
    from playwright.sync_api import sync_playwright
    name = f"{model['project']['repo']}-문서"
    out = jd / "out"
    shutil.rmtree(out, ignore_errors=True)
    bundle_dir = out / name
    images = bundle_dir / "images"
    images.mkdir(parents=True)
    layout = "github" if "readme" in selection else "flat"
    svgs = diagram_svgs(model, selection)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(offline=offline)
        allowed = (bundle_dir.resolve().as_uri(), (TOOLS / "fonts").resolve().as_uri())
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(allowed) or
                   r.request.url.startswith("data:") else r.abort())
        try:
            img_names = {}
            for k in ("erd", "ia", "userflow", "dataflow", "arch"):
                if k in svgs:
                    _png(page, svgs[k], images / f"{k}.png")
                    img_names[k] = f"{k}.png"
            if "erd_info" in svgs:
                img_names["erd_info"] = svgs["erd_info"]
            files = docs.build_docs(model, selection, layout, img_names)
            # copy only the screen images the documents use
            for md in files.values():
                for m in LINK.finditer(md):
                    if m.group(1) and "images/" in m.group(3):
                        fname = m.group(3).rsplit("/", 1)[-1]
                        if not (images / fname).exists() and (assets / fname).is_file():
                            shutil.copy(assets / fname, images / fname)
            files, problems = check_links(bundle_dir, files)
            for rel, md in files.items():
                (bundle_dir / rel).parent.mkdir(parents=True, exist_ok=True)
                (bundle_dir / rel).write_text(md, encoding="utf-8")
            pdf_name = "전체문서.pdf"
            _pdf(page, model, selection, files, bundle_dir, pdf_name)
        finally:
            browser.close()
    zip_path = out / "result.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        # folders get their own entries, so images/ is always present even when no selected document has images
        for f in sorted(bundle_dir.rglob("*")):
            if f.is_dir():
                z.write(f, f"{name}/{f.relative_to(bundle_dir).as_posix()}/")
            elif f.is_file():
                z.write(f, f"{name}/{f.relative_to(bundle_dir).as_posix()}")
    return {"bundle": name, "pdf": pdf_name, "zip": zip_path.name, "files": sorted(files), "link_problems": problems,
            "layout": layout}


def pdf_markdown(md: str) -> str:
    """Links between documents become anchors inside the one PDF; images resolve from the bundle root."""
    md = md.replace("](../images/", "](images/")
    md = re.sub(r"\]\((?:docs/)?([^)\s/]+\.md)\)", lambda m: f"](#doc-{_anchor(m.group(1))})", md)
    return md


def _anchor(fname: str) -> str:
    return re.sub(r"[^\w-]", "", fname.replace(".md", ""))


def _pdf(page, model, selection, files: dict[str, str], bundle_dir: Path, pdf_name: str):
    p = model["project"]
    order = [u[1] for u in catalog.units(selection, model.get("published_files"))]
    titles = {u[1]: u[2] for u in catalog.units(selection, model.get("published_files"))}
    seq = (["README.md"] if "README.md" in files else []) + [f for f in order]
    cover = (f"<div class='doc cover'><h1>{p['repo']}</h1><p>프로젝트 정리 문서</p><p>{p['html_url']}</p>"
             f"<p>분석한 커밋 {(p.get('commit') or '')[:10]} · {model.get('generated_at', '')}</p>"
             "<ol style='display:inline-block;text-align:left'>" + "".join(
                 f"<li>{titles.get(f, 'GitHub README')}</li>" for f in seq) + "</ol></div>")
    body = cover
    for f in seq:
        rel = f if f == "README.md" else (("docs/" + f) if ("docs/" + f) in files else f)
        cls = "doc summary" if f == catalog.FILE_OF["summary"] else "doc"
        body += f"<div class='{cls}' id='doc-{_anchor(f)}'>{render.md_to_html(pdf_markdown(files[rel]))}</div>"
    html_path = bundle_dir / "_print.html"
    html_path.write_text(render.html_page(body, p["repo"]), encoding="utf-8")
    render.render_pdf(page, html_path, bundle_dir / pdf_name)
    html_path.unlink(missing_ok=True)
