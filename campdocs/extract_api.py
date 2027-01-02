"""API endpoints straight from route definitions, plus frontend page routes for the IA.
Request/response notes come from code (params, body models, req.body usage); guesses are flagged."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .detect import iter_files, _read
from .extract_schema import _match_brace, _line, _src, _call_name, _kw, _const

HTTP = ("get", "post", "put", "patch", "delete", "head", "options")
JS_EXTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")


def _join(prefix: str, path: str) -> str:
    p = "/" + "/".join(x for x in (prefix.strip("/"), path.strip("/")) if x)
    return p if p != "" else "/"


def _ep(method, path, source, framework, handler="", params=None, query=None, body=None, response=None,
        notes=None, estimated=False):
    return {"method": method.upper(), "path": path, "source": source, "framework": framework, "handler": handler,
            "path_params": params if params is not None else re.findall(r"[{:<]([A-Za-z_]\w*)", path),
            "query": query or [], "body": body or [], "response": response or "", "notes": notes or [],
            "estimated": estimated}


# ------------------------------------------------------------------ Python
def _pydantic_models(trees) -> dict[str, list[str]]:
    models = {}
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and any(_src(b).endswith(("BaseModel", "Schema", "SQLModel")) for b in node.bases):
                fields = []
                for st in node.body:
                    if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                        fields.append(f"{st.target.id}: {_src(st.annotation)}")
                models[node.name] = fields
    return models


def _py_join(prefix: str, path: str) -> str:
    """FastAPI/Flask concatenate prefix and path literally: '/bookings' + '/' serves '/bookings/'."""
    full = _join(prefix, path)
    if path.endswith("/") and full != "/" and not full.endswith("/"):
        full += "/"
    return full


def _py_module(repo: Path, from_file: Path, module: str, level: int) -> Path | None:
    """File (or package __init__) for a Python import, searched like a source root would be."""
    parts = [x for x in (module or "").split(".") if x]
    if level:
        base = from_file.parent
        for _ in range(level - 1):
            base = base.parent
        bases = [base]
    else:
        bases = [from_file.parent] + [d for d in from_file.parents if d == repo or repo in d.parents]
    for b in bases:
        target = b.joinpath(*parts) if parts else b
        if target.with_suffix(".py").is_file():
            return target.with_suffix(".py")
        if (target / "__init__.py").is_file():
            return target / "__init__.py"
    return None


def _py_imports(repo: Path, f: Path, tree: ast.AST) -> dict[str, tuple]:
    """local name -> ("mod", file) for a module, or ("attr", file, name) for a name taken from a module."""
    out: dict[str, tuple] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for a in node.names:
                local = a.asname or a.name
                sub = _py_module(repo, f, ((node.module or "") + "." + a.name).strip("."), node.level)
                if sub is not None and (sub.stem == a.name or sub.parent.name == a.name):
                    out[local] = ("mod", sub)  # `from routes import booking [as x]` imports a submodule
                    continue
                mod = _py_module(repo, f, node.module or "", node.level)
                if mod is not None:
                    out[local] = ("attr", mod, a.name)
        elif isinstance(node, ast.Import):
            for a in node.names:
                mod = _py_module(repo, f, a.name, 0)
                if mod is None:
                    continue
                if a.asname:
                    out[a.asname] = ("mod", mod)
                else:
                    out.setdefault("import:" + a.name, ("mod", mod))
    return out


def _py_api(repo: Path, files: list[tuple[Path, ast.AST]], out: list):
    models = _pydantic_models([t for _, t in files])
    routers: dict[tuple[Path, str], tuple] = {}   # (file, var) -> own (prefix or None, known) from its constructor
    apps: set[tuple[Path, str]] = set()           # FastAPI()/Flask() instances: mount roots
    flask_bp: set[tuple[Path, str]] = set()
    imports: dict[Path, dict] = {}
    consts: dict[Path, dict] = {}                  # module-level NAME = expr
    includes = []                                  # (file, parent expr, child expr, (prefix or None, known))

    def index(f: Path, tree: ast.AST):
        imports[f] = _py_imports(repo, f, tree)
        consts[f] = {n.targets[0].id: n.value for n in tree.body if isinstance(n, ast.Assign) and len(n.targets) == 1
                     and isinstance(n.targets[0], ast.Name)}

    def loaded(f: Path) -> bool:
        """Modules without routes (settings, a package re-exporting its routers) are only read when referred to."""
        if repo not in f.parents:  # `from ..... import x` must not reach files outside the submitted repository
            return False
        if f not in imports:
            try:
                index(f, ast.parse(_read(f)))
            except (SyntaxError, ValueError):
                imports[f], consts[f] = {}, {}
        return True

    for f, tree in files:
        index(f, tree)

    def text(f: Path, expr, depth=0) -> str | None:
        """String value of a literal, module constant (own or imported), concatenation or f-string; None if unknown."""
        if depth > 8:
            return None
        if isinstance(expr, ast.Constant):
            return expr.value if isinstance(expr.value, str) else None
        if isinstance(expr, ast.Name):
            if expr.id in consts.get(f, {}):
                return text(f, consts[f][expr.id], depth + 1)
            hit = imports.get(f, {}).get(expr.id)
            return text(hit[1], ast.Name(hit[2]), depth + 1) if hit and hit[0] == "attr" and loaded(hit[1]) else None
        if isinstance(expr, ast.Attribute):
            base = _src(expr.value)
            hit = imports.get(f, {}).get(base) or imports.get(f, {}).get("import:" + base)
            return text(hit[1], ast.Name(expr.attr), depth + 1) if hit and hit[0] == "mod" and loaded(hit[1]) else None
        parts = None
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
            parts = [expr.left, expr.right]
        elif isinstance(expr, ast.JoinedStr) and not any(
                isinstance(v, ast.FormattedValue) and (v.format_spec or v.conversion != -1) for v in expr.values):
            parts = [v.value if isinstance(v, ast.FormattedValue) else v for v in expr.values]
        if parts is None:
            return None
        got = [text(f, x, depth + 1) for x in parts]
        return None if None in got else "".join(got)

    def prefix_arg(f: Path, call: ast.Call, name: str) -> tuple:
        """(prefix, known). Prefix None = not given; known False = given, but only decided at run time."""
        expr = _kw(call, name)
        if expr is None or (isinstance(expr, ast.Constant) and expr.value is None):
            return None, True
        value = text(f, expr)
        return value, value is not None

    for f, tree in files:
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and len(node.targets) == 1 \
                    and isinstance(node.targets[0], ast.Name):
                cname, var = _call_name(node.value), node.targets[0].id
                if cname == "APIRouter":
                    routers[(f, var)] = prefix_arg(f, node.value, "prefix")
                elif cname == "Blueprint":
                    routers[(f, var)] = prefix_arg(f, node.value, "url_prefix")
                    flask_bp.add((f, var))
                elif cname in ("FastAPI", "Flask"):
                    apps.add((f, var))
            if isinstance(node, ast.Call) and _call_name(node) in ("include_router", "register_blueprint") \
                    and node.args and isinstance(node.func, ast.Attribute):
                pref = prefix_arg(f, node, "prefix" if _call_name(node) == "include_router" else "url_prefix")
                includes.append((f, node.func.value, node.args[0], pref))

    def resolve(f: Path, expr, depth=0) -> tuple[Path, str] | None:
        """(file, variable) an expression like `router`, `calendar.router` or `routes.booking.router` refers to."""
        if depth > 5:
            return None
        imp = imports.get(f, {})
        if isinstance(expr, ast.Name):
            if (f, expr.id) in routers or (f, expr.id) in apps:
                return f, expr.id
            hit = imp.get(expr.id)
            if hit and hit[0] == "attr":
                return resolve(hit[1], ast.Name(hit[2]), depth + 1) if loaded(hit[1]) else None
            return None
        if isinstance(expr, ast.Attribute):
            base = _src(expr.value)
            hit = imp.get(base) or imp.get("import:" + base)
            if hit and hit[0] == "mod" and loaded(hit[1]):
                return resolve(hit[1], ast.Name(expr.attr), depth + 1)
        return None

    # parent None: registered on something not traceable, e.g. the `app` argument of `def init_app(app)` -> the root
    parents: dict[tuple[Path, str], list[tuple]] = {}
    for f, pexpr, cexpr, pref in includes:
        child = resolve(f, cexpr)
        if child:
            parents.setdefault(child, []).append((resolve(f, pexpr), pref))

    def combine(node, base: tuple, pref: tuple) -> tuple:
        """(prefix, known) of a router registered with `pref` below `base`. FastAPI adds the registration prefix in
        front of the router's own; in Flask a registration url_prefix (even "") replaces the blueprint's default."""
        own = routers[node]
        if node in flask_bp:
            use = pref if pref[0] is not None else (own[0], own[1] and pref[1])
            return _join(base[0], use[0] or ""), base[1] and use[1]
        return _join(_join(base[0], pref[0] or ""), own[0] or ""), base[1] and pref[1] and own[1]

    def mounts(node, seen=()) -> list[tuple]:
        """All (URL prefix, known) under which a router's own routes are served."""
        if node is None or node in apps:
            return [("", True)]
        if node in seen:
            return []
        return [combine(node, base, pref) for parent, pref in parents.get(node, [])
                for base in mounts(parent, seen + (node,))]

    # fallback when an include could not be traced to its module: match by file stem / name as before
    loose: dict[str, tuple] = {}
    for f, _p, cexpr, pref in includes:
        if resolve(f, cexpr) is None and pref != (None, True):
            target = _src(cexpr)
            loose.setdefault(target.split(".")[0], pref)
            loose[target] = pref

    for f, tree in files:
        rel = str(f.relative_to(repo))
        stem = f.stem
        is_flask_file = "flask" in _read(f)[:4000].lower()
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                    continue
                owner = _src(dec.func.value)
                meth = dec.func.attr
                path = _const(dec.args[0]) if dec.args else _const(_kw(dec, "path") or ast.Constant(None))
                if not isinstance(path, str):
                    continue
                key = resolve(f, dec.func.value)
                if key is None and isinstance(dec.func.value, ast.Name):
                    key = (f, owner)
                if key in apps:
                    prefixes = [("", True)]
                elif key in routers:
                    prefixes = mounts(key) or [combine(key, ("", True), loose.get(stem) or loose.get(f"{stem}.{owner}")
                                                       or loose.get(owner) or (None, True))]
                else:
                    prefixes = [("", True)]
                is_flask = key in flask_bp or is_flask_file
                if meth in HTTP or meth == "api_route":
                    methods = [meth] if meth != "api_route" else [_src(x).strip("'\"") for x in getattr(_kw(dec, "methods"), "elts", [])] or ["get"]
                    fw = "Flask" if is_flask else "FastAPI"
                elif meth == "route":
                    mlist = _kw(dec, "methods")
                    methods = [_const(x) or "GET" for x in mlist.elts] if isinstance(mlist, (ast.List, ast.Tuple)) else ["GET"]
                    fw = "Flask"
                else:
                    continue
                for prefix, known in dict.fromkeys(prefixes):
                    full = _py_join(prefix, path) if prefix.strip("/") else path
                    for m in methods:
                        ep = _flask_ep(m, full, rel, node) if fw == "Flask" and meth == "route" \
                            else _fastapi_ep(m, full, rel, node, dec, models, fw)
                        if not known:
                            ep["estimated"] = True
                            ep["notes"].append("경로 앞부분이 실행할 때 정해져 코드로 확정할 수 없음: 경로는 추정")
                        out.append(ep)


def _fastapi_ep(meth, path, rel, fn, dec, models, fw):
    path_params = re.findall(r"[{<](?:\w+:)?(\w+)[}>]", path)
    query, body = [], []
    args = fn.args.args + fn.args.kwonlyargs
    defaults = [None] * (len(fn.args.args) - len(fn.args.defaults)) + list(fn.args.defaults) + list(fn.args.kw_defaults)
    for a, d in zip(args, defaults):
        if a.arg in ("self", "request", "req", "db", "session", "response", "background_tasks"):
            continue
        ann = _src(a.annotation) if a.annotation is not None else ""
        dsrc = _src(d) if d is not None else ""
        if "Depends" in dsrc or ann in ("Request", "Response", "Session", "AsyncSession", "BackgroundTasks"):
            continue
        if a.arg in path_params:
            continue
        if ann in models:
            body.append(f"{ann} {{ " + ", ".join(models[ann]) + " }")
        elif "Body(" in dsrc or "Form(" in dsrc or "File(" in dsrc or ann in ("UploadFile",):
            body.append(f"{a.arg}: {ann or '?'}")
        else:
            query.append(f"{a.arg}: {ann or '?'}" + (" (선택)" if d is not None else ""))
    if fw == "Flask":
        query, body = [], []
        q2, b2 = _flask_usage(fn)
        query, body = q2, b2
    resp = ""
    rm = _kw(dec, "response_model")
    if rm is not None:
        name = _src(rm)
        base = re.sub(r"^(List|list)\[(\w+)\]$", r"\2", name)
        resp = f"{name}" + (f" {{ {', '.join(models[base])} }}" if base in models else "")
    elif fn.returns is not None:
        resp = _src(fn.returns)
    elif _kw(dec, "response_class") is not None:
        resp = _src(_kw(dec, "response_class")).replace("Response", " 응답").strip()
    sc = _const(_kw(dec, "status_code"))
    notes = [f"응답 상태 코드 {sc}"] if sc else []
    return _ep(meth, path, f"{rel}:{fn.lineno}", fw, fn.name, path_params, query, body, resp, notes,
               estimated=fw == "Flask" and bool(query or body))


def _flask_usage(fn):
    query, body = [], []
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args:
            base = _src(n.func.value)
            key = _const(n.args[0])
            if isinstance(key, str):
                if base.endswith("args"):
                    query.append(f"{key} (추정)")
                elif base.endswith(("json", "form", "get_json()")):
                    body.append(f"{key} (추정)")
        if isinstance(n, ast.Subscript):
            base = _src(n.value)
            key = _const(n.slice) if isinstance(n.slice, ast.Constant) else None
            if isinstance(key, str):
                if base.endswith("args"):
                    query.append(f"{key} (추정)")
                elif base.endswith(("json", "form", "get_json()")) or base == "data":
                    body.append(f"{key} (추정)")
    return sorted(set(query)), sorted(set(body))


def _flask_ep(meth, path, rel, fn):
    q, b = _flask_usage(fn)
    resp = ""
    src = _src(fn)
    if "jsonify(" in src:
        resp = "JSON (jsonify)"
    elif "render_template(" in src:
        m = re.search(r"render_template\(\s*['\"]([^'\"]+)", src)
        resp = f"HTML 페이지 ({m.group(1)})" if m else "HTML 페이지"
    return _ep(meth, path, f"{rel}:{fn.lineno}", "Flask", fn.name, None, q, b, resp, estimated=bool(q or b))


def _django_api(repo: Path, out: list):
    urls = {f: _read(f) for f in iter_files(repo, ("urls.py",), max_files=200)}
    if not urls:
        return
    by_module = {}
    for f in urls:
        rel = f.relative_to(repo).with_suffix("")
        by_module[".".join(rel.parts)] = f
        by_module[".".join(rel.parts[-2:])] = f

    def walk(f: Path, prefix: str, depth=0):
        if depth > 4:
            return
        try:
            tree = ast.parse(urls[f])
        except SyntaxError:
            return
        rel = str(f.relative_to(repo))
        routers = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_name(node) == "register" and len(node.args) >= 2:
                r = _const(node.args[0])
                if isinstance(r, str):
                    routers.setdefault(_src(node.func.value), []).append((r, _src(node.args[1]), node.lineno))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and _call_name(node) in ("path", "re_path", "url") and node.args):
                continue
            route = _const(node.args[0])
            if not isinstance(route, str):
                continue
            route = route.lstrip("^").rstrip("$")
            target = node.args[1] if len(node.args) > 1 else None
            full = _join(prefix, route)
            if isinstance(target, ast.Call) and _call_name(target) == "include":
                arg = target.args[0] if target.args else None
                mod = _const(arg)
                if isinstance(mod, str) and mod in by_module:
                    walk(by_module[mod], full, depth + 1)
                elif arg is not None and _src(arg).endswith(".urls"):
                    rname = _src(arg).split(".")[0]
                    for r, view, ln in routers.get(rname, []):
                        for m, suffix in (("GET", ""), ("POST", ""), ("GET", "{id}/"), ("PUT", "{id}/"),
                                          ("PATCH", "{id}/"), ("DELETE", "{id}/")):
                            out.append(_ep(m, _join(full, r + "/" + suffix), f"{rel}:{ln}", "Django REST framework",
                                           view, notes=["ViewSet 기본 동작(목록·생성·조회·수정·삭제)으로 추정"], estimated=True))
                continue
            view = _src(target) if target is not None else ""
            methods = _django_view_methods(repo, view)
            for m in methods or ["GET"]:
                out.append(_ep(m, re.sub(r"<(?:\w+:)?(\w+)>", r"{\1}", full), f"{rel}:{node.lineno}", "Django", view,
                               notes=[] if methods else ["메서드 정의를 찾지 못해 GET으로 추정"],
                               estimated=not methods))

    roots = [f for f in urls if (f.parent / "settings.py").exists() or (f.parent / "wsgi.py").exists()] or list(urls)[:1]
    for r in roots:
        walk(r, "")


def _django_view_methods(repo: Path, view: str) -> list[str]:
    name = view.split(".")[-1].replace(".as_view()", "").replace("as_view()", "").rstrip(".")
    name = re.sub(r"\.as_view\(.*\)$", "", view).split(".")[-1]
    for f in iter_files(repo, ("views.py",), max_files=200):
        text = _read(f)
        m = re.search(r"@api_view\(\s*\[([^\]]*)\]\s*\)\s*\n\s*def\s+" + re.escape(name) + r"\b", text)
        if m:
            return [x.strip("'\" ").upper() for x in m.group(1).split(",") if x.strip()]
        cm = re.search(r"class\s+" + re.escape(name) + r"\b[^:]*:(.*?)(?=\nclass\s|\Z)", text, re.S)
        if cm:
            ms = [x.upper() for x in re.findall(r"def\s+(get|post|put|patch|delete)\s*\(", cm.group(1))]
            if ms:
                return ms
            if "ModelViewSet" in text[cm.start():cm.start() + 200] or "CreateAPIView" in cm.group(0)[:200]:
                return []
    return []


# ------------------------------------------------------------------ JavaScript / TypeScript
JS_ROUTE = re.compile(r"\b(\w+)\s*\.\s*(get|post|put|patch|delete|all)\s*\(\s*(['\"`])([^'\"`]*)\3")


def _js_usage(handler_text: str):
    body, query, params = set(), set(), set()
    for kind, store in (("body", body), ("query", query), ("params", params)):
        for m in re.finditer(r"req(?:uest)?\." + kind + r"\.(\w+)", handler_text):
            store.add(m.group(1))
        for m in re.finditer(r"\{([^{}]*)\}\s*=\s*req(?:uest)?\." + kind + r"\b", handler_text):
            for k in m.group(1).split(","):
                k = k.split(":")[0].split("=")[0].strip()
                if re.match(r"^\w+$", k):
                    store.add(k)
    status = sorted(set(re.findall(r"\.status\(\s*(\d{3})\s*\)", handler_text)))
    resp = ""
    if re.search(r"\bres\.(?:status\([^)]*\)\.)?json\(", handler_text) or "ctx.body" in handler_text:
        resp = "JSON"
    elif "res.render(" in handler_text:
        resp = "HTML 페이지(render)"
    elif "res.send" in handler_text:
        resp = "텍스트/데이터(res.send)"
    return sorted(body), sorted(query), sorted(params), status, resp


def _resolve_import(f: Path, spec: str) -> Path | None:
    if not spec.startswith("."):
        return None
    base = (f.parent / spec).resolve()
    for cand in (base, *(base.with_suffix(e) for e in JS_EXTS), *(base / ("index" + e) for e in JS_EXTS)):
        if cand.is_file():
            return cand
    return None


def _express_api(repo: Path, files: dict[Path, str], out: list):
    # mount prefixes: app.use('/api/users', usersRouter) where usersRouter = require('./routes/users')
    mounts: dict[Path, list[str]] = {}
    for f, text in files.items():
        imports = {}
        for m in re.finditer(r"(?:const|let|var)\s+(\w+)\s*=\s*require\(\s*['\"]([^'\"]+)['\"]\s*\)", text):
            imports[m.group(1)] = m.group(2)
        for m in re.finditer(r"import\s+(\w+)\s+from\s+['\"]([^'\"]+)['\"]", text):
            imports[m.group(1)] = m.group(2)
        for m in re.finditer(r"\.use\(\s*['\"`]([^'\"`]+)['\"`]\s*,\s*(?:[\w.]+\s*,\s*)*(?:require\(\s*['\"]([^'\"]+)['\"]\s*\)|(\w+))\s*\)", text):
            prefix, req_spec, var = m.groups()
            spec = req_spec or imports.get(var or "")
            target = _resolve_import(f, spec) if spec else None
            if target is not None:
                mounts.setdefault(target, []).append(prefix)
    # nested mounts (router.use('/x', sub) inside a mounted router): one level
    for f in list(mounts):
        pass
    for f, text in files.items():
        if not re.search(r"\b(express|Router|koa-router|@koa/router|fastify|hono)\b", text) and not JS_ROUTE.search(text):
            continue
        if not re.search(r"(express|Router\(|koa|fastify|hono|app\s*=)", text):
            continue
        rel = str(f.relative_to(repo))
        prefixes = mounts.get(f.resolve(), [""]) or [""]
        positions = [(m.start(), m) for m in JS_ROUTE.finditer(text)]
        for idx, (pos, m) in enumerate(positions):
            var, meth, _q, path = m.groups()
            if var in ("axios", "http", "https", "fetch", "request", "superagent", "api", "client", "instance",
                       "localStorage", "sessionStorage", "map", "params", "searchParams", "headers", "cache",
                       "redis", "store", "config", "settings", "formData", "cookies", "url", "_", "lodash", "this", "res", "req"):
                continue
            if not path.startswith("/") and path != "*":
                continue
            end = positions[idx + 1][0] if idx + 1 < len(positions) else min(len(text), pos + 4000)
            b, q, prm, status, resp = _js_usage(text[pos:end])
            for pre in prefixes:
                full = _join(pre, path) if pre else path
                out.append(_ep("ALL" if meth == "all" else meth, full, f"{rel}:{_line(text, pos)}",
                               "Express" if "express" in text else "Node.js", "", None, [x + " (추정)" for x in q],
                               [x + " (추정)" for x in b], resp, [f"응답 상태 코드 {', '.join(status)}"] if status else [],
                               estimated=bool(q or b)))
        for m in re.finditer(r"\b(\w+)\s*\.\s*route\s*\(\s*(['\"`])([^'\"`]+)\2\s*\)", text):
            path = m.group(3)
            i = m.end()
            while True:
                cm = re.compile(r"\s*\.\s*(get|post|put|patch|delete|all)\s*\(").match(text, i)
                if not cm:
                    break
                close = _match_brace(text, cm.end() - 1, "(", ")")
                if close < 0:
                    break
                b, q, prm, status, resp = _js_usage(text[cm.end():close])
                for pre in prefixes:
                    out.append(_ep("ALL" if cm.group(1) == "all" else cm.group(1), _join(pre, path) if pre else path,
                                   f"{rel}:{_line(text, m.start())}", "Express", "", None, [x + " (추정)" for x in q],
                                   [x + " (추정)" for x in b], resp, estimated=bool(q or b)))
                i = close + 1


def _nest_api(repo: Path, files: dict[Path, str], out: list):
    for f, text in files.items():
        if "@Controller" not in text:
            continue
        rel = str(f.relative_to(repo))
        for cm in re.finditer(r"@Controller\(\s*(?:['\"`]([^'\"`]*)['\"`])?[^)]*\)", text):
            prefix = cm.group(1) or ""
            nxt = text.find("@Controller", cm.end())
            seg = text[cm.end(): nxt if nxt > 0 else len(text)]
            for mm in re.finditer(r"@(Get|Post|Put|Patch|Delete)\(\s*(?:['\"`]([^'\"`]*)['\"`])?\s*\)\s*(?:@\w+\([^)]*\)\s*)*(?:async\s+)?(\w+)\s*\(([^)]*)\)", seg):
                meth, path, name, args = mm.groups()
                body = re.findall(r"@Body\(\)\s*\w+\s*:\s*(\w+)", args)
                query = re.findall(r"@Query\(\s*['\"](\w+)", args)
                out.append(_ep(meth, _join(prefix, path or ""), f"{rel}:{_line(text, cm.end() + mm.start())}", "NestJS",
                               name, None, query, body))


def _next_api(repo: Path, out: list):
    for f in iter_files(repo, JS_EXTS, max_files=5000):
        parts = f.relative_to(repo).parts
        if "api" not in parts:
            continue
        rel = str(f.relative_to(repo))
        text = _read(f)
        if "pages" in parts and parts.index("api") == parts.index("pages") + 1:
            sub = parts[parts.index("api") + 1:]
            route = "/api/" + "/".join(sub)
            route = re.sub(r"\.(js|jsx|ts|tsx|mjs)$", "", route).replace("/index", "")
            route = re.sub(r"\[\.\.\.(\w+)\]", r"{\1*}", route)
            route = re.sub(r"\[(\w+)\]", r"{\1}", route)
            methods = sorted(set(re.findall(r"req\.method\s*===?\s*['\"](\w+)['\"]", text)))
            b, q, _p, status, resp = _js_usage(text)
            for m in methods or ["ALL"]:
                out.append(_ep(m, route, rel, "Next.js API Routes", "", None, [x + " (추정)" for x in q],
                               [x + " (추정)" for x in b], resp,
                               ["메서드 분기 없음: 모든 메서드 처리"] if not methods else [], estimated=not methods))
        elif f.stem == "route" and "app" in parts:
            idx = parts.index("app")
            segs = [s for s in parts[idx + 1:-1] if not (s.startswith("(") and s.endswith(")"))]
            route = "/" + "/".join(segs)
            route = re.sub(r"\[\.\.\.(\w+)\]", r"{\1*}", route)
            route = re.sub(r"\[(\w+)\]", r"{\1}", route)
            for m in re.findall(r"export\s+(?:async\s+)?(?:function|const)\s+(GET|POST|PUT|PATCH|DELETE)\b", text):
                b = re.findall(r"\{([^}]*)\}\s*=\s*await\s+req(?:uest)?\.json\(\)", text)
                fields = [x.strip().split(":")[0] + " (추정)" for x in (b[0].split(",") if b else []) if x.strip()]
                out.append(_ep(m, route, rel, "Next.js Route Handlers", m, None, [], fields,
                               "JSON" if "NextResponse.json" in text or "Response.json" in text else "",
                               estimated=bool(fields)))


# ------------------------------------------------------------------ Spring
SPRING_MAP = re.compile(r"@(Get|Post|Put|Patch|Delete|Request)Mapping\s*(\(([^)]*)\))?")


def _spring_path(args: str) -> list[str]:
    if not args:
        return [""]
    m = re.search(r"(?:value|path)\s*=\s*\{([^}]*)\}", args) or re.search(r"^\s*\{([^}]*)\}", args)
    if m:
        return re.findall(r"\"([^\"]*)\"", m.group(1)) or [""]
    m = re.search(r"(?:value|path)\s*=\s*\"([^\"]*)\"", args) or re.search(r"^\s*\"([^\"]*)\"", args)
    return [m.group(1)] if m else [""]


def _spring_api(repo: Path, out: list):
    for f in iter_files(repo, (".java", ".kt"), max_files=4000):
        text = _read(f)
        if "Controller" not in text or "Mapping" not in text:
            continue
        rel = str(f.relative_to(repo))
        cls = re.search(r"((?:@\w+(?:\([^)]*\))?\s*)+)(?:public\s+)?(?:open\s+)?class\s+(\w+)", text)
        if not cls or "Controller" not in cls.group(1):
            continue
        cm = re.search(r"@RequestMapping\s*\(([^)]*)\)", cls.group(1))
        prefix = _spring_path(cm.group(1))[0] if cm else ""
        body_start = cls.end()
        rest = text[body_start:]
        for m in SPRING_MAP.finditer(rest):
            kind, _p, args = m.group(1), m.group(2), m.group(3) or ""
            if kind == "Request":
                mm = re.findall(r"RequestMethod\.(\w+)", args)
                methods = mm or ["ALL"]
            else:
                methods = [kind.upper()]
            sig = re.search(r"(?:public\s+|fun\s+)?([\w<>?,\s\[\]]+?)\s+(\w+)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)", rest[m.end():m.end() + 800])
            ret, name, params = (sig.groups() if sig else ("", "", ""))
            if "fun " in rest[m.end():m.end() + 200]:
                ks = re.search(r"fun\s+(\w+)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*(?::\s*([\w<>?, ]+))?", rest[m.end():m.end() + 800])
                if ks:
                    name, params, ret = ks.group(1), ks.group(2), ks.group(3) or ""
            body = re.findall(r"@RequestBody\s+(?:@\w+\s+)?(?:final\s+)?(?:(\w+(?:<[^>]*>)?)\s+\w+|\w+\s*:\s*(\w+))", params)
            body = [a or b for a, b in body]
            query = re.findall(r"@RequestParam(?:\([^)]*\))?\s+(?:final\s+)?(?:\w+(?:<[^>]*>)?\s+(\w+)|(\w+)\s*:)", params)
            query = [a or b for a, b in query]
            ret = re.sub(r"\b(public|private|protected|static|final|suspend)\s+", "", ret.strip())
            m2 = re.match(r"^ResponseEntity<(.*)>$", ret)
            if m2:
                ret = m2.group(1)
            for path in _spring_path(args):
                for meth in methods:
                    out.append(_ep(meth, _join(prefix, path), f"{rel}:{_line(text, body_start + m.start())}", "Spring",
                                   name, None, query, body, "" if ret in ("void", "Unit") else ret))


def extract_api(repo: Path) -> list[dict]:
    out: list[dict] = []
    py_files = []
    js_files = {}
    for f in iter_files(repo, (".py",) + JS_EXTS, max_files=6000):
        try:
            if f.stat().st_size > 500_000:
                continue
        except OSError:
            continue
        text = _read(f)
        if f.suffix == ".py":
            if any(k in text for k in ("FastAPI", "APIRouter", "Flask", "Blueprint", "BaseModel",
                                         "include_router", "register_blueprint")):
                try:
                    py_files.append((f, ast.parse(text)))
                except SyntaxError:
                    pass
        else:
            if any(f".{m}(" in text for m in HTTP) or "@Controller" in text or ".route(" in text or ".use(" in text:
                js_files[f] = text
    for fn, args in ((_py_api, (repo, py_files, out)), (_django_api, (repo, out)),
                     (_express_api, (repo, {k: v for k, v in js_files.items() if "@Controller" not in v}, out)),
                     (_nest_api, (repo, js_files, out)), (_next_api, (repo, out)), (_spring_api, (repo, out))):
        try:
            fn(*args)
        except Exception:  # noqa: BLE001
            continue
    seen, uniq = set(), []
    for e in out:
        e["path"] = re.sub(r"/+", "/", e["path"]) or "/"
        k = (e["method"], e["path"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(e)
    return sorted(uniq, key=lambda e: (e["path"], HTTP.index(e["method"].lower()) if e["method"].lower() in HTTP else 9))


# ------------------------------------------------------------------ frontend page routes (IA)
def _uses(repo: Path, dep: str) -> bool:
    for f in iter_files(repo, ("package.json",), max_files=50):
        if f'"{dep}"' in _read(f):
            return True
    return False


def _crossplatform_shell(manifest: Path, repo: Path) -> bool:
    """True when the manifest sits in the android/ host folder of a Flutter or React Native project."""
    d = manifest.parent
    while d != repo and repo in d.parents:
        if d.name == "android" and ((d.parent / "pubspec.yaml").exists() or (d.parent / "package.json").exists()):
            return True
        d = d.parent
    return False


def extract_pages(repo: Path) -> list[dict]:
    pages: list[dict] = []
    is_next = _uses(repo, "next")
    is_expo_router = _uses(repo, "expo-router")

    def add(path, source, kind, name=""):
        if not any(p["path"] == path and p["kind"] == kind for p in pages):
            pages.append({"path": path, "source": source, "kind": kind, "name": name})

    for f in iter_files(repo, JS_EXTS + (".vue", ".dart", ".kt", ".xml", ".html"), max_files=6000):
        rel = str(f.relative_to(repo))
        parts = f.relative_to(repo).parts
        if f.suffix in JS_EXTS + (".vue",):
            text = _read(f)
            for m in re.finditer(r"<Route\s[^>]*?path\s*=\s*[{]?['\"`]([^'\"`]+)['\"`]", text):
                add(m.group(1) if m.group(1).startswith("/") else "/" + m.group(1), f"{rel}:{_line(text, m.start())}", "React Router")
            if "createBrowserRouter" in text or "createRouter" in text or "routes" in text:
                for m in re.finditer(r"\{\s*path\s*:\s*['\"`]([^'\"`]+)['\"`]", text):
                    if "vue-router" in text or "createRouter" in text:
                        add(m.group(1), f"{rel}:{_line(text, m.start())}", "Vue Router")
                    elif "react-router" in text:
                        add(m.group(1) if m.group(1).startswith("/") else "/" + m.group(1), f"{rel}:{_line(text, m.start())}", "React Router")
            # Next.js pages/ and app/ routers, Expo Router app/
            if is_next and "pages" in parts and "api" not in parts and f.suffix in JS_EXTS and not f.stem.startswith("_"):
                i = parts.index("pages")
                if i <= 2:
                    route = "/" + "/".join(parts[i + 1:-1] + ((f.stem,) if f.stem != "index" else ()))
                    add(re.sub(r"\[(\w+)\]", r"{\1}", route), rel, "Next.js pages")
            if is_next and f.stem == "page" and "app" in parts:
                i = parts.index("app")
                segs = [s for s in parts[i + 1:-1] if not (s.startswith("(") and s.endswith(")"))]
                add(re.sub(r"\[(\w+)\]", r"{\1}", "/" + "/".join(segs)), rel, "Next.js app")
            if is_expo_router and "app" in parts and f.suffix in (".tsx", ".jsx", ".js") \
                    and not f.stem.startswith("_") and f.stem not in ("page", "layout", "route"):
                i = parts.index("app")
                segs = [s for s in parts[i + 1:-1] if not (s.startswith("(") and s.endswith(")"))]
                add(re.sub(r"\[(\w+)\]", r"{\1}", "/" + "/".join(segs + ([f.stem] if f.stem != "index" else []))), rel, "Expo Router")
        elif f.suffix == ".dart":
            text = _read(f)
            for m in re.finditer(r"GoRoute\(\s*(?:name\s*:\s*['\"][^'\"]*['\"]\s*,\s*)?path\s*:\s*['\"]([^'\"]+)['\"]", text):
                add(m.group(1), f"{rel}:{_line(text, m.start())}", "go_router")
            for m in re.finditer(r"['\"](/[\w/-]*)['\"]\s*:\s*\(\s*(?:context|_|ctx)\s*\)\s*=>\s*(?:const\s+)?(\w+)", text):
                add(m.group(1), f"{rel}:{_line(text, m.start())}", "Flutter routes", m.group(2))
            for m in re.finditer(r"class\s+(\w+(?:Screen|Page|View))\s+extends\s+(?:Stateless|Stateful)Widget", text):
                add(m.group(1), f"{rel}:{_line(text, m.start())}", "Flutter 화면 위젯", m.group(1))
        elif f.name == "AndroidManifest.xml":
            if _crossplatform_shell(f, repo):
                continue  # Flutter/React Native generated android/ shell, not a screen of the app
            text = _read(f)
            for m in re.finditer(r"<activity[^>]*android:name\s*=\s*\"([^\"]+)\"", text):
                add(m.group(1).split(".")[-1], f"{rel}:{_line(text, m.start())}", "Android Activity", m.group(1))
        elif f.suffix == ".kt":
            text = _read(f)
            for m in re.finditer(r"\bcomposable\(\s*(?:route\s*=\s*)?['\"]([^'\"]+)['\"]", text):
                add(m.group(1), f"{rel}:{_line(text, m.start())}", "Compose Navigation")
    return pages[:80]
