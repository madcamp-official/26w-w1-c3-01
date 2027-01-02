"""Markdown documents, rendered only from the project model. One renderer per deliverable; two V1 documents
(IA 및 화면 설계서, DB 스키마) hold two deliverables when both are chosen. Cross links only point at chosen files."""
from __future__ import annotations

from . import catalog, erd
from .model import EDITED_KO, EVIDENCE, github_url

SOURCE_KO = {"run": "격리 환경에서 직접 실행해 캡처", "deploy": "배포 주소를 캡처(직접 실행 실패/미실행 대체)",
             "upload": "팀이 업로드한 이미지(직접 실행 실패/미실행 대체)", "none": "실제 화면 자료 없음"}
ORIGIN_KO = {"planned": "원래 기획", "restored": "코드에서 복원"}
STATUS_KO = {"implemented": "구현됨", "not_implemented_or_unknown": "미구현 또는 확인 불가"}
KIND_KO = {"rest_route": "REST 라우트", "edge_route": "Edge Function 경로", "edge_function": "Edge Function",
           "http": "HTTP 클라이언트", "observed_http": "실행 중 관찰한 요청", "supabase_table": "Supabase 테이블",
           "supabase_rpc": "Supabase RPC", "supabase_auth": "Supabase 인증", "supabase_storage": "Supabase 스토리지",
           "supabase_function": "Supabase 함수 호출", "supabase_realtime": "Supabase 실시간", "firebase_firestore": "Firestore",
           "firebase_auth": "Firebase 인증", "firebase_storage": "Firebase 스토리지", "firebase_function": "Firebase 함수",
           "firebase_rtdb": "Firebase Realtime DB", "graphql": "GraphQL", "sdk": "외부 SDK"}
CONV_KO = {"purpose": "최초 개발 목적", "requirement_change": "요구사항 변경", "tech_choice": "기술 선택 이유",
           "problem_solving": "문제 해결 과정", "decision": "의사결정 근거"}
NO_INPUT = "입력 없음"


def cell(s) -> str:
    return str(s if s not in (None, "") else "-").replace("|", "\\|").replace("\n", " ")


class Ctx:
    def __init__(self, model: dict, selection: list[str], layout: str, images: dict):
        self.m = model
        self.sel = selection
        self.layout = layout            # flat | github (README.md + docs/ + images/)
        self.images = images            # diagram name -> file name in images/
        self.file_of = {}
        for keys, fname, _t in catalog.units(selection, model.get("published_files")):
            for k in keys:
                self.file_of[k] = fname
        self.by_id = {}
        for k in ("features", "screens", "apis", "tables", "components", "requirements", "rules", "nfrs", "media"):
            for it in model.get(k, []):
                self.by_id[it["id"]] = it

    def img(self, name: str, alt: str) -> str:
        pre = "../images/" if self.layout == "github" else "images/"
        return f"![{alt}]({pre}{name})"

    def link(self, key: str, label: str | None = None) -> str:
        """Link to another chosen document; plain text when it was not chosen."""
        label = label or catalog.TITLE[key]
        f = self.file_of.get(key)
        return f"[{label}]({f})" if f else label

    def ev(self, e: dict, short=False) -> str:
        if not e:
            return EVIDENCE["unknown"]
        s = EVIDENCE.get(e.get("kind"), "확인 불가")
        if e.get("edited"):
            s += f" · {EDITED_KO}"
        refs = []
        for r in e.get("refs", [])[: (1 if short else 3)]:
            url = github_url(self.m, r)
            t = f"{r['file']}" + (f":{r['line']}" if r.get("line") else "")
            refs.append(f"[`{t}`]({url})" if url else f"`{t}`")
        return s + (" — " + ", ".join(refs) if refs else "")

    def name(self, item_id: str) -> str:
        it = self.by_id.get(item_id)
        if not it:
            return item_id
        return f"{item_id} {it.get('name') or it.get('title') or it.get('target') or ''}".strip()

    def names(self, ids, limit=8) -> str:
        ids = list(ids or [])
        if not ids:
            return "-"
        out = ", ".join(self.name(i) for i in ids[:limit])
        return out + (f" 외 {len(ids) - limit}개" if len(ids) > limit else "")


def main_subprojects(p: dict) -> list[dict]:
    """The app/front-end/back-end parts (a root manifest next to the same stack and helper tools left out)."""
    subs = [sp for sp in p["subprojects"] if sp["role"] in ("frontend", "backend", "app")] or p["subprojects"][:1]
    stacks = [sp.get("stack") for sp in subs]
    return [sp for sp in subs if not (sp["rel"] == "." and stacks.count(sp.get("stack")) > 1)]


def header(c: Ctx, title: str) -> str:
    p = c.m["project"]
    commit = (p.get("commit") or "")[:10]
    md = (f"# {title}\n\n- 프로젝트: [{p['owner']}/{p['repo']}]({p['html_url']})\n- 종류: {p['kind_label']}\n"
          f"- 사용 기술: {', '.join(p['techs']) or '판별 못 함'}\n")
    if commit:
        md += f"- 분석한 커밋: [`{commit}`]({p['html_url']}/tree/{p['commit']})\n"
    return md + f"- 생성일: {c.m.get('generated_at', '')}\n\n"


def ai_note(c: Ctx, task: str) -> str:
    t = c.m["ai"]["tasks"].get(task) or {}
    if t.get("status") == "failed":
        return (f"> ⚠️ **AI 작성 실패** — {t.get('error')}. 이 부분의 서술은 AI가 쓰지 못했습니다. "
                "아래는 코드와 입력에서 직접 뽑은 정보만으로 채운 내용입니다.\n\n")
    if t.get("status") in ("not_needed", None) and task in ("ai_plan",):
        return ""
    return ""


def legend() -> str:
    return ("> 근거 표시: 코드 확인 · 실행 확인 · 사용자 입력 · 대화 기록 · 추정 · 확인 불가 (사용자가 고친 항목은 '사용자 수정'). "
            "코드 위치는 분석한 커밋의 GitHub 주소로 연결됩니다.\n\n")


# ------------------------------------------------------------------ 한눈에 이해
def d_summary(c: Ctx) -> str:
    m, p = c.m, c.m["project"]
    plan = m.get("plan") or {}
    md = ai_note(c, "ai_plan")
    md += "## 이 서비스는\n\n"
    if plan.get("summary_plain"):
        md += plan["summary_plain"] + "\n\n"
    else:
        md += (p.get("description") or "저장소 설명이 없어 한 줄 소개를 확인하지 못했습니다") + f" ({p['kind_label']})\n\n"
    md += "## 주요 기능\n\n"
    core = plan.get("core_features") or []
    if core:
        md += "".join(f"- **{x['name']}** — {x['summary']}\n" for x in core[:7])
    elif m["features"]:
        md += "".join(f"- {f['name']}\n" for f in m["features"][:7])
    else:
        md += "- 확인된 기능 목록 없음\n"
    md += "\n## 무엇으로 만들었나\n\n"
    roles = {"frontend": "화면", "backend": "서버", "app": "앱", "lib": "사용 도구", "tool": "사용 도구"}
    for sp in main_subprojects(p)[:4]:
        md += f"- {roles.get(sp['role'], '기타')}: {', '.join(sp['techs'][:5])}\n"
    ext = [x for x in m.get("components", []) if x["kind"] == "external"]
    if ext:
        md += "- 함께 쓰는 외부 서비스: " + ", ".join(x["name"] for x in ext[:6]) + "\n"
    if m["tables"]:
        md += f"- 저장하는 데이터 종류: {len(m['tables'])}가지(" + ", ".join(t["name"] for t in m["tables"][:6]) + (" 등" if len(m["tables"]) > 6 else "") + ")\n"
    md += f"\n화면 {len(m['screens'])}개 · 기능 {len(m['features'])}개 · 데이터 연결 {len(m['apis'])}개를 코드에서 찾았습니다."
    more = [c.link(k) for k in ("screen_features", "dataflow", "spec", "erd") if k in c.file_of]
    if more:
        md += " 자세한 내용: " + ", ".join(more)
    return md + "\n"


def d_screen_features(c: Ctx) -> str:
    m = c.m
    md = ai_note(c, "ai_screens") + legend()
    if not m["screens"]:
        return md + f"**실제 화면 자료 없음** — 코드와 실행에서 화면을 찾지 못했습니다. {screen_reason(c)}\n"
    for s in sorted(m["screens"], key=lambda s: (s.get("depth") or 0, s["id"])):
        md += f"## {s['id']} {s['name']}\n\n"
        if s.get("images"):
            im = s["images"][0]
            md += c.img(im["file"], s["name"]) + "\n\n"
        else:
            md += f"- 실제 화면 자료 없음 ({one_screen_reason(c)})\n"
        if s.get("description"):
            md += s["description"] + "\n\n"
        acts = s.get("user_actions") or [a["label"] + " → " + c.name(a["to"]) for a in s["actions"]]
        md += "- 할 수 있는 것: " + ("; ".join(acts[:8]) if acts else "코드·실행에서 확인된 행동 없음") + "\n"
        md += "- 연결된 기능: " + c.names(s["feature_ids"]) + "\n"
        md += f"- 근거: {c.ev(s['evidence'], True)}\n\n"
    return md


def d_dataflow(c: Ctx) -> str:
    m = c.m
    md = legend()
    if c.images.get("dataflow"):
        md += c.img(c.images["dataflow"], "데이터 흐름도") + "\n\n"
    rows = []
    for s in m["screens"]:
        for aid in s["api_ids"]:
            a = c.by_id.get(aid)
            if not a:
                continue
            tabs = a["table_ids"] or ["-"]
            for t in tabs:
                rows.append((s, a, c.by_id.get(t)))
    if not rows:
        md += "화면 → API → 테이블로 이어지는 연결을 코드에서 찾지 못했습니다(화면 코드와 호출 코드가 이어지지 않거나 API를 쓰지 않음).\n\n"
    else:
        md += "## 데이터가 오가는 길 (화면 → API·외부 서비스 → DB 테이블)\n\n| 화면 | API·외부 서비스 | 테이블 | 근거 |\n|---|---|---|---|\n"
        for s, a, t in rows[:80]:
            md += (f"| {cell(s['id'] + ' ' + s['name'])} | {cell(a['id'] + ' ' + KIND_KO.get(a['kind'], a['kind']) + ' ' + a['target'])} | "
                   f"{cell((t['id'] + ' ' + t['name']) if t else '-')} | {cell(c.ev(a['evidence'], True))} |\n")
        md += "\n"
    orphan = [a for a in m["apis"] if a["table_ids"] and not a["screen_ids"]]
    if orphan:
        md += "화면과의 연결은 확인하지 못했지만 테이블을 쓰는 호출: " + ", ".join(f"{a['id']} {a['target']}" for a in orphan[:12]) + "\n"
    return md


# ------------------------------------------------------------------ 기획
def d_plan(c: Ctx) -> str:
    m, p = c.m, c.m["project"]
    plan = m.get("plan") or {}
    md = ai_note(c, "ai_plan")
    md += "## 주제\n\n" + (f"{p['repo']} — {p['description']}" if p.get("description") else p["repo"]) + "\n\n"
    md += "## 배경\n\n" + ((plan.get("background") or "") + (" (추정)" if plan.get("background_estimated") else "")
                          if plan.get("background") else "(AI 작성 실패 또는 근거 없음으로 비어 있음)") + "\n\n"
    purpose = [cv for cv in m.get("conversations", []) if cv["kind"] == "purpose"]
    if purpose:
        md += "대화 기록에서 확인한 최초 개발 목적:\n\n" + "".join(
            f"- {cv['summary']} — 근거: 대화 기록{(' · “' + cv['quote'][:80] + '”') if cv['quote'] else ''}"
            + (" · **현재 코드와 다름**" if cv["current_code"] == "different" else "") + "\n" for cv in purpose) + "\n"
    md += "## 목표(목적)\n\n" + ("".join(f"- {g}\n" for g in plan.get("goals") or []) or "- (AI 작성 실패로 비어 있음)\n") + "\n"
    md += "## 대상 사용자(예상 사용자)\n\n" + ("".join(f"- {u}\n" for u in plan.get("target_users") or []) or "- (AI 작성 실패로 비어 있음)\n") + "\n"
    md += "## 핵심 기능\n\n"
    if plan.get("core_features"):
        md += "".join(f"- **{f['name']}**: {f['summary']}{' (추정)' if f.get('estimated') else ''}\n" for f in plan["core_features"])
    else:
        md += "".join(f"- {f['id']} {f['name']}\n" for f in m["features"][:12]) or "- 확인된 기능 없음\n"
    md += f"\n자세한 기능: {c.link('spec')}\n\n" if "spec" in c.file_of else "\n"
    md += "## 팀원별 역할\n\n"
    if p["team"]:
        md += "| 이름 | 역할 |\n|---|---|\n" + "".join(f"| {cell(t['name'])} | {cell(t['role'] or NO_INPUT)} |\n" for t in p["team"]) + "\n"
    else:
        md += f"{NO_INPUT}\n\n"
    md += "## 개발 일정\n\n" + (p["schedule"].strip() + "\n\n" if p.get("schedule") else f"{NO_INPUT}\n\n")
    changes = [cv for cv in m.get("conversations", []) if cv["kind"] in ("requirement_change", "decision")]
    if changes:
        md += "## 대화 기록에서 본 기획 변경\n\n" + "".join(
            f"- [{CONV_KO[cv['kind']]}] {cv['summary']} — 근거: 대화 기록" + (" · **현재 코드와 다름**" if cv["current_code"] == "different" else "")
            + "\n" for cv in changes) + "\n"
    return md


def d_requirements(c: Ctx) -> str:
    m = c.m
    md = ai_note(c, "ai_plan") + legend()
    md += ("요구사항은 '원래 기획'(README·저장소 안 기획 문서, 기획 메모, 대화 기록, 팀 입력에 근거)과 '코드에서 복원'으로 나눕니다. "
           "기획에 있지만 코드에서 찾지 못한 것은 '미구현 또는 확인 불가'입니다. 우선순위는 팀이 입력한 것만 적습니다.\n\n")
    if not m["requirements"]:
        return md + "요구사항을 정리할 자료가 없습니다.\n"
    md += "| ID | 요구사항 | 구분 | 구현 | 우선순위 | 관련 기능 | 근거 |\n|---|---|---|---|---|---|---|\n"
    for r in m["requirements"]:
        md += (f"| {r['id']} | {cell(r['title'])} | {ORIGIN_KO[r['origin']]} | {STATUS_KO[r['status']]} | "
               f"{cell(r['priority'] or '-')} | {cell(', '.join(r['feature_ids']) or '-')} | {cell(c.ev(r['evidence'], True))} |\n")
    miss = [r for r in m["requirements"] if r["origin"] == "planned" and r["status"] != "implemented"]
    md += "\n## 미구현 또는 확인 불가\n\n" + ("".join(f"- {r['id']} {r['title']}\n" for r in miss) or "- 없음\n")
    md += "\n## 상세\n\n"
    for r in m["requirements"]:
        md += f"### {r['id']} {r['title']}\n\n{r['description'] or ''}\n\n- 구분: {ORIGIN_KO[r['origin']]}"
        if r["origin_sources"]:
            md += " (" + ", ".join({"readme": "README", "memo": "기획 메모", "chat": "대화 기록", "team": "팀 입력", "code": "코드"}.get(x, x)
                                   for x in r["origin_sources"]) + ")"
        md += f"\n- 구현 여부: {STATUS_KO[r['status']]}\n"
        if r.get("quote"):
            md += f"- 근거 문장: “{r['quote'][:200]}”\n"
        md += f"- 관련 기능: {c.names(r['feature_ids'])}\n- 관련 규칙: {c.names(r['rule_ids'])}\n\n"
    return md


def d_rules(c: Ctx) -> str:
    m = c.m
    md = ai_note(c, "ai_plan") + legend()
    if not m["rules"]:
        return md + "코드나 입력에서 확인된 업무 규칙이 없습니다(근거 없는 정책은 만들지 않습니다).\n"
    md += "| ID | 규칙 | 관련 요구사항 | 관련 기능 | 근거 |\n|---|---|---|---|---|\n"
    for r in m["rules"]:
        md += (f"| {r['id']} | {cell(r['title'])}: {cell(r['description'])} | {cell(', '.join(r['requirement_ids']) or '-')} | "
               f"{cell(', '.join(r['feature_ids']) or '-')} | {cell(c.ev(r['evidence']))} |\n")
    return md + "\n"


def d_spec(c: Ctx) -> str:
    m = c.m
    md = ai_note(c, "ai_plan") + legend()
    if not m["features"]:
        return md + "코드에서 기능 목록을 확인할 수 없습니다.\n"
    md += "| ID | 기능 | 관련 요구사항 | 우선순위 | 근거 |\n|---|---|---|---|---|\n"
    for f in m["features"]:
        md += (f"| {f['id']} | {cell(f['name'])} | {cell(', '.join(f['requirement_ids']) or '-')} | {cell(f['priority'] or '-')} | "
               f"{cell(c.ev(f['evidence'], True))} |\n")
    md += "\n"
    for f in m["features"]:
        md += f"## {f['id']} {f['name']}\n\n"
        md += (f["description"] or "설명: AI 작성 실패 또는 미작성(코드 구조로만 묶은 기능)") + "\n\n"
        md += f"- 관련 요구사항: {c.names(f['requirement_ids'])}\n- 관련 규칙: {c.names(f['rule_ids'])}\n"
        md += f"- 우선순위: {f['priority'] or NO_INPUT}\n"
        if f["steps"]:
            md += "- 동작 과정:\n" + "".join(f"  {i}. {s}\n" for i, s in enumerate(f["steps"], 1))
        if f["exceptions"]:
            md += "- 예외 조건:\n" + "".join(f"  - {s}\n" for s in f["exceptions"])
        md += f"- 관련 화면: {c.names(f['screen_ids'])}\n- 관련 API: {c.names(f['api_ids'])}\n- 관련 DB 테이블: {c.names(f['table_ids'])}\n"
        md += "- 코드 위치: " + (", ".join(c.ev({"kind": "code", "refs": [_ref(r)]}).replace("코드 확인 — ", "") for r in f["code_refs"][:4])
                              if f["code_refs"] else "확인 불가") + "\n"
        note = (c.m.get("architecture") or {}).get("feature_notes", {}).get(f["id"])
        if note:
            md += f"- 고칠 때 함께 볼 것: {note}\n"
        md += f"- 근거: {c.ev(f['evidence'])}\n\n"
    return md


def _ref(s: str) -> dict:
    f, _, line = s.rpartition(":")
    return {"file": f, "line": int(line)} if line.isdigit() else {"file": s, "line": None}


def d_nfr(c: Ctx) -> str:
    m = c.m
    md = ai_note(c, "ai_plan") + legend()
    md += "비기능 요구사항은 코드 줄이나 입력 문장에 근거가 있는 것만 적습니다(근거 없는 성능·보안 조건은 만들지 않음).\n\n"
    if not m["nfrs"]:
        return md + "근거가 확인된 비기능 요구사항이 없습니다.\n"
    md += "| ID | 분류 | 내용 | 관련 요구사항 | 근거 |\n|---|---|---|---|---|\n"
    for n in m["nfrs"]:
        md += (f"| {n['id']} | {cell(n['category'])} | {cell(n['description'])}" + (f" (“{cell(n['quote'][:80])}”)" if n.get("quote") else "")
               + f" | {cell(', '.join(n['requirement_ids']) or '-')} | {cell(c.ev(n['evidence']))} |\n")
    return md + "\n"


# ------------------------------------------------------------------ 화면·사용자 경험
def screen_reason(c: Ctx) -> str:
    run = c.m.get("run") or {}
    return run.get("screen_note") or ((run.get("info") or {}).get("reason")) or "실행하지 않았고 올린 화면 자료도 없습니다"


def one_screen_reason(c: Ctx) -> str:
    """Why one screen has no image although others may have one."""
    m = c.m
    src = (m.get("run") or {}).get("screen_source") or "none"
    if src in ("run", "deploy") or any(s["images"] for s in m["screens"]):
        return "이 화면은 실행 중 캡처되지 않았고(링크·버튼으로 도달하지 못함) 연결된 사용자 화면 자료도 없습니다"
    return screen_reason(c)


def d_ia(c: Ctx) -> str:
    m = c.m
    md = legend() + "## 페이지 구조도 (계층형 IA)\n\n"
    if c.images.get("ia"):
        md += c.img(c.images["ia"], "페이지 구조도") + "\n\n"
    if not m["screens"]:
        return md + "코드와 실행 화면에서 페이지 구조를 확인할 수 없습니다.\n\n"
    md += ("Depth 0은 시작(홈) 화면, Depth 1은 홈에서 바로 가는 큰 메뉴, Depth 2는 그 메뉴 안의 화면, Depth 3 이하는 세부 화면입니다. "
           "라우트, 메뉴·내비게이션, 버튼 동작, 실행 중 관찰한 이동으로 정했습니다.\n\n")
    kids: dict = {}
    for s in m["screens"]:
        kids.setdefault(s.get("parent"), []).append(s)
    root = next((s for s in m["screens"] if s.get("depth") == 0), None)

    def walk(pid, depth):
        out = ""
        for s in sorted(kids.get(pid, []), key=lambda x: x["id"]):
            if s is root and pid is not None:
                continue
            flag = " (연결 경로 확인 안 됨)" if s.get("unreached") else ""
            out += "  " * depth + f"- Depth {s['depth']} · {s['id']} {s['name']}" + (f" (`{s['route']}`)" if s.get("route") else "") + f"{flag}\n"
            out += walk(s["id"], depth + 1)
        return out
    md += walk(None, 0) + "\n"
    md += "| ID | 화면 | 경로/이름 | Depth | 상위 화면 | 정의 위치 |\n|---|---|---|---|---|---|\n"
    for s in sorted(m["screens"], key=lambda x: (x.get("depth") or 0, x["id"])):
        md += (f"| {s['id']} | {cell(s['name'])} | `{cell(s.get('route') or s['key'])}` | {s.get('depth')} | "
               f"{cell(c.name(s['parent']) if s.get('parent') else '-')} | {cell(c.ev(s['evidence'], True))} |\n")
    if "userflow" in c.file_of:
        md += f"\n화면 사이의 이동은 {c.link('userflow')}를 보세요.\n"
    return md + "\n"


def d_screens(c: Ctx) -> str:
    m = c.m
    md = ai_note(c, "ai_screens") + "## 화면 설계서(페이지별)\n\n"
    run = m.get("run") or {}
    src = run.get("screen_source") or "none"
    md += f"화면 출처: {SOURCE_KO.get(src, src)}"
    if m.get("media"):
        linked = sum(1 for x in m["media"] if x["linked_screen"])
        md += f" · 사용자 제공 화면 {len(m['media'])}장(연결 {linked}장, 연결 안 됨 {len(m['media']) - linked}장)"
    md += "\n\n"
    uploads = [x for x in m.get("media", []) if x["source"] == "upload"]
    if not any(s["images"] for s in m["screens"]) and not (src == "upload" and uploads):
        md += f"**실제 화면 자료 없음** (실행 화면 없음) — {screen_reason(c)}\n\n"
    if src == "upload" and uploads and not any(x["linked_screen"] for x in uploads):
        md += "직접 실행이 안 되어(또는 실행하지 않아) 팀이 올린 화면 자료를 실제 화면으로 씁니다(사용자 제공 화면).\n\n"
        for x in uploads:
            md += c.img(x["file"], f"{x['id']} 사용자 제공 화면") + f"\n\n*{x['id']} · 사용자 제공 화면*\n\n"
        uploads_shown = True
    else:
        uploads_shown = False
    if not m["screens"]:
        return md + "코드에서 화면을 찾지 못했습니다.\n"
    for s in sorted(m["screens"], key=lambda x: (x.get("depth") or 0, x["id"])):
        md += f"### {s['id']} {s['name']}" + (" (사용자 수정)" if s.get("name_edited") else "") + "\n\n"
        if s.get("route"):
            md += f"- 주소/경로: `{s['route']}`\n"
        md += f"- 위치: Depth {s.get('depth')}" + (f", 상위 {c.name(s['parent'])}" if s.get("parent") else "") + "\n"
        md += f"- 코드 위치: {c.ev(s['evidence'])}\n\n"
        if s["images"]:
            for im in s["images"][:3]:
                tag = {"run": "실행 확인(직접 실행 캡처)", "deploy": "실행 확인(배포 주소 캡처)",
                       "user": "사용자 제공 화면" + (" · 사용자 수정" if im["evidence"].get("edited") else "")}[im["source"]]
                md += c.img(im["file"], f"{s['name']} — {tag}") + f"\n\n*{tag}*\n\n"
        else:
            md += f"실제 화면 자료 없음 — {one_screen_reason(c)}\n\n"
        if s.get("description"):
            md += s["description"] + "\n\n"
        elif s.get("captured_text"):
            md += f"화면 글자 발췌: {s['captured_text'][:200]}\n\n"
        if s["ui"]:
            md += "**주요 UI 요소**(코드 확인)\n\n" + "".join(
                f"- {u['type']}" + (f": {u['label']}" if u.get("label") else "") + "\n" for u in s["ui"][:12]) + "\n"
        acts = s["actions"]
        if acts or s.get("user_actions"):
            md += "**사용자 행동**\n\n"
            for a in acts[:10]:
                md += f"- {a['label']} → {c.name(a['to'])} ({'실행 확인' if a['observed'] else '코드 확인'})\n"
            for ua in (s.get("user_actions") or [])[:6]:
                md += f"- {ua}\n"
            md += "\n"
        md += f"- 관련 기능: {c.names(s['feature_ids'])}\n- 관련 API: {c.names(s['api_ids'])}\n\n"
    unl = [x for x in m.get("media", []) if not x["linked_screen"] and not (uploads_shown and x["source"] == "upload")]
    if unl:
        md += "### 연결 안 됨(사용자 제공 화면)\n\n확신이 낮거나 맞는 화면을 찾지 못한 자료입니다. 결과 화면에서 직접 연결할 수 있습니다.\n\n"
        for x in unl[:12]:
            md += c.img(x["file"], f"{x['id']} 연결 안 됨") + f"\n\n*{x['id']} · 사용자 제공 화면 · 연결 안 됨*\n\n"
    if not m.get("media_auto_link", True) and m.get("media"):
        md += "> 자동 연결을 끈 상태로 생성해 화면 이미지를 AI에 보내지 않았습니다.\n\n"
    return md


def d_userflow(c: Ctx) -> str:
    m = c.m
    md = legend()
    if c.images.get("userflow"):
        md += c.img(c.images["userflow"], "사용자 흐름도") + "\n\n*실선: 실행 중 관찰한 이동 · 점선: 코드로만 확인한 이동*\n\n"
    if not m["flows"]:
        return md + "화면 사이의 이동을 코드와 실행에서 확인하지 못했습니다.\n"
    md += "| ID | 출발 화면 | 행동 | 도착 화면 | 확인 방법 | 근거 |\n|---|---|---|---|---|---|\n"
    for f in m["flows"]:
        md += (f"| {f['id']} | {cell(c.name(f['from']))} | {cell(f['action'])} | {cell(c.name(f['to']))} | "
               f"{'관찰(실행 확인)' if f['observed'] else '코드 확인'}{' · 전역 메뉴' if f.get('global') else ''} | {cell(c.ev(f['evidence'], True))} |\n")
    return md + "\n"


def d_journey(c: Ctx) -> str:
    m = c.m
    md = legend() + ("확인된 화면 이동과 기능만으로 정리한 단계입니다. 팀이 입력하지 않은 감정·불편 사항은 적지 않습니다.\n\n")
    root = next((s for s in m["screens"] if s.get("depth") == 0), None)
    if not root:
        return md + "시작 화면을 확인하지 못해 여정을 만들 수 없습니다.\n"
    by = {s["id"]: s for s in m["screens"]}
    out = {}
    for f in m["flows"]:
        out.setdefault(f["from"], []).append(f)
    # one journey per Depth-1 branch: home -> menu -> first deeper screens
    n = 0
    for first in [f for f in out.get(root["id"], [])][:6]:
        n += 1
        md += f"## 여정 {n}: {by[first['to']]['name']}\n\n| 단계 | 화면 | 사용자 행동 | 관련 기능 | 근거 |\n|---|---|---|---|---|\n"
        steps = [(root, "시작", root["evidence"])]
        cur, seen = first, {root["id"]}
        while cur and cur["to"] not in seen and len(steps) < 6:
            s = by[cur["to"]]
            steps.append((s, cur["action"], cur["evidence"]))
            seen.add(s["id"])
            nxt = [f for f in out.get(s["id"], []) if f["to"] not in seen]
            cur = nxt[0] if nxt else None
        for i, (s, act, e) in enumerate(steps, 1):
            md += f"| {i} | {cell(s['id'] + ' ' + s['name'])} | {cell(act)} | {cell(', '.join(s['feature_ids']) or '-')} | {cell(c.ev(e, True))} |\n"
        md += "\n"
    if n == 0:
        md += f"시작 화면({root['name']})에서 다른 화면으로 가는 이동이 확인되지 않았습니다.\n"
    return md


# ------------------------------------------------------------------ 데이터·API
def d_erd(c: Ctx) -> str:
    m = c.m
    md = "## 간소화 ERD\n\n"
    if not m["tables"]:
        return md + "코드에서 DB 모델·마이그레이션·스키마 정의를 찾지 못했습니다.\n\n"
    info = c.images.get("erd_info") or {}
    if c.images.get("erd"):
        md += c.img(c.images["erd"], "간소화 ERD") + "\n\n"
    md += ("핵심 테이블의 PK·FK 컬럼과 관계만 보여 줍니다. 선은 자식 테이블의 FK 컬럼 행과 부모 테이블의 참조 키 컬럼 행을 잇고, "
           "다중도는 선 양 끝의 Crow's Foot 기호로만 표시합니다. 다중도는 FK·UNIQUE·NULL 허용 같은 제약조건으로 판별된 것만 그리며, "
           "제약이 없는 참조는 점선과 '?'(확인 불가)로 구분합니다.\n\n")
    md += ("**범례**\n\n| 기호 | 뜻 |\n|---|---|\n| `||` (막대 둘) | 정확히 하나 |\n| `o|` (원+막대) | 0개 또는 1개 |\n"
           "| `|<` (막대+까마귀발) | 1개 이상(제약조건만으로는 판별하지 않음) |\n| `o<` (원+까마귀발) | 0개 이상 |\n| 점선 + `?` | 확인 불가 |\n\n")
    if info:
        md += (f"표시한 테이블 {len(info.get('shown', []))}개 / 전체 {len(m['tables'])}개 · 관계선 {info.get('relations')}개 · "
               f"선 교차 {info.get('crossings')}개(단순 격자 배치였다면 {info.get('grid_crossings')}개)\n\n")
        hidden = [t["name"] for t in m["tables"] if t["name"] not in info.get("shown", [])]
        if hidden:
            md += "간소화 ERD에서 생략한 테이블(상세 스키마에 모두 있음): " + ", ".join(hidden) + "\n\n"
    if m["relations"]:
        md += "| 관계 | 자식(FK) | 부모(참조 키) | 자식 쪽 | 부모 쪽 | 근거 |\n|---|---|---|---|---|---|\n"
        for r in m["relations"]:
            md += (f"| {r['id']} | {r['child']}.{','.join(r['child_columns'])} | {r['parent']}.{','.join(r['parent_columns'])} | "
                   f"{erd.CARD_KO[r['child_end']]} | {erd.CARD_KO[r['parent_end']]} | {cell(c.ev(r['evidence'], True))} |\n")
        md += "\n"
    if "db" in c.file_of and c.file_of["db"] != c.file_of.get("erd"):
        md += f"컬럼·타입·인덱스·제약조건 전체는 {c.link('db')}에 있습니다.\n\n"
    return md


def d_db(c: Ctx) -> str:
    m = c.m
    md = ("## 상세 DB 스키마\n\n> 코드의 모델·마이그레이션·스키마 정의에서 직접 뽑았습니다. 코드에 없는 테이블·필드는 넣지 않았고, "
          "정의만으로 확정할 수 없는 항목은 '추정'으로 표시했습니다.\n\n")
    if not m["tables"]:
        md += "코드에서 DB 모델·마이그레이션·스키마 정의를 찾지 못했습니다(DB를 쓰지 않거나 지원하지 않는 방식일 수 있음).\n\n"
    else:
        orms = sorted({t["orm"] for t in m["tables"] if t.get("orm")})
        md += f"- 테이블/컬렉션 {len(m['tables'])}개, 관계 {len(m['relations'])}개 · 정의 방식: {', '.join(orms)}\n\n"
        if "erd" not in c.file_of and c.images.get("erd"):
            md += "**관계도**\n\n" + c.img(c.images["erd"], "ER 다이어그램") + "\n\n"
        for t in m["tables"]:
            kind = "컬렉션" if t["kind"] == "collection" else "테이블"
            md += f"### {t['name']} ({t['id']})" + (" (추정)" if t["evidence"]["kind"] == "estimated" else "") + "\n\n"
            md += f"- 종류: {kind} ({t.get('orm')})" + (f" · 모델 클래스 `{t['model_class']}`" if t.get("model_class") and t["model_class"] != t["name"] else "") + "\n"
            md += f"- 정의 위치: {c.ev(t['evidence'])}\n"
            if t.get("note"):
                md += f"- 비고: {t['note']}\n"
            md += "\n| 컬럼 | 타입 | 키 | 참조 | NULL | UNIQUE | 기본값 | 제약 | 근거 |\n|---|---|---|---|---|---|---|---|---|\n"
            for col in t["columns"]:
                key = "PK" if col["pk"] else ""
                if col.get("fk"):
                    key = (key + ",FK") if key else "FK"
                nul = "확인 불가" if col["nullable"] is None else ("허용" if col["nullable"] else "NOT NULL")
                md += (f"| `{cell(col['name'])}` | {cell(col['type'])} | {key or '-'} | {cell(col.get('fk') or '-')} | {nul} | "
                       f"{'예' if col['unique'] else '-'} | {cell(col.get('default') or '-')} | {cell('; '.join(col.get('checks') or []) or '-')} | "
                       f"{cell(c.ev(col['evidence'], True))} |\n")
            md += "\n"
            if t["foreign_keys"]:
                md += "- 외래키: " + "; ".join(
                    f"({', '.join(fk['columns'])}) → {fk['ref_table']}({', '.join(fk['ref_columns'])})"
                    + (f" ON DELETE {fk['on_delete']}" if fk.get("on_delete") else "")
                    + (" [제약 없음·추정]" if fk.get("inferred") else "") + ("" if fk.get("resolved") else " [참조 대상 정의 없음]")
                    for fk in t["foreign_keys"]) + "\n"
            if t["indexes"]:
                md += "- 인덱스: " + "; ".join(f"{ix.get('name') or '-'}({', '.join(ix['columns'])}){' UNIQUE' if ix.get('unique') else ''}"
                                             for ix in t["indexes"]) + "\n"
            cons = [k for k in t["constraints"]]
            if cons:
                md += "- 제약조건: " + "; ".join(f"{k['kind'].upper()} {cell(k['expr'][:120])}" for k in cons) + "\n"
            if t["api_ids"]:
                md += f"- 이 테이블을 쓰는 API: {c.names(t['api_ids'])}\n"
            md += "\n```sql\n-- 코드 정의(마이그레이션 적용 후)에서 재구성한 SQL\n" + erd.ddl(t) + "\n```\n\n"
    md += "## 제외 목록(실제 DB로 넣지 않은 정의)\n\n"
    if m.get("excluded_schemas"):
        md += "| 이름 | 위치 | 이유 |\n|---|---|---|\n" + "".join(
            f"| {cell(x['name'])} | `{cell(x['source'])}` | {cell(x['reason'])} |\n" for x in m["excluded_schemas"]) + "\n"
    else:
        md += "- 없음\n\n"
    if m.get("undefined_refs"):
        md += "정의를 찾지 못한 참조 대상(다른 곳에서 만든 테이블로 보임, 확인 불가): " + ", ".join(
            f"{x['name']}({x['from']})" for x in m["undefined_refs"]) + "\n\n"
    return md


def d_api(c: Ctx) -> str:
    m = c.m
    md = ("> 정적 분석(코드)이 기본이고, 실행 중 관찰한 요청은 '실행 확인'으로 붙였습니다. SDK 호출(Supabase·Firebase 등)은 "
          "SDK 호출 그대로 적고 임의의 REST 주소로 바꾸지 않습니다.\n\n") + legend()
    status = m.get("api_status")
    if not m["apis"]:
        if status == "unsupported":
            md += "**분석기 미지원 또는 탐지 실패** — 네트워크 호출로 보이는 코드는 있지만 지원하는 방식으로 해석하지 못했습니다.\n\n"
            md += "".join(f"- `{h}`\n" for h in m.get("api_hints", [])[:10])
        else:
            md += "**API 사용 없음** — 코드에서 라우트 정의나 API·외부 서비스 호출을 찾지 못했습니다.\n"
        return md
    own = [a for a in m["apis"] if a["owner"] == "self"]
    ext = [a for a in m["apis"] if a["owner"] != "self"]
    for title, items in (("자체 개발 API", own), ("외부 서비스 API", ext)):
        md += f"## {title} ({len(items)}개)\n\n"
        if not items:
            md += "- 없음\n\n"
            continue
        md += "| 메서드/작업 | 경로·대상 | ID | 방식 | 실행 확인 | 정의 위치 |\n|---|---|---|---|---|---|\n"
        for a in items:
            md += (f"| {cell(a['method'])} | `{cell(a['target'])}` | {a['id']} | {KIND_KO.get(a['kind'], a['kind'])} ({cell(a['service'])}) | "
                   f"{'예' if a['observed'] else '-'} | {cell(c.ev(a['evidence'], True))} |\n")
        md += "\n"
    md += "## 상세\n\n"
    for a in m["apis"]:
        md += f"### {a['id']} {a['method']} `{a['target']}`" + (" (추정)" if a["evidence"]["kind"] == "estimated" else "") + "\n\n"
        md += f"- 방식: {KIND_KO.get(a['kind'], a['kind'])} · {a['service']} · {'자체 개발' if a['owner'] == 'self' else '외부 서비스'}\n"
        if a.get("handler"):
            md += f"- 처리 함수: `{a['handler']}`\n"
        req = a.get("request")
        if isinstance(req, dict):
            parts = []
            if req.get("path_params"):
                parts.append("경로 변수 " + ", ".join(f"`{x}`" for x in req["path_params"]))
            if req.get("query"):
                parts.append("쿼리 " + ", ".join(f"`{x}`" for x in req["query"]))
            if req.get("body"):
                parts.append("본문 " + ", ".join(f"`{x}`" for x in req["body"]))
            req = "; ".join(parts)
        md += f"- 요청: {req or '코드에서 확인되지 않음'}\n- 응답: {a.get('response') or '코드에서 확인되지 않음'}\n"
        md += f"- 인증: {a.get('auth') or '코드에서 확인되지 않음'}\n"
        md += f"- 관련 화면: {c.names(a['screen_ids'])}\n- 관련 기능: {c.names(a['feature_ids'])}\n- 관련 테이블: {c.names(a['table_ids'])}\n"
        for n in a.get("notes") or []:
            md += f"- 비고: {n}\n"
        for ob in a.get("observed", [])[:3]:
            md += (f"- 실행 확인: {ob['method']} {ob['url']} → {ob.get('status')} {ob.get('content_type') or ''}"
                   + (f", 응답 형태 `{cell(ob['response_shape'][:160])}`" if ob.get("response_shape") else "")
                   + (f", 요청 형태 `{cell(ob['request_shape'][:120])}`" if ob.get("request_shape") else "")
                   + (" (Authorization 헤더 있음, 값 제거)" if ob.get("auth_header") else "") + f" — 화면 `{ob.get('page')}`\n")
        md += f"- 근거: {c.ev(a['evidence'])}\n\n"
    if status == "found" and m.get("api_hints"):
        md += "해석하지 못한 네트워크 코드(분석기 미지원 가능성): " + ", ".join(f"`{h}`" for h in m["api_hints"][:6]) + "\n"
    return md


# ------------------------------------------------------------------ 구조·유지보수
def d_arch(c: Ctx) -> str:
    m = c.m
    md = ai_note(c, "ai_arch") + legend()
    if c.images.get("arch"):
        md += c.img(c.images["arch"], "시스템 아키텍처") + "\n\n"
    arch = m.get("architecture") or {}
    if arch.get("overview"):
        md += arch["overview"] + "\n\n"
    md += "## 구성 요소\n\n| ID | 구성 요소 | 종류 | 기술 | 역할 | 근거 |\n|---|---|---|---|---|---|\n"
    kind = {"frontend": "화면", "backend": "서버", "app": "앱", "db": "DB", "external": "외부 서비스"}
    for x in m["components"]:
        md += (f"| {x['id']} | {cell(x['name'])} | {kind.get(x['kind'], x['kind'])} | {cell(', '.join(x['techs'][:6]))} | "
               f"{cell(x.get('description') or '-')} | {cell(c.ev(x['evidence'], True))} |\n")
    md += "\n## 연결\n\n| 출발 | 도착 | 내용 | 근거 |\n|---|---|---|---|\n"
    for x in m["connections"]:
        md += f"| {cell(c.name(x['from']))} | {cell(c.name(x['to']))} | {cell(x['label'])} | {cell(c.ev(x['evidence'], True))} |\n"
    return md + "\n"


def d_codeguide(c: Ctx) -> str:
    m = c.m
    base_tree = m.get("tree") or []
    md = legend() + "## 폴더 구조\n\n```\n"
    for t in base_tree[:60]:
        md += "  " * t["level"] + (t["path"].split("/")[-1] if t["path"] != "." else m["project"]["repo"]) + f"/  ({t['files']}개 파일)\n"
    md += "```\n\n## 기능별 주요 코드 위치\n\n"
    if m["features"]:
        md += "| 기능 | 화면 코드 | API·호출 코드 | 테이블 정의 |\n|---|---|---|---|\n"
        for f in m["features"]:
            scr = [c.by_id[s] for s in f["screen_ids"] if s in c.by_id]
            api = [c.by_id[a] for a in f["api_ids"] if a in c.by_id]
            tab = [c.by_id[t] for t in f["table_ids"] if t in c.by_id]
            md += (f"| {cell(f['id'] + ' ' + f['name'])} | {cell(', '.join(c.ev(s['evidence'], True).split(' — ')[-1] for s in scr[:2]) or '-')} | "
                   f"{cell(', '.join(c.ev(a['evidence'], True).split(' — ')[-1] for a in api[:3]) or '-')} | "
                   f"{cell(', '.join(c.ev(t['evidence'], True).split(' — ')[-1] for t in tab[:2]) or '-')} |\n")
        md += "\n"
    md += "## 화면 코드\n\n" + ("".join(f"- {s['id']} {s['name']}: {c.ev(s['evidence'], True)}\n" for s in m["screens"][:40]) or "- 없음\n")
    md += "\n## API·호출 코드\n\n" + ("".join(f"- {a['id']} {a['method']} `{a['target']}`: {c.ev(a['evidence'], True)}\n" for a in m["apis"][:60]) or "- 없음\n")
    md += "\n## DB 정의 코드\n\n" + ("".join(f"- {t['id']} {t['name']}: {c.ev(t['evidence'], True)}\n" for t in m["tables"][:40]) or "- 없음\n")
    cf = m.get("config_files") or []
    if cf:
        md += "\n## 설정 파일\n\n" + "".join(f"- `{x}`\n" for x in cf) + "\n"
    return md


def d_howto(c: Ctx) -> str:
    m = c.m
    md = "설정 파일(package.json, requirements.txt, pubspec.yaml, Gradle 등)에서 확인된 만큼 적습니다.\n\n"
    md += "## 사용 기술\n\n" + "".join(f"- `{sp['rel']}` ({sp['role']}): {', '.join(sp['techs'])}\n" for sp in m["project"]["subprojects"]) + "\n"
    howto = m.get("howto") or []
    md += "## 설치와 실행 명령\n\n"
    if howto:
        for s in howto:
            md += f"### `{s['name']}` ({s['stack']})\n\n```\ncd {s.get('rel') or s['name']}\n"
            for x in (s.get("install") or []) + (s.get("build") or []):
                md += x + "\n"
            if s.get("start"):
                md += s["start"] + "\n"
            elif s.get("static_dir"):
                md += f"# 빌드 결과 {s['static_dir']} 폴더를 정적 서버로 제공\n"
            md += "```\n\n"
    else:
        md += f"설정 파일에서 실행 명령을 정하지 못했습니다: {m.get('run_reason') or '-'}\n\n"
        if m["project"]["kind"] == "app":
            md += "네이티브 앱은 Android Studio(또는 Xcode)에서 프로젝트를 열어 빌드·실행합니다(저장소 README 참고).\n\n"
    env = m["project"].get("env_hints") or []
    md += "## 환경변수 이름\n\n" + ("".join(f"- `{x}`\n" for x in env) if env else "- .env 예시 파일에서 확인된 이름 없음\n")
    cf = m.get("config_files") or []
    if cf:
        md += "\n근거 설정 파일: " + ", ".join(f"`{x}`" for x in cf[:12]) + "\n"
    return md


def d_history(c: Ctx) -> str:
    m = c.m
    h = m.get("history_summary") or {}
    md = ai_note(c, "ai_chat") + "## 커밋 기록으로 본 흐름\n\n"
    if h.get("count"):
        md += (f"- 기간: {h['first'][:10]} ~ {h['last'][:10]}" + (f" ({h['span_days']}일)" if h.get("span_days") else "") +
               f"\n- 커밋 {h['count']}개, 참여자 {len(h.get('authors', []))}명\n\n| ID | 날짜 | 커밋 수 | 주요 변경 | 근거 |\n|---|---|---|---|---|\n")
        md += "".join(f"| {d['id']} | {d['date']} | {d['count']} | {cell(' / '.join(d['subjects'][:3]))} | 코드 확인(Git) |\n"
                      for d in m["history"][-50:]) + "\n"
        if h.get("biggest"):
            md += "변경 파일이 많았던 커밋:\n\n" + "".join(f"- {x['date']} {x['subject']} (파일 {x['changed']}개)\n" for x in h["biggest"]) + "\n"
    else:
        md += "커밋 기록을 읽지 못했습니다.\n\n"
    md += "## 대화 기록에서 본 주요 변경\n\n" + conv_section(c, ("requirement_change", "decision", "tech_choice", "problem_solving"))
    return md


def conv_section(c: Ctx, kinds) -> str:
    m = c.m
    meta = m.get("conversation_meta") or {}
    if not meta.get("given"):
        return NO_INPUT + "(대화 기록을 올리지 않음)\n\n"
    items = [x for x in m.get("conversations", []) if x["kind"] in kinds]
    md = ""
    if meta.get("truncated"):
        md += f"> 대화 기록이 커서 앞부분 {meta.get('used_chars')}자만 사용했습니다(전체 {meta.get('total_chars')}자).\n\n"
    if (m["ai"]["tasks"].get("ai_chat") or {}).get("status") == "failed":
        return md + "대화 기록에서 맥락을 뽑는 AI 작성이 실패해 비어 있습니다.\n\n"
    if not items:
        return md + "대화 기록에서 해당 내용을 찾지 못했습니다.\n\n"
    for x in items:
        md += (f"- {x['id']} [{CONV_KO[x['kind']]}] {x['summary']} — 근거: 대화 기록" + (f"({x['source']})" if x.get("source") else "")
               + (" · **현재 코드와 다름**" + (f": {x['code_note']}" if x.get("code_note") else "") if x["current_code"] == "different" else "")
               + (f"\n  - “{x['quote'][:160]}”" if x.get("quote") else "") + "\n")
    return md + "\n"


def d_handover(c: Ctx) -> str:
    m = c.m
    arch = m.get("architecture") or {}
    md = ai_note(c, "ai_arch") + legend() + "## 기능별로 함께 봐야 할 구성 요소\n\n"
    if m["features"]:
        md += "| 기능 | 화면 | API·외부 호출 | 테이블 | 고칠 때 볼 것 |\n|---|---|---|---|---|\n"
        for f in m["features"]:
            md += (f"| {cell(f['id'] + ' ' + f['name'])} | {cell(', '.join(f['screen_ids']) or '-')} | {cell(', '.join(f['api_ids'][:6]) or '-')} | "
                   f"{cell(', '.join(f['table_ids']) or '-')} | {cell(arch.get('feature_notes', {}).get(f['id']) or '-')} |\n")
        md += "\n"
        for f in m["features"][:30]:
            refs = f["code_refs"][:4]
            if refs:
                md += f"- {f['id']} {f['name']} 코드 위치: " + ", ".join(c.ev({"kind": "code", "refs": [_ref(r)]}).replace("코드 확인 — ", "") for r in refs) + "\n"
        md += "\n"
    else:
        md += "기능 목록이 없습니다.\n\n"
    md += "## 기술 선택 이유\n\n"
    reasons = arch.get("tech_reasons") or []
    chat_reasons = [x for x in m.get("conversations", []) if x["kind"] == "tech_choice"]
    if reasons or chat_reasons:
        for t in reasons:
            md += f"- **{t['tech']}**: {t['reason']} — 근거: {({'readme': 'README', 'chat': '대화 기록', 'memo': '기획 메모'}).get(t['basis'])} (“{t['quote'][:120]}”)\n"
        for x in chat_reasons:
            md += f"- {x['summary']} — 근거: 대화 기록" + (" · **현재 코드와 다름**" if x["current_code"] == "different" else "") + "\n"
    else:
        md += "- 확인 불가 — README·대화 기록·기획 메모에 기술 선택 이유가 적혀 있지 않습니다.\n"
    md += "\n## 알려진 제약사항\n\n"
    cons = arch.get("constraints") or []
    items = [f"- {x['text']}" + (f" (근거: {x['basis_ref']})" if x.get("basis_ref") else "") for x in cons]
    run = m.get("run") or {}
    if run.get("screen_note"):
        items.append(f"- 직접 실행: {run['screen_note']} (근거: 실행 기록)")
    for x in m.get("undefined_refs", [])[:5]:
        items.append(f"- 테이블 `{x['name']}`의 정의를 저장소에서 찾지 못함(참조: {x['from']})")
    md += ("\n".join(items) if items else "- 확인된 제약사항 없음") + "\n\n"
    md += "## 대화 기록의 개발 맥락\n\n" + conv_section(c, ("purpose", "decision", "problem_solving", "requirement_change"))
    return md


# ------------------------------------------------------------------ 제출·공개
def primary_images(c: Ctx) -> list[tuple[str, str]]:
    """Real screens in R6 order: direct run -> deploy URL capture -> uploaded material."""
    m = c.m
    src = (m.get("run") or {}).get("screen_source") or "none"
    out = []
    if src in ("run", "deploy"):
        for s in sorted(m["screens"], key=lambda s: s["id"]):
            for im in s["images"]:
                if im["source"] in ("run", "deploy"):
                    out.append((im["file"], s["name"]))
    elif src == "upload":
        out = [(x["file"], x.get("orig_name") or x["id"]) for x in m.get("media", []) if x["source"] == "upload"]
        if not out:
            out = [(x["file"], x["id"]) for x in m.get("media", [])]
    return out


def d_deploy(c: Ctx) -> str:
    m, p = c.m, c.m["project"]
    run = m.get("run") or {}
    info = run.get("info") or {}
    deploy = p.get("deploy_url") or p.get("homepage")
    md = "## 배포 주소\n\n" + (f"- 배포 주소: {deploy}\n" if deploy else f"- 배포 주소: {NO_INPUT}\n") + f"- 저장소: {p['html_url']}\n"
    md += f"- 시연 영상: {p['demo_url'] or NO_INPUT}\n\n"
    md += "## 사용 기술\n\n" + f"- 프로젝트 종류: {p['kind_label']}\n" + "".join(
        f"- `{sp['rel']}` ({sp['role']}): {', '.join(sp['techs'])}\n" for sp in p["subprojects"]) + "\n"
    md += "## 실행 방법\n\n"
    plan = info.get("plan") or m.get("howto") or []
    if plan:
        md += "격리 환경에서 사용한(또는 설정 파일로 정한) 명령입니다.\n\n"
        for s in plan:
            md += f"### `{s['name']}` ({s['stack']})\n\n```\ncd {s['name']}\n" + "".join(x + "\n" for x in (s.get("install") or []) + (s.get("build") or []))
            md += (s["start"] + "\n" if s.get("start") else (f"# 빌드 결과 {s['static_dir']} 폴더를 정적 서버로 제공\n" if s.get("static_dir") else "")) + "```\n\n"
    else:
        md += f"직접 실행하지 않았습니다: {info.get('reason') or run.get('screen_note') or '-'}\n\n"
    if p.get("env_hints"):
        md += "필요한 환경변수(.env 예시 파일에서 확인): " + ", ".join(f"`{x}`" for x in p["env_hints"]) + "\n\n"
    md += "## 실행 결과\n\n"
    if info.get("ok"):
        md += "- 격리 환경 직접 실행: 성공\n"
    else:
        md += f"- 격리 환경 직접 실행: 실패 또는 미실행 — {info.get('reason') or run.get('screen_note') or '-'}\n"
    for st in info.get("stages") or []:
        md += f"  - {st.get('service')} / {st['stage']}: {'성공' if st['ok'] else '실패'}" + (f" ({st.get('reason')})" if st.get("reason") else "") + "\n"
    md += f"- 화면 출처: {SOURCE_KO.get(run.get('screen_source') or 'none')}\n\n"
    failed = [st for st in info.get("stages") or [] if not st["ok"] and st.get("log_tail")]
    if failed:
        tail = [x for x in failed[-1]["log_tail"].splitlines() if x.strip() and not x.startswith("=====")][-15:]
        if tail:
            md += f"실패한 단계({failed[-1]['stage']})의 로그 마지막 부분:\n\n```\n" + "\n".join(t[:200] for t in tail) + "\n```\n\n"
    md += "## 실행 화면\n\n"
    imgs = primary_images(c)
    if not imgs:
        md += f"**실제 화면 자료 없음** (실행 화면 없음) — {run.get('screen_note') or screen_reason(c)}\n"
    for f, title in imgs[:6]:
        md += c.img(f, cell(title)) + "\n\n"
    return md


def d_retro(c: Ctx) -> str:
    m = c.m
    r = m["retro"]
    ai = r.get("ai")
    md = ai_note(c, "ai_retro")
    src = {"notion": "노션 공개 페이지", "text": "자유 텍스트", "both": "노션 공개 페이지 + 자유 텍스트", "none": "팀 입력 없음"}[r["team_source"]]
    md += f"- 회고 자료: {src}\n"
    if r.get("notion_error"):
        md += f"\n> ⚠️ {r['notion_error']}\n"
    if r["team_source"] == "none":
        md += "\n> **팀 입력 없음** — 팀이 회고 내용을 주지 않아 커밋 기록만으로 쓴 초안입니다.\n"
    md += "\n"
    src_ko = {"team": "", "commit": " (커밋 기록 기반)", "chat": " (대화 기록 기반)"}
    if ai:
        md += "## 요약\n\n" + ai.get("summary", "") + "\n\n"
        for key, title in (("keep", "Keep — 잘된 점·계속할 것"), ("problem", "Problem — 아쉬운 점·문제"), ("try", "Try — 시도할 점")):
            md += f"## {title}\n\n"
            items = ai.get(key) or []
            md += "".join(f"- {x['point']}{'' if r['team_source'] == 'none' else src_ko.get(x.get('source'), '')}\n" for x in items) if items else "- (해당 내용 없음)\n"
            md += "\n"
        if ai.get("flow"):
            md += "## 개발 흐름\n\n" + ai["flow"] + "\n\n"
    else:
        md += "## Keep · Problem · Try\n\n(AI 작성 실패 또는 미작성 — 아래 팀 원문과 커밋 기록을 참고하세요)\n\n"
    md += "## 팀원별 소감\n\n"
    team = m["project"]["team"]
    if team:
        for t in team:
            md += f"- **{t['name']}**" + (f" ({t['role']})" if t.get("role") else "") + f": {t['comment'].strip() if t.get('comment', '').strip() else NO_INPUT}\n"
    else:
        md += f"{NO_INPUT}\n"
    md += "\n## 대화 기록의 문제 해결 과정\n\n" + conv_section(c, ("problem_solving",))
    h = m.get("history_summary") or {}
    md += "## 커밋 기록\n\n"
    if h.get("count"):
        md += (f"- 기간: {h['first'][:10]} ~ {h['last'][:10]}" + (f" ({h['span_days']}일)" if h.get("span_days") else "") + "\n"
               f"- 커밋 수: {h['count']}개, 참여자 {len(h.get('authors', []))}명\n\n| 날짜 | 커밋 수 | 주요 변경 |\n|---|---|---|\n")
        md += "".join(f"| {d['date']} | {d['count']} | {cell(' / '.join(d['subjects'][:3]))} |\n" for d in h.get("days", [])[-40:]) + "\n"
    else:
        md += "커밋 기록을 읽지 못했습니다.\n\n"
    if r.get("team_text"):
        md += "## 부록: 팀이 준 회고 원문\n\n" + "".join((f"> {line}\n" if line.strip() else ">\n") for line in r["team_text"].splitlines()) + "\n"
    return md


RENDER = {"summary": d_summary, "screen_features": d_screen_features, "dataflow": d_dataflow, "plan": d_plan,
          "requirements": d_requirements, "rules": d_rules, "spec": d_spec, "nfr": d_nfr, "ia": d_ia, "screens": d_screens,
          "userflow": d_userflow, "journey": d_journey, "erd": d_erd, "db": d_db, "api": d_api, "arch": d_arch,
          "codeguide": d_codeguide, "howto": d_howto, "history": d_history, "handover": d_handover, "deploy": d_deploy,
          "retro": d_retro}


def readme(c: Ctx) -> str:
    """GitHub README (repository root). Detailed-doc links only to the chosen documents (in docs/)."""
    m, p = c.m, c.m["project"]
    plan = m.get("plan") or {}
    md = f"# {p['repo']}\n\n"
    md += (plan.get("summary_plain") or p.get("description") or f"{p['kind_label']}입니다.") + "\n\n"
    md += "## 프로젝트 소개\n\n" + ((plan.get("background") or p.get("description") or NO_INPUT)) + "\n\n"
    if p["team"]:
        md += "## 팀\n\n| 이름 | 역할 |\n|---|---|\n" + "".join(f"| {cell(t['name'])} | {cell(t['role'] or NO_INPUT)} |\n" for t in p["team"]) + "\n"
    md += "## 주요 기능\n\n"
    core = plan.get("core_features") or []
    md += ("".join(f"- **{x['name']}** — {x['summary']}\n" for x in core) if core else
           "".join(f"- {f['name']}\n" for f in m["features"][:10]) or "- 확인된 기능 없음\n") + "\n"
    role_ko = {"frontend": "화면(프런트엔드)", "backend": "서버(백엔드)", "app": "앱"}
    md += "## 기술 스택\n\n" + "".join(f"- {role_ko.get(sp['role'], '기타')}: {', '.join(sp['techs'])}\n" for sp in main_subprojects(p)) + "\n"
    md += "## 실행 방법\n\n"
    howto = m.get("howto") or []
    if howto:
        for s in howto:
            md += f"```bash\ncd {s.get('rel') or s['name']}\n" + "".join(x + "\n" for x in (s.get("install") or []) + (s.get("build") or []))
            md += (s.get("start") or "") + "\n```\n\n"
    else:
        md += "설정 파일에서 실행 명령을 확인하지 못했습니다" + (" — 네이티브 앱은 Android Studio/Xcode에서 빌드합니다" if p["kind"] == "app" else "") + ".\n\n"
    if p.get("env_hints"):
        md += "환경변수: " + ", ".join(f"`{x}`" for x in p["env_hints"]) + "\n\n"
    md += "## 시연 자료\n\n"
    md += f"- 배포 주소: {p.get('deploy_url') or p.get('homepage') or NO_INPUT}\n- 시연 영상: {p['demo_url'] or NO_INPUT}\n\n"
    for f, title in primary_images(c)[:4]:
        md += f"![{cell(title)}](images/{f})\n\n"
    docs = [(keys, fname, title) for keys, fname, title in catalog.units(c.sel, c.m.get("published_files"))]
    if docs:
        md += "## 상세 문서\n\n" + "".join(f"- [{title}](docs/{fname})\n" for _k, fname, title in docs) + "\n"
    return md


def build_docs(model: dict, selection: list[str], layout: str, images: dict) -> dict[str, str]:
    """{relative path inside the bundle: markdown}."""
    c = Ctx(model, selection, layout, images)
    out = {}
    prefix = "docs/" if layout == "github" else ""
    for keys, fname, title in catalog.units(selection, model.get("published_files")):
        md = header(c, title)
        for k in keys:
            try:
                body = RENDER[k](c)
            except Exception as e:  # noqa: BLE001 - one broken section must not lose the rest
                body = f"> ⚠️ 문서를 만드는 중 오류가 났습니다: {e}\n"
            if len(keys) > 1:
                md += f"\n---\n\n<!-- {catalog.TITLE[k]} -->\n\n"
            md += body
        out[prefix + fname] = md
    if "readme" in selection:
        out["README.md"] = readme(c)
    return out
