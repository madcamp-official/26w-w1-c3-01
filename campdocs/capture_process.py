"""Worker-side wall clock and child entry point for a single Chromium capture."""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import sandbox
from .capture import capture_site, check_public_url
from .config import ROOT

CLOSE_SECONDS = 2.0


def _child(work: Path):
    args = json.loads((work / "input").read_text())
    network, errors = [], []

    def progress(phase, shots, records):
        if phase in ("저장", "브라우저 정리", "완료"):
            # Publish metadata only after Playwright has written the whole PNG.
            tmp = work / "snapshot.tmp"
            tmp.write_text(json.dumps([shots, errors[:1], records], ensure_ascii=False))
            tmp.replace(work / "snapshot")
        tmp = work / "phase.tmp"
        tmp.write_text(json.dumps([phase, len(shots)]))
        tmp.replace(work / "phase")

    try:
        if args.pop("public_only"):
            progress("배포 주소 확인", [], [])
            bad = check_public_url(args["base_url"])
            if bad:
                errors.append(bad)
                progress("완료", [], [])
                return
        progress("브라우저 시작", [], [])
        pages, errors = capture_site(work, **args, network=network, progress=progress)
        progress("완료", pages, network)
    except Exception as exc:
        # Keep the last good checkpoint if launch, crawl or teardown failed.
        (work / "failure").write_text(f"캡처 실패 ({type(exc).__name__})")
        raise


def capture(assets: Path, prefix: str, url: str, mobile: bool, max_pages: int, timeout: float,
            *, public_only=False, log=lambda msg: None):
    start = time.monotonic()
    deadline = start + timeout
    log(f"캡처 시작 ({prefix}, 제한 {timeout:.1f}초)")
    pages, errors, network = [], [], []
    phase = "준비"
    if timeout <= 0:
        reason = "캡처 시간 초과 (남은 시간 없음)"
        log(reason)
        log(f"캡처 종료 ({prefix}, 0장)")
        return [], [reason], []
    try:
        with tempfile.TemporaryDirectory(dir=assets, prefix=".capture-") as folder:
            work = Path(folder).resolve()
            args = dict(prefix=prefix, base_url=url, mobile=mobile, max_pages=max_pages,
                        time_budget=timeout, public_only=public_only)
            (work / "input").write_text(json.dumps(args))
            tag = secrets.token_hex(16)
            proc = subprocess.Popen(
                [sys.executable, "-m", "campdocs.capture_process", str(work)], cwd=ROOT,
                start_new_session=True, env=dict(os.environ, CAMPDOCS_CAPTURE=tag, TMPDIR=str(work)),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            problem = ""
            reported = 0
            try:
                while proc.poll() is None:
                    if (work / "phase").exists():
                        current, count = json.loads((work / "phase").read_text())
                        if count > reported:
                            log(f"캡처 진행 ({prefix}) {count}장 저장")
                            reported = count
                        if current != phase:
                            phase = current
                            log(f"캡처 진행 ({prefix}) {phase}")
                            if phase == "브라우저 정리":
                                deadline = min(deadline, time.monotonic() + CLOSE_SECONDS)
                    left = deadline - time.monotonic()
                    if left <= 0:
                        problem = f"캡처 시간 초과 ({prefix}, {phase})"
                        break
                    try:
                        proc.wait(timeout=min(0.1, left))
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                try:
                    sandbox.stop_process(proc, f"CAMPDOCS_CAPTURE={tag}")
                except (OSError, subprocess.TimeoutExpired) as exc:
                    # Even a teardown error must not discard the last good snapshot.
                    log(f"캡처 프로세스 정리 실패 ({type(exc).__name__})")
                    problem = problem or "캡처 프로세스 종료 확인 불가"
            if (work / "snapshot").exists():
                shots, errors, network = json.loads((work / "snapshot").read_text())
                for i, shot in enumerate(shots, 1):
                    name = f"{prefix}_{i:02d}.png"
                    path = work / name
                    if shot["file"] != name or path.is_symlink() or not path.is_file():
                        break
                    path.replace(assets / name)
                    pages.append(shot)
            if len(pages) > reported:
                log(f"캡처 진행 ({prefix}) {len(pages)}장 저장")
            if problem:
                errors.insert(0, problem)
            elif (work / "failure").exists():
                errors.insert(0, (work / "failure").read_text())
            elif proc.returncode or not (work / "snapshot").exists():
                errors.insert(0, f"캡처 프로세스 비정상 종료 ({proc.returncode}, {phase})")
    except Exception as exc:
        errors.append(f"캡처 실패 ({type(exc).__name__})")
    if errors:
        log(errors[0])
    log(f"캡처 종료 ({prefix}, {len(pages)}장, {time.monotonic() - start:.1f}초)")
    return pages, errors, network


if __name__ == "__main__":
    _child(Path(sys.argv[1]))
