"""Cached analyses + inputs + AI answers + user edits -> the project model (pure function of its inputs)."""
from __future__ import annotations

import re

from . import catalog
from .model import (Ids, build_apis, build_components, build_screens, build_tables, ev, fallback_features,
                    rule_candidates, validate)

AI_TASK_KO = {"ai_chat": "대화 맥락 추출", "ai_plan": "요구사항·기능·기획 문장", "ai_screens": "화면 설명·화면 자료 연결",
              "ai_arch": "아키텍처·인수인계 설명", "ai_retro": "회고"}


def _data(cache: dict, name: str):
    c = cache.get(name) or {}
    return c.get("data") if c.get("status") in ("done", "empty") else None


def assemble(cache: dict, job: dict, ids: Ids, selection: list[str], edits: dict | None = None) -> dict:
    inp = job["inputs"]
    base = _data(cache, "base") or {}
    analysis = base.get("analysis") or {"kind": "unknown", "kind_label": "판별 불가", "techs": [], "subprojects": []}
    info = inp["repo_info"]
    html_url = info.get("html_url") or f"https://github.com/{info['owner']}/{info['repo']}"
    team = []
    for i, m in enumerate(inp.get("members") or [], 1):
        team.append({"id": ids.get("TM", m["name"]), "name": m["name"], "role": m.get("role") or "",
                     "comment": m.get("comment") or "", "evidence": ev("user", [], "입력 화면의 팀원 항목")})
    project = {"id": "P", "name": info["repo"], "owner": info["owner"], "repo": info["repo"], "html_url": html_url,
               "commit": base.get("commit"), "branch": base.get("branch"), "commit_date": base.get("commit_date"),
               "kind": analysis["kind"], "kind_label": analysis["kind_label"], "techs": analysis["techs"],
               "subprojects": [{"rel": s["rel"], "role": s["role"], "stack": s.get("stack"),
                                "techs": [t["name"] for t in s["techs"]]} for s in analysis.get("subprojects", [])],
               "description": info.get("description") or "", "homepage": info.get("homepage") or "",
               "deploy_url": inp.get("deploy_url"), "demo_url": inp.get("demo_url") or "",
               "team": team, "schedule": inp.get("schedule") or "", "planning_memo": inp.get("plan_memo") or "",
               "readme_present": bool(base.get("readme")), "env_hints": base.get("env_hints", []),
               "evidence": ev("code", ["README.md"] if base.get("readme") else [])}
    model = {"schema_version": 2, "project": project, "selection": selection, "published_files": catalog.published_of(job),
             "tree": base.get("tree", []), "config_files": base.get("config_files", []), "howto": base.get("howto", []),
             "run_reason": base.get("run_reason", ""),
             "evidence_kinds": {**{k: v for k, v in catalog_evidence().items()}},
             "analyses": {k: {"status": v.get("status"), "seconds": v.get("seconds"), "run_at": v.get("at")}
                          for k, v in cache.items() if k != "base"}}
    # ---- DB
    schema = _data(cache, "db")
    tables, rels = build_tables(schema, ids) if schema else ([], [])
    model["tables"], model["relations"] = tables, rels
    model["excluded_schemas"] = (schema or {}).get("excluded", [])
    model["undefined_refs"] = (schema or {}).get("undefined_refs", [])
    # ---- run / captures
    run = _data(cache, "run") or {}
    captures = run.get("captures", [])
    network = run.get("network", [])
    model["run"] = {k: run.get(k) for k in ("info", "screen_source", "screen_note", "network_count")}
    model["run"]["decision"] = (cache.get("run") or {}).get("status", "skipped")
    # ---- API
    apid = _data(cache, "api")
    apis = build_apis(apid.get("routes", []), apid.get("calls", {}), network, ids) if apid else []
    model["apis"] = apis
    model["api_status"] = ((apid or {}).get("calls") or {}).get("status") if apid else None
    model["api_hints"] = ((apid or {}).get("calls") or {}).get("hints", []) if apid else []
    # ---- screens
    graph = _data(cache, "routes")
    screens, flows = build_screens(graph or {}, captures if (graph or captures) else [], ids)
    model["screens"], model["flows"] = screens, flows
    model["screen_platform"] = (graph or {}).get("platform")
    links = cache.get("links", {}).get("data") or {}
    for s in screens:
        s["api_ids"] = list(dict.fromkeys(s["api_ids"] + links.get("screen_api", {}).get(s["id"], [])))
        # requests observed while this screen was open (run evidence) belong to it as well
        route = (s.get("route") or "").rstrip("/") or "/"
        for a in apis:
            if s.get("route") and any(((ob.get("page") or "").rstrip("/") or "/") == route for ob in a.get("observed", [])):
                if a["id"] not in s["api_ids"]:
                    s["api_ids"].append(a["id"])
    for a in apis:
        a["table_ids"] = list(dict.fromkeys(a["table_ids"] + links.get("api_table", {}).get(a["id"], [])))
        a["screen_ids"] = [s["id"] for s in screens if a["id"] in s["api_ids"]]
    for t in tables:
        t["api_ids"] = [a["id"] for a in apis if t["id"] in a["table_ids"]]
    # ---- screen images: captures (run / deploy) and user material
    cap_by_id = {c["id"]: c for c in captures}
    src = run.get("screen_source", "none")
    for s in screens:
        for cid in s.get("capture_ids", []):
            c = cap_by_id.get(cid)
            if c:
                s["images"].append({"file": c["file"], "source": "deploy" if src == "deploy" else "run",
                                    "evidence": ev("run", [], "배포 주소 캡처" if src == "deploy" else "격리 실행 캡처")})
    mdata = _data(cache, "media") or {}
    media = []
    ai_scr = _data(cache, "ai_screens") or {}
    ai_links = {m["media_id"]: m for m in (ai_scr.get("media") or [])}
    sids = {s["id"] for s in screens}
    for it in mdata.get("items", []):
        mid = ids.get("M", it["file"])
        link = ai_links.get(mid)
        linked = link["screen_id"] if link and link.get("screen_id") in sids and link.get("confidence") in ("high", "medium") else None
        media.append({"id": mid, "file": it["file"], "source": it["source"], "video": it.get("video"),
                      "index": it.get("index"), "orig_name": it.get("orig_name", ""), "linked_screen": linked,
                      "confidence": link.get("confidence") if link else "", "reason": link.get("reason") if link else "",
                      "name": "", "evidence": ev("user", [], "사용자 제공 화면" + (
                          f" — AI 연결(확신도 {link.get('confidence')})" if linked else " — 연결 안 됨"))})
    model["media"] = media
    model["media_auto_link"] = bool(inp.get("auto_link", True))
    # ---- features / requirements / rules / nfrs
    plan = _norm_plan(_data(cache, "ai_plan"), apis, screens)
    _plan_items(model, plan, ids)
    if not model["features"] and (screens or apis):
        model["features"] = fallback_features(screens, apis, tables, ids)
        if project["planning_memo"]:
            pass
    if not plan:
        _fallback_requirements(model, ids)
    # ---- screens: AI names/descriptions, then user edits
    names = {x["id"]: x for x in (ai_scr.get("screens") or [])}
    for pg in ai_scr.get("pages") or []:   # answers keyed by capture id (pN)
        sid = next((s["id"] for s in screens if pg.get("id") in s.get("capture_ids", [])), None)
        if sid and sid not in names:
            names[sid] = {"name": pg.get("name"), "description": pg.get("description"), "user_actions": []}
    for s in screens:
        n = names.get(s["id"])
        if n:
            s["name"] = n.get("name") or s["name"]
            s["description"] = n.get("description") or ""
            s["user_actions"] = n.get("user_actions") or []
        s["feature_ids"] = [f["id"] for f in model["features"] if s["id"] in f["screen_ids"]]
    for f in model["features"]:
        f["table_ids"] = list(dict.fromkeys(f["table_ids"] + [t for a in apis if a["id"] in f["api_ids"] for t in a["table_ids"]]))
    for a in apis:
        a["feature_ids"] = [f["id"] for f in model["features"] if a["id"] in f["api_ids"]]
    for t in tables:
        t["feature_ids"] = [f["id"] for f in model["features"] if t["id"] in f["table_ids"]]
        t["screen_ids"] = sorted({s for a in apis if a["id"] in t["api_ids"] for s in a["screen_ids"]})
    apply_edits(model, edits or {})
    # ---- components
    comps, conns = build_components(analysis, apis, tables, ids) if base else ([], [])
    arch = _data(cache, "ai_arch") or {}
    roles = {c["id"]: c["role"] for c in arch.get("components", []) if c.get("id")}
    for c in comps:
        c["description"] = roles.get(c["id"], "")
    model["components"], model["connections"] = comps, conns
    model["architecture"] = {"overview": arch.get("overview", ""),
                             "tech_reasons": [t for t in arch.get("tech_reasons", []) if t.get("quote") and t.get("basis") in ("readme", "chat", "memo")],
                             "constraints": arch.get("constraints", []),
                             "feature_notes": {n["feature_id"]: n["note"] for n in arch.get("feature_notes", [])}}
    # ---- history and conversations
    commits = _data(cache, "commits") or {}
    model["history_summary"] = commits
    model["history"] = [{"id": ids.get("H", d["date"], 3), "date": d["date"], "count": d["count"], "subjects": d["subjects"],
                         "evidence": ev("code", [], "Git 커밋 기록")} for d in commits.get("days", [])]
    chat = _data(cache, "ai_chat") or {}
    kinds = {"purpose", "requirement_change", "tech_choice", "problem_solving", "decision"}
    model["conversations"] = [{"id": ids.get("CV", f"{c.get('kind')}:{c.get('summary', '')[:60]}"), "kind": c.get("kind") if c.get("kind") in kinds else "decision",
                               "summary": c.get("summary", ""), "quote": c.get("quote", ""), "source": c.get("source", ""),
                               "current_code": c.get("current_code") if c.get("current_code") in ("same", "different", "unknown") else "unknown",
                               "code_note": c.get("code_note", ""), "evidence": ev("chat", [], c.get("source", ""))}
                              for c in chat.get("items", []) if c.get("summary")]
    cmeta = _data(cache, "chat") or {}
    model["conversation_meta"] = {"sources": cmeta.get("sources", []), "truncated": cmeta.get("truncated", False),
                                  "used_chars": cmeta.get("used_chars", 0), "total_chars": cmeta.get("total_chars", 0),
                                  "share_errors": cmeta.get("share_errors", []), "given": bool(cmeta.get("sources"))}
    # ---- retro
    team = _data(cache, "team") or {}
    model["retro"] = {"ai": _norm_retro(_data(cache, "ai_retro")), "team_source": team.get("source", "none"),
                      "team_text": team.get("text", ""), "notion_error": team.get("notion_error")}
    # ---- plan prose
    model["plan"] = {k: (plan or {}).get(k) for k in ("summary_plain", "background", "background_estimated", "goals",
                                                       "target_users", "core_features")}
    # ---- AI status
    model["ai"] = {"tasks": {}, "calls": sum((cache.get(t) or {}).get("calls", 0) for t in catalog.AI_STEPS)}
    for t in catalog.AI_STEPS:
        c = cache.get(t) or {}
        model["ai"]["tasks"][t] = {"status": c.get("status", "not_needed"), "error": c.get("error", ""),
                                   "label": AI_TASK_KO[t]}
    model["dropped_links"] = validate(model)
    return model


def _norm_plan(plan: dict | None, apis: list, screens: list) -> dict | None:
    """Accept answers that only list features (description/behavior/related_api/related_pages): every such feature
    becomes a code-restored requirement and its 'METHOD path' / page strings are matched to model IDs."""
    if not plan:
        return plan
    plan = dict(plan)
    feats = []
    for i, f in enumerate(plan.get("features") or [], 1):
        f = dict(f)
        f.setdefault("key", f"F{i}")
        if "steps" not in f and f.get("behavior"):
            f["steps"] = f["behavior"]
        if not f.get("api_ids") and f.get("related_api"):
            f["api_ids"] = [a["id"] for a in apis for x in f["related_api"] if x == f"{a['method']} {a['target']}"]
        if not f.get("screen_ids") and f.get("related_pages"):
            f["screen_ids"] = [s["id"] for s in screens for x in f["related_pages"] if x in (s.get("route"), s["key"])]
        feats.append(f)
    plan["features"] = feats
    if not plan.get("requirements"):
        plan["requirements"] = []
        for f in feats:
            key = "R" + f["key"]
            plan["requirements"].append({"key": key, "title": f.get("name", ""), "description": f.get("description", ""),
                                         "origin": "restored", "origin_sources": ["code"], "implemented": "yes",
                                         "priority": "", "priority_from_input": False, "quote": ""})
            f.setdefault("requirement_keys", [key])
    for f in feats:
        if not f.get("requirement_keys"):
            f["requirement_keys"] = []
    return plan


def _norm_retro(r: dict | None) -> dict | None:
    """Accept good/bad/learned answers: good+learned -> Keep, bad -> Problem, next steps -> Try."""
    if not r or "keep" in r:
        return r
    src = lambda x: "team" if x.get("from_team") else "commit"  # noqa: E731
    out = dict(r)
    out["keep"] = [{"point": x["point"], "source": src(x)} for x in (r.get("good") or []) + (r.get("learned") or [])]
    out["problem"] = [{"point": x["point"], "source": src(x)} for x in r.get("bad") or []]
    out["try"] = [{"point": x, "source": "commit"} for x in r.get("next_steps") or []]
    return out


def catalog_evidence():
    from .model import EVIDENCE
    return EVIDENCE


def _plan_items(model: dict, plan: dict | None, ids: Ids):
    model.setdefault("requirements", [])
    model.setdefault("rules", [])
    model.setdefault("features", [])
    model.setdefault("nfrs", [])
    if not plan:
        return
    sids = {s["id"] for s in model["screens"]}
    aids = {a["id"] for a in model["apis"]}
    tids = {t["id"] for t in model["tables"]}
    memo = model["project"]["planning_memo"]
    req_id, rule_id = {}, {}
    for r in plan.get("requirements", []):
        rid = ids.get("REQ", r.get("key") or r.get("title", ""))
        req_id[r.get("key")] = rid
        origin = "planned" if r.get("origin") == "planned" else "restored"
        srcs = [x for x in r.get("origin_sources", []) if x in ("readme", "memo", "chat", "team", "code")]
        implemented = r.get("implemented") == "yes"
        kind = {"memo": "user", "team": "user", "chat": "chat", "readme": "code"}.get(srcs[0] if srcs else "", "code")
        if origin == "restored":
            kind = "code"
        status = "implemented" if implemented else "not_implemented_or_unknown"
        # priority only when it came from what the team entered
        prio = (r.get("priority") or "").strip() if r.get("priority_from_input") and memo else ""
        model["requirements"].append({"id": rid, "title": r.get("title", ""), "description": r.get("description", ""),
                                      "origin": origin, "origin_sources": srcs, "status": status, "priority": prio,
                                      "quote": r.get("quote", ""), "feature_ids": [], "rule_ids": [], "nfr_ids": [],
                                      "evidence": ev(kind, ["README.md"] if "readme" in srcs else [], r.get("quote", "")[:200])})
    for r in plan.get("rules", []):
        rid = ids.get("RULE", r.get("key") or r.get("title", ""))
        rule_id[r.get("key")] = rid
        refs = [x for x in r.get("code_refs", []) if re.match(r"^[\w./@-]+:\d+$", x)]
        basis = r.get("basis")
        kind = "code" if refs else ("user" if basis == "input" else ("chat" if basis == "chat" else "estimated"))
        model["rules"].append({"id": rid, "title": r.get("title", ""), "description": r.get("description", ""),
                               "requirement_ids": [req_id[k] for k in r.get("requirement_keys", []) if k in req_id],
                               "feature_ids": [], "evidence": ev(kind, refs)})
    for f in plan.get("features", []):
        fid = ids.get("F", "ai:" + (f.get("key") or f.get("name", "")))
        model["features"].append({
            "id": fid, "name": f.get("name", ""), "description": f.get("description", ""), "priority": "",
            "steps": f.get("steps", []), "exceptions": f.get("exceptions", []),
            "requirement_ids": [req_id[k] for k in f.get("requirement_keys", []) if k in req_id],
            "rule_ids": [rule_id[k] for k in f.get("rule_keys", []) if k in rule_id],
            "screen_ids": [x for x in f.get("screen_ids", []) if x in sids],
            "api_ids": [x for x in f.get("api_ids", []) if x in aids],
            "table_ids": [x for x in f.get("table_ids", []) if x in tids], "code_refs": [],
            "evidence": ev("estimated" if f.get("estimated") else "code", [], "AI가 코드 목록으로 정리한 기능")})
    for f in model["features"]:
        refs = []
        for s in model["screens"]:
            if s["id"] in f["screen_ids"] and s.get("source"):
                refs.append(s["source"])
        for a in model["apis"]:
            if a["id"] in f["api_ids"] and a.get("source"):
                refs.append(a["source"])
        f["code_refs"] = list(dict.fromkeys(refs))[:6]
        if refs and f["evidence"]["kind"] == "code":
            f["evidence"] = ev("code", refs[:4], "기능에 연결된 화면·API의 정의 위치")
        reqs = [r for r in model["requirements"] if r["id"] in f["requirement_ids"]]
        prios = [r["priority"] for r in reqs if r["priority"]]
        f["priority"] = prios[0] if prios else ""
    for n in plan.get("nfrs", []):
        refs = [x for x in n.get("evidence_refs", []) if re.match(r"^[\w./@-]+:\d+$", x)]
        basis = n.get("basis")
        if not refs and not (basis in ("input", "readme", "chat") and n.get("quote")):
            continue  # no code line and no quoted input: not stated, not made up
        kind = "code" if refs else {"input": "user", "readme": "code", "chat": "chat"}[basis]
        model["nfrs"].append({"id": ids.get("NFR", n.get("key") or n.get("description", "")[:40]),
                              "category": n.get("category", ""), "description": n.get("description", ""),
                              "quote": n.get("quote", ""), "basis": basis,
                              "requirement_ids": [req_id[k] for k in n.get("requirement_keys", []) if k in req_id],
                              "evidence": ev(kind, refs or (["README.md"] if basis == "readme" else []), n.get("quote", "")[:200])})
    for r in model["requirements"]:
        r["feature_ids"] = [f["id"] for f in model["features"] if r["id"] in f["requirement_ids"]]
        r["rule_ids"] = [x["id"] for x in model["rules"] if r["id"] in x["requirement_ids"]]
        r["nfr_ids"] = [x["id"] for x in model["nfrs"] if r["id"] in x["requirement_ids"]]
        if r["origin"] == "planned" and not r["feature_ids"]:
            r["status"] = "not_implemented_or_unknown"
    for x in model["rules"]:
        x["feature_ids"] = [f["id"] for f in model["features"] if x["id"] in f["rule_ids"]]


def _fallback_requirements(model: dict, ids: Ids):
    """Without AI: each line of the planning memo is a planned requirement (implementation unknown); each
    code-derived feature is a restored requirement. Rules are the CHECK/UNIQUE constraints of the schema."""
    memo = model["project"]["planning_memo"]
    for line in memo.splitlines():
        t = line.strip().lstrip("-*•0123456789.) ").strip()
        if len(t) < 2:
            continue
        rid = ids.get("REQ", "memo:" + t[:60])
        model["requirements"].append({"id": rid, "title": t[:80], "description": t, "origin": "planned",
                                      "origin_sources": ["memo"], "status": "not_implemented_or_unknown", "priority": "",
                                      "quote": t, "feature_ids": [], "rule_ids": [], "nfr_ids": [],
                                      "evidence": ev("user", [], "기획 메모(구현 여부는 AI 없이 확인 불가)")})
    for f in model["features"]:
        rid = ids.get("REQ", "restored:" + f["id"])
        f["requirement_ids"] = [rid]
        model["requirements"].append({"id": rid, "title": f["name"], "description": "코드에서 복원한 요구사항",
                                      "origin": "restored", "origin_sources": ["code"], "status": "implemented",
                                      "priority": "", "quote": "", "feature_ids": [f["id"]], "rule_ids": [], "nfr_ids": [],
                                      "evidence": ev("estimated", f["code_refs"][:2], "AI 없이 코드 구조로 복원")})
    for c in rule_candidates(model["tables"])[:40]:
        rid = ids.get("RULE", "code:" + c["text"][:80])
        model["rules"].append({"id": rid, "title": c["text"][:60], "description": c["text"], "requirement_ids": [],
                               "feature_ids": [], "evidence": ev("code", [c["ref"]] if c.get("ref") else [])})


def apply_edits(model: dict, edits: dict):
    """User corrections from the result screen: screen names and media links. Marked '사용자 수정'."""
    by = {s["id"]: s for s in model["screens"]}
    for sid, name in (edits.get("screen_names") or {}).items():
        if sid in by and name.strip():
            by[sid]["name"] = name.strip()[:60]
            by[sid]["name_edited"] = True
            by[sid]["evidence"] = {**by[sid]["evidence"], "edited": True}
    for mid, sid in (edits.get("media_links") or {}).items():
        m = next((x for x in model["media"] if x["id"] == mid), None)
        if m is None:
            continue
        m["linked_screen"] = sid if sid in by else None
        m["evidence"] = ev("user", [], "사용자 제공 화면 — 사용자가 연결을 고침", edited=True)
    for m in model["media"]:
        if m["linked_screen"] and m["linked_screen"] in by:
            s = by[m["linked_screen"]]
            s["images"].append({"file": m["file"], "source": "user", "media_id": m["id"],
                                "evidence": m["evidence"]})
