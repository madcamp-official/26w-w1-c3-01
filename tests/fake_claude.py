#!/usr/bin/env python3
"""Stand-in for the `claude` CLI used by tests and .ads/checks (no login, no allowance).

Prints the same envelope the real CLI prints with --output-format json. The answer for each purpose is built from
the IDs in the prompt (so links are valid), or replayed from FAKE_CLAUDE_ANSWERS/<purpose>.json when that file
exists. FAKE_CLAUDE_MODE: ok (default) | fail (exit 1) | quota (is_error, 429) | slow (sleeps FAKE_CLAUDE_SLEEP s)
| malformed. Every call is appended to FAKE_CLAUDE_LOG (if set), including the prompt length and images it got."""
import json
import os
import re
import sys
import time
from pathlib import Path

prompt = sys.stdin.read()
purpose = os.environ.get("CAMPDOCS_AI_PURPOSE") or (re.match(r"\[purpose:(\w+)\]", prompt) or [None, "unknown"])[1]
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
mode_file = os.environ.get("FAKE_CLAUDE_MODE_FILE")
if mode_file and Path(mode_file).exists():
    mode = Path(mode_file).read_text().strip() or mode
log = os.environ.get("FAKE_CLAUDE_LOG")
images = sorted(p.name for p in Path.cwd().iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp"))
if log:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"purpose": purpose, "mode": mode, "args": [a for a in sys.argv[1:] if len(a) < 60],
                            "chars": len(prompt), "images": images, "prompt": prompt}, ensure_ascii=False) + "\n")
if "--json-schema" not in sys.argv or "--tools" not in sys.argv:
    print("expected --json-schema and --tools", file=sys.stderr)
    sys.exit(2)
if mode == "fail":
    print("Error: not logged in", file=sys.stderr)
    sys.exit(1)
if mode == "quota":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429,
                      "result": "usage limit reached"}))
    sys.exit(1)
if mode == "slow":
    time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP", "30")))
if mode == "malformed":
    print("this is not json {")
    sys.exit(0)


def block(title):
    m = re.search(re.escape(title) + r"[^\n]*\n<<<\n(.*?)\n>>>", prompt, re.S)
    return m.group(1) if m else ""


def listed(prefix):
    return list(dict.fromkeys(re.findall(r"^- (" + prefix + r"-\d+): ([^·\n]*)", prompt, re.M)))


answers = os.environ.get("FAKE_CLAUDE_ANSWERS")
fixed = Path(answers) / f"{purpose}.json" if answers else None
if fixed and fixed.exists():
    answer = json.loads(fixed.read_text(encoding="utf-8"))
elif purpose == "plan_spec":
    screens = listed("S")
    apis = [a for a, _ in listed("A")]
    tables = [t for t, _ in listed("T")]
    memo = [x.strip("-• ").strip() for x in block("기획 메모").splitlines() if x.strip()]
    reqs, feats = [], []
    for i, line in enumerate(memo, 1):
        pm = re.search(r"\(우선순위[:：]?\s*([^)]+)\)", line)
        reqs.append({"key": f"REQ{i}", "title": re.sub(r"\s*\(우선순위[^)]*\)", "", line)[:40], "description": line,
                     "origin": "planned", "origin_sources": ["memo"], "implemented": "no_or_unknown",
                     "priority": pm.group(1).strip() if pm else "", "priority_from_input": bool(pm), "quote": line})
    for i, (sid, name) in enumerate(screens[:8], 1):
        key = f"REQC{i}"
        reqs.append({"key": key, "title": f"{name.strip()} 화면 제공", "description": "코드의 화면에서 복원",
                     "origin": "restored", "origin_sources": ["code"], "implemented": "yes", "priority": "",
                     "priority_from_input": False, "quote": ""})
        feats.append({"key": f"F{i}", "name": f"{name.strip()} 기능", "description": f"{name.strip()} 화면에서 제공하는 기능",
                      "requirement_keys": [key], "rule_keys": [], "steps": ["화면을 연다", "내용을 확인한다"], "exceptions": [],
                      "screen_ids": [sid], "api_ids": apis[:2], "table_ids": tables[:1], "estimated": False})
    if not feats:
        feats.append({"key": "F1", "name": "기본 기능", "description": "코드에서 확인한 기능", "requirement_keys": [r["key"] for r in reqs[:1]] or [],
                      "rule_keys": [], "steps": [], "exceptions": [], "screen_ids": [], "api_ids": apis[:3], "table_ids": tables[:2],
                      "estimated": True})
    cand = re.findall(r"^- ([\w./-]+:\d+) ", prompt.split("[비기능 후보(코드 줄)]")[-1], re.M)
    answer = {"summary_plain": "캠프 팀이 만든 서비스로, 사용자가 화면에서 정보를 확인하고 기록할 수 있습니다.",
              "background": "캠프 기간에 팀이 만든 프로젝트입니다.", "background_estimated": True,
              "goals": ["사용자가 필요한 정보를 빠르게 확인한다."], "target_users": ["캠프 참가자"],
              "core_features": [{"name": f["name"], "summary": f["description"], "estimated": False} for f in feats[:5]],
              "requirements": reqs, "rules": [], "features": feats,
              "nfrs": ([{"key": "N1", "category": "성능", "description": "요청 시간 제한을 둔다", "basis": "code",
                         "evidence_refs": cand[:1], "quote": "", "requirement_keys": []}] if cand else []) +
                      [{"key": "N2", "category": "보안", "description": "근거 없는 조건", "basis": "code", "evidence_refs": [],
                        "quote": "", "requirement_keys": []}]}
elif purpose == "screens":
    ids = re.findall(r'"id": "(S-\d+)"', prompt)
    media = re.findall(r"^- (M-\d+): 파일", prompt, re.M)
    answer = {"screens": [{"id": i, "name": f"화면 {i}", "description": f"{i} 화면에서 주요 내용을 확인한다.",
                           "user_actions": []} for i in ids],
              "media": [{"media_id": m, "screen_id": ids[k] if k < len(ids) else "", "confidence": "high" if k < len(ids) else "low",
                         "reason": "화면 글자 비교"} for k, m in enumerate(media)]}
elif purpose == "chat_context":
    tr = block("[대화 기록]")
    items = []
    for line in tr.splitlines():
        t = line.strip()
        if not t.startswith("[사용자]"):
            continue
        text = t[5:].strip()
        kind = "decision" if "가자" in text else "tech_choice" if "선택" in text or "쓰기로" in text else ("requirement_change" if "바꾸" in text or "변경" in text else "purpose")
        items.append({"kind": kind, "summary": text[:80], "quote": text[:60], "source": "업로드한 대화",
                      "current_code": "different" if "다르" in text or "MySQL" in text else "same", "code_note": "코드 목록과 비교"})
    answer = {"items": items[:10]}
elif purpose == "architecture":
    comps = re.findall(r'"id": "(CMP-\d+)"', prompt)
    answer = {"overview": "화면과 데이터 저장소로 이루어진 구조입니다.",
              "components": [{"id": c, "role": "구성 요소 역할"} for c in comps],
              "tech_reasons": [{"tech": "없음", "reason": "근거 없음", "basis": "none", "quote": ""}],
              "constraints": [], "feature_notes": []}
elif purpose == "retro":
    team = block("팀 회고 원문")
    out = {"keep": [], "problem": [], "try": []}
    covered = []
    for line in team.splitlines():
        t = line.strip("-• ").strip()
        if not t:
            continue
        where = "problem" if re.match(r"(아쉬운|문제|Problem)", t) else ("try" if re.match(r"(시도|배운|Try)", t) else "keep")
        out[where].append({"point": t, "source": "team"})
        covered.append({"team_text": t, "where": where})
    if not team:
        out["keep"].append({"point": "커밋이 꾸준히 이어졌다", "source": "commit"})
    answer = {"summary": "프로젝트를 마무리했다.", **out, "flow": "초기 설정 뒤 기능을 차례로 붙였다.", "team_items_covered": covered}
else:
    answer = json.loads((Path(__file__).parent / "fixtures" / "ai" / f"{purpose}.json").read_text(encoding="utf-8"))
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(answer, ensure_ascii=False),
                  "structured_output": answer, "usage": {"input_tokens": len(prompt) // 3, "output_tokens": 500}},
                 ensure_ascii=False))
