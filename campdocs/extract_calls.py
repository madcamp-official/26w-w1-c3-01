"""API calls beyond REST routes: Supabase, Firebase, RPC, GraphQL, HTTP clients and external SDKs (static analysis).

Every call keeps its own form (an SDK call is never rewritten into a REST address). Each item carries the file and
line it came from. `status()` tells 'API 사용 없음' apart from '분석기 미지원 또는 탐지 실패'."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlparse

from .detect import _read, iter_files
from .extract_schema import _line, _match_brace, file_role

EXTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte", ".dart", ".kt", ".java", ".swift", ".py")

# package / import -> external service (manifest facts)
SDKS = [
    ("openai", "OpenAI"), ("@anthropic-ai/sdk", "Anthropic"), ("anthropic", "Anthropic"), ("stripe", "Stripe"),
    ("@google/generative-ai", "Google Gemini"), ("@google/genai", "Google Gemini"), ("google.generativeai", "Google Gemini"),
    ("@aws-sdk/", "AWS"), ("aws-sdk", "AWS"), ("boto3", "AWS"), ("@sendgrid/mail", "SendGrid"), ("twilio", "Twilio"),
    ("cloudinary", "Cloudinary"), ("@react-native-kakao/", "Kakao"), ("kakao", "Kakao"), ("@tosspayments/", "Toss Payments"),
    ("nodemailer", "SMTP 메일"), ("@slack/web-api", "Slack"), ("discord.js", "Discord"), ("@octokit/", "GitHub API"),
    ("mapbox-gl", "Mapbox"), ("@googlemaps/", "Google Maps"), ("socket.io-client", "Socket.IO"),
    ("com.google.android.gms.auth", "Google 로그인"), ("androidx.credentials", "Google 로그인(Credential Manager)"),
    ("com.google.firebase", "Firebase"),
]
SUPA_TABLE_OPS = ("select", "insert", "update", "upsert", "delete")
FIRE_OPS = ("getDocs", "getDoc", "addDoc", "setDoc", "updateDoc", "deleteDoc", "onSnapshot", "get", "add", "set",
            "update", "delete", "snapshots", "where", "orderBy", "getDocuments", "addSnapshotListener", "setData")
HTTP_VERBS = ("get", "post", "put", "patch", "delete", "head", "options")
# network primitives we notice but do not analyse call by call -> "분석기 미지원 또는 탐지 실패" when nothing else is found
UNSUPPORTED_HINTS = re.compile(
    r"\b(XMLHttpRequest|new\s+WebSocket|EventSource|grpc|@grpc/|trpc|createTRPC|socket\.io|ApolloClient|urql|"
    r"OkHttpClient|Retrofit|HttpClient\(|URLSession|Alamofire|HttpURLConnection|requests\.|httpx\.|aiohttp|"
    r"NSURLConnection|WebClient|RestTemplate|ky\(|superagent|got\(|\$\.ajax|Dio\(|http\.(?:get|post)\(|"
    r"urllib3|PoolManager\(|urllib\.request|urlopen\(|http\.client|HTTPConnection\(|HTTPSConnection\(|"
    r"net/http|http\.NewRequest|reqwest|curl_exec|Faraday|Net::HTTP)")


def _call(kind, service, owner, op, target, rel, text, pos, **kw):
    return {"kind": kind, "service": service, "owner": owner, "operation": op, "target": target,
            "source": f"{rel}:{_line(text, pos)}", "request": kw.get("request", ""), "response": kw.get("response", ""),
            "auth": kw.get("auth", ""), "notes": kw.get("notes", []), "estimated": kw.get("estimated", False)}


def _strings(s: str) -> list[str]:
    return re.findall(r"['\"`]([^'\"`]*)['\"`]", s)


def _chain_after(text: str, pos: int, limit=400) -> str:
    """The method chain that follows a call (until the statement ends)."""
    seg = text[pos: pos + limit]
    depth = 0
    for i, c in enumerate(seg):
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                return seg[:i]
        elif c in ";\n" and depth == 0:
            nxt = seg[i + 1:].lstrip()
            if not nxt.startswith("."):
                return seg[:i]
    return seg


# ------------------------------------------------------------------ Supabase (JS/TS, Dart, Kotlin, Swift, Python)
def _supabase(rel, text, out, funcs_in_repo, rpc_in_repo):
    if "supabase" not in text.lower() and "postgrest" not in text.lower():
        return
    auth_note = "Supabase 클라이언트 키(anon)와 로그인 세션 토큰(RLS 적용)"
    for m in re.finditer(r"\.(?:from|table)\(\s*['\"]([\w.-]+)['\"]\s*\)", text):
        if re.search(r"\bstorage\s*\.?\s*$", text[max(0, m.start() - 20):m.start()]):  # match starts at '.from'
            continue
        chain = _chain_after(text, m.end())
        ops = [o for o in SUPA_TABLE_OPS if re.search(r"\." + o + r"\b\s*[({<]", chain)]
        cols = ""
        sm = re.search(r"\.select\(\s*(?:Columns\.(?:list|raw)\()?([^)]*)\)", chain)
        if sm:
            cols = ", ".join(x for x in _strings(sm.group(1)) if x) or ""
        filters = sorted(set(re.findall(r"\.(?:eq|neq|gt|gte|lt|lte|like|ilike|in_|isIn|is_|contains|match)\(\s*['\"](\w+)['\"]", chain)
                             + re.findall(r"\b(?:eq|neq|gt|gte|lt|lte|isIn|like)\(\s*['\"](\w+)['\"]", chain)))
        req = []
        if cols:
            req.append(f"조회 컬럼: {cols[:200]}")
        if filters:
            req.append("조건 컬럼: " + ", ".join(filters))
        dec = re.search(r"decode(?:List|Single|As|SingleOrNull)?<\s*([\w.]+)\s*>", chain)
        for op in ops or ["(작업 확인 불가)"]:
            out.append(_call("supabase_table", "Supabase", "external", op, m.group(1), rel, text, m.start(),
                             request="; ".join(req), response=(f"행 → {dec.group(1)}" if dec else
                                                               ("행 목록" if op == "select" else "")),
                             auth=auth_note, estimated=not ops))
    for m in re.finditer(r"\.rpc\(\s*['\"]([\w.]+)['\"]", text):
        chain = _chain_after(text, m.end(), 600)
        keys = re.findall(r"put\(\s*['\"](\w+)['\"]", chain) or re.findall(r"['\"]?(\w+)['\"]?\s*:", chain.split(")")[0])
        dec = re.search(r"decode(?:List|Single|As)?<\s*([\w.]+)\s*>", chain)
        own = m.group(1).split(".")[-1].lower() in rpc_in_repo
        out.append(_call("supabase_rpc", "Supabase", "self" if own else "external", "rpc", m.group(1), rel, text, m.start(),
                         request=("인자: " + ", ".join(dict.fromkeys(keys))) if keys else "",
                         response=f"반환 → {dec.group(1)}" if dec else "", auth=auth_note,
                         notes=["저장소 SQL에 정의된 DB 함수"] if own else []))
    for m in re.finditer(r"\bauth\s*\.\s*(sign\w+|updateUser|refreshSession|refreshCurrentSession|getUser|getSession|"
                         r"resetPasswordForEmail|verifyOtp|exchangeCodeForSession|onAuthStateChange|currentUserOrNull|"
                         r"currentSessionOrNull|awaitInitialization)\b", text):
        op = m.group(1)
        if op in ("currentUserOrNull", "currentSessionOrNull", "awaitInitialization", "getSession", "onAuthStateChange"):
            continue  # local session reads, no request
        args = text[m.end(): m.end() + 80]
        prov = re.search(r"^\s*\(\s*([A-Z]\w*)", args)
        out.append(_call("supabase_auth", "Supabase Auth", "external", op, prov.group(1) if prov else "auth", rel, text,
                         m.start(), auth="Supabase 클라이언트 키(anon)"))
    for m in re.finditer(r"storage\s*\.\s*from\(\s*['\"]([\w.-]+)['\"]\s*\)", text):
        chain = _chain_after(text, m.end())
        ops = re.findall(r"\.(upload|download|remove|list|getPublicUrl|createSignedUrl|update|move|copy)\b", chain)
        for op in dict.fromkeys(ops or ["(작업 확인 불가)"]):
            out.append(_call("supabase_storage", "Supabase Storage", "external", op, m.group(1), rel, text, m.start(),
                             auth=auth_note))
    for m in re.finditer(r"functions\s*\.\s*invoke\(\s*['\"]([\w-]+)['\"]", text):
        own = m.group(1) in funcs_in_repo
        out.append(_call("supabase_function", "Supabase Edge Functions", "self" if own else "external", "invoke",
                         m.group(1), rel, text, m.start(), auth=auth_note))
    for m in re.finditer(r"\.channel\(\s*['\"]([\w:-]+)['\"]", text):
        out.append(_call("supabase_realtime", "Supabase Realtime", "external", "subscribe", m.group(1), rel, text, m.start(),
                         auth=auth_note))


# ------------------------------------------------------------------ Firebase
def _firebase(rel, text, out):
    low = text.lower()
    if "firebase" not in low and "firestore" not in low:
        return
    seen = set()
    for m in re.finditer(r"\b(?:collection|doc|collectionGroup)\(\s*(?:[\w.]+(?:\(\))?\s*,\s*)?['\"]([\w-]+)['\"]", text):
        stmt = text[max(0, text.rfind("\n", 0, m.start())): m.end() + 200]
        ops = [o for o in FIRE_OPS if re.search(r"\b" + o + r"\s*\(", stmt)]
        op = next((o for o in ops if o not in ("where", "orderBy")), "참조")
        key = (m.group(1), op, _line(text, m.start()))
        if key in seen:
            continue
        seen.add(key)
        out.append(_call("firebase_firestore", "Firebase Firestore", "external", op, m.group(1), rel, text, m.start(),
                         auth="Firebase 인증 세션·보안 규칙"))
    for m in re.finditer(r"\b(signInWithEmailAndPassword|createUserWithEmailAndPassword|signInWithPopup|signInWithRedirect|"
                         r"signInAnonymously|signInWithCredential|signOut|sendPasswordResetEmail|signInWithPhoneNumber)\s*\(", text):
        out.append(_call("firebase_auth", "Firebase Auth", "external", m.group(1), "auth", rel, text, m.start()))
    for m in re.finditer(r"\b(uploadBytes|uploadBytesResumable|getDownloadURL|deleteObject|putFile|putData)\s*\(", text):
        out.append(_call("firebase_storage", "Firebase Storage", "external", m.group(1), "storage", rel, text, m.start()))
    for m in re.finditer(r"httpsCallable\(\s*(?:\w+\s*,\s*)?['\"]([\w-]+)['\"]", text):
        out.append(_call("firebase_function", "Firebase Functions", "external", "call", m.group(1), rel, text, m.start()))
    for m in re.finditer(r"\bref\(\s*\w+\s*,\s*['\"]([\w/-]+)['\"]\s*\)", text):
        if "firebase/database" in text:
            out.append(_call("firebase_rtdb", "Firebase Realtime Database", "external", "참조", m.group(1), rel, text, m.start()))


# ------------------------------------------------------------------ GraphQL
def _graphql(rel, text, out):
    if "gql" not in text and "graphql" not in text.lower() and "query " not in text:
        return
    for m in re.finditer(r"(?:gql|graphql)\s*(?:\(\s*)?`([^`]*)`", text):
        for om in re.finditer(r"\b(query|mutation|subscription)\s+(\w+)", m.group(1)):
            body = m.group(1)[om.end():]
            root = re.search(r"\{\s*(\w+)", body)
            out.append(_call("graphql", "GraphQL", "self", om.group(1), om.group(2), rel, text, m.start(),
                             request=f"루트 필드: {root.group(1)}" if root else ""))
    for m in re.finditer(r"""query\s*:\s*['"`]\s*(query|mutation)\s+(\w+)""", text):
        out.append(_call("graphql", "GraphQL", "self", m.group(1), m.group(2), rel, text, m.start()))


# ------------------------------------------------------------------ HTTP clients
def _url_owner(url: str, own_paths: list[re.Pattern]) -> tuple[str, str]:
    u = url.strip()
    if u.startswith(("http://", "https://")):
        host = urlparse(u).hostname or ""
        if host in ("localhost", "127.0.0.1", "0.0.0.0"):
            return "self", "자체 서버(localhost)"
        return "external", host
    path = u.split("?")[0]
    if any(p.match(path) for p in own_paths):
        return "self", "자체 API"
    if path.startswith("/") or path.startswith("{") or path.startswith("$"):
        return "self", "상대 경로(같은 서버)"
    return "external", "확인 불가"


def _norm_url(expr: str) -> str:
    """'${base}/api/x/${id}' -> '{base}/api/x/{id}'; keeps literal parts only."""
    s = re.sub(r"\$\{([^}]*)\}", lambda m: "{" + re.sub(r"\W+", "", m.group(1))[:20] + "}", expr)
    s = re.sub(r"\$(\w+)", r"{\1}", s)
    return s


def _js_http(rel, text, out, own_paths):
    bases = {}
    for m in re.finditer(r"(\w+)\s*=\s*axios\.create\(\s*\{[^}]*baseURL\s*:\s*['\"`]([^'\"`]*)['\"`]", text):
        bases[m.group(1)] = m.group(2)
    for m in re.finditer(r"\bfetch\(\s*(['\"`])((?:(?!\1).)*)\1", text):
        url = _norm_url(m.group(2))
        tail = text[m.end(): m.end() + 400]
        mm = re.search(r"method\s*:\s*['\"](\w+)['\"]", tail.split("fetch(")[0])
        owner, host = _url_owner(url, own_paths)
        auth = "Authorization 헤더" if re.search(r"Authorization", tail.split("fetch(")[0]) else ""
        out.append(_call("http", "fetch", owner, (mm.group(1) if mm else "GET").upper(), url, rel, text, m.start(),
                         auth=auth, notes=[host] if owner == "external" else []))
    for m in re.finditer(r"\b(axios|" + "|".join(map(re.escape, bases)) + r")\.(get|post|put|patch|delete)\(\s*(['\"`])((?:(?!\3).)*)\3"
                         if bases else r"\b(axios)\.(get|post|put|patch|delete)\(\s*(['\"`])((?:(?!\3).)*)\3", text):
        url = _norm_url(bases.get(m.group(1), "") + m.group(4))
        owner, host = _url_owner(url, own_paths)
        out.append(_call("http", "axios", owner, m.group(2).upper(), url, rel, text, m.start(),
                         notes=[host] if owner == "external" else []))
    for m in re.finditer(r"\baxios\(\s*\{([^}]*)\}", text):
        um = re.search(r"url\s*:\s*['\"`]([^'\"`]*)", m.group(1))
        if um:
            mm = re.search(r"method\s*:\s*['\"](\w+)", m.group(1))
            url = _norm_url(um.group(1))
            owner, host = _url_owner(url, own_paths)
            out.append(_call("http", "axios", owner, (mm.group(1) if mm else "GET").upper(), url, rel, text, m.start()))


def _other_http(rel, text, out, own_paths, suffix):
    pats = []
    if suffix == ".dart":
        pats = [r"\bhttp\.(get|post|put|patch|delete)\(\s*Uri\.(?:parse|https?)\(\s*['\"]([^'\"]+)['\"]",
                r"\b(?:dio|_dio|client)\.(get|post|put|patch|delete)\(\s*['\"]([^'\"]+)['\"]"]
    elif suffix == ".py":
        pats = [r"\b(?:requests|httpx|session|client)\.(get|post|put|patch|delete)\(\s*f?['\"]([^'\"]+)['\"]"]
    elif suffix in (".kt", ".java"):
        pats = [r"@(GET|POST|PUT|PATCH|DELETE)\(\s*\"([^\"]*)\"",
                r"\bclient\.(get|post|put|patch|delete)\(\s*\"([^\"]+)\""]
    elif suffix == ".swift":
        pats = [r"AF\.request\(\s*\"([^\"]+)\"(?:[^)]*method:\s*\.(\w+))?"]
    for p in pats:
        for m in re.finditer(p, text):
            if suffix == ".swift":
                url, verb = m.group(1), (m.group(2) or "get")
            else:
                verb, url = m.group(1), m.group(2)
            url = _norm_url(url)
            owner, host = _url_owner(url, own_paths)
            out.append(_call("http", {"dart": "http/Dio", "py": "requests/httpx", "kt": "Retrofit/Ktor",
                                      "java": "Retrofit", "swift": "Alamofire"}[suffix.lstrip(".")],
                             owner, verb.upper(), url, rel, text, m.start(), notes=[host] if owner == "external" else []))
    if suffix in (".kt", ".java", ".swift"):
        # URL(...)/URLRequest built from a string template: record the templates with a network path in them
        if re.search(r"HttpURLConnection|openConnection|URLSession|URLRequest", text):
            for m in re.finditer(r"\"((?:\$\{?\w+\}?|https?://|/)[^\"\s]*/[^\"\s]*)\"", text):
                url = _norm_url(m.group(1))
                if not re.search(r"/(?:api|v\d|functions|rest|graphql)\b|https?://", url):
                    continue
                verb = re.search(r"requestMethod\s*=\s*\"(\w+)\"|httpMethod\s*=\s*\"(\w+)\"", text[m.start(): m.start() + 2500])
                fn = re.search(r"/functions/v1/([\w-]+)", url)
                owner, host = _url_owner(url, own_paths)
                svc = "HttpURLConnection" if suffix != ".swift" else "URLSession"
                if fn:
                    svc, owner = "Supabase Edge Functions(HTTP)", "self"
                out.append(_call("http", svc, owner, (verb.group(1) or verb.group(2)) if verb else "확인 불가", url, rel,
                                 text, m.start(), auth="Authorization 헤더" if "Authorization" in text else "",
                                 estimated=verb is None))


# ------------------------------------------------------------------ external SDKs
def _sdk(rel, text, out):
    for pkg, service in SDKS:
        if pkg in ("com.google.firebase",):
            continue
        im = re.search(r"(?:import\s+(\w+)\s+from\s+|import\s+\{[^}]*\}\s+from\s+|(\w+)\s*=\s*require\()\s*['\"]" + re.escape(pkg),
                       text)
        pim = re.search(r"^\s*(?:import\s+" + re.escape(pkg) + r"|from\s+" + re.escape(pkg) + r"\s+import)", text, re.M)
        kim = re.search(r"^\s*import\s+" + re.escape(pkg), text, re.M) if "." in pkg else None
        if not (im or pim or kim):
            continue
        names = set()
        if im:
            names.update(x for x in (im.group(1), im.group(2)) if x)
        for vm in re.finditer(r"(\w+)\s*=\s*new\s+(\w+)\(", text):
            names.add(vm.group(1))
        found = False
        for n in names:
            for cm in re.finditer(r"\b" + re.escape(n) + r"((?:\.\w+){1,4})\s*\(", text):
                out.append(_call("sdk", service, "external", cm.group(1).lstrip("."), service, rel, text, cm.start()))
                found = True
        if not found:
            pos = (im or pim or kim).start()
            out.append(_call("sdk", service, "external", "사용(호출 위치 확인 불가)", pkg, rel, text, pos, estimated=True))


def _edge_functions(repo: Path) -> tuple[set[str], list[dict]]:
    """Supabase Edge Functions that live in this repository (self-developed) and their routes when written literally."""
    names, routes = set(), []
    fdir = repo / "supabase" / "functions"
    if not fdir.is_dir():
        return names, routes
    for d in sorted(fdir.iterdir()):
        if not d.is_dir() or d.name.startswith(("_", ".")):
            continue
        names.add(d.name)
        for f in sorted(d.iterdir()):
            if f.suffix not in (".ts", ".js", ".mjs") or file_role(str(f.relative_to(repo))):
                continue
            text = _read(f)
            rel = str(f.relative_to(repo))
            for m in re.finditer(r"method\s*===?\s*['\"](\w+)['\"]\s*&&\s*\w*(?:path|pathname)\w*\s*===?\s*['\"]([^'\"]+)['\"]",
                                 text):
                routes.append(_call("edge_route", "Supabase Edge Functions", "self", m.group(1).upper(),
                                    f"/functions/v1/{d.name}{m.group(2)}", rel, text, m.start()))
            if f.name in ("index.ts", "index.js"):
                routes.append(_call("edge_function", "Supabase Edge Functions", "self", "HTTP",
                                    f"/functions/v1/{d.name}", rel, text, 0,
                                    notes=["함수 진입점(세부 경로는 코드에 문자열로 적힌 것만 표시)"]))
    return names, routes


def _rpc_defined(repo: Path) -> set[str]:
    out = set()
    for f in iter_files(repo, (".sql",), max_files=2000):
        if file_role(str(f.relative_to(repo))):
            continue
        for m in re.finditer(r"create\s+(?:or\s+replace\s+)?function\s+(?:[\w\"]+\.)?\"?(\w+)\"?", _read(f), re.I):
            out.add(m.group(1).lower())
    return out


def extract_calls(repo: Path, routes: list[dict]) -> dict:
    """{'calls': [...], 'status': 'found'|'none'|'unsupported', 'hints': [...]}; routes = extract_api endpoints."""
    own = [re.compile("^" + re.sub(r"(:\w+|\{[^}]+\}|<[^>]+>)", r"[^/]+", re.escape(r["path"]).replace("\\{", "{").replace("\\}", "}")
                      .replace("\\:", ":").replace("\\<", "<").replace("\\>", ">")) + "/?$") for r in routes]
    funcs, edge = _edge_functions(repo)
    rpcs = _rpc_defined(repo)
    out: list[dict] = list(edge)
    hints = set()
    for f in iter_files(repo, EXTS, max_files=6000):
        try:
            if f.stat().st_size > 400_000:
                continue
        except OSError:
            continue
        rel = str(f.relative_to(repo))
        text = _read(f)
        if file_role(rel, text):
            continue
        if rel.startswith("supabase/functions/"):
            continue  # server side of the edge functions, listed above
        before = len(out)
        try:
            _supabase(rel, text, out, funcs, rpcs)
            _firebase(rel, text, out)
            _graphql(rel, text, out)
            if f.suffix in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte"):
                _js_http(rel, text, out, own)
            else:
                _other_http(rel, text, out, own, f.suffix)
            _sdk(rel, text, out)
        except Exception:  # noqa: BLE001 - one odd file must not stop the analysis
            pass
        if len(out) == before:
            for hm in UNSUPPORTED_HINTS.finditer(text):
                hints.add(f"{rel}:{_line(text, hm.start())} ({hm.group(1).strip()})")
    # one entry per (kind, operation, target, source)
    seen, uniq = set(), []
    for c in out:
        k = (c["kind"], c["operation"], c["target"], c["source"])
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    if uniq or routes:
        status = "found"
    elif hints:
        status = "unsupported"
    else:
        status = "none"
    return {"calls": uniq, "status": status, "hints": sorted(hints)[:20]}
