"""Screens, navigation and UI elements from source code (web, Flutter, native Android and iOS).

Output: {'platform', 'root', 'screens': [...], 'edges': [...], 'global': [...]}. Every screen and edge carries the
file:line it came from; nothing is executed. Used for the IA, user flow, screen specs and journeys."""
from __future__ import annotations

import re
from pathlib import Path

from .detect import _read, iter_files
from .extract_schema import _line, _match_brace, file_role

JS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".vue", ".svelte")


def _norm_path(p: str) -> str:
    p = p.strip()
    if not p.startswith("/"):
        p = "/" + p
    p = re.sub(r"/+", "/", p)
    return p.rstrip("/") or "/"


def _blocks(text: str, pattern: str) -> list[tuple[re.Match, int, int]]:
    """(match, body_start, body_end) for each match followed by a { ... } body."""
    out = []
    for m in re.finditer(pattern, text):
        b = text.find("{", m.end() - 1)
        if b < 0 or b - m.end() > 300:
            continue
        e = _match_brace(text, b)
        if e > 0:
            out.append((m, b, e))
    return out


def _inner(blocks, pos):
    """Innermost block containing pos."""
    best = None
    for m, b, e in blocks:
        if b <= pos <= e and (best is None or b > best[1]):
            best = (m, b, e)
    return best


def _label_near(text: str, pos: int) -> str:
    """Visible label of the control that triggers a navigation at pos (JSX/Compose/Flutter/SwiftUI text)."""
    seg = text[pos: pos + 400]
    m = re.search(r">\s*([^<>{}\n]{1,40}?)\s*</", seg)
    if m and m.group(1).strip():
        return m.group(1).strip()
    m = re.search(r"Text\(\s*(?:text\s*=\s*)?['\"]([^'\"]{1,40})['\"]", seg)
    if m:
        return m.group(1)
    back = text[max(0, pos - 240): pos]
    m = re.search(r"\b(on[A-Z]\w*)\s*[=:]\s*(?:\{|\(\)\s*=>)[^{}]*$", back)
    if m:
        return m.group(1)
    m = re.search(r"Text\(\s*['\"]([^'\"]{1,40})['\"]\s*\)[^\n]*$", back)
    if m:
        return m.group(1)
    return ""


UI_PATTERNS = [
    # (type label, regex with group 1 = visible label if any)
    ("버튼", r"<(?:button|Button|IconButton)\b[^>]*>\s*([^<{}\n]{1,30})?"),
    ("링크", r"<(?:Link|NavLink|a)\b[^>]*>\s*([^<{}\n]{1,30})?"),
    ("입력", r"<(?:input|textarea|select|TextField|Input)\b[^>]*?(?:placeholder|label|name)=['\"]([^'\"]{1,30})['\"]"),
    ("폼", r"<form\b()"),
    ("목록", r"\.map\(\s*\(?\s*\w+()"),
    ("이미지", r"<(?:img|Image)\b()"),
    ("버튼", r"\b(?:Button|TextButton|OutlinedButton|ElevatedButton|FilledButton|IconButton|FloatingActionButton)\s*\([^)]{0,200}?\)\s*\{?\s*(?:Text\(\s*['\"]([^'\"]{1,30})['\"])?"),
    ("버튼", r"\b(?:ElevatedButton|TextButton|OutlinedButton|FilledButton)\s*\([^;]{0,300}?child:\s*(?:const\s+)?Text\(\s*['\"]([^'\"]{1,30})['\"]"),
    ("입력", r"\b(?:OutlinedTextField|TextField|TextFormField|SecureField)\s*\((?:[^;]{0,200}?(?:label|placeholder|labelText|hintText)\s*[=:]\s*\{?\s*(?:Text\()?\s*['\"]([^'\"]{1,30})['\"]|\s*['\"]([^'\"]{1,30})['\"])?"),
    ("목록", r"\b(LazyColumn|LazyRow|LazyVerticalGrid|ListView|List|RecyclerView|GridView)\b"),
    ("탭/메뉴", r"\b(NavigationBar|BottomNavigationBar|TabView|TabRow|NavigationRail|BottomNavigationView|Drawer)\b"),
    ("대화상자", r"\b(AlertDialog|Dialog|showDialog|\.alert\(|\.sheet\()"),
    ("제목", r"\b(?:TopAppBar|AppBar|CenterAlignedTopAppBar)\s*\([^)]{0,200}?title\s*[=:]\s*\{?\s*(?:const\s+)?Text\(\s*['\"]([^'\"]{1,30})['\"]"),
    ("제목", r"\.navigationTitle\(\s*\"([^\"]{1,30})\""),
    ("제목", r"<h1[^>]*>\s*([^<{}\n]{1,40})"),
    ("토글", r"\b(Switch|Toggle|Checkbox|Slider)\b"),
]


def ui_elements(text: str, limit=14) -> list[dict]:
    out, seen = [], set()
    # Compose/Flutter/SwiftUI buttons: the first Text("...") that follows the call is its label
    for m in re.finditer(r"\b(Button|TextButton|OutlinedButton|ElevatedButton|FilledButton|FilledTonalButton|"
                         r"FloatingActionButton|ExtendedFloatingActionButton)\s*\(", text):
        lm = re.search(r"Text\(\s*(?:text\s*=\s*)?(?:const\s+)?['\"]([^'\"$]{1,30})['\"]", text[m.end(): m.end() + 400])
        if lm and ("버튼", lm.group(1)) not in seen:
            seen.add(("버튼", lm.group(1)))
            out.append({"type": "버튼", "label": lm.group(1), "line": _line(text, m.start())})
    for m in re.finditer(r"\bButton\(\s*\"([^\"]{1,30})\"", text):  # SwiftUI Button("label")
        if ("버튼", m.group(1)) not in seen:
            seen.add(("버튼", m.group(1)))
            out.append({"type": "버튼", "label": m.group(1), "line": _line(text, m.start())})
    out = out[:limit // 2]
    for kind, pat in UI_PATTERNS:
        for m in re.finditer(pat, text):
            label = next((g for g in m.groups() if g), "") if m.groups() else ""
            label = (label or "").strip()
            if kind in ("목록", "탭/메뉴", "대화상자", "토글") and label:
                label = ""
            key = (kind, label)
            if key in seen or (kind in ("목록", "이미지", "폼", "탭/메뉴", "대화상자", "토글") and (kind, "") in seen):
                continue
            seen.add(key)
            out.append({"type": kind, "label": label, "line": _line(text, m.start())})
            if len(out) >= limit:
                return out
    return out


class Graph:
    def __init__(self, platform: str):
        self.platform = platform
        self.screens: dict[str, dict] = {}
        self.edges: list[dict] = []
        self.globals: list[dict] = []
        self.root: str | None = None

    def screen(self, key: str, name: str, kind: str, source: str, file: str | None = None, **kw) -> dict:
        s = self.screens.get(key)
        if s is None:
            s = {"key": key, "name": name or key, "kind": kind, "source": source, "file": file or source.split(":")[0],
                 "route": kw.get("route"), "ui": [], "component": kw.get("component")}
            self.screens[key] = s
        return s

    def edge(self, a: str | None, b: str, action: str, source: str):
        if a == b:
            return
        if a is None:
            if not any(g["to"] == b for g in self.globals):
                self.globals.append({"to": b, "action": action, "source": source})
            return
        if not any(e["from"] == a and e["to"] == b and e["action"] == action for e in self.edges):
            self.edges.append({"from": a, "to": b, "action": action, "source": source})

    def result(self) -> dict:
        keys = set(self.screens)
        edges = [e for e in self.edges if e["from"] in keys and e["to"] in keys]
        globs = [g for g in self.globals if g["to"] in keys]
        root = self.root if self.root in keys else (next(iter(self.screens)) if self.screens else None)
        return {"platform": self.platform, "root": root, "screens": list(self.screens.values()), "edges": edges,
                "global": globs}


# ------------------------------------------------------------------ web
class _Tag:
    def __init__(self, whole, attrs, selfclose, start):
        self._g = (whole, attrs, selfclose)
        self._start = start

    def group(self, i):
        return self._g[i]

    def start(self):
        return self._start


def _route_tags(text: str):
    """<Route ...> / <Route .../> / </Route> with JSX braces inside attributes handled."""
    for m in re.finditer(r"<Route\b|</Route>", text):
        if m.group(0) == "</Route>":
            yield _Tag("</Route>", "", "", m.start())
            continue
        i, depth, n = m.end(), 0, len(text)
        quote = None
        while i < n:
            c = text[i]
            if quote:
                if c == quote:
                    quote = None
            elif c in "'\"`":
                quote = c
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            elif c == ">" and depth == 0:
                break
            i += 1
        body = text[m.end():i]
        selfclose = body.rstrip().endswith("/")
        yield _Tag(text[m.start():i + 1], body.rstrip().rstrip("/"), "/" if selfclose else "", m.start())


def _component_files(repo: Path, files: dict[Path, str]) -> dict[str, tuple[Path, int]]:
    comps = {}
    for f, text in files.items():
        for m in re.finditer(r"(?:export\s+(?:default\s+)?)?(?:function|const|class)\s+([A-Z]\w*)\b", text):
            comps.setdefault(m.group(1), (f, _line(text, m.start())))
        if f.stem[:1].isupper():
            comps.setdefault(f.stem, (f, 1))
    return comps


LAYOUT_NAME = re.compile(r"(nav|header|layout|menu|sidebar|tab|app|shell|frame|root)", re.I)


def _component_spans(text: str) -> list[tuple[str, int, int]]:
    """(name, start, end) of every top-level component declared in a file. A body ends at its matching brace
    (function/class) or, for expression-bodied arrows, where the next declaration starts."""
    decls = list(re.finditer(r"(?m)^(?:export\s+(?:default\s+)?)?(?:async\s+)?(function|const|let|class)\s+([A-Z]\w*)\b",
                             text))
    out = []
    for i, m in enumerate(decls):
        nxt = decls[i + 1].start() if i + 1 < len(decls) else len(text)
        end = nxt
        head = text[m.end(): nxt]
        if m.group(1) == "class":
            bm = re.match(r"[^{]*\{", head)
        elif m.group(1) == "function":
            bm = re.match(r"\s*(?:<[^>]*>)?\s*\((?:[^()]|\([^()]*\))*\)\s*(?::[^{]*)?\{", head)
        else:  # const X = (...) => { ... }  |  const X = function (...) { ... }  |  expression-bodied arrow
            bm = re.match(r"\s*(?::[^=]*)?=\s*(?:React\.)?(?:memo\(|forwardRef\()?\s*(?:async\s*)?"
                          r"(?:function\b[^{]*|(?:\([^)]*\)|\w+)\s*(?::[^=]*)?=>\s*)\{", head)
        if bm:
            e = _match_brace(text, m.end() + bm.end() - 1)
            if e > 0:
                end = min(e + 1, nxt)
        out.append((m.group(2), m.start(), end))
    return out


def _web(repo: Path) -> Graph | None:
    files = {}
    for f in iter_files(repo, JS + (".html",), max_files=4000):
        rel = str(f.relative_to(repo))
        if file_role(rel) or f.stat().st_size > 300_000:
            continue
        files[f] = _read(f)
    g = Graph("web")
    comps = _component_files(repo, {f: t for f, t in files.items() if f.suffix in JS})
    route_files: dict[str, str] = {}

    def add_route(path, f, text, pos, comp=None):
        rel = str(f.relative_to(repo))
        path = _norm_path(path)
        key = path
        cf = comps.get(comp) if comp else None
        file = str(cf[0].relative_to(repo)) if cf else rel
        s = g.screen(key, comp or path, "route", f"{rel}:{_line(text, pos)}", file, route=path, component=comp)
        route_files.setdefault(file, key)
        return s

    for f, text in files.items():
        if f.suffix not in JS:
            continue
        # React Router JSX <Route>, nested paths resolved through the open/close tags
        stack: list[str] = []
        for m in _route_tags(text):
            if m.group(0) == "</Route>":
                if stack:
                    stack.pop()
                continue
            attrs = m.group(1)
            pm = re.search(r"path\s*=\s*\{?\s*['\"`]([^'\"`]*)['\"`]", attrs)
            idx = re.search(r"\bindex\b", attrs)
            parent = stack[-1] if stack else ""
            if pm:
                p = pm.group(1)
                full = p if p.startswith("/") else (parent.rstrip("/") + "/" + p)
            elif idx:
                full = parent or "/"
            else:
                full = parent
            cm = re.search(r"(?:element|component)\s*=\s*\{\s*<?\s*([A-Z]\w*)", attrs)
            if (pm or idx) and not full.endswith("*"):
                add_route(full or "/", f, text, m.start(), cm.group(1) if cm else None)
            if not m.group(2):  # not self-closing: children are nested under this path
                stack.append(full)
        # object route configs { path: '/x', element: <X/> | component: X, children: [...] }
        if re.search(r"createBrowserRouter|createHashRouter|createRouter|RouterProvider|routes\s*[:=]\s*\[|useRoutes", text):
            def walk(body: str, base: str, offset: int):
                for om in re.finditer(r"\{\s*path\s*:\s*['\"`]([^'\"`]*)['\"`]", body):
                    p = om.group(1)
                    full = p if p.startswith("/") else base.rstrip("/") + "/" + p
                    end = _match_brace(body, om.start())
                    obj = body[om.start(): end if end > 0 else om.start() + 400]
                    cm = re.search(r"(?:element\s*:\s*<\s*|component\s*:\s*(?:\(\)\s*=>\s*import\([^)]*\)|))([A-Z]\w*)", obj)
                    if not full.endswith("*"):
                        add_route(full, f, text, offset + om.start(), cm.group(1) if cm else None)
                    ch = re.search(r"children\s*:\s*\[", obj)
                    if ch:
                        cb = obj.find("[", ch.start())
                        ce = _match_brace(obj, cb, "[", "]")
                        walk(obj[cb + 1: ce if ce > 0 else len(obj)], full, offset + om.start() + cb + 1)
            # only top-level objects (children handled recursively)
            walk(text, "", 0)
    # Next.js / Expo router files (existing rules)
    from .extract_api import extract_pages
    for p in extract_pages(repo):
        if p["kind"] in ("Next.js pages", "Next.js app", "Expo Router", "Vue Router") and p["path"].startswith("/"):
            f = repo / p["source"].split(":")[0]
            add_route(p["path"], f, _read(f) if f.exists() else "", 0, None)
    # plain multi-page HTML
    if not g.screens:
        for f, text in files.items():
            if f.suffix == ".html" and "node_modules" not in f.parts:
                rel = str(f.relative_to(repo))
                path = "/" if f.name == "index.html" else "/" + rel
                tm = re.search(r"<title>([^<]{1,60})</title>", text, re.I)
                g.screen(_norm_path(path), tm.group(1).strip() if tm else path, "html", f"{rel}:1", rel, route=_norm_path(path))
                route_files.setdefault(rel, _norm_path(path))
    if not g.screens:
        return None
    patterns = [(key, re.compile("^" + re.sub(r"(:\w+\??|\\\{[^}]+\\\}|\\\*)", r"[^/]+", re.escape(key)) + "$"))
                for key in g.screens]

    def match(path: str) -> str | None:
        path = _norm_path(path.split("?")[0].split("#")[0])
        for key, pat in patterns:
            if key == path:
                return key
        for key, pat in patterns:
            if pat.match(path):
                return key
        return None
    # navigation and UI inside each file belong to the screen whose code holds them. A file with one screen keeps the
    # whole-file rule (helpers used by that screen). In a file with several screens each screen owns its body plus the
    # helper components it renders; a helper rendered by no screen is layout (global) when named so, else unknown.
    comp_to_key = {s["component"]: k for k, s in g.screens.items() if s.get("component")}
    for f, text in files.items():
        rel = str(f.relative_to(repo))
        owner = route_files.get(rel)
        if owner is None:
            for cname, (cf, _ln) in comps.items():
                if cf == f and cname in comp_to_key:
                    owner = comp_to_key[cname]
                    break
        is_layout = owner is None and bool(LAYOUT_NAME.search(f.stem))
        if owner is None and not is_layout:
            continue
        spans = _component_spans(text) if f.suffix in JS else []
        span_of = {n: (a, b) for n, a, b in spans}
        screen_names = [n for n, _a, _b in spans if n in comp_to_key and comps.get(n, (None,))[0] == f]
        multi = len({comp_to_key[n] for n in screen_names}) > 1
        if multi:
            # a screen owns its own body plus the same-file helper components it renders (transitively);
            # another routed component is a separate screen, never part of this one
            def parts_of(n):
                seen, todo = [n], [n]
                while todo:
                    a, b = span_of[todo.pop()]
                    for u in re.findall(r"<([A-Z]\w*)\b", text[a:b]):
                        if u in span_of and u not in seen and u not in screen_names:
                            seen.append(u)
                            todo.append(u)
                return seen
            parts = {n: parts_of(n) for n in screen_names}
            for n in screen_names:
                sc = g.screens[comp_to_key[n]]
                if sc["ui"]:
                    continue
                ui = []
                for part in parts[n]:
                    a, b = span_of[part]
                    off = _line(text, a) - 1
                    ui += [{**u, "line": u["line"] + off} for u in ui_elements(text[a:b])]
                uniq = {(u.get("type"), u.get("label")): u for u in sorted(ui, key=lambda u: -u["line"])}
                sc["ui"] = sorted(uniq.values(), key=lambda u: u["line"])[:14]
        elif owner and not g.screens[owner]["ui"]:
            # one screen in the file: the whole file (its body, the helpers it renders) is that screen
            g.screens[owner]["ui"] = ui_elements(text)

        def owners_at(pos):
            """(screen keys, is_layout) for a navigation at pos; ([], False) = skip."""
            if not multi:
                return ([], True) if is_layout else ([owner], False)
            span = next(((n, a, b) for n, a, b in spans if a <= pos < b), None)
            if not span:
                return [], False
            who = [comp_to_key[n] for n in screen_names if span[0] in parts[n]]
            if who:
                return list(dict.fromkeys(who)), False
            if LAYOUT_NAME.search(span[0]):
                return [], True
            return [], False
        for m in re.finditer(r"<(?:Link|NavLink)\b[^>]*\bto\s*=\s*\{?\s*['\"`]([^'\"`$]+)['\"`]|"
                             r"<a\b[^>]*\bhref\s*=\s*['\"](/[^'\"#?]*|[\w-]+\.html)['\"]|"
                             r"\b(?:navigate|router\.push|router\.replace|history\.push|navigation\.navigate|router\.navigate)\(\s*['\"`]([^'\"`$]+)['\"`]",
                             text):
            target = m.group(1) or m.group(2) or m.group(3)
            if target.endswith(".html"):
                target = "/" if target == "index.html" else "/" + target
            key = match(target)
            if not key:
                continue
            src = f"{rel}:{_line(text, m.start())}"
            who, layout = owners_at(m.start())
            if layout:
                g.edge(None, key, _label_near(text, m.start()) or target, src)
            for w in who:
                g.edge(w, key, _label_near(text, m.start()) or target, src)
    g.root = match("/") or next(iter(g.screens))
    return g


# ------------------------------------------------------------------ Flutter
def _flutter(repo: Path) -> Graph | None:
    files = {f: _read(f) for f in iter_files(repo / "lib" if (repo / "lib").is_dir() else repo, (".dart",), max_files=3000)
             if not file_role(str(f.relative_to(repo)))}
    if not files:
        return None
    g = Graph("flutter")
    classes = {}
    for f, text in files.items():
        for m in re.finditer(r"class\s+(\w+)\s+extends\s+(?:Stateless|Stateful|ConsumerStateful|Consumer|HookConsumer|Hook)Widget", text):
            classes[m.group(1)] = (f, m)
    route_of = {}
    for f, text in files.items():
        rel = str(f.relative_to(repo))
        for m in re.finditer(r"['\"](/[\w/:-]*)['\"]\s*:\s*\(\s*\w*\s*\)\s*=>\s*(?:const\s+)?(\w+)", text):
            g.screen(m.group(1), m.group(2), "Flutter routes", f"{rel}:{_line(text, m.start())}",
                     str(classes[m.group(2)][0].relative_to(repo)) if m.group(2) in classes else rel,
                     route=m.group(1), component=m.group(2))
            route_of[m.group(2)] = m.group(1)
        for m in re.finditer(r"GoRoute\(\s*(?:name\s*:\s*['\"][^'\"]*['\"]\s*,\s*)?path\s*:\s*['\"]([^'\"]+)['\"]", text):
            seg = text[m.end(): m.end() + 300]
            cm = re.search(r"=>\s*(?:const\s+)?(\w+)\(", seg)
            comp = cm.group(1) if cm else None
            g.screen(_norm_path(m.group(1)), comp or m.group(1), "go_router", f"{rel}:{_line(text, m.start())}",
                     str(classes[comp][0].relative_to(repo)) if comp in classes else rel, route=_norm_path(m.group(1)),
                     component=comp)
            if comp:
                route_of[comp] = _norm_path(m.group(1))
        ir = re.search(r"initialRoute\s*:\s*['\"]([^'\"]+)['\"]", text)
        if ir:
            g.root = ir.group(1)
        hm = re.search(r"\bhome\s*:\s*(?:const\s+)?(\w+)\(", text)
        if hm and hm.group(1) in classes:
            g.root = route_of.get(hm.group(1), hm.group(1))
    # widget classes that build a Scaffold are screens even without a named route
    for cname, (f, m) in classes.items():
        text = files[f]
        end = _match_brace(text, text.find("{", m.end()))
        body = text[m.start(): end if end > 0 else len(text)]
        if cname in route_of or "Scaffold(" in body:
            key = route_of.get(cname, cname)
            s = g.screen(key, cname, "Flutter 화면 위젯", f"{f.relative_to(repo)}:{_line(text, m.start())}",
                         str(f.relative_to(repo)), component=cname, route=route_of.get(cname))
            if not s["ui"]:
                s["ui"] = ui_elements(body)
    for f, text in files.items():
        rel = str(f.relative_to(repo))
        blocks = [(m, text.find("{", m.end()), _match_brace(text, text.find("{", m.end())))
                  for m in re.finditer(r"class\s+(\w+)\s+extends\s+\w+", text)]
        blocks = [b for b in blocks if b[1] > 0 and b[2] > 0]
        for m in re.finditer(r"Navigator\.(?:of\(context\)\.)?push(?:Named|ReplacementNamed)?\(\s*(?:context\s*,\s*)?['\"]([^'\"]+)['\"]|"
                             r"context\.(?:go|push|replace)\(\s*['\"]([^'\"]+)['\"]|"
                             r"MaterialPageRoute\(\s*builder\s*:\s*\([^)]*\)\s*=>\s*(?:const\s+)?(\w+)\(", text):
            target = m.group(1) or m.group(2) or route_of.get(m.group(3) or "", m.group(3))
            blk = _inner(blocks, m.start())
            owner_cls = blk[0].group(1) if blk else None
            owner = route_of.get(owner_cls, owner_cls) if owner_cls else None
            # a State<X> class belongs to widget X
            if blk and owner_cls and owner_cls.startswith("_") and owner_cls.endswith("State"):
                sm = re.search(r"State<(\w+)>", blk[0].group(0) + text[blk[0].end(): blk[0].end() + 40])
                if sm:
                    owner = route_of.get(sm.group(1), sm.group(1))
            if target and owner in g.screens and target in g.screens:
                g.edge(owner, target, _label_near(text, m.start()) or target, f"{rel}:{_line(text, m.start())}")
    if not g.screens:
        return None
    if g.root not in g.screens:
        g.root = "/" if "/" in g.screens else next(iter(g.screens))
    return g


# ------------------------------------------------------------------ Android (Compose, Activity, Fragment, nav graph)
def _consts(files: dict[Path, str]) -> dict[str, str]:
    out = {}
    for text in files.values():
        for m in re.finditer(r"(?:const\s+)?val\s+(\w+)\s*(?::\s*String)?\s*=\s*\"([^\"$]+)\"", text):
            out.setdefault(m.group(1), m.group(2))
        for m in re.finditer(r"(?:data\s+)?object\s+(\w+)\s*:\s*\w+\(\s*(?:route\s*=\s*)?\"([^\"$]+)\"", text):
            out.setdefault(m.group(1), m.group(2))
    return out


def _route_arg(arg: str, consts: dict[str, str]) -> str | None:
    arg = arg.strip()
    m = re.match(r"^\"([^\"]*)\"", arg)
    if m:
        return m.group(1).split("?")[0].split("/{")[0] if "{" in m.group(1) else m.group(1)
    parts = [p for p in re.split(r"[.\s]", arg) if p and p not in ("route", "name")]
    for p in reversed(parts):
        if p in consts:
            return consts[p]
    return None


def _android(repo: Path) -> Graph | None:
    files = {}
    for f in iter_files(repo, (".kt", ".java", ".xml"), max_files=6000):
        rel = str(f.relative_to(repo))
        if file_role(rel) or "/build/" in rel:
            continue
        files[f] = _read(f)
    src = {f: t for f, t in files.items() if f.suffix in (".kt", ".java")}
    if not src:
        return None
    g = Graph("android")
    compose_start = None
    host_start: dict[Path, tuple[str, int]] = {}      # file -> (NavHost start destination, position)
    dest_blocks: dict[Path, list[tuple[int, int]]] = {}  # file -> composable destination bodies
    consts = _consts(src)
    funcs = {}
    for f, text in src.items():
        for m in re.finditer(r"fun\s+([A-Z]\w*)\s*\(", text):
            funcs.setdefault(m.group(1), (f, m.start()))
    # manifest activities
    launcher = None
    for f, text in files.items():
        if f.name != "AndroidManifest.xml":
            continue
        for m in re.finditer(r"<activity\b([^>]*?)/>|<activity\b([^>]*)>.*?</activity>", text, re.S):
            nm = re.search(r"android:name\s*=\s*\"([^\"]+)\"", m.group(1) or m.group(2) or "")
            if not nm:
                continue
            cls = nm.group(1).split(".")[-1]
            g.screen(cls, cls, "Android Activity", f"{f.relative_to(repo)}:{_line(text, m.start())}")
            if "android.intent.category.LAUNCHER" in m.group(0):
                launcher = cls
    cls_file = {}
    for f, text in src.items():
        for m in re.finditer(r"class\s+(\w+)\s*(?:\([^)]*\))?\s*:\s*([\w.<>, ()]+)", text):
            cls_file[m.group(1)] = (f, m)
    for cls in list(g.screens):
        if cls in cls_file:
            f, m = cls_file[cls]
            g.screens[cls]["file"] = str(f.relative_to(repo))
            g.screens[cls]["source"] = f"{f.relative_to(repo)}:{_line(src[f], m.start())}"
    # fragments
    for cls, (f, m) in cls_file.items():
        if re.search(r"\b(?:Fragment|DialogFragment|BottomSheetDialogFragment)\s*\(", m.group(2)):
            g.screen(cls, cls, "Android Fragment", f"{f.relative_to(repo)}:{_line(src[f], m.start())}")
    # navigation graph XML
    nav_ids = {}
    for f, text in files.items():
        if f.suffix != ".xml" or "<navigation" not in text:
            continue
        rel = str(f.relative_to(repo))
        sd = re.search(r"app:startDestination\s*=\s*\"@id/(\w+)\"", text)
        for m in re.finditer(r"<(fragment|activity|dialog)\b([^>]*)>(.*?)</\1>|<(fragment|activity|dialog)\b([^>]*)/>", text, re.S):
            attrs = m.group(2) or m.group(5) or ""
            idm = re.search(r"android:id\s*=\s*\"@\+id/(\w+)\"", attrs)
            nm = re.search(r"android:name\s*=\s*\"([^\"]+)\"", attrs)
            lb = re.search(r"android:label\s*=\s*\"([^\"]+)\"", attrs)
            if not idm:
                continue
            cls = nm.group(1).split(".")[-1] if nm else idm.group(1)
            nav_ids[idm.group(1)] = cls
            s = g.screen(cls, (lb.group(1) if lb and not lb.group(1).startswith("@") else cls), "내비게이션 그래프",
                         f"{rel}:{_line(text, m.start())}")
            if cls in cls_file:
                s["file"] = str(cls_file[cls][0].relative_to(repo))
            if sd and sd.group(1) == idm.group(1):
                g.root = g.root or cls
        for m in re.finditer(r"<(fragment|activity|dialog)\b([^>]*)>(.*?)</\1>", text, re.S):
            idm = re.search(r"android:id\s*=\s*\"@\+id/(\w+)\"", m.group(2))
            if not idm:
                continue
            for am in re.finditer(r"<action\b[^>]*android:id\s*=\s*\"@\+id/(\w+)\"[^>]*app:destination\s*=\s*\"@id/(\w+)\"", m.group(3)):
                if am.group(2) in nav_ids:
                    g.edge(nav_ids[idm.group(1)], nav_ids[am.group(2)], am.group(1),
                           f"{rel}:{_line(text, m.start(3) + am.start())}")
    # Compose NavHost
    for f, text in src.items():
        rel = str(f.relative_to(repo))
        if "composable(" not in text and "NavHost" not in text:
            continue
        blocks = []
        for m in re.finditer(r"\bcomposable\s*(?:<[^>]*>)?\s*\(\s*(?:route\s*=\s*)?([^,){]+)", text):
            route = _route_arg(m.group(1), consts)
            if not route:
                continue
            b = text.find("{", m.end())
            e = _match_brace(text, b) if b >= 0 else -1
            s = g.screen(route, route, "Compose Navigation", f"{rel}:{_line(text, m.start())}", rel, route=route)
            if e > 0:
                blocks.append((route, b, e))
                body = text[b:e]
                called = [c for c in re.findall(r"\b([A-Z]\w*(?:Screen|Route|Page|View))\s*[({]", body) if c in funcs]
                if called:
                    cf, cpos = funcs[called[0]]
                    s["component"] = called[0]
                    s["file"] = str(cf.relative_to(repo))
                    s["source_component"] = f"{cf.relative_to(repo)}:{_line(src[cf], cpos)}"
                    ce = _match_brace(src[cf], src[cf].find("{", cpos))
                    s["ui"] = ui_elements(src[cf][cpos: ce if ce > 0 else cpos + 6000]) or ui_elements(src[cf])
                else:
                    s["ui"] = ui_elements(body)
        sd = re.search(r"startDestination\s*=\s*([^,)\n]+)", text)
        dest_blocks[f] = [(b, e) for _r, b, e in blocks]
        if sd:
            r0 = _route_arg(sd.group(1), consts)
            if r0:
                compose_start = r0
                host_start[f] = (r0, sd.start())
        for m in re.finditer(r"\bnavigate\(", text):
            end = _match_brace(text, m.end() - 1, "(", ")")
            arg = text[m.end(): end if end > 0 else m.end() + 200]
            head = re.split(r",|\)\s*\{|\{", arg, maxsplit=1)[0] if not arg.lstrip().startswith("if") else arg.split("{")[0]
            lits = [x for x in re.findall(r"\"([^\"$]+)\"", head)]
            targets = [x.split("?")[0].split("/{")[0] for x in lits] or [t for t in [_route_arg(head, consts)] if t]
            owner = next((r for r, b, e in sorted(blocks, key=lambda x: x[1], reverse=True) if b <= m.start() <= e), None)
            label = _label_near(text, m.start())
            is_global = False
            if owner is None:
                # tab / menu handlers outside any destination (when-branches of a tab enum): global navigation
                back = text[max(0, m.start() - 120): m.start()]
                lm = re.search(r"([\w.]+)\s*->\s*(?:\{\s*)?(?:\w+\.)*$", back)
                if not lm:
                    continue  # a helper outside the destinations: the screen it is called from is unknown
                label, is_global = lm.group(1), True
            for target in targets:
                g.edge(None if is_global else owner, target, label or target, f"{rel}:{_line(text, m.start())}")
    # startActivity / fragment transactions inside classes
    for f, text in src.items():
        rel = str(f.relative_to(repo))
        blocks = [(m, text.find("{", m.end()), _match_brace(text, text.find("{", m.end())))
                  for m in re.finditer(r"class\s+(\w+)", text)]
        blocks = [b for b in blocks if b[1] > 0 and b[2] > 0]
        for m in re.finditer(r"Intent\(\s*[\w@.]+\s*,\s*(\w+)::class\.java\)|"
                             r"\.(?:replace|add)\(\s*R\.id\.\w+\s*,\s*(\w+)\(|"
                             r"findNavController\(\)\.navigate\(\s*R\.id\.(\w+)", text):
            target = m.group(1) or m.group(2)
            if m.group(3):
                target = nav_ids.get(m.group(3))
            blk = _inner(blocks, m.start())
            owner = blk[0].group(1) if blk else None
            if target in g.screens and owner in g.screens:
                g.edge(owner, target, _label_near(text, m.start()) or target, f"{rel}:{_line(text, m.start())}")
    # UI of activities/fragments: their class body or their XML layout (Compose destinations hosted inside the
    # class are separate screens, so their bodies are left out of the host's own UI)
    layouts = {f.stem: t for f, t in files.items() if f.suffix == ".xml" and "/layout" in str(f)}
    for key, s in g.screens.items():
        if s["ui"]:
            continue
        if key in cls_file:
            f, m = cls_file[key]
            text = src[f]
            for b, e in dest_blocks.get(f, []):
                text = text[:b] + re.sub(r"[^\n]", " ", text[b:e + 1]) + text[e + 1:]
            e = _match_brace(text, text.find("{", m.end()))
            body = text[m.start(): e if e > 0 else len(text)]
            ui = ui_elements(body)
            lm = re.search(r"R\.layout\.(\w+)|(\w+)Binding\.inflate", body)
            if lm:
                lay = lm.group(1) or re.sub(r"(?<!^)([A-Z])", r"_\1", lm.group(2)).lower()
                ui += _xml_ui(layouts.get(lay, ""))
            s["ui"] = ui[:14]
    compose = [k for k, v in g.screens.items() if v["kind"] == "Compose Navigation"]
    if compose:
        for k in [k for k, v in g.screens.items() if v["kind"] == "Android Activity"]:
            f = repo / g.screens[k]["file"]
            if f.suffix not in (".kt", ".java") or "setContent" not in src.get(f, ""):
                continue
            start, spos = host_start.get(f, (compose_start, None))
            if not start or start not in g.screens:
                continue
            if not g.screens[k]["ui"]:
                del g.screens[k]  # the activity only hosts the Compose destinations: moves into it go to the start destination
                for e in g.edges:
                    if e["to"] == k:
                        e["to"] = start
                if launcher == k:
                    launcher = start
            elif spos is not None:
                # the activity has its own UI around the NavHost: opening it shows the start destination
                g.edge(k, start, "시작 화면 표시", f"{f.relative_to(repo)}:{_line(src[f], spos)}")
    if not g.screens:
        return None
    if g.root not in g.screens:
        g.root = launcher if launcher in g.screens else (compose_start if compose_start in g.screens else next(iter(g.screens)))
    return g


def _xml_ui(text: str) -> list[dict]:
    out = []
    for m in re.finditer(r"<([\w.]*?(Button|EditText|TextInputEditText|RecyclerView|ImageView|Switch|CheckBox|ListView))\b([^>]*)>", text):
        kind = {"Button": "버튼", "EditText": "입력", "TextInputEditText": "입력", "RecyclerView": "목록", "ListView": "목록",
                "ImageView": "이미지", "Switch": "토글", "CheckBox": "토글"}[m.group(2)]
        lb = re.search(r"android:(?:text|hint)\s*=\s*\"([^\"@]{1,30})\"", m.group(3))
        out.append({"type": kind, "label": lb.group(1) if lb else "", "line": _line(text, m.start())})
    return out[:10]


# ------------------------------------------------------------------ iOS (SwiftUI, UIKit, storyboard)
def _ios(repo: Path) -> Graph | None:
    files = {f: _read(f) for f in iter_files(repo, (".swift", ".storyboard"), max_files=4000)
             if not file_role(str(f.relative_to(repo)))}
    swift = {f: t for f, t in files.items() if f.suffix == ".swift"}
    if not files:
        return None
    g = Graph("ios")
    views = {}
    for f, text in swift.items():
        for m in re.finditer(r"struct\s+(\w+)\s*:\s*(?:[\w, ]*\b)?View\b", text):
            b = text.find("{", m.end())
            e = _match_brace(text, b) if b >= 0 else -1
            views[m.group(1)] = (f, m, b, e)
        for m in re.finditer(r"class\s+(\w+)\s*:\s*(?:UI\w*ViewController|UIViewController)\b", text):
            b = text.find("{", m.end())
            e = _match_brace(text, b) if b >= 0 else -1
            views[m.group(1)] = (f, m, b, e)
    dest_pat = r"NavigationLink\s*\((?:[^()]|\([^()]*\))*?destination:\s*(\w+)\(|NavigationLink\s*(?:\(\s*\"([^\"]*)\"\s*\))?\s*\{\s*(\w+)\(|" \
               r"\.navigationDestination\([^)]*\)\s*\{[^}]*?(\w+)\(|\.(?:sheet|fullScreenCover)\([^)]*\)\s*\{\s*(\w+)\(|" \
               r"pushViewController\(\s*(\w+)\(|present\(\s*(\w+)\("
    referenced = set()
    tabs = []
    for f, text in swift.items():
        for m in re.finditer(dest_pat, text):
            t = next((x for x in (m.group(1), m.group(3), m.group(4), m.group(5), m.group(6), m.group(7)) if x), None)
            if t:
                referenced.add(t)
        for m in re.finditer(r"TabView\s*(?:\([^)]*\))?\s*\{", text):
            e = _match_brace(text, m.end() - 1)
            body = text[m.end(): e]
            for vm in re.finditer(r"(\w+)\(\)\s*\.tabItem\s*\{[^}]*?(?:Label|Text)\(\s*\"([^\"]+)\"", body):
                tabs.append((vm.group(1), vm.group(2), f"{f.relative_to(repo)}:{_line(text, m.end() + vm.start())}"))
                referenced.add(vm.group(1))
        wm = re.search(r"WindowGroup\s*\{\s*(\w+)\(", text)
        if wm:
            g.root = wm.group(1)
            referenced.add(wm.group(1))
    for name, (f, m, b, e) in views.items():
        body = files[f][b:e] if e > 0 else ""
        if name in referenced or re.search(r"NavigationStack|NavigationView|\.navigationTitle|UIViewController", body + m.group(0)):
            s = g.screen(name, name, "SwiftUI View" if "View" in m.group(0) and "Controller" not in m.group(0) else "UIKit",
                         f"{f.relative_to(repo)}:{_line(files[f], m.start())}")
            s["ui"] = ui_elements(body)
    for name, (f, m, b, e) in views.items():
        if name not in g.screens or e < 0:
            continue
        text = files[f]
        for dm in re.finditer(dest_pat, text[b:e]):
            t = next((x for x in (dm.group(1), dm.group(3), dm.group(4), dm.group(5), dm.group(6), dm.group(7)) if x), None)
            if t in g.screens:
                lab = dm.group(2) or _label_near(text, b + dm.start()) or t
                g.edge(name, t, lab, f"{f.relative_to(repo)}:{_line(text, b + dm.start())}")
    for t, label, srcpos in tabs:
        if t in g.screens:
            g.edge(None, t, label, srcpos)
    # storyboards
    for f, text in files.items():
        if f.suffix != ".storyboard":
            continue
        rel = str(f.relative_to(repo))
        init = re.search(r"initialViewController=\"([\w-]+)\"", text)
        ids = {}
        for m in re.finditer(r"<(\w*[vV]iewController)\b([^>]*)>", text):
            idm = re.search(r"\bid=\"([\w-]+)\"", m.group(2))
            cm = re.search(r"customClass=\"(\w+)\"", m.group(2))
            if not idm:
                continue
            name = cm.group(1) if cm else f"{m.group(1)}-{idm.group(1)}"
            ids[idm.group(1)] = name
            g.screen(name, name, "스토리보드", f"{rel}:{_line(text, m.start())}")
            if init and init.group(1) == idm.group(1):
                g.root = name
        scenes = [(m.start(), m.end()) for m in re.finditer(r"<scene\b.*?</scene>", text, re.S)]
        for a, b in scenes:
            chunk = text[a:b]
            vm = re.search(r"<\w*[vV]iewController\b[^>]*\bid=\"([\w-]+)\"", chunk)
            if not vm:
                continue
            for sm in re.finditer(r"<segue\b[^>]*destination=\"([\w-]+)\"[^>]*", chunk):
                idm = re.search(r"identifier=\"([^\"]+)\"", sm.group(0))
                if vm.group(1) in ids and sm.group(1) in ids:
                    g.edge(ids[vm.group(1)], ids[sm.group(1)], idm.group(1) if idm else "segue",
                           f"{rel}:{_line(text, a + sm.start())}")
    if not g.screens:
        return None
    if g.root not in g.screens:
        g.root = next(iter(g.screens))
    return g


def analyze(repo: Path, analysis: dict) -> dict:
    """Screen graph for the main app/front-end of the repository."""
    stacks = [s["stack"] for s in analysis.get("subprojects", [])]
    graphs = []
    order = []
    if "flutter" in stacks:
        order.append(("flutter", _flutter))
    if "android" in stacks:
        order.append(("android", _android))
    if "ios" in stacks:
        order.append(("ios", _ios))
    order.append(("web", _web))
    for sp in analysis.get("subprojects", []):
        root = Path(sp["path"])
        for name, fn in order:
            if (name == "flutter" and sp["stack"] != "flutter") or (name == "android" and sp["stack"] != "android") or \
                    (name == "ios" and sp["stack"] != "ios") or (name == "web" and sp["stack"] in ("flutter", "android", "ios")):
                continue
            try:
                gr = fn(root)
            except Exception:  # noqa: BLE001
                gr = None
            if gr and gr.screens:
                res = gr.result()
                prefix = str(root.relative_to(repo)) if root != repo else ""
                if prefix:
                    for s in res["screens"]:
                        s["file"] = f"{prefix}/{s['file']}"
                        s["source"] = f"{prefix}/{s['source']}"
                        if s.get("source_component"):
                            s["source_component"] = f"{prefix}/{s['source_component']}"
                    for e in res["edges"] + res["global"]:
                        e["source"] = f"{prefix}/{e['source']}"
                graphs.append(res)
    if not graphs:
        try:
            gr = _web(repo)
            if gr:
                graphs.append(gr.result())
        except Exception:  # noqa: BLE001
            pass
    if not graphs:
        return {"platform": None, "root": None, "screens": [], "edges": [], "global": []}
    # the app (native/Flutter) first, otherwise the front-end with the most screens
    graphs.sort(key=lambda r: (r["platform"] == "web", -len(r["screens"])))
    return graphs[0]
