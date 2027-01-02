"""Deliverables, categories, role presets and the analysis plan that each selection needs.

Everything here is a fixed table from the plan; the planner turns a selection into the set of analyses
(each run once), telling which ones are skipped and whether the daily counter is touched."""
from __future__ import annotations

CATEGORIES = [
    ("glance", "한눈에 이해"),
    ("planning", "기획"),
    ("ux", "화면·사용자 경험"),
    ("data", "데이터·API"),
    ("maint", "구조·유지보수"),
    ("submit", "제출·공개"),
]

# key, title, category, one-line description (shown next to the checkbox)
DELIVERABLES = [
    ("summary", "프로젝트 요약", "glance", "무엇을 하는 서비스인지, 주요 기능과 사용 기술을 쉬운 말로 한 페이지에 정리"),
    ("screen_features", "화면별 기능 설명", "glance", "화면마다 사용자가 할 수 있는 것과 연결된 기능"),
    ("dataflow", "데이터 흐름도", "glance", "화면에서 API·외부 서비스를 거쳐 DB 테이블까지 데이터가 오가는 길"),
    ("plan", "기획안", "planning", "배경, 목표, 대상 사용자, 핵심 기능, 팀원 역할과 개발 일정"),
    ("requirements", "요구사항 분석표", "planning", "원래 기획과 코드에서 복원한 요구사항을 ID로 정리하고 구현 여부를 구분"),
    ("rules", "규칙 명세표", "planning", "코드와 입력에서 확인된 업무 규칙(검증·제한·권한)을 ID로 정리"),
    ("spec", "기능 명세서", "planning", "기능별 설명, 동작 과정, 예외, 관련 요구사항·화면·API·DB·코드 위치"),
    ("nfr", "비기능 명세표", "planning", "코드·입력에 근거가 있는 성능·보안·호환성 등 비기능 요구사항"),
    ("ia", "IA", "ux", "홈에서 시작하는 계층형 화면 구조(Depth 1·2·3…)"),
    ("screens", "화면 설계서", "ux", "페이지별 실제 화면, 주요 UI 요소, 사용자 행동, 관련 기능 ID, 코드 위치"),
    ("userflow", "사용자 흐름도", "ux", "어느 화면에서 어떤 행동으로 어느 화면으로 가는지(관찰·코드 구분)"),
    ("journey", "사용자 여정", "ux", "확인된 화면 이동과 기능만으로 정리한 단계별 사용자 행동"),
    ("erd", "간소화 ERD", "data", "핵심 테이블과 PK·FK 컬럼, 관계만 담은 Crow's Foot 관계도"),
    ("db", "상세 DB 스키마", "data", "전체 테이블·컬럼·타입·키·인덱스·제약조건·SQL과 코드 근거, 제외 목록"),
    ("api", "API 명세서", "data", "자체 API와 외부 서비스 호출(Supabase·Firebase·GraphQL 등)의 방식·대상·요청·응답·인증"),
    ("arch", "시스템 아키텍처", "maint", "화면·서버·DB·외부 서비스 구성 요소와 연결을 그림과 표로"),
    ("codeguide", "코드 탐색 가이드", "maint", "폴더 구조와 주요 코드 위치를 기능·화면·API·DB와 연결"),
    ("howto", "실행 방법", "maint", "설치, 환경변수 이름, 실행 명령(설정 파일에서 확인된 만큼)"),
    ("history", "개발 이력", "maint", "커밋 기록과 대화 기록에서 본 주요 변경 흐름"),
    ("handover", "인수인계 가이드", "maint", "기능별로 함께 봐야 할 구성 요소, 기술 선택 이유(근거 있을 때만), 알려진 제약"),
    ("deploy", "배포 결과물", "submit", "배포 주소, 실행 방법, 사용 기술, 실행 화면"),
    ("retro", "회고(KPT)", "submit", "Keep·Problem·Try와 팀원별 소감(입력한 사람만), 커밋 흐름"),
    ("readme", "GitHub README", "submit", "저장소에 바로 올릴 README.md와 docs·images 폴더 구성"),
]
KEYS = [d[0] for d in DELIVERABLES]
TITLE = {d[0]: d[1] for d in DELIVERABLES}
CATEGORY_OF = {d[0]: d[2] for d in DELIVERABLES}
DESC = {d[0]: d[3] for d in DELIVERABLES}

ROLES = [
    ("nondev", "비개발자·바이브 코더", ["summary", "screen_features", "dataflow", "erd"]),
    ("planner", "기획자", ["plan", "requirements", "rules", "spec", "ia"]),
    ("designer", "디자이너", ["ia", "screens", "userflow", "journey"]),
    ("developer", "개발자", ["erd", "db", "api", "arch", "spec", "nfr"]),
    ("successor", "인수 개발자", ["codeguide", "howto", "arch", "spec", "db", "api", "history", "handover"]),
    ("camp", "몰입캠프 제출용", ["plan", "spec", "ia", "screens", "erd", "db", "api", "deploy", "retro", "readme"]),
    ("custom", "직접 선택", []),
]
ROLE_TITLE = {r[0]: r[1] for r in ROLES}
ROLE_PRESET = {r[0]: r[2] for r in ROLES}
# Nothing chosen on the form yet: the seven V1 documents, so a plain submission behaves like V1.
V1_DEFAULT = ["plan", "spec", "ia", "screens", "erd", "db", "api", "deploy", "retro"]

# Explore-screen purposes (the six roles without "직접 선택") and the deliverables they put first.
PURPOSES = [(k, t, p) for k, t, p in ROLES if k != "custom"]
LEVELS = [("core", "핵심 요약"), ("structure", "구조 이해"), ("detail", "상세 정보")]

# Analyses. Names are internal; Korean labels are shown in the work log.
ANALYSES = [
    ("db", "DB 추출"),
    ("api", "API 탐지"),
    ("routes", "라우트·화면 구조 분석"),
    ("run", "설치·빌드·실행·캡처"),
    ("media", "화면 자료 분석"),
    ("chat", "대화 기록 분석"),
    ("commits", "커밋 기록"),
    ("team", "팀 회고 입력 읽기"),
    ("ai_chat", "AI 작성: 대화 맥락 추출"),
    ("ai_plan", "AI 작성: 요구사항·기능·기획 문장"),
    ("ai_screens", "AI 작성: 화면 설명·화면 자료 연결"),
    ("ai_arch", "AI 작성: 아키텍처·인수인계 설명"),
    ("ai_retro", "AI 작성: 회고"),
]
ANALYSIS_KO = dict(ANALYSES)
AI_STEPS = ["ai_chat", "ai_plan", "ai_screens", "ai_arch", "ai_retro"]
AI_PURPOSE = {"ai_chat": "chat_context", "ai_plan": "plan_spec", "ai_screens": "screens",
              "ai_arch": "architecture", "ai_retro": "retro"}

NEEDS = {
    "summary": ["db", "api", "routes", "ai_plan"],
    "screen_features": ["routes", "run", "media", "api", "ai_plan", "ai_screens"],
    "dataflow": ["routes", "api", "db"],
    "plan": ["routes", "api", "db", "chat", "ai_chat", "ai_plan"],
    "requirements": ["routes", "api", "db", "chat", "ai_chat", "ai_plan"],
    "rules": ["routes", "api", "db", "chat", "ai_chat", "ai_plan"],
    "spec": ["routes", "api", "db", "chat", "ai_chat", "ai_plan"],
    "nfr": ["routes", "api", "db", "chat", "ai_chat", "ai_plan"],
    "ia": ["routes"],
    "screens": ["routes", "run", "media", "api", "ai_plan", "ai_screens"],
    "userflow": ["routes", "run", "media"],
    "journey": ["routes", "run", "media", "api", "ai_plan"],
    "erd": ["db"],
    "db": ["db"],
    "api": ["api", "routes"],
    "arch": ["api", "db", "ai_arch"],
    "codeguide": ["routes", "api", "db"],
    "howto": [],
    "history": ["commits", "chat", "ai_chat"],
    "handover": ["routes", "api", "db", "chat", "ai_chat", "ai_plan", "ai_arch"],
    "deploy": ["run", "media"],
    "retro": ["commits", "team", "chat", "ai_chat", "ai_retro"],
    "readme": ["run", "media", "api", "db", "routes", "ai_plan"],
}
# Deliverables that need real screens (run/capture, deploy URL capture, uploaded screen material).
SCREEN_DELIVERABLES = {"screens", "screen_features", "userflow", "journey", "deploy", "readme"}

# Single files that hold two deliverables when both are chosen (the V1 documents).
MERGED = [
    (("ia", "screens"), "03_IA_화면설계서.md", "IA 및 화면 설계서"),
    (("erd", "db"), "04_DB스키마.md", "DB 스키마"),
]
# File titles (the V1 document names stay visible where the deliverable is the V1 document)
FILE_TITLE = {"api": "API 명세서(API 문서)"}
FILE_OF = {
    "plan": "01_기획안.md", "spec": "02_기능명세서.md", "ia": "03_IA.md", "screens": "03_화면설계서.md",
    "erd": "04_간소화ERD.md", "db": "04_상세DB스키마.md", "api": "05_API문서.md", "deploy": "06_배포결과물.md",
    "retro": "07_회고.md", "summary": "00_프로젝트요약.md", "screen_features": "08_화면별기능설명.md",
    "dataflow": "09_데이터흐름도.md", "requirements": "10_요구사항분석표.md", "rules": "11_규칙명세표.md",
    "nfr": "12_비기능명세표.md", "userflow": "13_사용자흐름도.md", "journey": "14_사용자여정.md",
    "arch": "15_시스템아키텍처.md", "codeguide": "16_코드탐색가이드.md", "howto": "17_실행방법.md",
    "history": "18_개발이력.md", "handover": "19_인수인계가이드.md", "readme": "README.md",
}


def normalize(selected) -> list[str]:
    """Known keys only, in catalog order, no duplicates."""
    chosen = set(selected or [])
    return [k for k in KEYS if k in chosen]


def published_of(job: dict) -> list[str]:
    """Markdown file names this result has already published (its current ZIP), from the job record.
    Works for every older V2 job too, since each stored result lists its files."""
    files = (job.get("result") or {}).get("files") or []
    return sorted({str(f).rsplit("/", 1)[-1] for f in files if str(f).endswith(".md")})


def units(selected: list[str], published: list[str] | None = None) -> list[tuple[tuple[str, ...], str, str]]:
    """Output files for a selection: [(deliverable keys, file name, title)] in catalog/file order.
    README is separate (it is the entry point of the GitHub layout).
    Two deliverables share one merged V1 file when both are chosen. A document the result already published
    (`published`: its current file names) keeps its file name and title: when an add-request completes such a
    pair, the added deliverable joins the document the user already has, and an already merged document stays
    merged, so an add never renames an existing document."""
    sel = set(selected)
    pub = set(published or [])
    out, used = [], set()
    for keys, fname, title in MERGED:
        if not all(k in sel for k in keys):
            continue
        own = [k for k in keys if FILE_OF[k] in pub]
        if fname in pub or not own:
            out.append((keys, fname, title))
        elif len(own) == 1:   # the published document absorbs the newly added one
            k0 = own[0]
            out.append(((k0,) + tuple(k for k in keys if k != k0), FILE_OF[k0], FILE_TITLE.get(k0, TITLE[k0])))
        else:                 # both already published as separate documents: they stay separate
            continue
        used.update(keys)
    for k in KEYS:
        if k in sel and k not in used and k != "readme":
            out.append(((k,), FILE_OF[k], FILE_TITLE.get(k, TITLE[k])))
    return sorted(out, key=lambda u: u[1])


def analyses_for(selected: list[str]) -> list[str]:
    need = set()
    for k in selected:
        need.update(NEEDS.get(k, []))
    return [a for a, _ in ANALYSES if a in need]


def needs_screens(selected: list[str]) -> bool:
    return bool(SCREEN_DELIVERABLES & set(selected))


def plan_steps(selected: list[str], have: dict | None = None, inputs: dict | None = None,
               runnable: bool | None = None) -> list[dict]:
    """Every analysis with its decision: run | reuse | skip (+ Korean reason).
    `have`: analyses already in the cached model (add-requests); `inputs`: what the user gave."""
    have = have or {}
    inputs = inputs or {}
    need = set(analyses_for(selected))
    steps = []
    for name, label in ANALYSES:
        if name not in need:
            steps.append({"step": name, "label": label, "decision": "skip", "why": "선택한 결과물에 필요 없음"})
            continue
        if name in have and have[name].get("status") in ("done", "empty", "failed", "not_applicable"):
            # the cached result of this analysis is used as it is (same commit)
            steps.append({"step": name, "label": label, "decision": "reuse", "why": "이전 생성의 분석 결과 재사용"})
            continue
        why = ""
        if name == "chat" and not inputs.get("has_chat"):
            why = "대화 기록 입력 없음"
        elif name == "ai_chat" and not inputs.get("has_chat"):
            why = "대화 기록 입력 없음"
        elif name == "team" and not inputs.get("has_team"):
            why = "노션·회고 텍스트 입력 없음"
        elif name == "media" and not inputs.get("has_media"):
            why = "올린 화면 자료 없음"
        elif name == "run" and runnable is False:
            why = "실행 대상이 아님(순수 네이티브 앱 등)"
        if why:
            steps.append({"step": name, "label": label, "decision": "skip", "why": why})
        else:
            steps.append({"step": name, "label": label, "decision": "run", "why": ""})
    return steps


def counts_toward_limit(steps: list[dict]) -> bool:
    """Add-requests use a daily slot only when they run the project or call the AI."""
    return any(s["decision"] == "run" and (s["step"] == "run" or s["step"].startswith("ai_")) for s in steps)
