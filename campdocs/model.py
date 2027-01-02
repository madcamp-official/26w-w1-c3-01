"""The common project model (one JSON per generation): every item has a stable ID, an evidence kind and, where
possible, a file:line. Documents, README, PDF and the explore screen are rendered from this model only."""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import erd
from .detect import _read, iter_files
from .extract_schema import file_role

EVIDENCE = {"code": "코드 확인", "run": "실행 확인", "user": "사용자 입력", "chat": "대화 기록", "estimated": "추정",
            "unknown": "확인 불가"}
EDITED_KO = "사용자 수정"
LIST_KEYS = ["requirements", "rules", "features", "nfrs", "screens", "flows", "apis", "tables", "relations",
             "components", "connections", "history", "conversations", "media"]


def ev(kind: str, refs=(), note: str = "", edited: bool = False) -> dict:
    out = []
    for r in refs or ():
        if not r:
            continue
        if isinstance(r, dict):
            out.append(r)
            continue
        file, _, line = str(r).rpartition(":")
        if not file or not line.isdigit():
            file, line = str(r), ""
        out.append({"file": file, "line": int(line) if line else None})
    return {"kind": kind if kind in EVIDENCE else "unknown", "refs": out[:6], "note": note, "edited": edited}


class Ids:
    """Natural key -> ID, persisted so that add-requests keep every existing ID."""

    def __init__(self, path: Path | None = None):
        self.path = path
        self.data = {"counters": {}, "map": {}}
        if path and path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                pass

    def get(self, prefix: str, key: str, width=2) -> str:
        k = f"{prefix}:{key}"
        if k not in self.data["map"]:
            n = self.data["counters"].get(prefix, 0) + 1
            self.data["counters"][prefix] = n
            self.data["map"][k] = f"{prefix}-{n:0{width}d}"
        return self.data["map"][k]

    def save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")


# ------------------------------------------------------------------ code reference graph (screen -> calls)
IDENT_DEF = re.compile(r"\b(?:class|object|interface|struct|enum|func|fun|function|def|const|let|var|val|typealias)\s+([A-Za-z_]\w{2,})")


def reference_index(repo: Path) -> dict:
    """Which file defines which identifier, and the text of each code file (for 'who uses whom')."""
    defs: dict[str, set[str]] = {}
    texts: dict[str, str] = {}
    for f in iter_files(repo, (".kt", ".java", ".swift", ".dart", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".vue", ".py"),
                        max_files=5000):
        rel = str(f.relative_to(repo))
        if file_role(rel):
            continue
        try:
            if f.stat().st_size > 300_000:
                continue
        except OSError:
            continue
        t = _read(f)
        texts[rel] = t
        for m in IDENT_DEF.finditer(t):
            name = m.group(1)
            kw = m.group(0).split()[0]
            # types and objects always; functions only when the name is specific; local variables never
            if name[0].isupper() or (kw in ("fun", "def", "function", "func") and len(name) >= 6):
                defs.setdefault(name, set()).add(rel)
        stem = f.stem
        if stem[:1].isupper() and stem not in ("Index", "App", "Main"):
            defs.setdefault(stem, set()).add(rel)
    return {"defs": defs, "texts": texts}


UI_FILE = re.compile(r"@Composable|extends\s+(?:Stateless|Stateful)Widget|:\s*View\s*\{|return\s*\(?\s*<[A-Za-z]|<template>")


def reached_files(index: dict, start_files: list[str], extra_text: str = "", depth: int = 2,
                  blocked: set | None = None) -> dict[str, int]:
    """Files reachable from the start files through identifiers they use (BFS, depth-limited). The second hop
    only leaves logic files (view models, stores, repositories), never other UI files or navigation hosts."""
    defs, texts = index["defs"], index["texts"]
    blocked = blocked or set()
    seen = {f: 0 for f in start_files if f in texts}
    frontier = list(seen)
    extra = extra_text
    for d in range(1, depth + 1):
        nxt = []
        blobs = [texts.get(f, "") for f in frontier if d == 1 or not UI_FILE.search(texts.get(f, ""))]
        blobs += [extra] if extra else []
        extra = ""
        words = set()
        for b in blobs:
            words.update(re.findall(r"\b[A-Za-z_]\w{2,}\b", b))
        for w in words:
            for f in defs.get(w, ()):
                if f not in seen and f not in blocked and len(defs.get(w, ())) <= 2:
                    seen[f] = d
                    nxt.append(f)
        frontier = nxt
        if not frontier:
            break
    return seen


def rpc_tables(repo: Path, table_names: list[str]) -> dict[str, list[str]]:
    """SQL function name -> tables its body touches (from/join/into/update), from the repository's SQL."""
    out: dict[str, list[str]] = {}
    names = {t.lower(): t for t in table_names}
    for f in iter_files(repo, (".sql",), max_files=2000):
        if file_role(str(f.relative_to(repo))):
            continue
        text = _read(f)
        for m in re.finditer(r"create\s+(?:or\s+replace\s+)?function\s+(?:[\w\"]+\.)?\"?(\w+)\"?\s*\(", text, re.I):
            body_m = re.search(r"\$(\w*)\$(.*?)\$\1\$", text[m.end(): m.end() + 60000], re.S)
            if not body_m:
                continue
            body = body_m.group(2)
            hit = []
            for tm in re.finditer(r"\b(?:from|join|into|update)\s+(?:only\s+)?(?:[\w\"]+\.)?\"?(\w+)\"?", body, re.I):
                t = names.get(tm.group(1).lower())
                if t and t not in hit:
                    hit.append(t)
            if hit:
                out.setdefault(m.group(1).lower(), [])
                out[m.group(1).lower()] = list(dict.fromkeys(out[m.group(1).lower()] + hit))
    return out


# ------------------------------------------------------------------ builders
def build_tables(schema: dict, ids: Ids) -> tuple[list[dict], list[dict]]:
    tables = []
    for t in schema.get("tables", []):
        tid = ids.get("T", t["name"].lower())
        cols = []
        for f in t["fields"]:
            cols.append({"id": ids.get(f"{tid}.C", f["name"].lower()).replace(f"{tid}.C-", f"{tid}.C"),
                         "name": f["name"], "type": f.get("type"), "pk": bool(f.get("pk")), "fk": f.get("fk"),
                         "nullable": f.get("nullable"), "unique": bool(f.get("unique")), "default": f.get("default"),
                         "checks": f.get("checks") or [], "note": f.get("note") or "",
                         "evidence": ev("estimated" if f.get("estimated") else "code", [f.get("source")],
                                        f.get("note") or "")})
        fks = []
        for i, fk in enumerate(t.get("fks", [])):
            fks.append({"id": ids.get("FK", f"{t['name'].lower()}:{','.join(fk['columns'])}", 3),
                        "columns": fk["columns"], "ref_table": fk.get("ref_table_resolved") or fk["ref_table"],
                        "ref_columns": fk.get("ref_columns") or ["id"], "on_delete": fk.get("on_delete") or "",
                        "resolved": bool(fk.get("ref_table_resolved")), "source": fk.get("source"),
                        "evidence": ev("code", [fk.get("source")])})
        for fk in t.get("inferred_refs", []):
            fks.append({"id": ids.get("FK", f"{t['name'].lower()}:{','.join(fk['columns'])}", 3),
                        "columns": fk["columns"], "ref_table": fk["ref_table"], "ref_columns": ["id"], "on_delete": "",
                        "resolved": True, "inferred": True, "source": fk.get("source"),
                        "evidence": ev("estimated", [fk.get("source")], "FK 제약 없이 컬럼 이름으로만 보이는 참조")})
        tables.append({"id": tid, "name": t["name"], "kind": t.get("kind", "table"), "orm": t.get("orm"),
                       "model_class": t.get("model"), "columns": cols, "foreign_keys": fks,
                       "indexes": t.get("indexes", []), "constraints": t.get("constraints", []),
                       "sources": t.get("sources", []), "original_sql": t.get("sql", ""), "note": t.get("note", ""),
                       "partial": bool(t.get("partial")), "api_ids": [], "feature_ids": [], "screen_ids": [],
                       "evidence": ev("estimated" if t.get("estimated") else "code", t.get("sources", [])[:3],
                                      t.get("note", ""))})
    # column ids of FK targets
    by = {t["name"].lower(): t for t in tables}
    for t in tables:
        for c in t["columns"]:
            if c.get("fk"):
                tgt, _, col = c["fk"].partition(".")
                pt = by.get(tgt.lower()) or next((x for x in tables if x["name"].lower().rstrip("s") == tgt.lower().rstrip("s")), None)
                if pt:
                    c["fk_table_id"] = pt["id"]
                    pc = next((x for x in pt["columns"] if x["name"] == (col or "id")), None)
                    if pc:
                        c["fk_column_id"] = pc["id"]
    rels = erd.relations(tables)
    for r in rels:
        r["id"] = ids.get("R", f"{r['child']}:{','.join(r['child_columns'])}->{r['parent']}")
        r["evidence"] = ev("code" if r["constraint"] else "estimated", [r.get("source")],
                           "" if r["constraint"] else "제약조건이 없어 다중도 확인 불가")
    return tables, rels


def _api_key(a: dict) -> str:
    return f"{a['kind']}|{a.get('method') or a.get('operation')}|{a.get('target') or a.get('path')}"


def build_apis(routes: list[dict], calls: dict, network: list[dict], ids: Ids) -> list[dict]:
    apis = []
    for r in routes:
        apis.append({"kind": "rest_route", "service": r.get("framework"), "owner": "self", "method": r["method"],
                     "target": r["path"], "operation": r["method"], "request": {
                         "path_params": r.get("path_params", []), "query": r.get("query", []), "body": r.get("body", [])},
                     "response": r.get("response") or "", "auth": "", "handler": r.get("handler", ""),
                     "notes": r.get("notes", []), "source": r.get("source"),
                     "evidence": ev("estimated" if r.get("estimated") else "code", [r.get("source")])})
    for c in calls.get("calls", []):
        apis.append({"kind": c["kind"], "service": c["service"], "owner": c["owner"], "method": c["operation"],
                     "target": c["target"], "operation": c["operation"], "request": c.get("request") or "",
                     "response": c.get("response") or "", "auth": c.get("auth") or "", "handler": "",
                     "notes": c.get("notes", []), "source": c.get("source"),
                     "evidence": ev("estimated" if c.get("estimated") else "code", [c.get("source")])})
    for a in apis:
        a["id"] = ids.get("A", _api_key(a) + "|" + str(a.get("source")))
        a["observed"] = []
    # observed requests: attach to a static item when method+path match, else a run-only item
    own = [(a, re.compile("^" + re.sub(r"(:\w+|\\\{[^}]+\\\}|<[^>]+>)", "[^/]+", re.escape(a["target"].split("?")[0])) + "/?$"))
           for a in apis if a["kind"] in ("rest_route", "edge_route", "http") and a["target"].startswith("/")]
    for n in network or []:
        from urllib.parse import urlparse
        p = urlparse(n["url"])
        path = p.path or "/"
        hit = None
        for a, pat in own:
            if (a["method"] or "").upper() in (n["method"], "확인 불가") and (pat.match(path) or a["target"].split("?")[0] == path):
                hit = a
                break
        rec = {k: n.get(k) for k in ("method", "url", "status", "content_type", "request_shape", "response_shape",
                                       "auth_header", "cookie", "page", "same_origin")}
        if hit:
            hit["observed"].append(rec)
            hit["evidence"] = ev("run", [r for r in ([hit.get("source")] if hit.get("source") else [])],
                                 "실행 중 요청을 관찰했고 코드 위치도 확인함")
        else:
            svc = "자체 서버" if n.get("same_origin") else (p.hostname or "외부")
            a = {"kind": "observed_http", "service": svc, "owner": "self" if n.get("same_origin") else "external",
                 "method": n["method"], "target": path if n.get("same_origin") else f"{p.scheme}://{p.hostname}{path}",
                 "operation": n["method"], "request": n.get("request_shape") or "", "response": n.get("response_shape") or "",
                 "auth": "Authorization 헤더(값 제거)" if n.get("auth_header") else ("쿠키(값 제거)" if n.get("cookie") else ""),
                 "handler": "", "notes": ["실행 중 관찰한 요청(코드에서 호출 위치를 찾지 못함)"], "source": None,
                 "observed": [rec], "evidence": ev("run", [], "실행 중 관찰")}
            a["id"] = ids.get("A", _api_key(a))
            if not any(x["id"] == a["id"] for x in apis):
                apis.append(a)
            else:
                next(x for x in apis if x["id"] == a["id"])["observed"].append(rec)
    for a in apis:
        for ob in a["observed"]:
            if ob.get("auth_header") and not a["auth"]:
                a["auth"] = "Authorization 헤더(실행 중 관찰, 값 제거)"
        a.setdefault("screen_ids", [])
        a.setdefault("table_ids", [])
        a.setdefault("feature_ids", [])
    return apis


def build_screens(graph: dict, captures: list[dict], ids: Ids) -> tuple[list[dict], list[dict]]:
    screens = []
    key_to_id = {}
    for s in graph.get("screens", []):
        sid = ids.get("S", s["key"])
        key_to_id[s["key"]] = sid
        screens.append({"id": sid, "key": s["key"], "name": s.get("name") or s["key"], "route": s.get("route"),
                        "kind": s.get("kind"), "file": s.get("file"), "component": s.get("component"),
                        "source": s.get("source"), "ui": s.get("ui", []), "images": [], "actions": [],
                        "feature_ids": [], "api_ids": [], "table_ids": [], "depth": None, "parent": None,
                        "description": "", "user_actions": [], "name_edited": False,
                        "evidence": ev("code", [s.get("source"), s.get("source_component")])})
    flows = []

    def add_flow(a, b, action, observed, source=None, note=""):
        fid = ids.get("FL", f"{a}->{b}|{action}")
        for f in flows:
            if f["from"] == a and f["to"] == b:
                if observed and not f["observed"]:
                    f["observed"] = True
                    f["evidence"] = ev("run", [r["file"] + (f":{r['line']}" if r.get("line") else "")
                                               for r in f["evidence"]["refs"]], "실행 중 이동을 관찰(코드 근거도 있음)")
                return f
        f = {"id": fid, "from": a, "to": b, "action": action, "observed": observed, "global": a is None,
             "evidence": ev("run" if observed else "code", [source] if source else [], note)}
        flows.append(f)
        return f
    for e in graph.get("edges", []):
        if e["from"] in key_to_id and e["to"] in key_to_id:
            add_flow(key_to_id[e["from"]], key_to_id[e["to"]], e["action"], False, e.get("source"))
    root_id = key_to_id.get(graph.get("root"))
    for gl in graph.get("global", []):
        if gl["to"] in key_to_id and root_id:
            add_flow(root_id, key_to_id[gl["to"]], gl["action"], False, gl.get("source"), "전역 메뉴(탭·내비게이션)")
    # captured pages: match their path to a code route, or add the observed page as its own screen
    patterns = []
    for s in screens:
        if s.get("route"):
            pat = re.sub(r"(:\w+\??|\\\{[^}]+\\\}|\\\*)", "[^/]+", re.escape(s["route"].rstrip("/") or "/"))
            patterns.append((s, re.compile("^" + pat + "/?$")))
    cap_to_sid = {}
    for c in captures:
        path = (c.get("path") or "/").split("?")[0]
        path = path.lstrip("#") if path.startswith("#/") else path
        target = next((s for s, p in patterns if p.match(path.rstrip("/") or "/")), None)
        if target is None:
            sid = ids.get("S", "observed:" + path)
            target = next((s for s in screens if s["id"] == sid), None)
            if target is None:
                target = {"id": sid, "key": "observed:" + path, "name": c.get("title") or path, "route": path,
                          "kind": "실행 중 관찰", "file": None, "component": None, "source": None, "ui": [],
                          "images": [], "actions": [], "feature_ids": [], "api_ids": [], "table_ids": [], "depth": None,
                          "parent": None, "description": "", "user_actions": [], "name_edited": False,
                          "evidence": ev("run", [], "코드에서 화면 정의를 찾지 못했지만 실행 중 관찰함")}
                screens.append(target)
        cap_to_sid[c["id"]] = target["id"]
        target.setdefault("capture_ids", []).append(c["id"])
        if target["evidence"]["kind"] == "code":
            target["evidence"] = ev("run", [r["file"] + (f":{r['line']}" if r.get("line") else "")
                                            for r in target["evidence"]["refs"]], "실행 화면을 캡처했고 코드 위치도 확인함")
        target["captured_text"] = c.get("text", "")[:400]
        target["captured_title"] = c.get("title", "")
    for c in captures:
        parent = c.get("parent")
        if parent and parent in cap_to_sid and c["id"] in cap_to_sid:
            via = c.get("via") or ""
            action = via[6:] if via.startswith("click:") else ("링크" if via == "link" else via)
            add_flow(cap_to_sid[parent], cap_to_sid[c["id"]], action or "이동", True)
    if root_id is None and screens:
        root_id = screens[0]["id"]
    _depths(screens, flows, root_id)
    for s in screens:
        s["actions"] = [{"flow_id": f["id"], "label": f["action"], "to": f["to"], "observed": f["observed"]}
                        for f in flows if f["from"] == s["id"]]
    return screens, flows


def _depths(screens, flows, root_id):
    """Depth 0 = home/start, Depth 1 = global menus and screens reached from home, deeper as the real graph goes.
    A route nested under another route's path is placed under it."""
    by = {s["id"]: s for s in screens}
    if root_id not in by:
        return
    by[root_id]["depth"], by[root_id]["parent"] = 0, None
    out = {}
    for f in flows:
        if f["from"] in by and f["to"] in by:
            out.setdefault(f["from"], []).append(f)
    # BFS with global menus first
    queue = [root_id]
    for f in sorted(out.get(root_id, []), key=lambda f: not f["global"]):
        t = by[f["to"]]
        if t["depth"] is None:
            t["depth"], t["parent"] = 1, root_id
            queue.append(t["id"])
    i = 1
    while i < len(queue):
        cur = queue[i]
        i += 1
        for f in out.get(cur, []):
            t = by[f["to"]]
            if t["depth"] is None:
                t["depth"], t["parent"] = by[cur]["depth"] + 1, cur
                queue.append(t["id"])
    # path nesting beats link order when both exist (/menu/sub is under /menu)
    routes = {s["route"].rstrip("/"): s for s in screens if s.get("route") and s["route"].startswith("/")}
    for s in screens:
        r = (s.get("route") or "").rstrip("/")
        if not r.startswith("/") or s["id"] == root_id:
            continue
        parts = r.split("/")
        for k in range(len(parts) - 1, 1, -1):
            pr = "/".join(parts[:k])
            p = routes.get(pr)
            if p and p["id"] != s["id"] and p.get("depth") is not None:
                s["parent"], s["depth"] = p["id"], p["depth"] + 1
                break
    # unreachable screens hang under home, marked
    for s in screens:
        if s["depth"] is None and s["id"] != root_id:
            s["depth"], s["parent"], s["unreached"] = 1, root_id, True
    # depths below re-parented screens
    changed = True
    while changed:
        changed = False
        for s in screens:
            p = by.get(s.get("parent"))
            if p and p.get("depth") is not None and s["depth"] != p["depth"] + 1:
                s["depth"] = p["depth"] + 1
                changed = True


def link_screens_apis(screens, apis, graph_screens: list[dict], repo: Path | None, index: dict | None):
    """screen -> API calls made in files the screen's code reaches (identifier references, depth 2)."""
    if not index:
        return
    by_file: dict[str, list[dict]] = {}
    for a in apis:
        if a.get("source"):
            by_file.setdefault(a["source"].rsplit(":", 1)[0], []).append(a)
    gs = {g["key"]: g for g in graph_screens}
    for s in screens:
        starts = [x for x in {s.get("file"), (s.get("source") or "").rsplit(":", 1)[0]} if x]
        g = gs.get(s["key"], {})
        extra = ""
        if g.get("kind") == "Compose Navigation" and g.get("source"):
            # the destination block in the NavHost also calls repositories directly
            f, _, line = g["source"].rpartition(":")
            text = index["texts"].get(f, "")
            lines = text.splitlines()
            try:
                ln = int(line)
            except ValueError:
                ln = 0
            from .extract_schema import _match_brace
            pos = sum(len(x) + 1 for x in lines[:max(0, ln - 1)])
            b = text.find("{", pos)
            e = _match_brace(text, b) if b >= 0 else -1
            extra = text[b:e] if e > 0 else ""
            starts = [x for x in starts if x != f]
        hosts = {(x.get("source") or "").rsplit(":", 1)[0] for x in graph_screens} - set(starts)
        reached = reached_files(index, starts, extra, blocked=hosts)
        for f in reached:
            for a in by_file.get(f, []):
                if a["id"] not in s["api_ids"]:
                    s["api_ids"].append(a["id"])
        for a in apis:
            for ob in a.get("observed", []):
                if ob.get("page") and s.get("route") and (ob["page"].rstrip("/") or "/") == (s["route"].rstrip("/") or "/"):
                    if a["id"] not in s["api_ids"]:
                        s["api_ids"].append(a["id"])
    for a in apis:
        a["screen_ids"] = [s["id"] for s in screens if a["id"] in s["api_ids"]]


def _route_handler_text(text: str, source: str) -> str:
    """Body of an inline route handler (`app.get('/x', (req, res) => {...})`) or the whole file otherwise."""
    from .extract_schema import _match_brace
    try:
        line = int(source.rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return text
    lines = text.splitlines(keepends=True)
    if not 0 < line <= len(lines):
        return text
    pos = sum(len(x) for x in lines[:line - 1])
    b = text.find("(", pos, pos + len(lines[line - 1]))
    if b < 0:
        return text
    e = _match_brace(text, b, "(", ")")
    span = text[b:e + 1] if e > 0 else ""
    if span and re.search(r"=>|\bfunction\b|\blambda\b", span):
        return span
    return text


def link_apis_tables(apis, tables, repo: Path | None, index: dict | None):
    by = {t["name"].lower(): t for t in tables}
    rpc = rpc_tables(repo, [t["name"] for t in tables]) if repo else {}
    for a in apis:
        hit = []
        if a["kind"] == "supabase_table" and a["target"].lower() in by:
            hit = [by[a["target"].lower()]]
        elif a["kind"] == "supabase_rpc":
            hit = [by[t.lower()] for t in rpc.get(a["target"].split(".")[-1].lower(), []) if t.lower() in by]
        elif a["kind"] in ("firebase_firestore",) and a["target"].lower() in by:
            hit = [by[a["target"].lower()]]
        elif a["kind"] in ("rest_route", "edge_route", "edge_function") and index and a.get("source"):
            text = index["texts"].get(a["source"].rsplit(":", 1)[0], "")
            if a["kind"] == "edge_function":
                text = "\n".join(t for f, t in index["texts"].items() if f.startswith(a["source"].rsplit("/", 1)[0] + "/"))
            if a["kind"] == "rest_route":
                text = _route_handler_text(text, a["source"])
            for t in tables:
                names = [t["name"]] + ([t["model_class"]] if t.get("model_class") else [])
                if any(re.search(r"['\"`]" + re.escape(n) + r"['\"`]|\b" + re.escape(n) + r"\.", text) for n in names) or \
                        re.search(r"(?i)\b(?:from|join|into|update|delete\s+from)\s+[\"'`\[]?" + re.escape(t["name"]) + r"\b",
                                  text):
                    hit.append(t)
        a["table_ids"] = [t["id"] for t in hit]
        for t in hit:
            if a["id"] not in t["api_ids"]:
                t["api_ids"].append(a["id"])


def build_components(analysis: dict, apis: list[dict], tables: list[dict], ids: Ids) -> tuple[list[dict], list[dict]]:
    comps, conns = [], []
    role_ko = {"frontend": "화면(프런트엔드)", "backend": "서버(백엔드)", "app": "앱(모바일)", "lib": "라이브러리", "tool": "도구"}
    subs = [sp for sp in analysis.get("subprojects", []) if sp["role"] in ("frontend", "backend", "app")] or \
        analysis.get("subprojects", [])[:1]
    stacks = [sp.get("stack") for sp in subs]
    subs = [sp for sp in subs if not (sp["rel"] == "." and stacks.count(sp.get("stack")) > 1)]
    for sp in subs:
        cid = ids.get("CMP", f"sub:{sp['rel']}")
        pkg = "package.json" if isinstance(sp.get("pkg"), dict) else None
        ref = (f"{sp['rel']}/{pkg}" if sp["rel"] != "." else pkg) if pkg else sp["rel"]
        comps.append({"id": cid, "name": ("저장소 루트" if sp["rel"] == "." else sp["rel"]) + f" ({role_ko.get(sp['role'], sp['role'])})",
                      "kind": sp["role"], "path": sp["rel"], "techs": [t["name"] for t in sp["techs"]],
                      "api_ids": [], "table_ids": [], "description": "", "evidence": ev("code", [ref])})
    services: dict[str, dict] = {}
    for a in apis:
        if a["kind"] in ("rest_route",):
            continue
        svc = a["service"] or ""
        if a["kind"].startswith("supabase") or a["kind"].startswith("edge") or "Supabase" in svc:
            svc = "Supabase"
        elif a["kind"].startswith("firebase"):
            svc = "Firebase"
        elif a["kind"] in ("http", "observed_http") and a["owner"] == "self":
            continue
        elif a["kind"] == "graphql":
            svc = "GraphQL API"
        if not svc:
            continue
        c = services.setdefault(svc, {"id": ids.get("CMP", f"ext:{svc}"), "name": svc, "kind": "external", "path": "",
                                      "techs": [svc], "api_ids": [], "table_ids": [], "description": "",
                                      "evidence": ev("code", [])})
        c["api_ids"].append(a["id"])
        if a.get("source") and len(c["evidence"]["refs"]) < 4:
            c["evidence"]["refs"].append(ev("code", [a["source"]])["refs"][0])
    comps += list(services.values())
    if tables:
        orms = sorted({t["orm"] for t in tables if t.get("orm")})
        db = {"id": ids.get("CMP", "db"), "name": "데이터베이스" + (" (Supabase PostgreSQL)" if "Supabase" in services else ""),
              "kind": "db", "path": "", "techs": orms, "api_ids": [], "table_ids": [t["id"] for t in tables],
              "description": "", "evidence": ev("code", [t["sources"][0] for t in tables[:3] if t["sources"]])}
        comps.append(db)
    # connections: each client component -> services/backends it calls; backends/Supabase -> DB
    clients = [c for c in comps if c["kind"] in ("frontend", "app")] or [c for c in comps if c["kind"] not in ("external", "db")][:1]
    backs = [c for c in comps if c["kind"] == "backend"]
    dbc = next((c for c in comps if c["kind"] == "db"), None)

    def conn(a, b, label, refs, kind="code"):
        key = f"{a}->{b}"
        if any(x["key"] == key for x in conns):
            return
        conns.append({"id": ids.get("CN", key), "key": key, "from": a, "to": b, "label": label, "evidence": ev(kind, refs)})
    for a in apis:
        src_file = (a.get("source") or "").rsplit(":", 1)[0]
        owner_comp = next((c for c in comps if c["kind"] in ("frontend", "app", "backend") and
                           (c["path"] in (".", "") or src_file.startswith(c["path"] + "/"))), None)
        if a["kind"] == "rest_route":
            tgt = owner_comp if owner_comp and owner_comp["kind"] == "backend" else (backs[0] if backs else owner_comp)
            if tgt:
                tgt["api_ids"].append(a["id"])
            continue
        svc = next((c for c in comps if c["kind"] == "external" and a["id"] in c["api_ids"]), None)
        client = owner_comp or (clients[0] if clients else None)
        if svc and client:
            conn(client["id"], svc["id"], a["service"] or svc["name"], [a.get("source")])
        elif a["kind"] in ("http", "observed_http") and a["owner"] == "self" and client and backs:
            conn(client["id"], backs[0]["id"], "HTTP 요청", [a.get("source")], "run" if a["kind"] == "observed_http" else "code")
    if dbc:
        for b in backs:
            conn(b["id"], dbc["id"], "DB 접근", [t["sources"][0] for t in tables[:2] if t["sources"]], "estimated")
        sup = next((c for c in comps if c["name"] == "Supabase"), None)
        if sup:
            conn(sup["id"], dbc["id"], "Supabase가 관리하는 DB", [t["sources"][0] for t in tables[:2] if t["sources"]])
    return comps, conns


def fallback_features(screens, apis, tables, ids: Ids) -> list[dict]:
    """Without AI: one feature per screen that reaches code (names from the code), else per API group."""
    feats = []
    for s in screens:
        if not s["api_ids"] and not s["actions"]:
            continue
        fid = ids.get("F", "screen:" + s["key"])
        feats.append({"id": fid, "name": f"{s['name']} 화면 기능", "description": "", "priority": "", "steps": [],
                      "exceptions": [], "requirement_ids": [], "rule_ids": [], "screen_ids": [s["id"]],
                      "api_ids": list(s["api_ids"]), "table_ids": sorted({t for a in apis if a["id"] in s["api_ids"] for t in a["table_ids"]}),
                      "code_refs": [s["source"]] if s.get("source") else [],
                      "evidence": ev("estimated", [s.get("source")], "AI 없이 화면 단위로 묶은 기능(이름·설명은 코드에서 확인된 만큼)")})
    if not feats:
        groups: dict[str, list] = {}
        for a in apis:
            segs = [x for x in re.split(r"[/.]", a["target"] or "") if x and x not in ("api", "v1", "v2", "functions")
                    and not x.startswith((":", "{", "<", "$"))]
            groups.setdefault(segs[0] if segs else a["kind"], []).append(a)
        for g, items in list(groups.items())[:20]:
            fid = ids.get("F", "api:" + g)
            feats.append({"id": fid, "name": f"{g} 관련 기능", "description": "", "priority": "", "steps": [],
                          "exceptions": [], "requirement_ids": [], "rule_ids": [], "screen_ids": [],
                          "api_ids": [a["id"] for a in items], "table_ids": sorted({t for a in items for t in a["table_ids"]}),
                          "code_refs": [a["source"] for a in items[:3] if a.get("source")],
                          "evidence": ev("estimated", [a.get("source") for a in items[:3]], "AI 없이 API 경로로 묶은 기능")})
    return feats


def rule_candidates(tables: list[dict]) -> list[dict]:
    out = []
    for t in tables:
        for c in t["columns"]:
            for ck in c.get("checks") or []:
                out.append({"text": f"{t['name']}.{c['name']}: {ck}", "ref": c["evidence"]["refs"][0] if c["evidence"]["refs"] else None})
        for k in t.get("constraints", []):
            if k["kind"] in ("check", "unique"):
                out.append({"text": f"{t['name']}: {k['expr'][:200]}", "ref": ev("code", [k.get("source")])["refs"][0] if k.get("source") else None})
    return out[:80]


NFR_HINT = re.compile(r"(timeout|Timeout|TIMEOUT|limit|Limit|LIMIT|max[A-Z_]|MAX_|rate|retry|Retry|cache|Cache|"
                      r"encrypt|bcrypt|hash|jwt|JWT|Bearer|https://|cors|CORS|policy|POLICY|row level security|"
                      r"idempot|Idempotency|minSdk|targetSdk|compileSdk|throttle|debounce|lock_timeout|statement_timeout)")


def nfr_candidates(index: dict | None, limit=60) -> list[dict]:
    """Code lines that may state a non-functional condition (the AI decides which really are)."""
    out = []
    if not index:
        return out
    for f, text in index["texts"].items():
        for i, line in enumerate(text.splitlines(), 1):
            if NFR_HINT.search(line) and len(line.strip()) < 180:
                out.append({"ref": f"{f}:{i}", "code": line.strip()[:160]})
                if len(out) >= limit:
                    return out
    return out


def validate(model: dict) -> list[str]:
    """Drop links to IDs that do not exist; return what was dropped (for the log)."""
    all_ids = set()
    for k in LIST_KEYS:
        for it in model.get(k, []):
            if isinstance(it, dict) and it.get("id"):
                all_ids.add(it["id"])
    for t in model.get("tables", []):
        for c in t["columns"]:
            all_ids.add(c["id"])
    dropped = []
    for k in LIST_KEYS:
        for it in model.get(k, []):
            if not isinstance(it, dict):
                continue
            for field, val in list(it.items()):
                if field.endswith("_ids") and isinstance(val, list):
                    keep = [v for v in val if v in all_ids]
                    if len(keep) != len(val):
                        dropped.append(f"{it.get('id')}.{field}: {sorted(set(val) - set(keep))}")
                    it[field] = list(dict.fromkeys(keep))
            for field in ("from", "to", "parent", "linked_screen"):
                v = it.get(field)
                if isinstance(v, str) and (v.startswith(("S-", "CMP-")) and v not in all_ids):
                    dropped.append(f"{it.get('id')}.{field}: {v}")
                    it[field] = None
            if "evidence" not in it or it["evidence"].get("kind") not in EVIDENCE:
                it["evidence"] = ev("unknown", [], "근거를 확인하지 못함")
    return dropped


def github_url(model: dict, ref: dict) -> str:
    p = model["project"]
    if not ref or not ref.get("file") or not p.get("commit"):
        return ""
    return f"{p['html_url']}/blob/{p['commit']}/{ref['file']}" + (f"#L{ref['line']}" if ref.get("line") else "")


def find(model: dict, item_id: str) -> dict | None:
    for k in LIST_KEYS:
        for it in model.get(k, []):
            if isinstance(it, dict) and it.get("id") == item_id:
                return it
    return None
