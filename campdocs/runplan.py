"""Turns detection (Railpack plan + own rules) into commands to run inside the sandbox."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .detect import iter_files, _read

NATIVE_REASON = {
    "android": "순수 Android 앱이라 직접 실행하지 않았습니다(에뮬레이터 실행은 지원하지 않음).",
    "ios": "순수 iOS 앱이라 직접 실행하지 않았습니다(에뮬레이터 실행은 지원하지 않음).",
    "react-native": "Expo가 아닌 React Native 앱은 웹 빌드를 할 수 없어 직접 실행하지 않았습니다.",
}


def _major(v) -> int | None:
    m = re.search(r"(\d+)", str(v or ""))
    return int(m.group(1)) if m else None


def _rp_cmds(rp: dict, step: str) -> list[str]:
    for s in (rp.get("plan") or {}).get("steps", []):
        if s.get("name") == step:
            return [c["cmd"] for c in s.get("commands", []) if c.get("cmd")]
    return []


def _rp_vars(rp: dict) -> dict:
    out = {}
    for s in (rp.get("plan") or {}).get("steps", []):
        if s.get("name") in ("install", "build"):
            for k, v in (s.get("variables") or {}).items():
                if "/mise" not in str(v) and k not in ("PATH", "NPM_CONFIG_PRODUCTION", "NODE_ENV"):
                    out[k] = str(v)
    return out


def _localize(cmd: str, cwd: str) -> str:
    """Railpack commands assume the app lives in /app inside an image."""
    cmd = cmd.replace("/app/", "./").replace("/app ", "./ ")
    if cmd.endswith("/app"):
        cmd = cmd[:-4] + "."
    return cmd


def _find_python_app(d: Path, ctor: str) -> str | None:
    """module:variable holding FastAPI()/Flask() (code structure lookup)."""
    pat = re.compile(r"^(\w+)\s*(?::[^=]+)?=\s*" + ctor + r"\(", re.M)
    for f in iter_files(d, (".py",), max_files=800):
        m = pat.search(_read(f))
        if m:
            rel = f.relative_to(d).with_suffix("")
            return ".".join(rel.parts) + ":" + m.group(1)
    return None


def _base_path(d: Path, pkg: dict) -> str:
    """Sub-path the built site expects (Vite `base`, CRA `homepage`), e.g. GitHub Pages '/repo/'."""
    for name in ("vite.config.js", "vite.config.ts", "vite.config.mjs", "vite.config.mts"):
        m = re.search(r"\bbase\s*:\s*['\"`](/[^'\"`]*)['\"`]", _read(d / name))
        if m:
            return m.group(1) if m.group(1).endswith("/") else m.group(1) + "/"
    home = (pkg or {}).get("homepage") or ""
    if home:
        from urllib.parse import urlparse
        path = urlparse(home).path if "://" in home else home
        if path.startswith("/") and path != "/":
            return path if path.endswith("/") else path + "/"
    return "/"


def node_service(sp: dict, port: int, settings) -> dict:
    d = Path(sp["path"])
    pkg = sp.get("pkg") or {}
    scripts = pkg.get("scripts") or {}
    deps = set(pkg.get("deps") or [])
    rp = sp.get("railpack") or {}
    meta = rp.get("metadata") or {}
    pm = meta.get("nodePackageManager") or ("pnpm" if (d / "pnpm-lock.yaml").exists() else
                                            "yarn" if (d / "yarn.lock").exists() else "npm")
    if pm == "bun":
        pm = "npm"
    install = [_localize(c, sp["path"]) for c in _rp_cmds(rp, "install") if not c.startswith("mkdir -p /app")] if rp else []
    install = [c for c in install if not c.startswith("bun ")]
    if not install:
        install = {"npm": ["npm ci" if (d / "package-lock.json").exists() else "npm install"],
                   "pnpm": ["pnpm install"], "yarn": ["yarn install"]}[pm]
    install = [("npm install --no-audit --no-fund" if c.startswith("npm ci") and not (d / "package-lock.json").exists() else c)
               for c in install]
    build = [_localize(c, sp["path"]) for c in _rp_cmds(rp, "build")] if rp else []
    if not rp and "build" in scripts:
        build = [f"{pm} run build"]
    env = {k: v for k, v in _rp_vars(rp).items()} if rp else {}
    env.pop("NODE_ENV", None)  # devDependencies are needed for builds
    names = {t["name"] for t in sp["techs"]}
    svc = {"name": sp["rel"], "rel": sp["rel"], "stack": "node", "pm": pm, "install": install, "build": build,
           "start": None, "static_dir": None, "port": port, "env": env,
           "node_major": _major((pkg.get("engines") or {}).get("node")) if (pkg.get("engines") or {}).get("node") else None}
    static_out = meta.get("staticOutputDir")
    if "Expo" in names:
        missing = [d for d in ("react-native-web", "react-dom", "@expo/metro-runtime") if d not in deps]
        svc["build"] = ([f"npx expo install {' '.join(missing)}"] if missing else []) + \
            ["npx expo export --platform web --output-dir dist"]
        svc["static_dir"] = "dist"
        svc["mobile"] = True
        return svc
    if static_out:
        svc["static_dir"] = static_out.replace("/app/", "").replace("/app", ".") or "."
        return svc
    start = (rp.get("plan") or {}).get("deploy", {}).get("startCommand") if rp else None
    if "Next.js" in names:
        svc["build"] = svc["build"] or [f"{pm} run build"]
        start = f"npx next start -p {port} -H 127.0.0.1"
    elif not start:
        if "start" in scripts:
            start = f"{pm} run start"
        elif "Vite" in names or "vite" in deps:
            svc["build"] = svc["build"] or [f"{pm} run build"]
            svc["static_dir"] = "dist"
            return svc
        elif "React" in names and "react-scripts" in deps:
            svc["build"] = svc["build"] or [f"{pm} run build"]
            svc["static_dir"] = "build"
            return svc
        elif "dev" in scripts:
            start = f"{pm} run dev"
        else:
            main = pkg.get("main") or next((n for n in ("server.js", "index.js", "app.js", "src/index.js",
                                                         "src/server.js", "src/app.js") if (d / n).exists()), None)
            start = f"node {main}" if main else None
    svc["start"] = start
    return svc


def _with_base(svc: dict, sp: dict) -> dict:
    if svc.get("static_dir"):
        try:
            pkg = json.loads(_read(Path(sp["path"]) / "package.json") or "{}")
        except ValueError:
            pkg = {}
        svc["base_path"] = _base_path(Path(sp["path"]), pkg)
    return svc


def python_service(sp: dict, port: int, settings) -> dict:
    d = Path(sp["path"])
    rp = sp.get("railpack") or {}
    names = {t["name"] for t in sp["techs"]}
    install = ["python3 -m venv .venv"]
    if (d / "requirements.txt").exists():
        install.append(".venv/bin/pip install -r requirements.txt")
    elif (d / "pyproject.toml").exists():
        install.append(".venv/bin/pip install .")
    elif (d / "Pipfile").exists():
        install.append(".venv/bin/pip install pipenv && .venv/bin/pipenv requirements > .campdocs-req.txt && .venv/bin/pip install -r .campdocs-req.txt")
    start = None
    if "Django" in names and (d / "manage.py").exists():
        install.append(".venv/bin/python manage.py migrate --noinput || true")
        start = f".venv/bin/python manage.py runserver 127.0.0.1:{port} --noreload"
    elif "FastAPI" in names:
        app = _find_python_app(d, "FastAPI") or "main:app"
        install.append(".venv/bin/pip install uvicorn")
        start = f".venv/bin/python -m uvicorn {app} --host 127.0.0.1 --port {port}"
    elif "Flask" in names:
        app = _find_python_app(d, "Flask") or "app:app"
        start = f".venv/bin/python -m flask --app {app} run --host 127.0.0.1 --port {port}"
    elif "Streamlit" in names:
        target = next((f.name for f in d.glob("*.py") if "streamlit" in _read(f)), "app.py")
        start = f".venv/bin/python -m streamlit run {target} --server.port {port} --server.address 127.0.0.1 --server.headless true"
    else:
        rp_start = (rp.get("plan") or {}).get("deploy", {}).get("startCommand") if rp else None
        start = rp_start.replace("${PORT:-8000}", str(port)).replace("$PORT", str(port)) if rp_start else None
        if start:
            start = ".venv/bin/" + start if not start.startswith(("python", ".venv")) else start
    return {"name": sp["rel"], "rel": sp["rel"], "stack": "python", "install": install, "build": [],
            "start": start, "static_dir": None, "port": port, "env": {"PYTHONUNBUFFERED": "1"}}


def java_service(sp: dict, port: int, settings) -> dict:
    d = Path(sp["path"])
    rp = sp.get("railpack") or {}
    java_major = 21
    for k, v in (rp.get("resolvedPackages") or {}).items():
        if k == "java":
            java_major = _major(v.get("resolvedVersion")) or 21
    text = _read(d / "build.gradle") + _read(d / "build.gradle.kts") + _read(d / "pom.xml")
    m = re.search(r"(?:languageVersion\.set\(JavaLanguageVersion\.of\(|sourceCompatibility\s*=\s*['\"]?(?:JavaVersion\.VERSION_)?|<java\.version>)(\d+)", text)
    if m:
        java_major = int(m.group(1))
    if (d / "gradlew").exists():
        build = ["chmod +x gradlew && ./gradlew --no-daemon -q bootJar -x test || ./gradlew --no-daemon -q build -x test"]
        jar = "$(ls -1 build/libs/*.jar | grep -v plain | head -1)"
    elif (d / "mvnw").exists():
        build = ["chmod +x mvnw && ./mvnw -q -DskipTests package"]
        jar = "$(ls -1 target/*.jar | head -1)"
    else:
        build = []
        jar = None
    return {"name": sp["rel"], "rel": sp["rel"], "stack": "java", "install": [], "build": build,
            "start": f"java -Xmx768m -jar {jar} --server.port={port} --server.address=127.0.0.1" if jar else None,
            "static_dir": None, "port": port, "env": {}, "java_major": java_major,
            "missing": None if jar else "Gradle/Maven 래퍼(gradlew, mvnw)가 없어 빌드할 수 없습니다."}


def flutter_service(sp: dict, port: int, settings) -> dict:
    return {"name": sp["rel"], "rel": sp["rel"], "stack": "flutter", "install": ["flutter pub get"],
            # mobile-only projects have no web/ scaffold; create it in the workspace copy only
            "build": ["[ -d web ] || flutter create . --platforms web --no-pub --no-overwrite",
                      "flutter build web --release"],
            "start": None, "static_dir": "build/web", "port": port, "env": {}, "mobile": True}


def build_plan(analysis: dict, settings) -> dict:
    """Pick what to run and capture. Returns {runnable, reason, services[], target, mobile}."""
    subs = analysis["subprojects"]
    apps = [s for s in subs if s["role"] == "app"]
    fronts = [s for s in subs if s["role"] == "frontend"]
    backs = [s for s in subs if s["role"] == "backend"]
    services = []
    port = 4100
    target = None
    mobile = False
    if analysis["kind"] == "app":
        app = next((a for a in apps if a["stack"] in ("flutter", "expo")), None)
        if app is None:
            stack = apps[0]["stack"] if apps else None
            return {"runnable": False, "reason": NATIVE_REASON.get(stack, "직접 실행할 수 있는 앱 형식이 아닙니다."),
                    "services": [], "target": None, "mobile": True}
        svc = flutter_service(app, port, settings) if app["stack"] == "flutter" else _with_base(node_service(app, port, settings), app)
        svc["mobile"] = True
        services.append(svc)
        target, mobile = svc["name"], True
    else:
        front = None
        if fronts:
            # prefer the shallowest frontend
            front = sorted(fronts, key=lambda s: (s["rel"].count("/"), s["rel"] != "."))[0]
            if front.get("stack") == "static":
                services.append({"name": front["rel"], "rel": front["rel"], "stack": "static", "install": [],
                                 "build": [], "start": None, "static_dir": ".", "port": port, "env": {}})
            else:
                services.append(_with_base(node_service(front, port, settings), front))
            target = services[0]["name"]
    port = 4200
    for b in backs:
        if len(services) >= 3:
            break
        if b["stack"] == "python":
            svc = python_service(b, port, settings)
        elif b["stack"] == "java":
            svc = java_service(b, port, settings)
        else:
            svc = node_service(b, port, settings)
        svc["backend"] = True
        services.append(svc)
        if target is None:
            target = svc["name"]
        port += 1
    if not services:
        return {"runnable": False, "reason": "실행할 수 있는 웹 프로젝트 구성을 찾지 못했습니다.", "services": [],
                "target": None, "mobile": False}
    tsvc = next(s for s in services if s["name"] == target)
    if not tsvc.get("start") and not tsvc.get("static_dir"):
        return {"runnable": False, "reason": tsvc.get("missing") or "시작 명령을 찾지 못했습니다(package.json의 start 스크립트 등).",
                "services": services, "target": target, "mobile": mobile}
    return {"runnable": True, "reason": "", "services": services, "target": target, "mobile": mobile}
