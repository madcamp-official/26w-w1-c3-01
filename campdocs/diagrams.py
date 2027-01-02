"""SVG diagrams (ER diagram, page structure). Rendered to PNG by the browser in bundle.py."""
from __future__ import annotations

import math
from html import escape

FONT = "'Noto Sans KR','WenQuanYi Zen Hei',sans-serif"


def erd_svg(schema: dict, max_fields=14) -> str | None:
    tables = schema.get("tables") or []
    if not tables:
        return None
    n = len(tables)
    cols = max(1, min(4, math.ceil(math.sqrt(n))))
    bw, row_h, head_h, gap_x, gap_y = 270, 20, 30, 90, 70
    boxes = {}
    heights = []
    for t in tables:
        shown = min(len(t["fields"]), max_fields) + (1 if len(t["fields"]) > max_fields else 0)
        heights.append(head_h + max(1, shown) * row_h + 10)
    rows = math.ceil(n / cols)
    row_heights = [max(heights[r * cols:(r + 1) * cols] or [0]) for r in range(rows)]
    y_off = [40]
    for h in row_heights[:-1]:
        y_off.append(y_off[-1] + h + gap_y)
    parts = []
    for i, t in enumerate(tables):
        r, c = divmod(i, cols)
        x, y, h = 40 + c * (bw + gap_x), y_off[r], heights[i]
        boxes[t["name"]] = (x, y, bw, h)
        est = t.get("estimated")
        dash = ' stroke-dasharray="5 3"' if est else ""
        stroke = "#d08700" if est else "#334"
        parts.append(f'<rect x="{x}" y="{y}" width="{bw}" height="{h}" rx="6" fill="#fff" stroke="{stroke}" stroke-width="1.5"{dash}/>')
        parts.append(f'<rect x="{x}" y="{y}" width="{bw}" height="{head_h}" rx="6" fill="{"#f6d58e" if est else "#3b5bdb"}"/>')
        label = t["name"] + (" (추정)" if est else "") + ("  [컬렉션]" if t.get("kind") == "collection" else "")
        parts.append(f'<text x="{x + 10}" y="{y + 20}" font-size="14" font-weight="700" fill="{"#333" if est else "#fff"}">{escape(label)}</text>')
        for j, f in enumerate(t["fields"][:max_fields]):
            fy = y + head_h + 15 + j * row_h
            key = "PK " if f["pk"] else ("FK " if f["fk"] else "")
            parts.append(f'<text x="{x + 10}" y="{fy}" font-size="12" fill="#c92a2a" font-weight="700">{key}</text>')
            parts.append(f'<text x="{x + 36}" y="{fy}" font-size="12" fill="#222">{escape(f["name"][:22])}</text>')
            parts.append(f'<text x="{x + bw - 10}" y="{fy}" font-size="11" fill="#666" text-anchor="end">{escape(str(f["type"])[:18])}</text>')
        if len(t["fields"]) > max_fields:
            fy = y + head_h + 15 + max_fields * row_h
            parts.append(f'<text x="{x + 36}" y="{fy}" font-size="11" fill="#888">… 외 {len(t["fields"]) - max_fields}개 필드</text>')
    lines = []
    for rel in schema.get("relations") or []:
        a, b = boxes.get(rel["from"]), boxes.get(rel["to"])
        if not a or not b:
            continue
        (x1, y1), (x2, y2) = _edge(a, b), _edge(b, a)
        dash = ' stroke-dasharray="6 4"' if rel.get("estimated") else ""
        lines.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#495057" stroke-width="1.6" marker-end="url(#arr)"{dash}/>')
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        lab = f'{rel["type"]}' + (f' ({rel["via"]})' if rel.get("via") else "")
        lines.append(f'<rect x="{mx - 4 * len(lab) - 6}" y="{my - 11}" width="{8 * len(lab) + 12}" height="18" rx="4" fill="#f1f3f5"/>')
        lines.append(f'<text x="{mx}" y="{my + 3}" font-size="11" text-anchor="middle" fill="#212529">{escape(lab)}</text>')
    width = 40 + cols * (bw + gap_x)
    height = y_off[-1] + row_heights[-1] + 40
    return _wrap(width, height, "".join(lines) + "".join(parts))


def _edge(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    cx, cy = ax + aw / 2, ay + ah / 2
    dx, dy = (bx + bw / 2) - cx, (by + bh / 2) - cy
    if dx == 0 and dy == 0:
        return cx, cy
    sx = (aw / 2) / abs(dx) if dx else float("inf")
    sy = (ah / 2) / abs(dy) if dy else float("inf")
    s = min(sx, sy)
    return round(cx + dx * s, 1), round(cy + dy * s, 1)


def _wrap(w, h, inner):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'font-family="{FONT}"><defs><marker id="arr" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="8" '
            f'markerHeight="8" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#495057"/></marker></defs>'
            f'<rect width="100%" height="100%" fill="#fbfbfd"/>{inner}</svg>')


def tree_svg(nodes: list[dict]) -> str | None:
    """nodes: [{id, label, parent}] -> top-down tree."""
    if not nodes:
        return None
    ids = {n["id"] for n in nodes}
    children: dict[str | None, list[dict]] = {}
    for n in nodes:
        p = n.get("parent") if n.get("parent") in ids else None
        children.setdefault(p, []).append(n)
    roots = children.get(None, [])
    if len(roots) > 1:
        root = {"id": "__root__", "label": "서비스", "parent": None}
        for r in roots:
            r["parent"] = "__root__"
        children = {"__root__": roots, **{k: v for k, v in children.items() if k is not None}}
        top = root
    else:
        top = roots[0]
    bw, bh, gx, gy = 170, 44, 24, 60
    pos = {}
    x_cursor = [40]

    def place(n, depth):
        kids = children.get(n["id"], [])
        if not kids:
            pos[n["id"]] = (x_cursor[0], 40 + depth * (bh + gy))
            x_cursor[0] += bw + gx
        else:
            for k in kids:
                place(k, depth + 1)
            xs = [pos[k["id"]][0] for k in kids]
            pos[n["id"]] = ((min(xs) + max(xs)) / 2, 40 + depth * (bh + gy))

    place(top, 0)
    allnodes = {n["id"]: n for n in nodes}
    allnodes[top["id"]] = top
    parts = []
    for pid, kids in children.items():
        if pid not in pos:
            continue
        px, py = pos[pid]
        for k in kids:
            kx, ky = pos[k["id"]]
            parts.append(f'<path d="M {px + bw / 2} {py + bh} C {px + bw / 2} {py + bh + gy / 2}, {kx + bw / 2} {ky - gy / 2}, {kx + bw / 2} {ky}" fill="none" stroke="#868e96" stroke-width="1.5"/>')
    for nid, (x, y) in pos.items():
        n = allnodes[nid]
        lab = n["label"]
        parts.append(f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" rx="8" fill="#e7f5ff" stroke="#1c7ed6"/>')
        line1, line2 = (lab[:16], lab[16:32]) if len(lab) > 16 else (lab, "")
        if line2:
            parts.append(f'<text x="{x + bw / 2}" y="{y + 19}" font-size="12" text-anchor="middle">{escape(line1)}</text>')
            parts.append(f'<text x="{x + bw / 2}" y="{y + 35}" font-size="12" text-anchor="middle">{escape(line2)}</text>')
        else:
            parts.append(f'<text x="{x + bw / 2}" y="{y + 27}" font-size="13" text-anchor="middle">{escape(line1)}</text>')
    w = max(x for x, _ in pos.values()) + bw + 40
    h = max(y for _, y in pos.values()) + bh + 40
    return _wrap(int(w), int(h), "".join(parts))


def layered_svg(columns: list[tuple[str, list[dict]]], edges: list[dict], node_w=190, node_h=40, gap_x=120, gap_y=18) -> str | None:
    """Left-to-right layered graph. columns: [(title, [{id, label, style}])]; edges: [{from, to, label, dashed}].
    Used for user flows, data flows and the architecture (labels next to arrows are allowed there)."""
    cols = [(t, ns) for t, ns in columns if ns]
    if not cols:
        return None
    pos = {}
    max_rows = max(len(ns) for _t, ns in cols)
    height = 70 + max_rows * (node_h + gap_y) + 30
    parts = []
    colors = {"screen": ("#e7f5ff", "#1c7ed6"), "api": ("#fff4e6", "#e8590c"), "ext": ("#f8f0fc", "#ae3ec9"),
              "table": ("#ebfbee", "#2f9e44"), "comp": ("#f1f3f5", "#495057"), "db": ("#ebfbee", "#2f9e44")}
    for ci, (title, nodes) in enumerate(cols):
        x = 40 + ci * (node_w + gap_x)
        parts.append(f'<text x="{x + node_w / 2}" y="30" font-size="14" font-weight="700" text-anchor="middle" fill="#343a40">{escape(title)}</text>')
        top = 50 + (max_rows - len(nodes)) * (node_h + gap_y) / 2
        for ri, n in enumerate(nodes):
            y = top + ri * (node_h + gap_y)
            pos[n["id"]] = (x, y)
            fill, stroke = colors.get(n.get("style", "comp"), colors["comp"])
            lab = n["label"]
            parts.append(f'<g class="node" data-id="{escape(n["id"])}"><rect x="{x}" y="{y}" width="{node_w}" height="{node_h}" rx="7" fill="{fill}" stroke="{stroke}" stroke-width="1.4"/>')
            l1, l2 = (lab[:20], lab[20:40]) if len(lab) > 20 else (lab, "")
            if l2:
                parts.append(f'<text x="{x + node_w / 2}" y="{y + 17}" font-size="11.5" text-anchor="middle">{escape(l1)}</text>'
                             f'<text x="{x + node_w / 2}" y="{y + 32}" font-size="11.5" text-anchor="middle">{escape(l2)}</text></g>')
            else:
                parts.append(f'<text x="{x + node_w / 2}" y="{y + 25}" font-size="12.5" text-anchor="middle">{escape(l1)}</text></g>')
    lines = []
    for e in edges:
        a, b = pos.get(e["from"]), pos.get(e["to"])
        if not a or not b:
            continue
        if a[0] < b[0]:
            x1, y1, x2, y2 = a[0] + node_w, a[1] + node_h / 2, b[0], b[1] + node_h / 2
        elif a[0] > b[0]:
            x1, y1, x2, y2 = a[0], a[1] + node_h / 2, b[0] + node_w, b[1] + node_h / 2
        else:  # same column: loop on the right side
            x1, y1, x2, y2 = a[0] + node_w, a[1] + node_h / 2, b[0] + node_w, b[1] + node_h / 2
        dash = ' stroke-dasharray="6 4"' if e.get("dashed") else ""
        color = "#868e96" if e.get("dashed") else "#343a40"
        if a[0] == b[0]:
            d = f"M {x1} {y1} C {x1 + 60} {y1}, {x2 + 60} {y2}, {x2} {y2}"
            mx, my = x1 + 46, (y1 + y2) / 2
        else:
            cx = (x1 + x2) / 2
            d = f"M {x1} {y1} C {cx} {y1}, {cx} {y2}, {x2} {y2}"
            mx, my = cx, (y1 + y2) / 2
        lines.append(f'<g class="edge" data-from="{escape(e["from"])}" data-to="{escape(e["to"])}"><path d="{d}" fill="none" stroke="{color}" stroke-width="1.4" marker-end="url(#arr)"{dash}/>')
        if e.get("label"):
            lab = e["label"][:18]
            lines.append(f'<rect x="{mx - 3.6 * len(lab) - 4}" y="{my - 9}" width="{7.2 * len(lab) + 8}" height="15" rx="3" fill="#fff" opacity="0.85"/>'
                         f'<text x="{mx}" y="{my + 3}" font-size="10.5" text-anchor="middle" fill="#495057">{escape(lab)}</text>')
        lines.append("</g>")
    width = 40 + len(cols) * (node_w + gap_x) + 40
    return _wrap(int(width), int(height), "".join(lines) + "".join(parts))
