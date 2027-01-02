"""Job records on disk, the FIFO queue, the daily counter and retention cleanup."""
from __future__ import annotations

import json
import os
import secrets
import shutil
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

STAGES = ["분석", "실행", "캡처", "문서 작성", "묶기"]

_lock = threading.RLock()


class Store:
    def __init__(self, settings):
        self.s = settings
        self.jobs_dir = settings.data / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.usage_path = settings.data / "usage.json"
        self.wake = threading.Event()

    # ---- jobs -------------------------------------------------------------
    def job_dir(self, job_id: str) -> Path:
        if not job_id or not all(c.isalnum() or c in "-_" for c in job_id):
            raise KeyError(job_id)
        return self.jobs_dir / job_id

    def _write(self, job: dict):
        d = self.job_dir(job["id"])
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "job.json.tmp"
        tmp.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, d / "job.json")

    def get(self, job_id: str) -> dict | None:
        try:
            p = self.job_dir(job_id) / "job.json"
        except KeyError:
            return None
        with _lock:
            if not p.exists():
                return None
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None

    def all_jobs(self) -> list[dict]:
        out = []
        with _lock:
            for d in self.jobs_dir.iterdir():
                j = self.get(d.name) if d.is_dir() else None
                if j:
                    out.append(j)
        return sorted(out, key=lambda j: j["created"])

    def update(self, job_id: str, **fields) -> dict:
        with _lock:
            job = self.get(job_id)
            if job is None:
                raise KeyError(job_id)
            job.update(fields)
            self._write(job)
            return job

    def add_event(self, job_id: str, msg: str):
        with _lock:
            job = self.get(job_id)
            if job is None:
                return
            job.setdefault("events", []).append({"t": time.time(), "msg": msg})
            job["events"] = job["events"][-60:]
            self._write(job)

    def try_create(self, inputs: dict, files: list[tuple[str, bytes]],
                   prefetched: Path | None = None, selection: list[str] | None = None,
                   videos: list[tuple[str, Path]] = (), chat: dict | None = None,
                   warnings: list[str] | None = None) -> tuple[dict | None, str]:
        """Count against today's limit and enqueue atomically. Returns (job, error).
        `prefetched` is a clone made during validation; it becomes the job's repo before the job is visible."""
        with _lock:
            today = self.today()
            usage = self._usage()
            used = usage.get(today, 0)
            if used >= self.s.daily_limit:
                return None, (f"오늘 생성 가능 횟수({self.s.daily_limit}회)를 모두 사용했습니다. "
                              "내일 다시 이용해 주세요.")
            job_id = secrets.token_urlsafe(16).replace("-", "x").replace("_", "y")
            now = time.time()
            job = {
                "id": job_id, "created": now, "queued_at": now, "status": "queued", "stage": None,
                "stage_index": -1, "inputs": inputs, "uploads": [], "upload_names": {}, "videos": [], "events": [],
                "warnings": warnings or [], "result": None, "error": None, "selection": selection, "mode": "new",
                "expires": now + self.s.retention_days * 86400,
            }
            d = self.job_dir(job_id)
            (d / "uploads").mkdir(parents=True, exist_ok=True)
            for i, item in enumerate(files):
                name, data = item[0], item[1]
                fname = f"upload_{i + 1:02d}{name}"
                (d / "uploads" / fname).write_bytes(data)
                job["uploads"].append(fname)
                if len(item) > 2:
                    job["upload_names"][fname] = item[2]
            for i, (ext, tmp) in enumerate(videos):
                fname = f"video_{i + 1:02d}{ext}"
                shutil.move(str(tmp), d / "uploads" / fname)
                job["videos"].append(fname)
            if chat:
                (d / "chat").mkdir(exist_ok=True)
                (d / "chat" / "transcript.json").write_text(json.dumps(chat, ensure_ascii=False), encoding="utf-8")
            if prefetched is not None and prefetched.exists():
                os.replace(prefetched, d / "repo")
            self._write(job)
            usage = {k: v for k, v in usage.items() if k >= self._days_ago(7)}
            usage[today] = used + 1
            self._save_usage(usage)
        self.wake.set()
        return job, ""

    def queue(self) -> list[dict]:
        return sorted([j for j in self.all_jobs() if j["status"] == "queued"], key=lambda j: j.get("queued_at", j["created"]))

    def try_add(self, job_id: str, keys: list[str], counts: bool) -> tuple[dict | None, str]:
        """Queue an add-request on a finished result. Uses a daily slot only when `counts` (run or AI needed)."""
        with _lock:
            job = self.get(job_id)
            if job is None or job["status"] != "done":
                return None, "완성된 결과에만 결과물을 추가할 수 있습니다."
            if counts:
                today = self.today()
                usage = self._usage()
                used = usage.get(today, 0)
                if used >= self.s.daily_limit:
                    return None, (f"오늘 생성 가능 횟수({self.s.daily_limit}회)를 모두 사용했습니다. 내일 다시 이용해 주세요.")
                usage[today] = used + 1
                self._save_usage(usage)
            sel = list(dict.fromkeys((job.get("selection") or []) + keys))
            job.update(status="queued", queued_at=time.time(), mode="add", add_selection=keys, selection=sel,
                       stage=None, stage_index=-1, add_counted=counts, add_error=None)
            self._write(job)
        self.wake.set()
        return job, ""

    def position(self, job_id: str) -> int:
        """1-based place in line among waiting jobs (0 = not waiting)."""
        q = self.queue()
        for i, j in enumerate(q):
            if j["id"] == job_id:
                return i + 1
        return 0

    def next_queued(self) -> dict | None:
        q = self.queue()
        return q[0] if q else None

    # ---- usage ------------------------------------------------------------
    @staticmethod
    def today() -> str:
        return datetime.now().strftime("%Y-%m-%d")

    @staticmethod
    def _days_ago(n: int) -> str:
        return datetime.fromtimestamp(time.time() - n * 86400).strftime("%Y-%m-%d")

    def _usage(self) -> dict:
        try:
            return json.loads(self.usage_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_usage(self, usage: dict):
        tmp = self.usage_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(usage), encoding="utf-8")
        os.replace(tmp, self.usage_path)

    def used_today(self) -> int:
        with _lock:
            return self._usage().get(self.today(), 0)

    # ---- retention --------------------------------------------------------
    def is_expired(self, job: dict) -> bool:
        return time.time() >= job.get("expires", 0)

    def staging_dir(self) -> Path:
        """Fresh folder for a clone made while validating a submission."""
        d = self.s.data / "staging"
        d.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(dir=d)) / "repo"

    def cleanup_expired(self) -> list[str]:
        removed = []
        staging = self.s.data / "staging"
        if staging.is_dir():  # validation clones left behind by a crash
            for d in staging.iterdir():
                try:
                    if time.time() - d.stat().st_mtime > 3600:
                        shutil.rmtree(d, ignore_errors=True)
                except OSError:
                    pass
        with _lock:
            for d in list(self.jobs_dir.iterdir()):
                if not d.is_dir():
                    continue
                job = self.get(d.name)
                if job is None:
                    # half-written or foreign dir older than a day
                    if time.time() - d.stat().st_mtime > 86400:
                        shutil.rmtree(d, ignore_errors=True)
                    continue
                if job["status"] in ("queued", "running"):
                    continue
                if self.is_expired(job):
                    shutil.rmtree(d, ignore_errors=True)
                    removed.append(d.name)
        return removed

    def recover_after_restart(self):
        """A job that was running when the server stopped cannot be resumed: mark it failed, drop its
        workspace (installed packages can be large) and give back its daily count so the team can retry."""
        for j in self.all_jobs():
            if j["status"] in ("running", "queued") and j.get("mode") == "add" and j.get("result"):
                if j["status"] == "queued":
                    continue  # an add-request still waiting keeps its place
                self.update(j["id"], status="done", mode="done", add_selection=[],
                            selection=j["result"].get("selection"),
                            add_error="서버가 다시 시작되어 추가 요청이 중단되었습니다. 다시 요청해 주세요.")
                for d in ("ws", "repo", "media_ws"):
                    shutil.rmtree(self.job_dir(j["id"]) / d, ignore_errors=True)
                if j.get("add_counted"):
                    self.refund({**j, "created": j.get("queued_at", j["created"])})
                continue
            if j["status"] == "running":
                self.update(j["id"], status="failed", error="서버가 다시 시작되어 작업이 중단되었습니다. 다시 생성해 주세요. "
                                                            "(이번 생성은 오늘 사용 횟수에 넣지 않았습니다)",
                            expires=time.time() + self.s.retention_days * 86400)
                for d in ("ws", "repo"):
                    shutil.rmtree(self.job_dir(j["id"]) / d, ignore_errors=True)
                self.refund(j)

    def refund(self, job: dict):
        day = datetime.fromtimestamp(job["created"]).strftime("%Y-%m-%d")
        with _lock:
            usage = self._usage()
            if usage.get(day, 0) > 0:
                usage[day] -= 1
                self._save_usage(usage)
