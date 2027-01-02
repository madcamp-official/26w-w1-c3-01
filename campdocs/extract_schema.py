"""DB schema straight from code: ORM models, schema files and migrations. Nothing is invented:
every table/field carries the file it came from; anything guessed is flagged `estimated`."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .detect import iter_files, _read

CODE_EXTS = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".kt", ".prisma", ".sql", ".dart")


def _rel(repo: Path, f: Path) -> str:
    return str(f.relative_to(repo))


class Schema:
    def __init__(self):
        self.tables: dict[str, dict] = {}
        self.relations: list[dict] = []
        self.excluded: list[dict] = []   # definitions that are not the real DB (test, example, duplicate)

    def table(self, name: str, kind: str, source: str, orm: str, estimated=False, redefine=False) -> dict:
        """`redefine`: a full CREATE TABLE statement. If another file already created the table, the later
        definition replaces it (it is the newer one in migration order) and the earlier one is listed as a duplicate."""
        name = _ident(name)
        key = name.lower()
        t = self.tables.get(key)
        if t is not None and redefine and t.get("_created_in") and t["_created_in"] != source.rsplit(":", 1)[0]:
            self.excluded.append({"name": t["name"], "source": t["sources"][0], "kind": "duplicate",
                                  "reason": f"중복 정의 — 같은 이름의 테이블을 `{source}`에서 다시 정의해 그 정의를 실제 테이블로 사용"})
            del self.tables[key]
            t = None
        if t is None:
            t = {"name": name, "kind": kind, "sources": [source], "orm": orm, "fields": [], "estimated": estimated,
                 "fks": [], "indexes": [], "constraints": []}
            if redefine:
                t["_created_in"] = source.rsplit(":", 1)[0]
            self.tables[key] = t
        else:
            if source not in t["sources"]:
                t["sources"].append(source)
            if not estimated:
                t["estimated"] = False
        return t

    @staticmethod
    def field(t: dict, name: str, typ: str, pk=False, fk=None, unique=False, nullable=None, note="", estimated=False,
              source=None, default=None, checks=None):
        for f in t["fields"]:
            if f["name"] == name:
                if fk and not f["fk"]:
                    f["fk"] = fk
                if unique and not f.get("unique"):
                    f["unique"] = True
                if nullable is not None and f.get("nullable") is None:
                    f["nullable"] = nullable
                return f
        f = {"name": name, "type": typ or "?", "pk": pk, "fk": fk, "unique": unique, "nullable": nullable,
             "note": note, "estimated": estimated, "source": source, "default": default, "checks": checks or []}
        t["fields"].append(f)
        return f

    @staticmethod
    def add_fk(t: dict, cols: list[str], target: str, target_cols: list[str], source: str, on_delete: str = ""):
        cols = [_ident(c) for c in cols]
        target_cols = [_ident(c) for c in (target_cols or [])] or ["id"] * len(cols)
        for fk in t.setdefault("fks", []):
            if fk["columns"] == cols:
                fk.update(ref_table=_ident(target), ref_columns=target_cols)
                return fk
        fk = {"columns": cols, "ref_table": _ident(target), "ref_columns": target_cols, "source": source,
              "on_delete": on_delete}
        t["fks"].append(fk)
        return fk

    # -- changes made by later migrations (applied in migration order)
    def find(self, name: str) -> dict | None:
        return self.tables.get(_ident(name).lower())

    def drop_table(self, name: str):
        self.tables.pop(_ident(name).lower(), None)

    def rename_table(self, old: str, new: str):
        t = self.tables.pop(_ident(old).lower(), None)
        if t is None:
            return
        t["name"] = _ident(new)
        cur = self.tables.get(t["name"].lower())
        if cur:
            for f in t["fields"]:
                self.field(cur, **{k: f[k] for k in ("name", "type", "pk", "fk", "unique", "nullable", "note")})
        else:
            self.tables[t["name"].lower()] = t

    def drop_field(self, table: str, name: str):
        t = self.find(table)
        if t:
            t["fields"] = [f for f in t["fields"] if f["name"] != _ident(name)]

    def rename_field(self, table: str, old: str, new: str):
        t = self.find(table)
        if t:
            for f in t["fields"]:
                if f["name"] == _ident(old):
                    f["name"] = _ident(new)

    def alter_field(self, table: str, name: str, typ: str | None = None, nullable=None):
        t = self.find(table)
        if t:
            for f in t["fields"]:
                if f["name"] == _ident(name):
                    if typ:
                        f["type"] = typ
                    if nullable is not None:
                        f["nullable"] = nullable

    def set_fk(self, table: str, cols: list[str], target: str, target_cols: list[str], source: str = "",
               on_delete: str = ""):
        t = self.find(table)
        if t:
            for c, tc in zip(cols, target_cols or ["id"] * len(cols)):
                for f in t["fields"]:
                    if f["name"] == _ident(c):
                        f["fk"] = f"{_ident(target)}.{_ident(tc)}"
            self.add_fk(t, cols, target, target_cols, source or t["sources"][-1], on_delete)

    def relate(self, a: str, b: str, kind: str, via: str = "", estimated=False):
        for r in self.relations:
            if {r["from"].lower(), r["to"].lower()} == {a.lower(), b.lower()} and r["via"] == via:
                return
        self.relations.append({"from": a, "to": b, "type": kind, "via": via, "estimated": estimated})

    def finish(self) -> dict:
        names = {k: t["name"] for k, t in self.tables.items()}
        undefined: dict[str, str] = {}
        for t in self.tables.values():
            t.pop("_created_in", None)
            t.setdefault("fks", [])
            t.setdefault("indexes", [])
            t.setdefault("constraints", [])
            in_fk = {c for fk in t["fks"] for c in fk["columns"]}
            for f in t["fields"]:
                f.setdefault("source", None)
                f["source"] = f["source"] or t["sources"][0]
                f.setdefault("default", None)
                f.setdefault("checks", [])
                if f["fk"] and f["name"] not in in_fk:
                    tgt, _, col = f["fk"].partition(".")
                    t["fks"].append({"columns": [f["name"]], "ref_table": _ident(tgt), "ref_columns": [col or "id"],
                                     "source": f["source"], "on_delete": ""})
            for fk in t["fks"]:
                tn = _match_table(fk["ref_table"], names)
                fk["ref_table_resolved"] = tn
                if not tn:
                    undefined.setdefault(fk["ref_table"], f"{t['name']}.{','.join(fk['columns'])}")
            # a `<table>_id` column without any constraint: a reference the code implies but does not enforce
            for f in t["fields"]:
                if f["fk"] or f["pk"] or f["name"] in in_fk:
                    continue
                m = re.fullmatch(r"(\w+?)_?(?:id|Id|ID)", f["name"])
                if not m or t.get("kind") == "collection":
                    continue
                tn = _match_table(m.group(1), names)
                if tn and tn.lower() != t["name"].lower():
                    t.setdefault("inferred_refs", []).append({"columns": [f["name"]], "ref_table": tn,
                                                              "ref_columns": ["id"], "source": f["source"]})
        # resolve FK targets to known table names (users.id -> users)
        for t in self.tables.values():
            for f in t["fields"]:
                if f["fk"]:
                    target = f["fk"].split(".")[0]
                    tn = _match_table(target, names)
                    if tn:
                        self.relate(t["name"], tn, "N:1", f["name"])
        rels = []
        for r in self.relations:
            a = _match_table(r["from"], names)
            b = _match_table(r["to"], names)
            if a and b:
                rels.append({**r, "from": a, "to": b})
        # keep only one entry per pair+via, prefer the non-estimated N:1 view
        uniq, seen = [], set()
        strong = {frozenset((r["from"], r["to"])) for r in rels if r["type"] in ("N:1", "1:1", "N:M")}
        for r in sorted(rels, key=lambda r: (r["estimated"], r["type"] != "N:1", not str(r["via"]).lower().endswith("id"))):
            pair = frozenset((r["from"], r["to"]))
            if r["type"] in ("1:N", "관계") and pair in strong:
                continue  # the other side of an FK we already show
            k = (pair, r["type"]) if r["type"] in ("N:1", "1:1") else (pair, r["via"] or r["type"])
            if k in seen:
                continue
            seen.add(k)
            uniq.append(r)
        return {"tables": sorted(self.tables.values(), key=lambda t: t["name"].lower()), "relations": uniq,
                "excluded": self.excluded, "undefined_refs": [{"name": k, "from": v} for k, v in sorted(undefined.items())]}


def _ident(name: str) -> str:
    """Bare identifier: strips quotes and a schema prefix (public."User" -> User)."""
    n = (name or "").strip().strip(";")
    n = re.split(r"\.(?=[`\"\[]?\w+[`\"\]]?$)", n)[-1] if "." in n else n
    return n.strip("`\"[]' ")


def _natural(path: str):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", path)]


def _match_table(name: str, names: dict[str, str]) -> str | None:
    n = name.strip("'\"").lower()
    for cand in (n, n + "s", n.rstrip("s"), n + "es", re.sub(r"ies$", "y", n), re.sub(r"y$", "ies", n),
                 n.replace("_", "")):
        if cand in names:
            return names[cand]
    for k, v in names.items():
        if k.replace("_", "") == n.replace("_", ""):
            return v
    return None


# ------------------------------------------------------------------ Python (AST)
def _src(node) -> str:
    try:
        return ast.unparse(node)
    except Exception:
        return "?"


def _call_name(node) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _kw(call: ast.Call, name: str):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _const(node):
    return node.value if isinstance(node, ast.Constant) else None


SA_TYPES = {"Integer", "String", "Text", "Boolean", "DateTime", "Date", "Float", "Numeric", "JSON", "BigInteger",
            "SmallInteger", "Enum", "LargeBinary", "Time", "Interval", "UUID", "ARRAY", "JSONB", "Uuid", "Double"}


def _py_schema(repo: Path, f: Path, tree: ast.AST, sc: Schema):
    rel = _rel(repo, f)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            bases = [_src(b) for b in node.bases]
            body_assign = {}
            tablename = None
            is_sqlmodel = any("SQLModel" in b for b in bases) and any(
                k.arg == "table" and _const(k.value) is True for k in node.keywords)
            is_django = any(b.endswith("models.Model") or b == "Model" and "django" in _read(f)[:3000] for b in bases)
            for st in node.body:
                if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name):
                    if st.targets[0].id == "__tablename__":
                        tablename = _const(st.value)
                    else:
                        body_assign[st.targets[0].id] = (st.value, None, st.lineno)
                elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                    body_assign[st.target.id] = (st.value, st.annotation, st.lineno)
            if tablename or is_sqlmodel:
                name = tablename or node.name.lower()
                t = sc.table(name, "table", f"{rel}:{node.lineno}", "SQLAlchemy" if tablename else "SQLModel")
                t["model"] = node.name
                for fname, (val, ann, _ln) in body_assign.items():
                    _sa_field(sc, t, fname, val, ann, is_sqlmodel)
            elif is_django:
                db_table = None
                for st in node.body:
                    if isinstance(st, ast.ClassDef) and st.name == "Meta":
                        for m in st.body:
                            if isinstance(m, ast.Assign) and _src(m.targets[0]) == "db_table":
                                db_table = _const(m.value)
                        if any(isinstance(m, ast.Assign) and _src(m.targets[0]) == "abstract" and _const(m.value) is True for m in st.body):
                            db_table = "__abstract__"
                if db_table == "__abstract__":
                    continue
                t = sc.table(db_table or node.name, "table", f"{rel}:{node.lineno}", "Django")
                t["model"] = node.name
                sc.field(t, "id", "AutoField", pk=True, note="Django 자동 기본키")
                for fname, (val, _ann, _ln) in body_assign.items():
                    if not isinstance(val, ast.Call):
                        continue
                    ctype = _call_name(val)
                    if not ctype.endswith("Field") and ctype not in ("ForeignKey", "OneToOneField", "ManyToManyField"):
                        continue
                    if ctype in ("ForeignKey", "OneToOneField"):
                        target = _src(val.args[0]).strip("'\"") if val.args else _src(_kw(val, "to") or ast.Constant("?"))
                        target = target.split(".")[-1]
                        sc.field(t, fname + "_id", ctype, fk=f"{target}.id", unique=ctype == "OneToOneField")
                        sc.relate(t["name"], target, "1:1" if ctype == "OneToOneField" else "N:1", fname + "_id")
                    elif ctype == "ManyToManyField":
                        target = _src(val.args[0]).strip("'\"").split(".")[-1] if val.args else "?"
                        sc.relate(t["name"], target, "N:M", fname)
                        t.setdefault("m2m", []).append({"name": fname, "to": target})
                    else:
                        pk = _const(_kw(val, "primary_key")) is True
                        nullable = _const(_kw(val, "null"))
                        ml = _const(_kw(val, "max_length"))
                        typ = ctype + (f"({ml})" if ml else "")
                        sc.field(t, fname, typ, pk=pk, unique=_const(_kw(val, "unique")) is True,
                                 nullable=nullable if nullable is not None else False)


ALEMBIC_OPS = {"create_table", "add_column", "drop_column", "alter_column", "drop_table", "rename_table",
               "create_foreign_key"}


def _alembic_collect(repo: Path, f: Path, tree: ast.AST) -> dict | None:
    """Schema operations of one migration file, in source order, from upgrade() only (downgrade undoes them)."""
    meta = {}
    for st in tree.body:
        targets = st.targets if isinstance(st, ast.Assign) else [st.target] if isinstance(st, ast.AnnAssign) else []
        for tg in targets:
            if isinstance(tg, ast.Name) and tg.id in ("revision", "down_revision") and st.value is not None:
                v = st.value
                meta[tg.id] = tuple(_const(x) for x in v.elts) if isinstance(v, (ast.Tuple, ast.List)) else _const(v)
    up = next((n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "upgrade"), None)
    root = up if up is not None else tree
    batch = {}
    for n in ast.walk(root):
        if isinstance(n, (ast.With, ast.AsyncWith)):
            for it in n.items:
                if _call_name(it.context_expr) == "batch_alter_table" and isinstance(it.optional_vars, ast.Name) \
                        and it.context_expr.args and isinstance(_const(it.context_expr.args[0]), str):
                    batch[it.optional_vars.id] = _const(it.context_expr.args[0])
    ops = []
    calls = sorted((n for n in ast.walk(root) if isinstance(n, ast.Call)), key=lambda n: (n.lineno, n.col_offset))
    for c in calls:
        name = _call_name(c)
        if name not in ALEMBIC_OPS or not isinstance(c.func, (ast.Attribute, ast.Name)):
            continue
        owner = _src(c.func.value) if isinstance(c.func, ast.Attribute) else ""
        args = list(c.args)
        if owner in batch:
            args = [ast.Constant(batch[owner])] + args
        elif name != "create_table" and owner != "op":
            continue
        ops.append((name, args, c))
    if not ops:
        return None
    return {"file": f, "rel": _rel(repo, f), "revision": meta.get("revision"), "down": meta.get("down_revision"),
            "ops": ops}


def _alembic_apply(migs: list[dict], sc):
    """Apply migrations along the revision chain (filenames are hashes, not an order)."""
    with_rev = {m["revision"]: m for m in migs if isinstance(m.get("revision"), str)}
    order = sorted([m for m in migs if not isinstance(m.get("revision"), str)], key=lambda m: _natural(m["rel"]))
    deps = {}
    for rev, m in with_rev.items():
        d = m["down"]
        deps[rev] = {x for x in (d if isinstance(d, tuple) else (d,)) if x in with_rev}
    done: set = set()
    while len(done) < len(with_rev):
        ready = sorted((r for r in with_rev if r not in done and deps[r] <= done), key=lambda r: _natural(with_rev[r]["rel"]))
        if not ready:  # broken chain: keep the rest in filename order
            ready = sorted((r for r in with_rev if r not in done), key=lambda r: _natural(with_rev[r]["rel"]))
        for r in ready[:1]:
            done.add(r)
            order.append(with_rev[r])
    for m in order:
        for name, args, call in m["ops"]:
            vals = [_const(a) for a in args]
            src = f"{m['rel']}:{call.lineno}"
            if name == "create_table" and vals and isinstance(vals[0], str):
                t = sc.table(vals[0], "table", src, "Alembic 마이그레이션")
                for a in args[1:]:
                    if isinstance(a, ast.Call) and _call_name(a) == "Column" and a.args and isinstance(_const(a.args[0]), str):
                        _sa_column(sc, t, _const(a.args[0]), a, skip_name=True)
            elif name == "add_column" and len(args) >= 2 and isinstance(vals[0], str) and isinstance(args[1], ast.Call) \
                    and args[1].args and isinstance(_const(args[1].args[0]), str):
                t = sc.table(vals[0], "table", src, "Alembic 마이그레이션")
                _sa_column(sc, t, _const(args[1].args[0]), args[1], skip_name=True)
            elif name == "drop_column" and len(vals) >= 2 and all(isinstance(v, str) for v in vals[:2]):
                sc.drop_field(vals[0], vals[1])
            elif name == "alter_column" and len(vals) >= 2 and all(isinstance(v, str) for v in vals[:2]):
                typ = _kw(call, "type_")
                nullable = _const(_kw(call, "nullable"))
                sc.alter_field(vals[0], vals[1], _src(typ).replace("sa.", "") if typ is not None else None, nullable)
                new = _const(_kw(call, "new_column_name"))
                if isinstance(new, str):
                    sc.rename_field(vals[0], vals[1], new)
            elif name == "drop_table" and vals and isinstance(vals[0], str):
                sc.drop_table(vals[0])
            elif name == "rename_table" and len(vals) >= 2 and all(isinstance(v, str) for v in vals[:2]):
                sc.rename_table(vals[0], vals[1])
            elif name == "create_foreign_key" and len(args) >= 5:
                # op.create_foreign_key(name, source, referent, local_cols, remote_cols);
                # batch_op.create_foreign_key(name, referent, local, remote) gets the batch table prepended
                source = args[0] if _is_batch(call) else args[1]
                referent, local, remote = args[2], args[3], args[4]
                if isinstance(_const(source), str) and isinstance(_const(referent), str):
                    sc.set_fk(_const(source), [_const(x) for x in getattr(local, "elts", [])], _const(referent),
                              [_const(x) for x in getattr(remote, "elts", [])])


def _is_batch(call: ast.Call) -> bool:
    return isinstance(call.func, ast.Attribute) and _src(call.func.value) != "op"


def _sa_column(sc, t, fname, call: ast.Call, skip_name=False):
    args = call.args[1:] if skip_name else call.args
    if args and isinstance(_const(args[0]), str) and not skip_name:
        fname = _const(args[0])
        args = args[1:]
    typ, fk = "?", None
    for a in args:
        n = _call_name(a)
        if n == "ForeignKey":
            fk = _const(a.args[0]) if a.args else None
        elif n in SA_TYPES or (isinstance(a, (ast.Name, ast.Attribute, ast.Call)) and typ == "?"):
            typ = _src(a).replace("sa.", "").replace("db.", "")
    pk = _const(_kw(call, "primary_key")) is True
    nullable = _const(_kw(call, "nullable"))
    sc.field(t, fname, typ, pk=pk, fk=fk, unique=_const(_kw(call, "unique")) is True,
             nullable=(not pk) if nullable is None else nullable)


def _sa_field(sc, t, fname, val, ann, is_sqlmodel):
    if isinstance(val, ast.Call):
        cname = _call_name(val)
        if cname in ("Column", "mapped_column"):
            _sa_column(sc, t, fname, val)
            if ann is not None and sc.field(t, fname, "?")["type"] == "?":
                for fld in t["fields"]:
                    if fld["name"] == fname:
                        fld["type"] = _src(ann).replace("Mapped[", "").rstrip("]")
            return
        if cname == "relationship":
            target = _const(val.args[0]) if val.args else None
            if target is None and ann is not None:
                target = re.sub(r"^.*\[|\]$|['\"]", "", _src(ann)).split("[")[-1].strip("]'\" ")
            if target:
                ann_s = _src(ann).lower() if ann is not None else ""
                uselist = _const(_kw(val, "uselist"))
                kind = "1:N" if ("list[" in ann_s or uselist is True) else "관계"
                sc.relate(t["name"], target, kind, fname)
            return
        if cname == "Relationship":
            return
        if is_sqlmodel and cname == "Field":
            fk = _const(_kw(val, "foreign_key"))
            sc.field(t, fname, _src(ann) if ann is not None else "?", pk=_const(_kw(val, "primary_key")) is True, fk=fk)
            return
    if is_sqlmodel and ann is not None:
        a = _src(ann)
        if "Relationship" in _src(val) if val is not None else False:
            return
        if "list[" in a.lower() or "List[" in a:
            return
        sc.field(t, fname, a)
    elif ann is not None and "Mapped[" in _src(ann):
        a = _src(ann).replace("Mapped[", "")[:-1]
        if "list[" in a.lower() or "List[" in a or "'" in a or '"' in a:
            return
        sc.field(t, fname, a)


# ------------------------------------------------------------------ JS / TS helpers
def _match_brace(text: str, start: int, open_ch="{", close_ch="}") -> int:
    depth, i, n = 0, start, len(text)
    quote = None
    while i < n:
        c = text[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        elif c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _split_top(body: str) -> list[str]:
    parts, depth, cur, quote, i = [], 0, [], None, 0
    while i < len(body):
        c = body[i]
        if quote:
            cur.append(c)
            if c == "\\" and i + 1 < len(body):
                cur.append(body[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
            cur.append(c)
        elif body.startswith("//", i):
            j = body.find("\n", i)
            i = len(body) if j < 0 else j
            continue
        elif c in "{[(":
            depth += 1
            cur.append(c)
        elif c in "}])":
            depth -= 1
            cur.append(c)
        elif c == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    if "".join(cur).strip():
        parts.append("".join(cur).strip())
    return parts


def _obj_entries(body: str) -> list[tuple[str, str]]:
    out = []
    for part in _split_top(body):
        m = re.match(r"^\s*['\"]?([A-Za-z_$][\w$]*)['\"]?\s*:\s*(.*)$", part, re.S)
        if m:
            out.append((m.group(1), m.group(2).strip()))
    return out


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _mongoose(repo, f, text, sc):
    rel = _rel(repo, f)
    schemas = {}
    for m in re.finditer(r"(?:const|let|var)\s+(\w+)\s*=\s*new\s+(?:mongoose\.)?Schema\s*(?:<[^>]*>)?\s*\(\s*\{", text):
        start = m.end() - 1
        end = _match_brace(text, start)
        if end > 0:
            schemas[m.group(1)] = (text[start + 1:end], m.start())
    models = re.findall(r"(?:mongoose\.)?model\s*(?:<[^>]*>)?\s*\(\s*['\"](\w+)['\"]\s*,\s*(\w+)", text)
    if not schemas:
        return
    named = {var: name for name, var in models}
    for var, (body, pos) in schemas.items():
        if var not in named and models:
            continue
        name = named.get(var) or re.sub(r"Schema$", "", var).capitalize()
        t = sc.table(name, "collection", f"{rel}:{_line(text, pos)}", "Mongoose", estimated=var not in named)
        sc.field(t, "_id", "ObjectId", pk=True, note="MongoDB 자동 기본키")
        for key, val in _obj_entries(body):
            typ, ref, req, uniq = _mongoose_type(val)
            sc.field(t, key, typ, fk=f"{ref}._id" if ref else None, unique=uniq,
                     nullable=None if req is None else not req)
            if ref:
                sc.relate(t["name"], ref, "1:N" if typ.startswith("[") else "N:1", key)


def _mongoose_type(val: str):
    val = val.strip()
    arr = val.startswith("[")
    inner = val[1:-1].strip() if arr else val
    ref = None
    req = None
    uniq = False
    if inner.startswith("{"):
        body = inner[1:inner.rfind("}")]
        entries = dict(_obj_entries(body))
        typ = entries.get("type", "Object")
        r = entries.get("ref")
        if r:
            ref = r.strip("'\"`")
        if "required" in entries:
            req = not entries["required"].startswith("false")
        uniq = entries.get("unique", "").startswith("true")
        if "type" not in entries:
            typ = "Object"
    else:
        typ = inner or "Mixed"
    typ = typ.replace("mongoose.", "").replace("Schema.Types.", "").replace("Types.", "")
    typ = re.sub(r"\s+", " ", typ)[:40]
    return (f"[{typ}]" if arr else typ), ref, req, uniq


SEQ_TYPE = re.compile(r"(?:DataTypes|Sequelize)\.(\w+)")


def _sequelize(repo, f, text, sc):
    rel = _rel(repo, f)
    found = []
    for m in re.finditer(r"\.define\s*\(\s*['\"](\w+)['\"]\s*,\s*\{", text):
        found.append((m.group(1), m.end() - 1, m.start()))
    for m in re.finditer(r"\b(\w+)\.init\s*\(\s*\{", text):
        if re.search(r"class\s+" + m.group(1) + r"\s+extends\s+(?:Sequelize\.)?Model", text):
            found.append((m.group(1), m.end() - 1, m.start()))
    for name, start, pos in found:
        end = _match_brace(text, start)
        if end < 0:
            continue
        t = sc.table(name, "table", f"{rel}:{_line(text, pos)}", "Sequelize")
        for key, val in _obj_entries(text[start + 1:end]):
            tm = SEQ_TYPE.search(val)
            pk = "primaryKey: true" in val.replace(" ", "").replace("primaryKey:true", "primaryKey: true")
            ref = re.search(r"model\s*:\s*['\"]?(\w+)", val)
            sc.field(t, key, tm.group(1) if tm else "?", pk=pk, fk=f"{ref.group(1)}.id" if ref else None,
                     nullable=False if "allowNull: false" in val or "allowNull:false" in val else None)
        if not any(fl["pk"] for fl in t["fields"]):
            sc.field(t, "id", "INTEGER", pk=True, note="Sequelize 기본 id(자동)", estimated=True)
            t["fields"].insert(0, t["fields"].pop())
    for a, kind, b in re.findall(r"\b(\w+)\.(belongsTo|hasMany|hasOne|belongsToMany)\s*\(\s*(?:models\.)?(\w+)", text):
        sc.relate(a, b, {"belongsTo": "N:1", "hasMany": "1:N", "hasOne": "1:1", "belongsToMany": "N:M"}[kind], kind)


def _decorated_classes(text: str, deco: str):
    """(class_name, body, pos, header) for classes annotated with @deco (TypeORM/JPA/Room).
    Kotlin data classes keep their fields in the constructor and may have no body."""
    for m in re.finditer(r"@" + deco + r"\b(\s*\([^)]*\))?", text):
        cm = re.compile(r"\bclass\s+(\w+)").search(text, m.end())
        if not cm or cm.start() - m.end() > 600:
            continue
        header = text[m.start():cm.start()]
        i = cm.end()
        while i < len(text) and text[i] in " \t\r\n":
            i += 1
        ctor = ""
        if i < len(text) and text[i] == "<":
            j = text.find(">", i)
            i = j + 1 if j > 0 else i
        if i < len(text) and text[i] == "(":
            pend = _match_brace(text, i, "(", ")")
            if pend > 0:
                ctor = text[i + 1:pend]
                i = pend + 1
        brace = text.find("{", i)
        nxt_cls = re.compile(r"\n\s*(?:@\w+|(?:data\s+|abstract\s+|public\s+|open\s+)*class\s)").search(text, i)
        body = ""
        if brace >= 0 and (nxt_cls is None or brace < nxt_cls.start()):
            end = _match_brace(text, brace)
            if end > 0:
                body = text[brace + 1:end]
        yield cm.group(1), ctor + "\n" + body, m.start(), header + (m.group(1) or "")


def _typeorm(repo, f, text, sc):
    rel = _rel(repo, f)
    for cls, body, pos, header in _decorated_classes(text, "Entity"):
        nm = re.search(r"@Entity\s*\(\s*['\"](\w+)['\"]", header) or re.search(r"name\s*:\s*['\"](\w+)['\"]", header)
        t = sc.table(nm.group(1) if nm else cls, "table", f"{rel}:{_line(text, pos)}", "TypeORM")
        t["model"] = cls
        for dm in re.finditer(r"@(\w+)\s*\(([^)]*(?:\([^)]*\)[^)]*)*)\)\s*(?:@\w+\([^)]*\)\s*)*(?:public\s+|private\s+|readonly\s+)*(\w+)[!?]?\s*:\s*([\w<>\[\]| .]+)", body):
            dec, args, name, typ = dm.groups()
            typ = typ.strip()
            if dec in ("PrimaryGeneratedColumn", "PrimaryColumn"):
                sc.field(t, name, typ, pk=True)
            elif dec in ("Column", "CreateDateColumn", "UpdateDateColumn", "DeleteDateColumn"):
                tm = re.search(r"['\"](\w+)['\"]", args) or re.search(r"type\s*:\s*['\"](\w+)", args)
                sc.field(t, name, (tm.group(1) if tm else typ), unique="unique: true" in args,
                         nullable=True if "nullable: true" in args else None)
            elif dec in ("ManyToOne", "OneToOne"):
                tm = re.search(r"=>\s*(\w+)", args)
                if tm:
                    sc.field(t, name + "Id", "FK", fk=f"{tm.group(1)}.id", note="관계 컬럼(TypeORM 기본 이름)", estimated=True)
                    sc.relate(t["name"], tm.group(1), "N:1" if dec == "ManyToOne" else "1:1", name)
            elif dec in ("OneToMany", "ManyToMany"):
                tm = re.search(r"=>\s*(\w+)", args)
                if tm:
                    sc.relate(t["name"], tm.group(1), "1:N" if dec == "OneToMany" else "N:M", name)


JAVA_FIELD = re.compile(r"((?:@\w+(?:\([^)]*\))?\s*)*)(?:private|protected|public)?\s*(?:final\s+)?([\w<>, .?]+?)\s+(\w+)\s*(?:=[^;]*)?;")
KT_FIELD = re.compile(r"((?:@[\w.:]+(?:\([^)]*\))?\s*)*)(?:val|var)\s+(\w+)\s*:\s*([\w<>?, .]+)")


def _jpa(repo, f, text, sc, orm_label):
    rel = _rel(repo, f)
    for cls, body, pos, header in _decorated_classes(text, "Entity"):
        tn = re.search(r"@Table\s*\(\s*(?:name\s*=\s*)?\"(\w+)\"", text[pos:pos + 800]) or \
            re.search(r"tableName\s*=\s*\"(\w+)\"", header)
        t = sc.table(tn.group(1) if tn else cls, "table", f"{rel}:{_line(text, pos)}", orm_label)
        t["model"] = cls
        body_clean = re.sub(r"\{[^{}]*\}", ";", body) if f.suffix == ".java" else body
        if f.suffix == ".kt":
            items = [(a, n, ty) for a, n, ty in KT_FIELD.findall(body)]
        else:
            items = [(a, n, ty) for a, ty, n in JAVA_FIELD.findall(body_clean)]
        for annos, name, typ in items:
            typ = re.sub(r"\b(private|protected|public|final|transient|volatile|lateinit|override)\s+", "", typ.strip().rstrip(","))
            if "static" in typ or name in ("serialVersionUID",):
                continue
            if "@Transient" in annos or "@Ignore" in annos:
                continue
            cm = re.search(r"@Column\s*\([^)]*name\s*=\s*\"(\w+)\"", annos) or re.search(r"@ColumnInfo\s*\([^)]*name\s*=\s*\"(\w+)\"", annos)
            col = cm.group(1) if cm else name
            pk = "@Id" in annos or "@PrimaryKey" in annos or "@EmbeddedId" in annos
            if "@ManyToOne" in annos or "@OneToOne" in annos:
                jc = re.search(r"@JoinColumn\s*\([^)]*name\s*=\s*\"(\w+)\"", annos)
                target = re.sub(r"[?<>].*", "", typ)
                sc.field(t, jc.group(1) if jc else name + "_id", "FK", fk=f"{target}.id",
                         estimated=not jc, note="" if jc else "조인 컬럼 이름 추정")
                sc.relate(t["name"], target, "N:1" if "@ManyToOne" in annos else "1:1", name)
            elif "@OneToMany" in annos or "@ManyToMany" in annos:
                gm = re.search(r"<\s*(\w+)\s*>", typ)
                if gm:
                    sc.relate(t["name"], gm.group(1), "1:N" if "@OneToMany" in annos else "N:M", name)
            else:
                fk = None
                fm = re.search(r"ForeignKey\s*\(\s*entity\s*=\s*(\w+)::class[^)]*childColumns\s*=\s*\[\s*\"(\w+)\"", header)
                if fm and fm.group(2) == col:
                    fk = f"{fm.group(1)}.id"
                sc.field(t, col, typ, pk=pk, fk=fk, unique="unique = true" in annos,
                         nullable=False if "nullable = false" in annos else ("?" in typ if f.suffix == ".kt" else None))
        for fm in re.finditer(r"ForeignKey\s*\(\s*entity\s*=\s*(\w+)::class", header):
            sc.relate(t["name"], fm.group(1), "N:1", "")


def _prisma(repo, f, text, sc):
    rel = _rel(repo, f)
    for m in re.finditer(r"^\s*model\s+(\w+)\s*\{", text, re.M):
        start = m.end() - 1
        end = _match_brace(text, start)
        t = sc.table(m.group(1), "table", f"{rel}:{_line(text, m.start())}", "Prisma")
        mm = re.search(r"@@map\(\s*\"(\w+)\"", text[start:end])
        if mm:
            t["mapped"] = mm.group(1)
        pending = []
        for k, line in enumerate(text[start + 1:end].splitlines()):
            lsrc = f"{rel}:{_line(text, start + 1) + k}"
            line = line.split("//")[0].strip()
            bm = re.match(r"^@@(id|unique|index)\(\s*(?:fields\s*:\s*)?\[([^\]]*)\]", line)
            if bm:
                cols = _cols(bm.group(2))
                if bm.group(1) == "index":
                    t["indexes"].append({"name": "", "columns": cols, "unique": False, "source": lsrc})
                else:
                    t["constraints"].append({"kind": "primary" if bm.group(1) == "id" else "unique", "columns": cols,
                                             "expr": line, "source": lsrc})
                    pending.append((bm.group(1), cols))
                continue
            fm = re.match(r"^(\w+)\s+([\w\[\]?]+)\s*(.*)$", line)
            if not fm or line.startswith("@@"):
                continue
            name, typ, attrs = fm.groups()
            base = typ.rstrip("?[]")
            rm = re.search(r"@relation\(([^)]*)\)", attrs)
            fields_m = re.search(r"fields\s*:\s*\[([^\]]*)\]", rm.group(1)) if rm else None
            if fields_m:
                cols = _cols(fields_m.group(1))
                refs_m = re.search(r"references\s*:\s*\[([^\]]*)\]", rm.group(1))
                refs = _cols(refs_m.group(1)) if refs_m else ["id"] * len(cols)
                od = re.search(r"onDelete\s*:\s*(\w+)", rm.group(1))
                pending.append(("fk", (cols, base, refs, lsrc, od.group(1) if od else "")))
                continue
            if base[:1].isupper() and base not in ("String", "Int", "BigInt", "Float", "Decimal", "Boolean",
                                                    "DateTime", "Json", "Bytes", "Unsupported"):
                continue   # the other side of a relation: no column in this table
            dm = re.search(r"@default\(((?:[^()]|\([^)]*\))*)\)", attrs)
            sc.field(t, name, typ, pk="@id" in attrs, unique="@unique" in attrs, nullable=typ.endswith("?"),
                     source=lsrc, default=dm.group(1) if dm else None)
        for kind, data in pending:
            if kind == "fk":
                cols, base, refs, lsrc, od = data
                for fl in t["fields"]:
                    if fl["name"] in cols:
                        fl["fk"] = f"{base}.{refs[cols.index(fl['name'])]}"
                sc.add_fk(t, cols, base, refs, lsrc, od)
            elif kind == "id":
                for fl in t["fields"]:
                    if fl["name"] in data:
                        fl["pk"], fl["nullable"] = True, False
            elif kind == "unique" and len(data) == 1:
                for fl in t["fields"]:
                    if fl["name"] == data[0]:
                        fl["unique"] = True


SQL_CREATE = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?(?:\w+[`\"\]]?\.)?[`\"\[]?(\w+)[`\"\]]?\s*\(", re.I)


SQL_ID = r"[`\"\[]?(?:\w+[`\"\]]?\.)?[`\"\[]?(\w+)[`\"\]]?"
SQL_STMT = re.compile(r"\b(?:(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?" + SQL_ID + r"\s*\()"
                      r"|(ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?" + SQL_ID + r")"
                      r"|(DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?)"
                      r"|(RENAME\s+TABLE\s+" + SQL_ID + r"\s+TO\s+" + SQL_ID + r")"
                      r"|(CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?)[`\"]?(\w+)[`\"]?\s+ON\s+"
                      r"(?:ONLY\s+)?" + SQL_ID + r"\s*(?:USING\s+\w+\s*)?\(([^;]*?)\)\s*(?:WHERE[^;]*)?;)", re.I)


def _sql_column(sc, t, part: str, src: str | None = None):
    cm = re.match(r"[`\"\[]?(\w+)[`\"\]]?\s+([\w]+(?:\s+(?:VARYING|PRECISION|WITHOUT TIME ZONE|WITH TIME ZONE))?"
                  r"(?:\s*\([^)]*\))?(?:\[\])?)(.*)$", part.strip(), re.S | re.I)
    if not cm:
        return
    name, typ, rest = cm.groups()
    if name.upper() in ("LIKE", "PERIOD"):
        return
    up = rest.upper()
    ref = re.search(r"REFERENCES\s+" + SQL_ID + r"\s*(?:\(\s*[`\"]?(\w+)[`\"]?\s*\))?", rest, re.I)
    pk = "PRIMARY KEY" in up
    dm = re.search(r"\bDEFAULT\s+('(?:[^']|'')*'|\([^)]*\)|[\w.:]+(?:\(\))?)", rest, re.I)
    checks = []
    for ck in re.finditer(r"\bCHECK\s*\(", rest, re.I):
        end = _match_brace(rest, ck.end() - 1, "(", ")")
        if end > 0:
            checks.append(re.sub(r"\s+", " ", rest[ck.start():end + 1]))
    # SQL columns allow NULL unless NOT NULL or PRIMARY KEY says otherwise
    f = sc.field(t, name, typ.upper(), pk=pk, fk=f"{_ident(ref.group(1))}.{ref.group(2) or 'id'}" if ref else None,
                 unique=bool(re.search(r"\bUNIQUE\b", up)), nullable=not ("NOT NULL" in up or pk),
                 source=src, default=dm.group(1) if dm else None, checks=checks)
    if ref:
        od = re.search(r"ON\s+DELETE\s+(CASCADE|SET NULL|RESTRICT|NO ACTION|SET DEFAULT)", rest, re.I)
        sc.add_fk(t, [name], ref.group(1), [ref.group(2) or "id"], src or t["sources"][-1], od.group(1).upper() if od else "")
    return f


def _cols(s: str) -> list[str]:
    return [_ident(c) for c in re.findall(r"[`\"\[]?\w+[`\"\]]?", s) if c.upper() not in ("ASC", "DESC")]


def _sql(repo, f, text, sc, label):
    """CREATE/ALTER/DROP/RENAME statements applied in the order they appear."""
    rel = _rel(repo, f)
    for m in SQL_STMT.finditer(text):
        src = f"{rel}:{_line(text, m.start())}"
        if m.group(1):
            start = m.end() - 1
            end = _match_brace(text, start, "(", ")")
            if end < 0:
                continue
            t = sc.table(m.group(2), "table", src, label, redefine=True)
            semi = text.find(";", end)
            t["sql"] = text[m.start(): (semi + 1) if 0 <= semi < end + 400 else end + 1][:4000]
            body = text[start + 1:end]
            offset = 0
            for raw in _split_top(body):
                pos = body.find(raw[:40], offset)
                offset = pos + 1 if pos >= 0 else offset
                # a column may be preceded by comment lines inside the part: point at the definition itself
                lead = re.match(r"(?:\s*--[^\n]*\n)*\s*", raw)
                psrc = f"{rel}:{_line(text, start + 1 + max(pos, 0) + (lead.end() if lead else 0))}"
                part = re.sub(r"--[^\n]*", "", raw).strip().strip("'\"+ \n")
                if not part:
                    continue
                up = part.upper()
                cname = re.match(r"CONSTRAINT\s+[`\"]?(\w+)[`\"]?\s+", part, re.I)
                body_part = part[cname.end():] if cname else part
                fk = re.match(r"FOREIGN\s+KEY\s*\(([^)]*)\)\s*REFERENCES\s+" + SQL_ID + r"\s*(?:\(([^)]*)\))?(.*)$",
                              body_part, re.I | re.S)
                if fk:
                    od = re.search(r"ON\s+DELETE\s+(CASCADE|SET NULL|RESTRICT|NO ACTION|SET DEFAULT)", fk.group(4) or "", re.I)
                    sc.set_fk(t["name"], _cols(fk.group(1)), fk.group(2), _cols(fk.group(3) or ""), psrc,
                              od.group(1).upper() if od else "")
                    continue
                pkm = re.match(r"PRIMARY\s+KEY\s*\(([^)]*)\)", body_part, re.I)
                if pkm:
                    cols = _cols(pkm.group(1))
                    for fl in t["fields"]:
                        if fl["name"] in cols:
                            fl["pk"] = True
                            fl["nullable"] = False
                    t["constraints"].append({"kind": "primary", "columns": cols, "expr": re.sub(r"\s+", " ", part),
                                             "source": psrc})
                    continue
                um = re.match(r"UNIQUE\s*(?:KEY\s+\w+\s*|INDEX\s+\w+\s*)?\(([^)]*)\)", body_part, re.I)
                if um:
                    cols = _cols(um.group(1))
                    if len(cols) == 1:
                        for fl in t["fields"]:
                            if fl["name"] == cols[0]:
                                fl["unique"] = True
                    t["constraints"].append({"kind": "unique", "columns": cols, "expr": re.sub(r"\s+", " ", part),
                                             "source": psrc})
                    continue
                if re.match(r"CHECK\b", body_part, re.I) or re.match(r"EXCLUDE\b", body_part, re.I):
                    t["constraints"].append({"kind": "check", "columns": [], "expr": re.sub(r"\s+", " ", part)[:300],
                                             "source": psrc})
                    continue
                im = re.match(r"(?:INDEX|KEY)\s+[`\"]?(\w+)?[`\"]?\s*\(([^)]*)\)", body_part, re.I)
                if im:
                    t["indexes"].append({"name": im.group(1) or "", "columns": _cols(im.group(2)), "unique": False,
                                         "source": psrc})
                    continue
                if up.startswith(("FULLTEXT", "SPATIAL", "PERIOD")):
                    continue
                _sql_column(sc, t, part, psrc)
        elif m.group(3):
            table = m.group(4)
            semi = text.find(";", m.end())
            body = text[m.end(): semi if semi >= 0 else len(text)]
            for action in _split_top(body):
                _sql_alter(sc, table, action.strip(), src, label)
        elif m.group(5):
            semi = text.find(";", m.end())
            for name in re.findall(SQL_ID, text[m.end(): semi if semi >= 0 else len(text)]):
                if name.upper() not in ("CASCADE", "RESTRICT"):
                    sc.drop_table(name)
        elif m.group(6):
            sc.rename_table(m.group(7), m.group(8))
        elif m.group(9):
            t = sc.find(m.group(11))
            if t is not None:
                t["indexes"].append({"name": m.group(10), "columns": _cols(m.group(12)), "unique": bool(m.group(9).strip().upper().startswith("CREATE UNIQUE")),
                                     "source": src})
                cols = _cols(m.group(12))
                if "UNIQUE" in m.group(9).upper() and len(cols) == 1:
                    for fl in t["fields"]:
                        if fl["name"] == cols[0]:
                            fl["unique"] = True


def _sql_alter(sc, table, action, src, label):
    a = re.sub(r"\s+", " ", action).strip()
    up = a.upper()
    fk = re.match(r"ADD (?:CONSTRAINT \S+ )?FOREIGN KEY ?\(([^)]*)\) ?REFERENCES " + SQL_ID + r" ?(?:\(([^)]*)\))?(.*)$", a, re.I)
    if fk:
        od = re.search(r"ON DELETE (CASCADE|SET NULL|RESTRICT|NO ACTION|SET DEFAULT)", fk.group(4) or "", re.I)
        sc.set_fk(table, _cols(fk.group(1)), fk.group(2), _cols(fk.group(3) or ""), src, od.group(1).upper() if od else "")
        return
    cm = re.match(r"ADD (?:CONSTRAINT \S+ )?(PRIMARY KEY|UNIQUE|CHECK)\s*\((.*)\)", a, re.I)
    if cm:
        t = sc.find(table)
        if t is not None:
            kind = {"PRIMARY KEY": "primary", "UNIQUE": "unique", "CHECK": "check"}[cm.group(1).upper()]
            cols = _cols(cm.group(2)) if kind != "check" else []
            t.setdefault("constraints", []).append({"kind": kind, "columns": cols, "expr": a[:300], "source": src})
            for fl in t["fields"]:
                if kind == "unique" and len(cols) == 1 and fl["name"] == cols[0]:
                    fl["unique"] = True
                if kind == "primary" and fl["name"] in cols:
                    fl["pk"], fl["nullable"] = True, False
        return
    if re.match(r"ADD (CONSTRAINT|PRIMARY|UNIQUE|INDEX|KEY|CHECK|FULLTEXT|SPATIAL)\b", up):
        return
    m = re.match(r"ADD (?:COLUMN )?(?:IF NOT EXISTS )?(.+)$", a, re.I)
    if m:
        t = sc.find(table)
        if t is None:
            t = sc.table(table, "table", src, label)
            t["note"] = "CREATE TABLE 정의를 찾지 못하고 ALTER TABLE(컬럼 추가)로만 확인된 테이블 — 나머지 컬럼은 확인 불가"
            t["partial"] = True
        _sql_column(sc, t, m.group(1), src)
        return
    if re.match(r"DROP (CONSTRAINT|INDEX|KEY|PRIMARY|FOREIGN|CHECK)\b", up):
        return
    m = re.match(r"DROP (?:COLUMN )?(?:IF EXISTS )?" + SQL_ID, a, re.I)
    if m:
        sc.drop_field(table, m.group(1))
        return
    m = re.match(r"RENAME (?:COLUMN )?" + SQL_ID + r" TO " + SQL_ID, a, re.I)
    if m and not up.startswith("RENAME TO"):
        sc.rename_field(table, m.group(1), m.group(2))
        return
    m = re.match(r"RENAME (?:TO|AS) " + SQL_ID, a, re.I)
    if m:
        sc.rename_table(table, m.group(1))
        return
    m = re.match(r"ALTER (?:COLUMN )?" + SQL_ID + r" (?:SET DATA )?TYPE (\S+(?: ?\([^)]*\))?)", a, re.I)
    if m:
        sc.alter_field(table, m.group(1), m.group(2).upper())
        return
    m = re.match(r"ALTER (?:COLUMN )?" + SQL_ID + r" (SET|DROP) NOT NULL", a, re.I)
    if m:
        sc.alter_field(table, m.group(1), nullable=m.group(2).upper() == "DROP")
        return
    m = re.match(r"MODIFY (?:COLUMN )?(.+)$", a, re.I)
    if m:
        t = sc.find(table)
        if t:
            sc.drop_field(table, re.match(r"[`\"\[]?(\w+)", m.group(1)).group(1))
            _sql_column(sc, t, m.group(1))
        return
    m = re.match(r"CHANGE (?:COLUMN )?" + SQL_ID + r" (.+)$", a, re.I)
    if m:
        t = sc.find(table)
        if t:
            sc.drop_field(table, m.group(1))
            _sql_column(sc, t, m.group(2))


def _up_part(text: str) -> str:
    """The `up` half of a JS migration (Knex/Sequelize); `down` reverses it and must not be applied."""
    up = re.search(r"exports\.up\b|export\s+(?:async\s+)?function\s+up\b|\bup\s*[:=]\s*(?:async\s*)?(?:function\b|\()"
                   r"|\basync\s+up\s*\(", text)
    down = re.search(r"exports\.down\b|export\s+(?:async\s+)?function\s+down\b|\bdown\s*[:=]\s*(?:async\s*)?(?:function\b|\()"
                     r"|\basync\s+down\s*\(", text)
    if up and down:
        return text[up.start():down.start()] if up.start() < down.start() else text[up.start():]
    if down:
        return text[:down.start()]
    return text


def _knex_columns(sc, t, var: str, body: str):
    for cm in re.finditer(re.escape(var) + r"\.(\w+)\(\s*([^)]*)\)([^;\n]*)", body):
        typ, argstr, chain = cm.groups()
        names = re.findall(r"['\"](\w+)['\"]", argstr)
        if typ in ("dropColumn", "dropColumns"):
            for n in names:
                sc.drop_field(t["name"], n)
            continue
        if typ == "renameColumn" and len(names) >= 2:
            sc.rename_field(t["name"], names[0], names[1])
            continue
        if typ == "timestamps":
            sc.field(t, "created_at", "timestamp")
            sc.field(t, "updated_at", "timestamp")
            continue
        name = names[0] if names else None
        if not name or typ in ("foreign", "index", "unique", "primary", "dropForeign", "dropIndex", "dropUnique",
                               "dropPrimary", "dropTimestamps", "comment", "engine", "charset", "collate"):
            if typ == "foreign" and name:
                ref = re.search(r"references\(\s*['\"](\w+)\.?(\w+)?['\"]", chain)
                inn = re.search(r"inTable\(\s*['\"](\w+)", chain)
                if ref:
                    target = inn.group(1) if inn else ref.group(1)
                    sc.set_fk(t["name"], [name], target, [ref.group(1) if inn else (ref.group(2) or "id")])
            continue
        ref = re.search(r"references\(\s*['\"](\w+)\.?(\w+)?['\"]", chain)
        inn = re.search(r"inTable\(\s*['\"](\w+)", chain)
        fk = None
        if ref:
            fk = f"{inn.group(1)}.{ref.group(1)}" if inn else (f"{ref.group(1)}.{ref.group(2)}" if ref.group(2) else None)
        if ".alter()" in chain:
            sc.alter_field(t["name"], name, typ)
            continue
        sc.field(t, name, typ, pk=typ in ("increments", "bigIncrements", "uuid") and name == "id" or ".primary()" in chain,
                 fk=fk, unique=".unique()" in chain, nullable=False if ".notNullable()" in chain else None)


def _knex(repo, f, text, sc):
    rel = _rel(repo, f)
    text = _up_part(text)
    ops = []
    for m in re.finditer(r"\b(createTable|createTableIfNotExists|alterTable|table)\s*\(\s*['\"](\w+)['\"]\s*,\s*"
                         r"(?:async\s*)?(?:function\s*)?\(?\s*(\w+)\s*\)?\s*(?:=>)?\s*\{", text):
        ops.append((m.start(), "cols", m))
    for m in re.finditer(r"\b(dropTable|dropTableIfExists)\s*\(\s*['\"](\w+)['\"]", text):
        ops.append((m.start(), "drop", m))
    for m in re.finditer(r"\brenameTable\s*\(\s*['\"](\w+)['\"]\s*,\s*['\"](\w+)['\"]", text):
        ops.append((m.start(), "rename", m))
    for _pos, kind, m in sorted(ops, key=lambda x: x[0]):
        if kind == "drop":
            sc.drop_table(m.group(2))
        elif kind == "rename":
            sc.rename_table(m.group(1), m.group(2))
        else:
            start = m.end() - 1
            end = _match_brace(text, start)
            if m.group(1).startswith("create"):
                t = sc.table(m.group(2), "table", f"{rel}:{_line(text, m.start())}", "Knex 마이그레이션")
            else:
                t = sc.find(m.group(2)) or sc.table(m.group(2), "table", f"{rel}:{_line(text, m.start())}", "Knex 마이그레이션")
            _knex_columns(sc, t, m.group(3), text[start:end])


def _sequelize_migration(repo, f, text, sc):
    """queryInterface.createTable/addColumn/removeColumn/renameColumn/changeColumn/dropTable/renameTable in `up`."""
    rel = _rel(repo, f)
    text = _up_part(text)
    q = r"['\"`](\w+)['\"`]"
    for m in re.finditer(r"\.(createTable|addColumn|removeColumn|renameColumn|changeColumn|dropTable|renameTable)\s*\(", text):
        op = m.group(1)
        src = f"{rel}:{_line(text, m.start())}"
        end = _match_brace(text, m.end() - 1, "(", ")")
        args = _split_top(text[m.end(): end if end > 0 else len(text)])
        names = [re.fullmatch(q, a.strip()).group(1) if re.fullmatch(q, a.strip()) else None for a in args]
        if not names or not names[0]:
            continue
        table = names[0]
        if op == "createTable" and len(args) > 1 and args[1].strip().startswith("{"):
            t = sc.table(table, "table", src, "Sequelize 마이그레이션")
            body = args[1].strip()
            for key, val in _obj_entries(body[1:body.rfind("}")]):
                _seq_field(sc, t, key, val)
        elif op == "addColumn" and len(args) > 2 and names[1]:
            _seq_field(sc, sc.find(table) or sc.table(table, "table", src, "Sequelize 마이그레이션"), names[1], args[2])
        elif op == "changeColumn" and len(args) > 2 and names[1]:
            tm = SEQ_TYPE.search(args[2])
            sc.alter_field(table, names[1], tm.group(1) if tm else None)
        elif op == "removeColumn" and len(args) > 1 and names[1]:
            sc.drop_field(table, names[1])
        elif op == "renameColumn" and len(args) > 2 and names[1] and names[2]:
            sc.rename_field(table, names[1], names[2])
        elif op == "dropTable":
            sc.drop_table(table)
        elif op == "renameTable" and len(args) > 1 and names[1]:
            sc.rename_table(table, names[1])


def _seq_field(sc, t, key, val):
    tm = SEQ_TYPE.search(val)
    pk = re.search(r"primaryKey\s*:\s*true", val) is not None
    ref = re.search(r"model\s*:\s*['\"]?(\w+)", val)
    refkey = re.search(r"key\s*:\s*['\"](\w+)", val)
    sc.field(t, key, tm.group(1) if tm else "?", pk=pk,
             fk=f"{ref.group(1)}.{refkey.group(1) if refkey else 'id'}" if ref else None,
             nullable=False if re.search(r"allowNull\s*:\s*false", val) else None)


def _firestore(repo, f, text, sc):
    rel = _rel(repo, f)
    for m in re.finditer(r"\bcollection\s*\(\s*(?:\w+\s*,\s*)?['\"]([\w-]+)['\"]", text):
        t = sc.table(m.group(1), "collection", f"{rel}:{_line(text, m.start())}", "Firestore", estimated=True)
        t["note"] = "코드에서 컬렉션 이름만 확인됨(필드는 스키마 정의가 없어 추출하지 않음)"


MIGRATION_JS = ("createTable", "alterTable", "addColumn", "removeColumn", "renameColumn", "dropTable", "renameTable",
                "dropColumn", "changeColumn")


def _git_mtimes(repo: Path) -> dict[str, int]:
    """Last commit time per file (newest commit wins), so a newer loose schema file replaces an older draft."""
    import subprocess
    try:
        out = subprocess.run(["git", "-C", str(repo), "log", "--format=%x00%ct", "--name-only", "--no-merges",
                              "--max-count=3000"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    times: dict[str, int] = {}
    cur = 0
    for line in out.splitlines():
        if line.startswith("\x00"):
            try:
                cur = int(line[1:])
            except ValueError:
                cur = 0
        elif line.strip() and line not in times:
            times[line.strip()] = cur
    return times


def extract_schema(repo: Path, *, use_git: bool = True) -> dict:
    sc = Schema()
    sides = {"test": Schema(), "example": Schema()}   # parsed but never part of the real DB
    alembic: list[dict] = []
    ordered: list[tuple[str, object]] = []   # SQL / Knex / Sequelize migrations, applied in natural filename order
    for f in iter_files(repo, CODE_EXTS, max_files=5000):
        try:
            if f.stat().st_size > 600_000:
                continue
        except OSError:
            continue
        text = _read(f)
        ext = f.suffix
        rel = _rel(repo, f)
        role = file_role(rel, text)
        real = sc
        sc = sides[role] if role else real
        try:
            if ext == ".py":
                if any(k in text for k in ("__tablename__", "models.Model", "SQLModel", "create_table", "Model)", "op.")):
                    try:
                        tree = ast.parse(text)
                    except SyntaxError:
                        continue
                    _py_schema(repo, f, tree, sc)
                    mig = _alembic_collect(repo, f, tree)
                    if mig and not role:
                        alembic.append(mig)
                if "CREATE TABLE" in text.upper():
                    _sql(repo, f, text, sc, "SQL(코드 내)")
            elif ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"):
                if "Schema" in text and "mongoose" in text:
                    _mongoose(repo, f, text, sc)
                if ".define(" in text or ".init(" in text:
                    if "sequelize" in text.lower() or "DataTypes" in text:
                        _sequelize(repo, f, text, sc)
                if "@Entity" in text:
                    _typeorm(repo, f, text, sc)
                if "queryInterface" in text or "QueryInterface" in text:
                    ordered.append((rel, lambda f=f, text=text, sc=sc: _sequelize_migration(repo, f, text, sc)))
                elif any(k in text for k in MIGRATION_JS) and ("knex" in text.lower() or "exports.up" in text
                                                                or re.search(r"function\s+up\b", text)):
                    ordered.append((rel, lambda f=f, text=text, sc=sc: _knex(repo, f, text, sc)))
                if "CREATE TABLE" in text.upper():
                    _sql(repo, f, text, sc, "SQL(코드 내)")
                if "firestore" in text.lower() and "collection(" in text:
                    _firestore(repo, f, text, sc)
            elif ext == ".java" and "@Entity" in text:
                _jpa(repo, f, text, sc, "JPA")
            elif ext == ".kt" and "@Entity" in text:
                _jpa(repo, f, text, sc, "Room" if "androidx.room" in text else "JPA")
            elif ext == ".prisma":
                _prisma(repo, f, text, sc)
            elif ext == ".sql":
                label = "SQL 마이그레이션" if "migrat" in rel.lower() else "SQL 스키마"
                ordered.append((rel, lambda f=f, text=text, label=label, sc=sc: _sql(repo, f, text, sc, label)))
            elif ext == ".dart":
                if "CREATE TABLE" in text.upper():
                    _sql(repo, f, text, sc, "SQLite(sqflite)")
                if "collection(" in text and "firestore" in text.lower():
                    _firestore(repo, f, text, sc)
        except Exception:  # noqa: BLE001 - one odd file must not stop the analysis
            pass
        finally:
            sc = real
    # migrations change what earlier ones created: apply them in their own order
    mtimes = _git_mtimes(repo) if use_git else {}

    def order(item):
        rel_path = item[0]
        if "migrat" in rel_path.lower():
            return (1, 0, _natural(rel_path))      # migration folders: their own (timestamped) name order
        return (0, mtimes.get(rel_path, 0), _natural(rel_path))   # loose schema files: last commit first to last
    for _rel_path, apply in sorted(ordered, key=order):
        try:
            apply()
        except Exception:  # noqa: BLE001
            continue
    try:
        _alembic_apply(alembic, sc)
    except Exception:  # noqa: BLE001
        pass
    why = {"test": "테스트용 스키마 — 시험 코드·fixture 안의 정의라 실제 DB로 보지 않음",
           "example": "예시 코드 — 예시·샘플·데모 폴더의 정의라 실제 DB로 보지 않음"}
    for role, side in sides.items():
        for t in side.tables.values():
            for src in t["sources"][:3]:
                sc.excluded.append({"name": t["name"], "source": src, "kind": role, "reason": why[role]})
    return sc.finish()


TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "e2e", "fixtures", "fixture", "__mocks__", "mocks",
             "testdata", "test-data", "test_data", "androidtest", "testing", "cypress", "playwright", "__fixtures__"}
EXAMPLE_DIRS = {"example", "examples", "sample", "samples", "demo", "demos", "tutorial", "tutorials", "playground",
                "snippets", "sandbox"}
# imports that make a file a test harness (assertion libraries, test runners, throwaway in-memory databases)
TEST_IMPORTS = re.compile(r"""(?:from\s+['"]|require\(\s*['"]|import\s+['"])(?:node:assert|assert|vitest|@jest/globals|jest|mocha|chai|"""
                          r"""ava|tap|uvu|@electric-sql/pglite|pg-mem|@testing-library/[\w-]+|supertest|testcontainers)(?:/[\w/]*)?['"]"""
                          r"""|^\s*import\s+(?:pytest|unittest)\b|^\s*from\s+(?:pytest|unittest)\b|\bsqlite3\.connect\(\s*['"]:memory:""",
                          re.M)


def file_role(rel: str, text: str = "") -> str | None:
    """'test' | 'example' | None (real code). Path conventions first, then test-harness imports."""
    parts = [x.lower() for x in Path(rel).parts]
    name = parts[-1] if parts else ""
    if any(p in TEST_DIRS for p in parts[:-1]) or re.search(r"(^test_|_test\.|\.test\.|\.spec\.|-test\.|_spec\.|fixture)", name):
        return "test"
    if any(p in EXAMPLE_DIRS for p in parts[:-1]) or re.search(r"(\.example\.|\.sample\.|^example[_.-]|^sample[_.-])", name):
        return "example"
    if text and not name.endswith(".sql") and TEST_IMPORTS.search(text[:20000]):
        return "test"
    return None
