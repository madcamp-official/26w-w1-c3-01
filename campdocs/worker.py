"""Single worker: takes queued jobs one at a time and runs 분석 → 실행 → 캡처 → 문서 작성 → 묶기.

Only the analyses the selected deliverables need are run, each once (catalog.plan_steps). Their results are cached
in the job's model folder; an add-request reuses them and runs only what is missing."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from . import (ai_tasks, capture_process, catalog, chatlog, detect, extract_api, extract_calls, extract_schema, github, media,
               mock_dev, notion, runner, screens as screens_mod)
from .ai import AIClient, AIError
from .assemble import assemble
from .bundle import write_bundle
from .model import Ids, build_apis, build_screens, link_apis_tables, link_screens_apis, nfr_candidates, reference_index
from .runplan import build_plan
from .redact import redact_obj
from .store import STAGES

VIA_KO = {"start": "첫 화면", "link": "링크 따라가기", "deploy": "배포 주소", "upload": "업로드 이미지"}
SOURCE_KO = {"run": "격리 환경에서 직접 실행해 캡처", "deploy": "배포 주소를 캡처(직접 실행 실패/미실행 대체)",
             "upload": "팀이 업로드한 이미지(직접 실행 실패/미실행 대체)", "none": "실제 화면 자료 없음(실행 화면 없음)"}
REPO_STEPS = ("db", "api", "routes", "run", "commits")


def _via_ko(v: str) -> str:
    if v.startswith("click:"):
        return f"클릭 이동('{v[6:]}')"
    return VIA_KO.get(v, v)


class Budget:
    """The job's hard time limit (job_timeout_s) split into phase deadlines.

    Documents and the bundle are always produced, so their shares are reserved from the end; the shares
    scale with the configured total, so a short limit is honoured as well as the default 40 minutes."""

    def __init__(self, settings, start: float):
        total = float(settings.job_timeout_s)
        self.total = settings.job_timeout_s
        self.capture_deadline = None
        self.end = start + total
        bundle = min(90.0, max(3.0, 0.15 * total))
        ai = min(settings.ai_call_cap * settings.ai_timeout_s, 0.2 * total) if settings.ai_call_cap > 0 else 0.0
        capture = min(float(settings.capture_timeout_s), 0.2 * total)
        self.ai_end = self.end - bundle        # AI calls stop here, bundling follows
        self.capture_end = self.ai_end - ai    # capture (and its fallbacks) stop here
        self.run_end = self.capture_end - capture  # clone, install, build, start stop here

    @staticmethod
    def left(until: float) -> float:
        return max(0.0, until - time.time())


def load_cache(jd: Path) -> dict:
    p = jd / "model" / "analyses.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_cache(jd: Path, cache: dict):
    d = jd / "model"
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "analyses.json.tmp"
    tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    tmp.replace(d / "analyses.json")


def input_flags(job: dict, jd: Path) -> dict:
    inp = job["inputs"]
    return {"has_chat": (jd / "chat" / "transcript.json").exists(),
            "has_team": bool(inp.get("notion_url") or (inp.get("retro_text") or "").strip()),
            "has_media": bool(job.get("uploads") or job.get("videos") or inp.get("demo_url"))}


def runnable_of(analysis: dict | None) -> bool | None:
    if not analysis:
        return None
    if analysis["kind"] == "app" and analysis.get("app_stack") not in ("flutter", "expo"):
        return False
    return True


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def job_lock(job_id: str) -> threading.Lock:
    """One writer per result folder (worker run or a user edit re-rendering the documents)."""
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(job_id, threading.Lock())


def rerender(settings, store, job_id: str):
    """Rebuild model, documents, PDF and ZIP from the cached analyses and the user's edits — no AI, no analysis."""
    jd = store.job_dir(job_id)
    with job_lock(job_id):
        job = store.get(job_id)
        cache = load_cache(jd)
        ids = Ids(jd / "model" / "ids.json")
        selection = catalog.normalize(job.get("selection") or catalog.V1_DEFAULT)
        old = json.loads((jd / "model" / "project_model.json").read_text(encoding="utf-8"))
        model = assemble(cache, job, ids, selection, job.get("edits") or {})
        for k in ("generated_at", "warnings"):
            model[k] = old.get(k)
        model["ai"]["cap"] = old.get("ai", {}).get("cap")
        model["ai"]["calls_this_run"] = 0
        (jd / "model" / "project_model.json").write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")
        offline = settings.ai_provider == "mock" or bool(job["inputs"]["repo_info"].get("mock"))
        files = write_bundle(model, selection, jd, jd / "assets", offline=offline)
        res = job["result"]
        res.update(files=files["files"], link_problems=files.get("link_problems", []))
        store.update(job_id, result=res)


class Worker:
    def __init__(self, settings, store):
        self.s = settings
        self.store = store
        self._stop = threading.Event()
        self.current: str | None = None

    @property
    def mock(self) -> bool:
        return self.s.ai_provider == "mock"

    def lock(self, job_id: str) -> threading.Lock:
        return job_lock(job_id)

    def start(self):
        threading.Thread(target=self.loop, daemon=True, name="campdocs-worker").start()
        threading.Thread(target=self.janitor, daemon=True, name="campdocs-janitor").start()

    def stop(self):
        self._stop.set()
        self.store.wake.set()

    def janitor(self):
        while not self._stop.is_set():
            try:
                self.store.cleanup_expired()
            except Exception:  # noqa: BLE001
                pass
            self._stop.wait(600)

    def loop(self):
        while not self._stop.is_set():
            job = self.store.next_queued()
            if job is None:
                self.store.wake.wait(5)
                self.store.wake.clear()
                continue
            self.process(job["id"])

    # ------------------------------------------------------------------
    def stage(self, job_id, idx, note=None):
        self.store.update(job_id, stage=STAGES[idx], stage_index=idx)
        self.store.add_event(job_id, f"{STAGES[idx]} 시작" + (f": {note}" if note else ""))
        if self.mock:
            self._stop.wait(mock_dev.STAGE_SECONDS)

    def work(self, jd: Path, job_id: str, step: str, decision: str, why: str = "", seconds: float = 0.0, mode="new"):
        rec = {"t": round(time.time(), 1), "step": step, "label": catalog.ANALYSIS_KO.get(step, step),
               "decision": decision, "why": why, "seconds": round(seconds, 1), "mode": mode}
        (jd / "logs").mkdir(exist_ok=True)
        with open(jd / "logs" / "work_log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        word = {"run": "실행", "skip": "생략", "reuse": "재사용", "failed": "실패"}.get(decision, decision)
        self.store.add_event(job_id, f"{rec['label']}: {word}" + (f" ({why})" if why else ""))

    def process(self, job_id: str):
        self.current = job_id
        jd = self.store.job_dir(job_id)
        started = time.time()
        budget = Budget(self.s, started)
        job = self.store.get(job_id)
        mode = job.get("mode", "new")
        prev_result = job.get("result")
        self.store.update(job_id, status="running", started=started, stage_skipped=[])
        try:
            with self.lock(job_id):
                result = self._pipeline(job_id, jd, budget, mode)
            result["seconds"] = round(time.time() - started, 1)
            runs = (prev_result or {}).get("runs", []) + [{"mode": mode, "seconds": result["seconds"],
                                                           "ai_calls": result["ai_calls"], "at": time.time(),
                                                           "added": job.get("add_selection") or []}]
            result["runs"] = runs
            expires = job["expires"] if mode == "add" and prev_result else time.time() + self.s.retention_days * 86400
            self.store.update(job_id, status="done", result=result, finished=time.time(), stage="완료",
                              stage_index=len(STAGES), expires=expires, mode="done", add_selection=[])
        except Exception as e:  # noqa: BLE001
            (jd / "logs").mkdir(exist_ok=True)
            (jd / "logs" / "error.txt").write_text(traceback.format_exc())
            msg = str(e) if isinstance(e, github.RepoError) else f"처리 중 오류가 발생했습니다: {e}"
            if mode == "add" and prev_result:
                # the earlier result stays usable; the added deliverables are dropped again
                self.store.update(job_id, status="done", result=prev_result, selection=prev_result.get("selection"),
                                  add_error=f"추가 요청 실패: {msg}", finished=time.time(), stage="완료",
                                  stage_index=len(STAGES), mode="done", add_selection=[])
            else:
                self.store.update(job_id, status="failed", error=msg, finished=time.time(),
                                  expires=time.time() + self.s.retention_days * 86400)
        finally:
            for d in ("ws", "repo", "media_ws"):
                shutil.rmtree(jd / d, ignore_errors=True)
            from .redact import redact_text
            for f in (jd / "logs").glob("*.log"):   # the project's own output may print keys or personal data
                try:
                    f.write_text(redact_text(f.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
                except OSError:
                    pass
            self.current = None

    # ------------------------------------------------------------------
    def _pipeline(self, job_id: str, jd: Path, b: Budget, mode: str) -> dict:
        job = self.store.get(job_id)
        inp = job["inputs"]
        selection = catalog.normalize(job.get("selection") or catalog.V1_DEFAULT)
        warnings: list[str] = list(job.get("warnings") or [])   # e.g. unreadable share links noted at intake
        cache = load_cache(jd) if mode == "add" else {}
        ids = Ids(jd / "model" / "ids.json")
        flags = input_flags(job, jd)
        assets = jd / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        info = inp["repo_info"]
        if self.mock != bool(info.get("mock")):
            raise github.RepoError("이 작업을 만든 AI 모드로 서버를 실행한 뒤 다시 시도해 주세요.")
        repo = mock_dev.REPO if self.mock else jd / "repo"

        # ---------------- 분석
        self.stage(job_id, 0)
        if self.mock and info["html_url"].lower() == mock_dev.FAIL_REPO:
            raise github.RepoError(mock_dev.FAIL_MESSAGE)
        base = (cache.get("base") or {}).get("data")
        steps = catalog.plan_steps(selection, cache if mode == "add" else {}, flags,
                                   runnable_of(base["analysis"]) if base else None)
        need_repo = base is None or any(s["decision"] == "run" and s["step"] in REPO_STEPS for s in steps)
        if need_repo and not self.mock:
            if not (info.get("prefetched") and (repo / ".git").is_dir()) or mode == "add":
                shutil.rmtree(repo, ignore_errors=True)
                github.clone(self.s, info["owner"], info["repo"], repo, timeout=max(5, int(min(300, b.left(b.run_end)))))
            if base and base.get("commit"):
                r = subprocess.run(["git", "-C", str(repo), "checkout", "-q", base["commit"]], capture_output=True, text=True)
                if r.returncode != 0:
                    raise github.RepoError("처음 분석한 커밋을 다시 받지 못했습니다(저장소 이력이 바뀐 것 같습니다). 새로 생성해 주세요.")
        if base is None:
            t0 = time.time()
            base = redact_obj(self._base(repo))
            cache["base"] = {"status": "done", "data": base, "seconds": round(time.time() - t0, 1), "at": time.time()}
            steps = catalog.plan_steps(selection, {}, flags, runnable_of(base["analysis"]))
        analysis = base["analysis"]
        self.store.update(job_id, detected={"kind": analysis["kind"], "kind_label": analysis["kind_label"],
                                            "techs": analysis["techs"],
                                            "subprojects": [{"rel": s["rel"], "role": s["role"],
                                                             "techs": [t["name"] for t in s["techs"]]}
                                                            for s in analysis["subprojects"]]},
                          plan_steps=steps, selection=selection)
        decide = {s["step"]: s for s in steps}

        def step(name, fn):
            st = decide[name]
            if st["decision"] != "run":
                self.work(jd, job_id, name, st["decision"], st["why"], mode=mode)
                return
            t0 = time.time()
            try:
                data = redact_obj(fn())   # code can hold keys and personal data: never stored as is
                cache[name] = {"status": "done", "data": data, "seconds": round(time.time() - t0, 1), "at": time.time()}
                self.work(jd, job_id, name, "run", "", time.time() - t0, mode)
            except Exception as e:  # noqa: BLE001 - one analysis failing must not lose the others
                cache[name] = {"status": "failed", "data": None, "error": str(e)[:300], "at": time.time()}
                self.work(jd, job_id, name, "failed", str(e)[:200], time.time() - t0, mode)

        step("db", lambda: extract_schema.extract_schema(repo, use_git=not self.mock))

        def api_step():
            routes = extract_api.extract_api(repo)
            return {"routes": routes, "calls": extract_calls.extract_calls(repo, routes)}
        step("api", api_step)
        step("routes", lambda: screens_mod.analyze(repo, analysis))
        step("commits", mock_dev.commit_history if self.mock else lambda: github.commit_history(repo))
        step("team", lambda: self._team(inp, warnings, b))
        step("chat", lambda: self._chat_meta(jd))
        self.store.update(job_id, warnings=list(warnings))
        if need_repo and repo.exists():
            self._links(repo, cache, ids)
        save_cache(jd, cache)

        # ---------------- 실행 / 캡처
        skipped = []
        screen_need = catalog.needs_screens(selection)
        if decide["run"]["decision"] == "run":
            self.stage(job_id, 1)
            t0 = time.time()
            cache["run"] = {"status": "done", "data": redact_obj(self._run(job_id, jd, repo, analysis, b, assets, inp, warnings)),
                            "seconds": 0, "at": time.time()}
            cache["run"]["seconds"] = round(time.time() - t0, 1)
            self.work(jd, job_id, "run", "run", mock_dev.SCREEN_LABEL if self.mock else "", time.time() - t0, mode)
        else:
            self.work(jd, job_id, "run", decide["run"]["decision"], decide["run"]["why"], mode=mode)
            if decide["run"]["decision"] == "skip":
                skipped.append(1)
                if screen_need:
                    # not run (native app): the fallbacks still apply
                    reason = build_plan(analysis, self.s).get("reason") or decide["run"]["why"]
                    cache["run"] = {"status": "done", "data": self._fallback(job_id, jd, assets, inp, warnings, b,
                                                                            {"ok": False, "reason": reason, "stages": [], "plan": []},
                                                                            mobile=analysis["kind"] == "app"),
                                    "seconds": 0, "at": time.time()}
        if decide["media"]["decision"] == "run":
            self.stage(job_id, 2, "화면 자료 분석")
            t0 = time.time()
            cache["media"] = {"status": "done", "data": self._media(job_id, jd, assets, job, inp, warnings),
                              "seconds": 0, "at": time.time()}
            cache["media"]["seconds"] = round(time.time() - t0, 1)
            self.work(jd, job_id, "media", "run", "", time.time() - t0, mode)
            run = (cache.get("run") or {}).get("data")
            if run is not None and run.get("screen_source") == "none" and cache["media"]["data"]["items"]:
                # no run and no deploy capture: the uploaded screens become the real screens (R6 order)
                run["screen_source"] = "upload"
                self.store.add_event(job_id, "대체 경로: 업로드한 화면 자료 사용")
        else:
            self.work(jd, job_id, "media", decide["media"]["decision"], decide["media"]["why"], mode=mode)
            if decide["run"]["decision"] != "run":
                skipped.append(2)
        self.store.update(job_id, stage_skipped=sorted(set(skipped)))
        save_cache(jd, cache)

        # ---------------- 문서 작성 (AI only where the selection needs it)
        self.stage(job_id, 3)
        (jd / "logs").mkdir(exist_ok=True)
        ai = AIClient(self.s, jd / "logs" / "ai_calls.jsonl", deadline=b.ai_end)
        readme = base.get("readme", "")
        edits = job.get("edits") or {}
        for t in catalog.AI_STEPS:
            st = decide[t]
            if st["decision"] != "run":
                self.work(jd, job_id, t, st["decision"], st["why"], mode=mode)
                if st["decision"] == "skip" and t not in cache:
                    cache[t] = {"status": "not_needed", "data": None, "why": st["why"]}
                continue
            # provisional model for the prompt: a copy of the ID registry, so placeholder items use no IDs
            model = assemble(cache, job, copy.deepcopy(ids), selection, edits)
            before = ai.calls
            t0 = time.time()
            try:
                if t == "ai_chat":
                    tr = json.loads((jd / "chat" / "transcript.json").read_text(encoding="utf-8"))
                    data = ai_tasks.task_chat(ai, model, tr["text"])
                elif t == "ai_plan":
                    from .model import rule_candidates
                    data = ai_tasks.task_plan(ai, model, readme, rule_candidates(model["tables"]),
                                              base.get("nfr_candidates", []))
                elif t == "ai_screens":
                    imgs = []
                    if inp.get("auto_link", True) and model["media"]:
                        imgs = [assets / m["file"] for m in model["media"][: self.s.ai_max_images]]
                    data = ai_tasks.task_screens(ai, model, model["media"][: self.s.ai_max_images] if imgs else [], imgs)
                elif t == "ai_arch":
                    data = ai_tasks.task_arch(ai, model, readme)
                else:
                    data = ai_tasks.task_retro(ai, model, ((cache.get("team") or {}).get("data") or {}).get("text", ""))
                cache[t] = {"status": "done", "data": redact_obj(data), "calls": ai.calls - before, "seconds": round(time.time() - t0, 1),
                            "at": time.time()}
                self.work(jd, job_id, t, "run", "", time.time() - t0, mode)
            except AIError as e:
                cache[t] = {"status": "failed", "data": None, "error": e.korean(), "calls": ai.calls - before,
                            "at": time.time()}
                self.work(jd, job_id, t, "failed", e.korean(), time.time() - t0, mode)
            save_cache(jd, cache)
        ids.save()
        model = redact_obj(assemble(cache, job, ids, selection, edits))
        ids.save()
        model["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        model["warnings"] = warnings
        model["ai"]["cap"] = self.s.ai_call_cap
        model["ai"]["calls_this_run"] = ai.calls
        (jd / "model").mkdir(exist_ok=True)
        (jd / "model" / "project_model.json").write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")

        # ---------------- 묶기
        self.store.update(job_id, warnings=list(warnings))
        self.stage(job_id, 4)
        files = write_bundle(model, selection, jd, assets, offline=self.mock)
        return self.result(model, selection, files, warnings, ai.calls, steps)

    # ------------------------------------------------------------------ analyses
    def _base(self, repo: Path) -> dict:
        analysis = detect.analyze(repo, use_railpack=not self.mock)
        sha = date = branch = ""
        if not self.mock:
            head = subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%H%x1f%cI"],
                                  capture_output=True, text=True).stdout.strip()
            sha, _, date = head.partition("\x1f")
            branch = subprocess.run(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True,
                                    text=True).stdout.strip()
        plan = build_plan(analysis, self.s)
        howto = [{k: v for k, v in s.items() if k in ("name", "rel", "stack", "install", "build", "start", "static_dir", "port")}
                 for s in plan.get("services", [])]
        index = reference_index(repo)
        return {"analysis": analysis, "readme": detect.readme_text(repo), "env_hints": detect.env_hints(repo),
                "commit": sha or None, "commit_date": date, "branch": branch, "runnable": plan.get("runnable"),
                "run_reason": plan.get("reason", ""), "howto": howto, "tree": _tree(repo),
                "config_files": _config_files(repo), "nfr_candidates": nfr_candidates(index)}

    def _links(self, repo: Path, cache: dict, ids: Ids):
        """screen -> API and API -> table links need the code; computed whenever the repo is here, cached by ID."""
        apid = (cache.get("api") or {}).get("data")
        graph = (cache.get("routes") or {}).get("data")
        run = (cache.get("run") or {}).get("data") or {}
        if not apid:
            cache["links"] = {"status": "done", "data": {"screen_api": {}, "api_table": {}}}
            return
        apis = build_apis(apid.get("routes", []), apid.get("calls", {}), run.get("network", []), ids)
        screens, _flows = build_screens(graph or {}, run.get("captures", []), ids)
        index = reference_index(repo)
        link_screens_apis(screens, apis, (graph or {}).get("screens", []), repo, index)
        from .model import build_tables
        schema = (cache.get("db") or {}).get("data")
        tables, _ = build_tables(schema, ids) if schema else ([], [])
        link_apis_tables(apis, tables, repo, index)
        cache["links"] = {"status": "done", "data": {"screen_api": {s["id"]: s["api_ids"] for s in screens if s["api_ids"]},
                                                     "api_table": {a["id"]: a["table_ids"] for a in apis if a["table_ids"]}}}

    def _team(self, inp: dict, warnings: list, b: Budget) -> dict:
        text, parts, err = "", [], None
        if inp.get("notion_url") and self.mock:
            err = "Mock 모드: 노션 링크를 읽지 않았습니다."
        elif inp.get("notion_url"):
            try:
                t = notion.fetch_notion_text(inp["notion_url"], timeout_s=max(5, int(min(45, b.left(b.run_end)))))
                parts.append("notion")
                text += t
            except notion.NotionError as e:
                err = str(e)
                warnings.append(err)
        if (inp.get("retro_text") or "").strip():
            parts.append("text")
            text += ("\n\n" if text else "") + inp["retro_text"].strip()
        source = "both" if len(parts) == 2 else (parts[0] if parts else "none")
        return {"text": text, "source": source, "notion_error": err}

    def _chat_meta(self, jd: Path) -> dict:
        tr = json.loads((jd / "chat" / "transcript.json").read_text(encoding="utf-8"))
        return {k: tr.get(k) for k in ("sources", "truncated", "used_chars", "total_chars", "share_errors")}

    def _capture(self, job_id, jd, assets, prefix, url, mobile, b, warnings):
        def log(message):
            with (jd / "logs" / "capture.log").open("a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {message}\n")
            if "진행" not in message or "저장" in message:
                self.store.add_event(job_id, message)

        # A fallback can spend only the unused part of this job's capture limit.
        if b.capture_deadline is None:
            b.capture_deadline = time.monotonic() + min(self.s.capture_timeout_s, b.left(b.capture_end))
        timeout = max(0, min(b.capture_deadline - time.monotonic(), b.left(b.capture_end)))
        deploy = prefix == "deploy"
        pages, errors, network = capture_process.capture(
            assets, prefix, url, mobile, self.s.max_screens, min(timeout, 180) if deploy else timeout,
            public_only=deploy and not self.s.allow_private_deploy_urls, log=log)
        if errors:
            warnings.append(errors[0])
        return pages, errors, network

    def _close_run(self, job_id, handle, warnings):
        def bounded(fn, seconds):
            failed = []

            def close():
                try:
                    fn()
                except Exception as exc:
                    failed.append(type(exc).__name__)

            thread = threading.Thread(target=close, daemon=True)
            thread.start()
            thread.join(timeout=seconds)
            if thread.is_alive():
                return "시간 초과"
            if failed:
                return f"실패 ({failed[0]})"
            return None

        problem = bounded(handle.close, 3)
        if problem:
            reason = "직접 실행 환경 정리 " + problem
            sb = handle.sandbox
            if sb and bounded(sb.stop_services, 1):
                reason += " (서버 종료 확인 불가)"
            warnings.append(reason)
            self.store.add_event(job_id, reason)

    def _run(self, job_id, jd, repo, analysis, b, assets, inp, warnings) -> dict:
        if self.mock:
            self.stage(job_id, 2, mock_dev.SCREEN_LABEL)
            return mock_dev.capture(assets)
        handle = runner.run_project(self.s, job_id, jd, repo, analysis, b.run_end,
                                    log=lambda m: self.store.add_event(job_id, m), serve_until=b.capture_end)
        captures, network = [], []
        try:
            self.stage(job_id, 2)
            if handle.ok:
                pages, errs, network = self._capture(job_id, jd, assets, "screen", handle.url, handle.mobile, b, warnings)
                if pages:
                    captures = pages
                else:
                    handle.reason = "서버는 떴지만 화면을 캡처하지 못했습니다" + (f" ({errs[0]})" if errs else "")
        finally:
            run_info = handle.to_dict()
            self._close_run(job_id, handle, warnings)
            run_info["leftover_processes"] = handle.leftovers
        if captures:
            for c in captures:
                c["via_ko"] = _via_ko(c.get("via", ""))
            return {"info": run_info, "captures": captures, "network": network, "screen_source": "run",
                    "screen_note": errs[0] if errs else "", "network_count": len(network)}
        reason = handle.reason or "직접 실행에 실패했습니다."
        env_need = detect.env_hints(repo)
        if env_need and handle.failed_stage in ("build", "start", "install"):
            reason += f" — 환경변수 {len(env_need)}개(.env 예시 파일: {', '.join(env_need[:6])}) 가 필요한 것으로 보입니다(추정)"
        run_info["reason"] = run_info.get("reason") or reason
        return self._fallback(job_id, jd, assets, inp, warnings, b, run_info, handle.mobile, reason)

    def _fallback(self, job_id, jd, assets, inp, warnings, b, run_info, mobile=False, reason=None) -> dict:
        """No screens from a direct run: deploy URL capture, else (later) the user's screen material."""
        reason = reason or run_info.get("reason") or ""
        out = {"info": run_info, "captures": [], "network": [], "screen_source": "none", "screen_note": reason,
               "network_count": 0}
        if inp.get("deploy_url") and not self.mock:
            self.store.add_event(job_id, "대체 경로: 배포 주소 캡처")
            pages, errs, _ = self._capture(job_id, jd, assets, "deploy", inp["deploy_url"], mobile, b, warnings)
            if pages:
                for p in pages:
                    p["via"] = "deploy" if p["via"] == "start" else p["via"]
                    p["via_ko"] = _via_ko(p["via"])
                out.update(captures=pages, screen_source="deploy")
            else:
                out["screen_note"] = reason + " — 배포 주소를 열지 못했습니다" + (f": {errs[0][:120]}" if errs else "")
                if not errs:
                    warnings.append("배포 주소를 열지 못했습니다")
        return out

    def _media(self, job_id, jd, assets, job, inp, warnings) -> dict:
        items = []
        for i, name in enumerate(job.get("uploads") or [], 1):
            dest = f"upload_{i:02d}{Path(name).suffix}"
            shutil.copy(jd / "uploads" / name, assets / dest)
            items.append({"file": dest, "source": "upload", "orig_name": (job.get("upload_names") or {}).get(name, "")})
        videos = [jd / "uploads" / v for v in job.get("videos") or []]
        if inp.get("demo_url") and not self.mock:
            path, note = media.fetch_demo_video(self.s, inp["demo_url"], jd / "uploads" / "demo")
            if path:
                videos.append(path)
            elif note:
                warnings.append(note)
        if videos and self.mock:
            note = "Mock 모드: 녹화 파일에서 화면을 추출하지 않았습니다."
            if note not in warnings:
                warnings.append(note)
        elif videos:
            frames, warns = media.extract_frames(self.s, job_id, jd, videos, assets,
                                                 log=lambda m: self.store.add_event(job_id, m),
                                                 timeout_s=self.s.video_timeout_s)
            warnings.extend(warns)
            for f in frames:
                items.append({"file": f["file"], "source": "frame", "video": f["video"], "index": f["index"]})
        return {"items": items}

    # ------------------------------------------------------------------ result summary (job.json)
    def result(self, model, selection, files, warnings, calls, steps) -> dict:
        p = model["project"]
        run = model.get("run") or {}
        info = run.get("info") or {}
        src = run.get("screen_source") or "none"
        shots = [{"file": s["file"], "title": s.get("title"), "path": s.get("path"), "via": s.get("via_ko")}
                 for s in (((model.get("_captures")) or []))]
        primary = []
        for s in model["screens"]:
            for im in s["images"]:
                if im["source"] in ("run", "deploy"):
                    primary.append({"file": im["file"], "title": s.get("captured_title") or s["name"], "path": s.get("route"),
                                    "via": im["source"], "screen_id": s["id"], "name": s["name"]})
        if src == "upload":
            primary = [{"file": m["file"], "title": m.get("orig_name") or m["file"], "path": "", "via": "업로드"}
                       for m in model["media"] if m["source"] == "upload"]
        ai_errors = {t: v["error"] for t, v in model["ai"]["tasks"].items() if v["status"] == "failed"}
        return {
            "kind": p["kind"], "kind_label": p["kind_label"], "techs": p["techs"], "commit": p.get("commit"),
            "screens": primary or shots, "screen_source": src,
            "screen_source_ko": mock_dev.SCREEN_LABEL if self.mock and src == "run" else SOURCE_KO.get(src, src),
            "screen_note": run.get("screen_note") or "", "run_ok": bool(info.get("ok")), "run_reason": info.get("reason", ""),
            "run_decision": run.get("decision"), "leftover_processes": info.get("leftover_processes", 0),
            "tables": len(model["tables"]), "endpoints": len(model["apis"]), "screens_count": len(model["screens"]),
            "features": len(model["features"]), "ai_calls": calls, "ai_cap": self.s.ai_call_cap,
            "ai_errors": ai_errors, "team_source": model["retro"]["team_source"], "notion_error": model["retro"]["notion_error"],
            "warnings": warnings, "bundle": files["bundle"], "files": files["files"], "pdf": files["pdf"],
            "selection": selection, "steps": steps, "link_problems": files.get("link_problems", []),
        }


def _tree(repo: Path, depth=3, limit=120) -> list[dict]:
    """Folder structure (dirs with file counts) for the code guide."""
    out = []

    def walk(d: Path, level: int):
        if len(out) >= limit or level > depth:
            return
        try:
            entries = sorted(d.iterdir())
        except OSError:
            return
        dirs = [e for e in entries if e.is_dir() and not e.name.startswith(".") and e.name not in detect.SKIP_DIRS]
        files = [e for e in entries if e.is_file()]
        rel = str(d.relative_to(repo)) if d != repo else "."
        out.append({"path": rel, "files": len(files), "level": level,
                    "sample": [f.name for f in files[:6]]})
        for x in dirs:
            walk(x, level + 1)
    walk(repo, 0)
    return out


def _config_files(repo: Path) -> list[str]:
    names = ("package.json", "requirements.txt", "pyproject.toml", "build.gradle", "build.gradle.kts", "settings.gradle.kts",
             "pubspec.yaml", "Podfile", "Package.swift", "docker-compose.yml", "Dockerfile", ".env.example", "local.properties.example",
             "vite.config.js", "vite.config.ts", "next.config.js", "app.json", "supabase/config.toml", "Makefile")
    out = []
    for f in detect.iter_files(repo, max_files=4000):
        rel = str(f.relative_to(repo))
        if f.name in names or rel in names:
            out.append(rel)
    return out[:30]
