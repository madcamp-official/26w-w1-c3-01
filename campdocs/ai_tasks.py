"""The five AI tasks. Each builds its prompt from the project model (code-derived items with their IDs), asks for
structured fields and returns them; the caller stores the answer and the model builder acts on the fields."""
from __future__ import annotations

import json
from pathlib import Path

from .ai import ARCH, CHAT_CONTEXT, PLAN_SPEC, RETRO, SCREENS


def _facts(model: dict, limit_api=70, limit_tables=30) -> str:
    p = model["project"]
    lines = [f"프로젝트: {p['owner']}/{p['repo']}", f"GitHub 설명: {p.get('description') or '-'}",
             f"종류: {p['kind_label']}", f"사용 기술: {', '.join(p['techs'])}"]
    if model["screens"]:
        lines.append("화면(코드·실행에서 확인, ID: 이름 · 경로 · 근거):")
        for s in model["screens"][:40]:
            ui = ", ".join(f"{u['type']}:{u['label']}" for u in s.get("ui", [])[:6] if u.get("label"))
            lines.append(f"- {s['id']}: {s['name']} · {s.get('route') or s['key']} · {s['evidence']['kind']}"
                         + (f" · UI[{ui}]" if ui else "") + (f" · 화면 글자: {s.get('captured_text', '')[:120]}" if s.get("captured_text") else ""))
    if model["flows"]:
        lines.append("화면 이동(출발 → 도착 : 행동):")
        for f in model["flows"][:60]:
            lines.append(f"- {f['from']} → {f['to']} : {f['action']}{' (관찰)' if f['observed'] else ''}")
    if model["apis"]:
        lines.append("API·외부 호출(ID: 방식 대상 · 자체/외부 · 관련 테이블):")
        for a in model["apis"][:limit_api]:
            lines.append(f"- {a['id']}: {a['kind']} {a['method']} {a['target']} · {'자체' if a['owner'] == 'self' else '외부'}"
                         + (f" · 테이블 {','.join(a['table_ids'])}" if a["table_ids"] else "")
                         + (f" · 화면 {','.join(a['screen_ids'][:4])}" if a["screen_ids"] else ""))
    if model["tables"]:
        lines.append("DB 테이블(ID: 이름: 컬럼):")
        for t in model["tables"][:limit_tables]:
            lines.append(f"- {t['id']}: {t['name']}: " + ", ".join(c["name"] for c in t["columns"][:14]))
    h = model.get("history_summary") or {}
    if h.get("count"):
        lines.append(f"커밋 {h['count']}개, {(h.get('first') or '')[:10]} ~ {(h.get('last') or '')[:10]}")
    return "\n".join(lines)


def _inputs(model: dict) -> str:
    p = model["project"]
    parts = []
    if p.get("planning_memo"):
        parts.append("기획 메모(팀이 입력, 원래 기획한 요구사항과 우선순위):\n<<<\n" + p["planning_memo"][:6000] + "\n>>>")
    if p.get("team"):
        parts.append("팀원(입력): " + "; ".join(f"{m['name']}({m.get('role') or '역할 입력 없음'})" for m in p["team"]))
    if p.get("schedule"):
        parts.append("개발 일정(입력):\n" + p["schedule"][:2000])
    conv = model.get("conversations") or []
    if conv:
        parts.append("대화 기록에서 뽑은 개발 맥락(ID: 종류: 요약 · 현재 코드와 비교):\n" + "\n".join(
            f"- {c['id']}: {c['kind']}: {c['summary']} · {c.get('current_code')}" for c in conv[:30]))
    return "\n\n".join(parts)


def task_chat(ai, model: dict, transcript: str) -> dict:
    prompt = ("아래는 사용자가 동의하고 올린 AI 대화 기록(민감정보 제거됨)과 지금 코드에서 뽑은 사실이다. 대화에서 개발 맥락만 뽑아라.\n"
              "- kind: purpose(최초 개발 목적) | requirement_change(요구사항 변경) | tech_choice(기술 선택 이유) | "
              "problem_solving(문제 해결 과정) | decision(의사결정 근거) 중 하나.\n"
              "- summary: 한 문장 요약. quote: 대화에서 그대로 옮긴 짧은 근거 문장. source: 대화 출처 이름.\n"
              "- current_code: 그 내용이 지금 코드와 같으면 same, 다르면 different, 코드로 알 수 없으면 unknown. code_note: 판단 근거(코드의 어떤 항목과 비교했는지).\n"
              "- 대화에 없는 팀원 경험·소감은 만들지 않는다.\n\n"
              f"[현재 코드 사실]\n{_facts(model, 40, 20)}\n\n[대화 기록]\n<<<\n{transcript}\n>>>")
    return ai.call("chat_context", prompt, CHAT_CONTEXT)


def task_plan(ai, model: dict, readme: str, rule_cands: list[dict], nfr_cands: list[dict]) -> dict:
    prompt = (
        "아래 자료로 요구사항 분석표, 규칙 명세표, 기능 명세표, 비기능 명세표와 기획안 문장을 채워라.\n"
        "1) requirements: 요구사항마다 key(REQ1, REQ2 …), title, description.\n"
        "   origin: README·저장소 안 기획 문서·기획 메모·대화 기록·팀 입력에 적힌 것이면 planned, 코드에만 있는 기능에서 거꾸로 만든 것이면 restored.\n"
        "   origin_sources: readme | memo | chat | team | code 중 해당하는 것. implemented: 코드(화면·API·테이블)로 구현이 보이면 yes, 안 보이거나 알 수 없으면 no_or_unknown.\n"
        "   priority: 기획 메모·팀 입력에 적힌 우선순위만 그대로. 입력에 없으면 빈 문자열, priority_from_input=false. quote: 근거 문장(입력·README에서).\n"
        "2) rules: 업무 규칙(검증·제한·권한·상태 전이). 아래 '규칙 후보'나 입력에 근거가 있는 것만. code_refs에는 후보에 적힌 파일:줄만. basis: code | input | chat.\n"
        "3) features: 기능마다 key(F1 …), name, description, requirement_keys, rule_keys, steps(동작 과정), exceptions(예외 조건, 코드로 보이는 것만), "
        "screen_ids·api_ids·table_ids(위 목록의 ID만), 확인이 부족하면 estimated=true. 모든 기능은 requirement_keys를 하나 이상 가진다. "
        "기능은 코드(화면·API·테이블)로 구현이 보이는 것만 만든다. 구현이 보이지 않는 요구사항(implemented=no_or_unknown)에는 기능을 만들지 않는다.\n"
        "4) nfrs: 비기능 요구사항. 아래 '비기능 후보' 코드 줄이나 입력·README 문장에 근거가 있는 것만. evidence_refs에는 후보의 파일:줄만, "
        "입력 근거면 quote에 그 문장. 근거 없는 성능·보안 조건은 만들지 않는다. basis: code | input | readme | chat.\n"
        "5) summary_plain: 비개발자도 알 수 있게 코드 용어 없이 이 서비스가 무엇인지 2~3문장. background(배경), goals(목표), "
        "target_users(대상 사용자), core_features(핵심 기능 3~8개, 한 문장씩).\n\n"
        f"[코드에서 뽑은 사실]\n{_facts(model)}\n\n[팀 입력]\n{_inputs(model) or '(없음)'}\n\n"
        "[규칙 후보(코드 제약조건)]\n" + "\n".join(f"- {c['ref']['file']}:{c['ref']['line']} {c['text']}" if c.get("ref") else f"- {c['text']}"
                                             for c in rule_cands[:60]) +
        "\n\n[비기능 후보(코드 줄)]\n" + "\n".join(f"- {c['ref']} {c['code']}" for c in nfr_cands[:50]) +
        f"\n\n[README]\n{(readme or '(없음)')[:6000]}")
    return ai.call("plan_spec", prompt, PLAN_SPEC)


def task_screens(ai, model: dict, media: list[dict], image_paths: list[Path]) -> dict:
    screens = [{"id": s["id"], "code_name": s["name"], "route": s.get("route") or s["key"], "kind": s.get("kind"),
                "ui": [f"{u['type']}:{u['label']}" for u in s.get("ui", [])[:10]],
                "captured_text": s.get("captured_text", "")[:300],
                "moves_to": [f"{f['to']}({f['action']})" for f in model["flows"] if f["from"] == s["id"]][:8]}
               for s in model["screens"][:40]]
    head = ("아래는 코드와 실행에서 확인한 화면 목록이다. 화면마다 name(사람이 부르는 짧은 화면 이름), description(이 화면에서 "
            "사용자가 보고 할 수 있는 것 2~3문장, 확인된 UI·이동만), user_actions(확인된 버튼·이동으로 할 수 있는 행동)를 써라. "
            "id는 그대로 돌려준다. 확인되지 않은 행동은 만들지 않는다.\n")
    if image_paths:
        head += ("\n또한 현재 폴더에 사용자가 올린 화면 이미지 파일이 있다(목록 아래). Read 도구로 각 이미지를 열어 보고, "
                 "media 배열에 media_id마다 가장 잘 맞는 화면 id(screen_id)와 confidence(high|medium|low), reason(화면 글자·구성 근거)를 적어라. "
                 "어느 화면과도 맞지 않거나 관련 없는 이미지면 screen_id를 빈 문자열로 둔다.\n"
                 "이미지 목록:\n" + "\n".join(f"- {m['id']}: 파일 {m['file']}" + (f" (녹화 {m['video']}의 {m['index']}번째 장면)" if m.get("video") else "")
                                            for m in media))
    else:
        head += "\nmedia는 빈 배열로 둔다.\n"
    prompt = head + f"\n프로젝트 기술: {', '.join(model['project']['techs'])}\n" + json.dumps(screens, ensure_ascii=False, indent=1)
    return ai.call("screens", prompt, SCREENS, images=image_paths or None)


def task_arch(ai, model: dict, readme: str) -> dict:
    comps = [{"id": c["id"], "name": c["name"], "kind": c["kind"], "techs": c["techs"]} for c in model["components"]]
    conns = [f"{c['from']} → {c['to']} ({c['label']})" for c in model["connections"]]
    feats = [f"{f['id']}: {f['name']} (화면 {','.join(f['screen_ids'][:3])} · API {','.join(f['api_ids'][:4])} · 테이블 {','.join(f['table_ids'][:4])})"
             for f in model["features"][:30]]
    prompt = ("아래는 코드에서 확인한 시스템 구성 요소와 연결, 기능 목록이다. 시스템 아키텍처 설명과 인수인계 안내를 써라.\n"
              "- overview: 전체 구조 설명 3~5문장(확인된 구성 요소와 연결만).\n- components: 구성 요소 id마다 role(한 줄 역할).\n"
              "- tech_reasons: 기술 선택 이유. README·대화 기록·기획 메모에 적힌 이유만, basis(readme|chat|memo)와 quote(그 문장). "
              "근거가 없으면 넣지 않는다.\n- constraints: 알려진 제약사항(코드·README·대화에서 확인된 것), basis_ref(파일:줄 또는 출처).\n"
              "- feature_notes: 기능 id마다 고칠 때 함께 봐야 할 것 한 줄.\n\n"
              f"구성 요소: {json.dumps(comps, ensure_ascii=False)}\n연결:\n" + "\n".join(conns) + "\n기능:\n" + "\n".join(feats) +
              f"\n\n[팀 입력·대화 맥락]\n{_inputs(model) or '(없음)'}\n\n[README]\n{(readme or '(없음)')[:5000]}")
    return ai.call("architecture", prompt, ARCH)


def task_retro(ai, model: dict, team_text: str) -> dict:
    h = model.get("history_summary") or {}
    days = "\n".join(f"- {d['date']}: 커밋 {d['count']}개 — " + " / ".join(d["subjects"][:4]) for d in (h.get("days") or [])[:40])
    conv = [c for c in model.get("conversations", []) if c["kind"] == "problem_solving"]
    if team_text:
        head = ("아래 '팀 회고 원문'을 바탕으로 KPT 회고를 써라. 팀이 적은 잘된 점은 keep, 아쉬운 점은 problem, 시도할 점은 try에, "
                "배운 점은 뜻에 맞게 keep 또는 try에 빠짐없이 옮긴다(source=team, 뜻은 바꾸지 말고 다듬기만). "
                "원문의 각 항목이 어디에 반영됐는지 team_items_covered(team_text=원문 문장, where=keep|problem|try|summary)에 적는다. "
                "커밋 기록과 대화 기록의 문제 해결 과정은 source=commit|chat으로 덧붙일 수 있다. 팀원 소감은 쓰지 않는다(따로 싣는다).\n\n"
                f"팀 회고 원문:\n<<<\n{team_text[:12000]}\n>>>\n\n")
    else:
        head = ("팀이 회고 내용을 주지 않았다. 커밋 기록(과 있으면 대화 기록의 문제 해결 과정)만으로 KPT 초안을 써라. source는 commit 또는 chat. "
                "커밋으로 알 수 없는 감정·평가는 지어내지 말고 진행 흐름에서 보이는 사실 위주로 쓴다. team_items_covered는 빈 배열.\n\n")
    prompt = (head + f"프로젝트: {model['project']['repo']} ({', '.join(model['project']['techs'][:8])})\n"
              f"커밋 기간: {(h.get('first') or '-')[:10]} ~ {(h.get('last') or '-')[:10]}, 커밋 {h.get('count', 0)}개\n"
              f"날짜별 흐름:\n{days or '(커밋 없음)'}\n\n" +
              ("대화 기록의 문제 해결 과정:\n" + "\n".join(f"- {c['summary']}" for c in conv[:10]) + "\n\n" if conv else "") +
              "summary: 전체 요약 2~3문장. flow: 커밋 기록으로 본 개발 흐름 2~4문장.")
    return ai.call("retro", prompt, RETRO)
