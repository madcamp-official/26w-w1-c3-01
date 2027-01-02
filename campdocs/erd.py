"""Simplified ERD (Crow's Foot, column-to-column lines, crossing-reduced layout) and SQL DDL for the detailed schema.

Multiplicity comes only from constraints: FK NOT NULL -> exactly one parent, nullable FK -> zero or one parent,
UNIQUE/PK FK columns -> zero or one child (1:1), otherwise zero or more children. A reference with no FK constraint
gets no multiplicity ('unknown'). 'one or more' is never derived from constraints (it is only in the legend)."""
from __future__ import annotations

import math
import random
from html import escape

FONT = "'Noto Sans KR','WenQuanYi Zen Hei',sans-serif"
CARD_KO = {"one": "정확히 하나", "zero_one": "0개 또는 1개", "one_many": "1개 이상", "zero_many": "0개 이상",
           "unknown": "확인 불가"}
BOX_W, HEAD_H, ROW_H, GAP_X, GAP_Y, MARGIN = 250, 30, 22, 150, 60, 40
MAX_CORE = 14


# ------------------------------------------------------------------ relations from constraints
def relations(tables: list[dict]) -> list[dict]:
    """Model tables (with columns/foreign_keys) -> relation list with both end multiplicities."""
    by_name = {t["name"].lower(): t for t in tables}
    out = []
    for t in tables:
        cols = {c["name"]: c for c in t["columns"]}
        uniques = [set(u["columns"]) for u in t.get("constraints", []) if u["kind"] in ("unique", "primary")]
        uniques += [set(i["columns"]) for i in t.get("indexes", []) if i.get("unique")]
        pk = {c["name"] for c in t["columns"] if c.get("pk")}
        if pk:
            uniques.append(pk)
        for fk in t.get("foreign_keys", []):
            parent = by_name.get((fk.get("ref_table") or "").lower())
            if parent is None:
                continue
            child_cols = [c for c in fk["columns"] if c in cols]
            if not child_cols:
                continue
            ref_cols = fk.get("ref_columns") or ["id"]
            pcols = {c["name"] for c in parent["columns"]}
            ref_cols = [c for c in ref_cols if c in pcols] or ([c["name"] for c in parent["columns"] if c.get("pk")][:1])
            if not ref_cols:
                continue
            if fk.get("inferred"):
                parent_end, child_end, kind = "unknown", "unknown", "unknown"
            else:
                nulls = [cols[c].get("nullable") for c in child_cols]
                if any(n is None for n in nulls):
                    parent_end = "unknown"
                elif any(nulls):
                    parent_end = "zero_one"
                else:
                    parent_end = "one"
                one_to_one = any(u == set(child_cols) for u in uniques) or (
                    len(child_cols) == 1 and cols[child_cols[0]].get("unique"))
                child_end = "zero_one" if one_to_one else "zero_many"
                kind = "1:1" if one_to_one else "1:N"
            out.append({"id": fk.get("id"), "child": t["name"], "child_id": t.get("id"), "child_columns": child_cols,
                        "parent": parent["name"], "parent_id": parent.get("id"), "parent_columns": ref_cols,
                        "child_end": child_end, "parent_end": parent_end, "kind": kind,
                        "constraint": not fk.get("inferred"), "source": fk.get("source")})
    return out


def core_tables(tables: list[dict], rels: list[dict], limit=MAX_CORE) -> list[str]:
    """The tables shown by default: all of them when few, otherwise the most connected ones."""
    names = [t["name"] for t in tables]
    if len(names) <= limit:
        return names
    degree = {n: 0 for n in names}
    for r in rels:
        degree[r["child"]] = degree.get(r["child"], 0) + 1
        degree[r["parent"]] = degree.get(r["parent"], 0) + 1
    keep = sorted(names, key=lambda n: (-degree.get(n, 0), n))[:limit]
    return [n for n in names if n in keep]


# ------------------------------------------------------------------ layout
def _rows(t: dict, rels: list[dict]) -> tuple[list[dict], int]:
    """Columns shown in the simplified box: PK, FK and referenced key columns. Returns (rows, hidden count)."""
    used = set()
    for r in rels:
        if r["child"] == t["name"]:
            used.update(r["child_columns"])
        if r["parent"] == t["name"]:
            used.update(r["parent_columns"])
    rows = [c for c in t["columns"] if c.get("pk")]
    rows += [c for c in t["columns"] if not c.get("pk") and (c.get("fk") or c["name"] in used)]
    return rows, len(t["columns"]) - len(rows)


def _box_height(n_rows: int, hidden: int) -> int:
    return HEAD_H + max(1, n_rows + (1 if hidden else 0)) * ROW_H + 8


class Layout:
    def __init__(self, tables: list[dict], rels: list[dict], order: list[str], cols: int):
        self.tables = {t["name"]: t for t in tables}
        self.rels = rels
        self.order = order
        self.cols = cols
        self.rows = {}
        self.hidden = {}
        for n in order:
            self.rows[n], self.hidden[n] = _rows(self.tables[n], rels)
        self.pos = {}
        heights = [_box_height(len(self.rows[n]), self.hidden[n]) for n in order]
        nrow = math.ceil(len(order) / cols) if order else 0
        row_h = [max(heights[r * cols:(r + 1) * cols] or [0]) for r in range(nrow)]
        y = MARGIN
        for r in range(nrow):
            for c in range(cols):
                i = r * cols + c
                if i >= len(order):
                    break
                self.pos[order[i]] = (MARGIN + c * (BOX_W + GAP_X), y, heights[i])
            y += row_h[r] + GAP_Y
        self.width = MARGIN * 2 + cols * BOX_W + (cols - 1) * GAP_X + 60
        self.height = y + 10

    def row_y(self, table: str, col: str) -> float:
        x, y, _h = self.pos[table]
        for i, c in enumerate(self.rows[table]):
            if c["name"] == col:
                return y + HEAD_H + i * ROW_H + ROW_H / 2
        return y + HEAD_H / 2

    def anchors(self, r: dict):
        """End points on the facing box edges: (x1, ys1, dir1), (x2, ys2, dir2); ys are the touched rows."""
        cx, cy, _ = self.pos[r["child"]]
        px, py, _ = self.pos[r["parent"]]
        ys_c = [self.row_y(r["child"], c) for c in r["child_columns"]]
        ys_p = [self.row_y(r["parent"], c) for c in r["parent_columns"]]
        if r["child"] == r["parent"]:
            return (cx + BOX_W, ys_c, 1), (px + BOX_W, ys_p, 1)
        if abs(cx - px) < 1:  # same grid column: both ends leave on the right
            return (cx + BOX_W, ys_c, 1), (px + BOX_W, ys_p, 1)
        if cx < px:
            return (cx + BOX_W, ys_c, 1), (px, ys_p, -1)
        return (cx, ys_c, -1), (px + BOX_W, ys_p, 1)

    def path_points(self, r: dict, k: int = 0) -> list[tuple[float, float]]:
        (x1, ys1, d1), (x2, ys2, d2) = self.anchors(r)
        y1, y2 = sum(ys1) / len(ys1), sum(ys2) / len(ys2)
        lead = 28 + 6 * k
        a = (x1 + d1 * 18, y1)
        b = (x2 + d2 * 18, y2)
        if d1 == d2:  # loop out to the right
            out = max(x1, x2) + lead + 20
            return [a, (out, y1), (out, y2), b]
        return [a, (a[0] + d1 * lead, y1), (b[0] + d2 * lead, y2), b]

    def crossings(self) -> int:
        segs = []
        for i, r in enumerate(self.rels):
            pts = self.path_points(r)
            segs.append((i, r, [(pts[j], pts[j + 1]) for j in range(len(pts) - 1)]))
        n = 0
        for a in range(len(segs)):
            for b in range(a + 1, len(segs)):
                ra, rb = segs[a][1], segs[b][1]
                if {ra["child"], ra["parent"]} & {rb["child"], rb["parent"]}:
                    continue  # lines meeting at a shared table are not crossings
                if any(_intersect(p, q) for p in segs[a][2] for q in segs[b][2]):
                    n += 1
        return n


def _intersect(s1, s2) -> bool:
    (x1, y1), (x2, y2) = s1
    (x3, y3), (x4, y4) = s2

    def ccw(ax, ay, bx, by, cx, cy):
        return (cy - ay) * (bx - ax) - (by - ay) * (cx - ax)
    d1 = ccw(x3, y3, x4, y4, x1, y1)
    d2 = ccw(x3, y3, x4, y4, x2, y2)
    d3 = ccw(x1, y1, x2, y2, x3, y3)
    d4 = ccw(x1, y1, x2, y2, x4, y4)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and 0 not in (d1, d2, d3, d4)


def best_layout(tables: list[dict], rels: list[dict], names: list[str], tries: int = 160) -> tuple[Layout, int, int]:
    """Try the plain grid order and reorderings; keep the fewest crossings (never worse than the grid)."""
    n = len(names)
    cols = max(1, min(4, math.ceil(math.sqrt(n)))) if n else 1
    grid = Layout(tables, rels, names, cols)
    grid_x = grid.crossings()
    best, best_x = grid, grid_x
    if grid_x == 0 or n < 3:
        return best, best_x, grid_x
    # connectivity order: BFS from the most connected table
    adj = {x: set() for x in names}
    for r in rels:
        adj[r["child"]].add(r["parent"])
        adj[r["parent"]].add(r["child"])
    cands = []
    seen, order = set(), []
    for start in sorted(names, key=lambda x: -len(adj[x])):
        if start in seen:
            continue
        queue = [start]
        seen.add(start)
        while queue:
            cur = queue.pop(0)
            order.append(cur)
            for nb in sorted(adj[cur], key=lambda x: -len(adj[x])):
                if nb not in seen:
                    seen.add(nb)
                    queue.append(nb)
    cands.append(order)
    rng = random.Random(7)
    for _ in range(tries):
        base = list(rng.choice(cands + [names]))
        i, j = rng.randrange(n), rng.randrange(n)
        base[i], base[j] = base[j], base[i]
        cands.append(base)
    for c in cands:
        for k in (cols, max(1, cols - 1), min(n, cols + 1)):
            lay = Layout(tables, rels, c, k)
            x = lay.crossings()
            if x < best_x:
                best, best_x = lay, x
                if x == 0:
                    return best, best_x, grid_x
    return best, best_x, grid_x


# ------------------------------------------------------------------ SVG
def _glyph(kind: str, x: float, y: float, d: int) -> str:
    """Crow's Foot end mark drawn at box edge (x, y); d = +1 line goes right, -1 goes left."""
    s = ""
    stroke = 'stroke="#343a40" stroke-width="1.6" fill="none"'
    bar1 = x + d * 8
    bar2 = x + d * 13
    circ = x + d * 18
    if kind == "one":
        s += f'<line x1="{bar1}" y1="{y - 7}" x2="{bar1}" y2="{y + 7}" {stroke}/>'
        s += f'<line x1="{bar2}" y1="{y - 7}" x2="{bar2}" y2="{y + 7}" {stroke}/>'
    elif kind == "zero_one":
        s += f'<line x1="{bar1}" y1="{y - 7}" x2="{bar1}" y2="{y + 7}" {stroke}/>'
        s += f'<circle cx="{circ}" cy="{y}" r="4.5" fill="#fff" stroke="#343a40" stroke-width="1.6"/>'
    elif kind in ("one_many", "zero_many"):
        s += f'<path d="M {x + d * 14} {y} L {x} {y - 8} M {x + d * 14} {y} L {x} {y} M {x + d * 14} {y} L {x} {y + 8}" {stroke}/>'
        if kind == "one_many":
            s += f'<line x1="{x + d * 17}" y1="{y - 7}" x2="{x + d * 17}" y2="{y + 7}" {stroke}/>'
        else:
            s += f'<circle cx="{x + d * 21}" cy="{y}" r="4.5" fill="#fff" stroke="#343a40" stroke-width="1.6"/>'
    else:  # unknown: no multiplicity is claimed
        s += f'<circle cx="{x + d * 11}" cy="{y}" r="7" fill="#fff" stroke="#868e96" stroke-width="1.2"/>'
        s += f'<text x="{x + d * 11}" y="{y + 4}" font-size="11" text-anchor="middle" fill="#868e96">?</text>'
    return s


def erd_svg(tables: list[dict], rels: list[dict], names: list[str] | None = None, legend=True) -> tuple[str, dict] | None:
    """SVG + info {crossings, grid_crossings, shown, relations}. `names`: tables to show (default: core tables)."""
    if not tables:
        return None
    all_names = [t["name"] for t in tables]
    names = [n for n in (names or core_tables(tables, rels)) if n in all_names]
    if not names:
        return None
    shown_rels = [r for r in rels if r["child"] in names and r["parent"] in names]
    lay, x, gx = best_layout(tables, shown_rels, names)
    parts, lines = [], []
    for n in lay.order:
        t = lay.tables[n]
        bx, by, bh = lay.pos[n]
        tid = escape(t.get("id") or "")
        parts.append(f'<g class="table" data-table="{escape(n)}" data-id="{tid}">'
                     f'<rect x="{bx}" y="{by}" width="{BOX_W}" height="{bh}" rx="5" fill="#fff" stroke="#343a40" stroke-width="1.4"/>'
                     f'<rect x="{bx}" y="{by}" width="{BOX_W}" height="{HEAD_H}" rx="5" fill="#3b5bdb"/>'
                     f'<text x="{bx + 10}" y="{by + 20}" font-size="14" font-weight="700" fill="#fff">{escape(n[:28])}</text>')
        for i, c in enumerate(lay.rows[n]):
            ry = by + HEAD_H + i * ROW_H
            key = "PK" if c.get("pk") else ""
            if c.get("fk"):
                key = (key + ",FK") if key else "FK"
            parts.append(f'<rect class="col" data-col="{escape(n)}.{escape(c["name"])}" x="{bx}" y="{ry}" width="{BOX_W}" '
                         f'height="{ROW_H}" fill="{"#f1f3ff" if c.get("pk") else "#fff"}" stroke="#dee2e6" stroke-width="0.6"/>')
            parts.append(f'<text x="{bx + 8}" y="{ry + 15}" font-size="11" font-weight="700" fill="#c92a2a">{key}</text>')
            parts.append(f'<text x="{bx + 48}" y="{ry + 15}" font-size="12" fill="#212529">{escape(c["name"][:22])}</text>')
            parts.append(f'<text x="{bx + BOX_W - 8}" y="{ry + 15}" font-size="10.5" fill="#868e96" text-anchor="end">'
                         f'{escape(str(c.get("type") or "")[:14])}</text>')
        if lay.hidden[n]:
            ry = by + HEAD_H + len(lay.rows[n]) * ROW_H
            parts.append(f'<text x="{bx + 48}" y="{ry + 15}" font-size="11" fill="#868e96">… 외 {lay.hidden[n]}개 컬럼(상세 스키마 참고)</text>')
        parts.append("</g>")
    pair_count: dict = {}
    for r in shown_rels:
        key = frozenset((r["child"], r["parent"]))
        k = pair_count.get(key, 0)
        pair_count[key] = k + 1
        (x1, ys1, d1), (x2, ys2, d2) = lay.anchors(r)
        pts = lay.path_points(r, k)
        y1, y2 = sum(ys1) / len(ys1), sum(ys2) / len(ys2)
        dash = '' if r["constraint"] else ' stroke-dasharray="6 4"'
        color = "#343a40" if r["constraint"] else "#868e96"
        (ax, ay), (bx1, by1), (bx2, by2), (bx, by) = pts
        d = (f"M {x1} {y1} L {ax} {ay} C {bx1} {by1}, {bx2} {by2}, {bx} {by} L {x2} {y2}")
        g = [f'<g class="rel" data-child="{escape(r["child"])}.{escape(",".join(r["child_columns"]))}" '
             f'data-parent="{escape(r["parent"])}.{escape(",".join(r["parent_columns"]))}" '
             f'data-child-end="{r["child_end"]}" data-parent-end="{r["parent_end"]}" data-kind="{r["kind"]}" '
             f'data-x1="{x1}" data-y1="{y1}" data-x2="{x2}" data-y2="{y2}">',
             f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.5"{dash}/>']
        for ys, xx, dd in ((ys1, x1, d1), (ys2, x2, d2)):
            if len(ys) > 1:  # composite key: a bracket touching every key row
                g.append(f'<line x1="{xx + dd * 4}" y1="{min(ys)}" x2="{xx + dd * 4}" y2="{max(ys)}" stroke="{color}" stroke-width="1.5"/>')
                for yy in ys:
                    g.append(f'<line x1="{xx}" y1="{yy}" x2="{xx + dd * 4}" y2="{yy}" stroke="{color}" stroke-width="1.5"/>')
        g.append(_glyph(r["child_end"], x1, y1, d1))
        g.append(_glyph(r["parent_end"], x2, y2, d2))
        g.append("</g>")
        lines.append("".join(g))
    width, height = lay.width, lay.height
    if legend:
        lg, lh = legend_svg(x0=MARGIN, y0=height)
        parts.append(lg)
        height += lh
        width = max(width, 760)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
           f'font-family="{FONT}" class="erd"><rect width="100%" height="100%" fill="#fbfbfd"/>'
           + "".join(lines) + "".join(parts) + "</svg>")
    return svg, {"crossings": x, "grid_crossings": gx, "shown": lay.order, "relations": len(shown_rels)}


def legend_svg(x0=40, y0=0) -> tuple[str, int]:
    items = [("one", "NOT NULL FK가 가리키는 부모 쪽"), ("zero_one", "NULL 허용 FK의 부모 쪽, UNIQUE FK(1:1)의 자식 쪽"),
             ("one_many", "제약조건만으로는 판별할 수 없어 그리지 않음"), ("zero_many", "일반 FK의 자식 쪽"),
             ("unknown", "FK 제약 없는 참조(점선)")]
    s = [f'<g class="legend"><text x="{x0}" y="{y0 + 18}" font-size="13" font-weight="700" fill="#212529">범례 (선 양 끝 기호)</text>']
    for i, (k, label) in enumerate(items):
        y = y0 + 40 + i * 24
        s.append(f'<line x1="{x0}" y1="{y}" x2="{x0 + 50}" y2="{y}" stroke="#343a40" stroke-width="1.5"'
                 f'{" stroke-dasharray=\"6 4\"" if k == "unknown" else ""}/>')
        s.append(_glyph(k, x0 + 50, y, -1))
        s.append(f'<text x="{x0 + 64}" y="{y + 4}" font-size="12" fill="#212529">{escape(CARD_KO[k])} — {escape(label)}</text>')
    s.append("</g>")
    return "".join(s), 40 + len(items) * 24 + 10


# ------------------------------------------------------------------ DDL
def ddl(t: dict) -> str:
    """CREATE TABLE rebuilt from the final model of the table (after migrations)."""
    lines = []
    pk = [c["name"] for c in t["columns"] if c.get("pk")]
    for c in t["columns"]:
        s = f'  {c["name"]} {c.get("type") or "?"}'
        if c.get("pk") and len(pk) == 1:
            s += " PRIMARY KEY"
        elif c.get("nullable") is False:
            s += " NOT NULL"
        if c.get("unique") and not c.get("pk"):
            s += " UNIQUE"
        if c.get("default") not in (None, ""):
            s += f" DEFAULT {c['default']}"
        for ck in c.get("checks") or []:
            s += f" {ck}"
        lines.append(s)
    if len(pk) > 1:
        lines.append(f"  PRIMARY KEY ({', '.join(pk)})")
    for u in t.get("constraints", []):
        if u["kind"] == "unique" and len(u["columns"]) > 1:
            lines.append(f"  UNIQUE ({', '.join(u['columns'])})")
        elif u["kind"] == "check":
            lines.append("  " + u["expr"])
    for fk in t.get("foreign_keys", []):
        if fk.get("inferred"):
            continue
        s = f"  FOREIGN KEY ({', '.join(fk['columns'])}) REFERENCES {fk['ref_table']} ({', '.join(fk.get('ref_columns') or ['id'])})"
        if fk.get("on_delete"):
            s += f" ON DELETE {fk['on_delete']}"
        lines.append(s)
    out = f"CREATE TABLE {t['name']} (\n" + ",\n".join(lines) + "\n);"
    for ix in t.get("indexes", []):
        out += (f"\nCREATE {'UNIQUE ' if ix.get('unique') else ''}INDEX {ix.get('name') or 'idx_' + t['name'] + '_' + '_'.join(ix['columns'])}"
                f" ON {t['name']} ({', '.join(ix['columns'])});")
    return out
