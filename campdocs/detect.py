"""Project detection: subprojects, technologies, web vs app. Railpack supplies build facts."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .config import TOOLS

SKIP_DIRS = {"node_modules", ".git", "build", "dist", ".next", "venv", ".venv", "env", "__pycache__",
             "Pods", ".dart_tool", "target", ".gradle", "vendor", "out", "coverage", ".idea", ".vscode",
             "site-packages"}
PLATFORM_DIRS = {"ios", "android", "macos", "windows", "linux", "web"}

# Dependency name -> technology label (manifest facts, not prose).
NODE_TECH = [
    ("next", "Next.js", "frontend"), ("react-native", "React Native", "app"), ("expo", "Expo", "app"),
    ("react", "React", "frontend"), ("vue", "Vue", "frontend"), ("nuxt", "Nuxt", "frontend"),
    ("svelte", "Svelte", "frontend"), ("@sveltejs/kit", "SvelteKit", "frontend"),
    ("@angular/core", "Angular", "frontend"), ("vite", "Vite", "tool"), ("react-scripts", "Create React App", "tool"),
    ("express", "Express", "backend"), ("@nestjs/core", "NestJS", "backend"), ("koa", "Koa", "backend"),
    ("fastify", "Fastify", "backend"), ("socket.io", "Socket.IO", "lib"),
    ("mongoose", "MongoDB(Mongoose)", "db"), ("mongodb", "MongoDB", "db"), ("prisma", "Prisma", "db"),
    ("@prisma/client", "Prisma", "db"), ("sequelize", "Sequelize", "db"), ("typeorm", "TypeORM", "db"),
    ("pg", "PostgreSQL", "db"), ("mysql2", "MySQL", "db"), ("mysql", "MySQL", "db"), ("sqlite3", "SQLite", "db"),
    ("firebase", "Firebase", "lib"), ("tailwindcss", "Tailwind CSS", "lib"), ("typescript", "TypeScript", "lang"),
    ("electron", "Electron", "app"),
]
PY_TECH = [("fastapi", "FastAPI", "backend"), ("flask", "Flask", "backend"), ("django", "Django", "backend"),
           ("sqlalchemy", "SQLAlchemy", "db"), ("sqlmodel", "SQLModel", "db"), ("pymongo", "MongoDB", "db"),
           ("psycopg2", "PostgreSQL", "db"), ("psycopg2-binary", "PostgreSQL", "db"), ("psycopg", "PostgreSQL", "db"),
           ("pymysql", "MySQL", "db"), ("streamlit", "Streamlit", "frontend"), ("torch", "PyTorch", "lib"),
           ("tensorflow", "TensorFlow", "lib"), ("openai", "OpenAI API", "lib"), ("djangorestframework", "Django REST framework", "backend")]


def _read(p: Path, limit=400_000) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def iter_files(root: Path, exts: tuple[str, ...] = (), max_files=6000, skip=SKIP_DIRS):
    count = 0
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_symlink():
                continue
            if e.is_dir():
                if e.name not in skip and not e.name.startswith("."):
                    stack.append(e)
            elif not exts or e.name.endswith(exts):
                yield e
                count += 1
                if count >= max_files:
                    return


def _pkg_deps(pkg: dict) -> dict:
    deps = {}
    for k in ("dependencies", "devDependencies", "peerDependencies"):
        deps.update(pkg.get(k) or {})
    return deps


def _py_deps(d: Path) -> set[str]:
    names = set()
    text = _read(d / "requirements.txt") + "\n" + _read(d / "Pipfile") + "\n" + _read(d / "pyproject.toml")
    for line in text.splitlines():
        line = line.strip().strip('"\',').lower()
        m = re.match(r"^([a-z0-9_.\-]+)\s*(\[.*\])?\s*([=<>~!]=?.*)?$", line)
        if m:
            names.add(m.group(1).replace("_", "-"))
        m2 = re.match(r'^"?([a-z0-9_.\-]+)\s*[=<>~!\[]', line)
        if m2:
            names.add(m2.group(1).replace("_", "-"))
    return names


def find_subprojects(repo: Path) -> list[dict]:
    """Directories (depth <= 3) that hold a project manifest."""
    found = []
    markers = ["package.json", "requirements.txt", "pyproject.toml", "Pipfile", "manage.py", "pubspec.yaml",
               "build.gradle", "build.gradle.kts", "pom.xml", "Podfile", "Package.swift"]

    def walk(d: Path, depth: int):
        names = set()
        try:
            names = {e.name for e in d.iterdir()}
        except OSError:
            return
        hit = [m for m in markers if m in names] + [n for n in names if n.endswith(".xcodeproj")]
        if hit:
            found.append({"path": d, "rel": str(d.relative_to(repo)) or ".", "markers": hit})
        if depth >= 3:
            return
        cross_platform = "pubspec.yaml" in names
        for e in sorted(d.iterdir()):
            if not e.is_dir() or e.is_symlink() or e.name in SKIP_DIRS or e.name.startswith("."):
                continue
            if cross_platform and e.name in PLATFORM_DIRS:
                continue
            walk(e, depth + 1)

    walk(repo, 0)
    return found


def classify_subproject(sp: dict) -> dict:
    d: Path = sp["path"]
    markers = sp["markers"]
    techs: list[tuple[str, str]] = []
    info = {"rel": sp["rel"], "path": str(d), "techs": [], "role": None, "stack": None, "pkg": None}
    if "package.json" in markers:
        try:
            pkg = json.loads(_read(d / "package.json"))
        except ValueError:
            pkg = {}
        deps = _pkg_deps(pkg)
        info["pkg"] = {"scripts": pkg.get("scripts") or {}, "deps": sorted(deps), "engines": pkg.get("engines") or {},
                       "main": pkg.get("main"), "name": pkg.get("name")}
        for dep, label, role in NODE_TECH:
            if dep in deps:
                techs.append((label, role))
        techs.append(("Node.js", "lang"))
    if {"requirements.txt", "pyproject.toml", "Pipfile", "manage.py"} & set(markers):
        deps = _py_deps(d)
        for dep, label, role in PY_TECH:
            if dep in deps:
                techs.append((label, role))
        if "manage.py" in markers and not any(t[0] == "Django" for t in techs):
            techs.append(("Django", "backend"))
        techs.append(("Python", "lang"))
    if "pubspec.yaml" in markers:
        text = _read(d / "pubspec.yaml")
        if re.search(r"^\s*flutter\s*:", text, re.M) or "sdk: flutter" in text:
            techs.append(("Flutter", "app"))
        techs.append(("Dart", "lang"))
    gradle = _read(d / "build.gradle") + _read(d / "build.gradle.kts") + _read(d / "app" / "build.gradle") + \
        _read(d / "app" / "build.gradle.kts") + _read(d / "settings.gradle") + _read(d / "settings.gradle.kts")
    pom = _read(d / "pom.xml")
    if gradle or pom:
        jvm = gradle + pom
        if "com.android.application" in jvm or "com.android.library" in jvm or \
                (d / "app" / "src" / "main" / "AndroidManifest.xml").exists() or (d / "src" / "main" / "AndroidManifest.xml").exists():
            kotlin = "kotlin" in jvm.lower() or any(True for _ in iter_files(d, (".kt",), max_files=1))
            techs.append(("Android", "app"))
            techs.append(("Kotlin" if kotlin else "Java", "lang"))
            if "compose" in jvm.lower():
                techs.append(("Jetpack Compose", "lib"))
        elif "spring-boot" in jvm or "org.springframework.boot" in jvm:
            techs.append(("Spring Boot", "backend"))
            if "spring-boot-starter-data-jpa" in jvm:
                techs.append(("JPA", "db"))
            techs.append(("Kotlin" if "kotlin" in jvm.lower() else "Java", "lang"))
            if "thymeleaf" in jvm:
                techs.append(("Thymeleaf", "frontend"))
        else:
            techs.append(("Java/Kotlin(JVM)", "lang"))
    if "Podfile" in markers or "Package.swift" in markers or any(m.endswith(".xcodeproj") for m in markers):
        techs.append(("iOS(Swift)", "app"))
    seen = set()
    for label, role in techs:
        if label not in seen:
            seen.add(label)
            info["techs"].append({"name": label, "role": role})
    roles = {t["role"] for t in info["techs"]}
    names = {t["name"] for t in info["techs"]}
    if "Flutter" in names:
        info["role"], info["stack"] = "app", "flutter"
    elif "Expo" in names:
        info["role"], info["stack"] = "app", "expo"
    elif "React Native" in names:
        info["role"], info["stack"] = "app", "react-native"
    elif "Android" in names:
        info["role"], info["stack"] = "app", "android"
    elif "iOS(Swift)" in names and not (roles & {"frontend", "backend"}):
        info["role"], info["stack"] = "app", "ios"
    elif "frontend" in roles or ("Vite" in names):
        info["role"], info["stack"] = "frontend", "node"
    elif "Spring Boot" in names:
        info["role"], info["stack"] = "backend", "java"
    elif "backend" in roles:
        info["role"], info["stack"] = "backend", "python" if "Python" in names else "node"
    elif "Node.js" in names:
        scripts = (info["pkg"] or {}).get("scripts") or {}
        runnable = any(k in scripts for k in ("start", "dev", "serve")) or any(
            (d / n).exists() for n in ("server.js", "index.js", "app.js"))
        info["role"], info["stack"] = ("backend" if runnable else "other"), "node"
    elif "Python" in names:
        info["role"], info["stack"] = "other", "python"
    else:
        info["role"], info["stack"] = "other", None
    # plain static site with index.html next to package.json-less dir handled by caller
    return info


def railpack_info(path: Path, timeout=90) -> dict | None:
    exe = TOOLS / "railpack" / "railpack"
    if not exe.exists():
        return None
    try:
        r = subprocess.run([str(exe), "info", "--format", "json", str(path)], capture_output=True, text=True,
                           timeout=timeout, env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"})
        data = json.loads(r.stdout)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None
    return data if data.get("success") else {"failed": True, "logs": data.get("logs", [])}


def analyze(repo: Path, use_railpack=True) -> dict:
    subs = [classify_subproject(sp) for sp in find_subprojects(repo)]
    # Flutter/RN projects contain android/ios dirs: those belong to the cross-platform app.
    cross = [s for s in subs if s["stack"] in ("flutter", "expo", "react-native")]
    if cross:
        subs = [s for s in subs if not (s["stack"] in ("android", "ios") and any(
            Path(s["path"]).parent == Path(c["path"]) for c in cross))]
    subs = [s for s in subs if s["techs"]]
    if len(subs) > 1:
        # a bare root manifest (workspaces / "concurrently" scripts) next to real subprojects is not a project itself
        subs = [s for s in subs if not (s["rel"] == "." and {t["role"] for t in s["techs"]} <= {"lang", "tool", "lib"})]
    if not subs and (repo / "index.html").exists():
        subs = [{"rel": ".", "path": str(repo), "techs": [{"name": "HTML/CSS/JS", "role": "frontend"}],
                 "role": "frontend", "stack": "static", "pkg": None}]
    if use_railpack:
        for s in subs:
            if s["stack"] in ("node", "python", "java"):
                s["railpack"] = railpack_info(Path(s["path"]))
    apps = [s for s in subs if s["role"] == "app"]
    fronts = [s for s in subs if s["role"] == "frontend"]
    backs = [s for s in subs if s["role"] == "backend"]
    if apps and not fronts:
        kind = "app"
    elif fronts or backs:
        kind = "web"
    elif apps:
        kind = "app"
    else:
        kind = "unknown"
    techs: list[str] = []
    for group in (apps, fronts, backs, subs):
        for s in group:
            for t in s["techs"]:
                if t["name"] not in techs and t["role"] != "lang":
                    techs.append(t["name"])
    for s in subs:
        for t in s["techs"]:
            if t["name"] not in techs:
                techs.append(t["name"])
    app_stack = apps[0]["stack"] if apps else None
    return {"kind": kind, "kind_label": {"web": "웹 프로젝트", "app": "앱 프로젝트", "unknown": "판별 불가"}[kind],
            "app_stack": app_stack, "techs": techs, "subprojects": subs}


def readme_text(repo: Path, limit=6000) -> str:
    for name in ("README.md", "readme.md", "README.MD", "Readme.md", "README", "README.txt"):
        p = repo / name
        if p.exists():
            return _read(p, limit)
    return ""


def env_hints(repo: Path) -> list[str]:
    """Environment variable names the project expects (from .env.example-like files)."""
    names = []
    for p in iter_files(repo, max_files=4000):
        n = p.name
        if n in (".env.example", ".env.sample", ".env.template", "env.example", ".env.local.example", ".env.development.example"):
            for line in _read(p).splitlines():
                m = re.match(r"^\s*([A-Z][A-Z0-9_]+)\s*=", line)
                if m and m.group(1) not in names:
                    names.append(m.group(1))
    return names[:30]
