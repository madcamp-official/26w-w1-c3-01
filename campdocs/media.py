"""User screen material: uploaded screenshots and screen recordings.

Recordings are untrusted input for a video decoder, so frames are extracted by ffmpeg (imageio-ffmpeg's static
binary, no root) inside the same srt sandbox as project runs: no network, time and memory limits, workspace only."""
from __future__ import annotations

import hashlib
import shutil
import time
import urllib.request
from pathlib import Path

from .capture import check_public_url

VIDEO_EXT = {".mp4": "mp4", ".m4v": "mp4", ".mov": "mov", ".webm": "webm", ".mkv": "mkv", ".avi": "avi"}


def video_kind(data_head: bytes) -> str | None:
    """Container type from magic bytes (the file name is not trusted)."""
    if len(data_head) >= 12 and data_head[4:8] == b"ftyp":
        return ".mp4"
    if data_head.startswith(b"\x1a\x45\xdf\xa3"):
        return ".webm"
    if data_head.startswith(b"RIFF") and data_head[8:12] == b"AVI ":
        return ".avi"
    return None


def ffmpeg_path() -> Path | None:
    try:
        import imageio_ffmpeg
        p = Path(imageio_ffmpeg.get_ffmpeg_exe())
        return p if p.exists() else None
    except Exception:  # noqa: BLE001
        return None


def extract_frames(settings, job_id: str, job_dir: Path, videos: list[Path], out_dir: Path, log=print,
                   per_video: int = 6, timeout_s: int = 120) -> tuple[list[dict], list[str]]:
    """Representative frames (scene changes, first frame) of each recording -> [{file, video, index}], warnings."""
    from .sandbox import Sandbox
    ff = ffmpeg_path()
    if ff is None:
        return [], ["영상 도구(ffmpeg)가 설치되어 있지 않아 녹화 파일에서 화면을 뽑지 못했습니다(setup.sh를 다시 실행해 주세요)."]
    ws = job_dir / "media_ws"
    shutil.rmtree(ws, ignore_errors=True)
    (ws / "in").mkdir(parents=True)
    (ws / "out").mkdir()
    frames, warns = [], []
    logs = job_dir / "logs"
    logs.mkdir(exist_ok=True)
    sb = Sandbox(settings, f"{job_id}-media", ws, [ff.parent], logs)
    try:
        for vi, v in enumerate(videos, 1):
            src = ws / "in" / f"v{vi}{v.suffix}"
            shutil.copy(v, src)
            outp = ws / "out" / f"v{vi}"
            outp.mkdir()
            env = sb.base_env([str(ff.parent)])
            # pass 1: first frame + scene changes; pass 2 (if too few): one frame every 2 s
            script = (f'"{ff}" -nostdin -hide_banner -loglevel error -t 900 -i "{src}" '
                      f'-vf "select=\'eq(n\\,0)+gt(scene\\,0.22)\',scale=\'min(720,iw)\':-2" -vsync vfr '
                      f'-frames:v {per_video * 2} "{outp}/s_%02d.png"; '
                      f'n=$(ls "{outp}" | wc -l); if [ "$n" -lt 2 ]; then "{ff}" -nostdin -hide_banner -loglevel error '
                      f'-t 900 -i "{src}" -vf "fps=0.5,scale=\'min(720,iw)\':-2" -frames:v {per_video * 2} '
                      f'"{outp}/f_%02d.png"; fi')
            res = sb.run("run", script, env, ws, timeout_s, f"media_{vi}")
            got = sorted(outp.glob("*.png"))
            if not res.ok and not got:
                warns.append(f"녹화 파일 {vi}에서 화면을 뽑지 못했습니다: {res.reason}")
                log(f"녹화 파일 {vi}: 실패 ({res.reason})")
                continue
            seen, kept = set(), []
            for f in got:
                h = hashlib.sha1(f.read_bytes()).hexdigest()
                if h in seen:
                    continue
                seen.add(h)
                kept.append(f)
            if len(kept) > per_video:  # spread the picks over the recording
                step = len(kept) / per_video
                kept = [kept[int(i * step)] for i in range(per_video)]
            for k, f in enumerate(kept, 1):
                name = f"frame_{vi:02d}_{k:02d}.png"
                shutil.copy(f, out_dir / name)
                frames.append({"file": name, "video": vi, "index": k})
            log(f"녹화 파일 {vi}: 대표 화면 {len(kept)}장")
    finally:
        sb.cleanup()
        shutil.rmtree(ws, ignore_errors=True)
    return frames, warns


def fetch_demo_video(settings, url: str, dest_dir: Path, timeout: int = 60) -> tuple[Path | None, str]:
    """Download a demo video only when the address is a direct video file on a public host."""
    bad = None if settings.allow_private_deploy_urls else check_public_url(url)
    if bad:
        return None, "시연 영상 주소가 공개 주소가 아니라 내려받지 않았습니다."
    limit = settings.video_max_mb * 1024 * 1024
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "campdocs"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ctype = r.headers.get("Content-Type", "")
            if not ctype.startswith("video/") and "octet-stream" not in ctype:
                return None, "시연 영상 주소가 영상 파일이 아니라(스트리밍 페이지 등) 링크로만 실었습니다."
            size = int(r.headers.get("Content-Length") or 0)
            if size > limit:
                return None, f"시연 영상이 {settings.video_max_mb}MB보다 커서 분석하지 않았습니다."
            dest_dir.mkdir(parents=True, exist_ok=True)
            tmp = dest_dir / "demo.bin"
            got = 0
            start = time.time()
            with open(tmp, "wb") as f:
                while True:
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > limit or time.time() - start > timeout:
                        f.close()
                        tmp.unlink(missing_ok=True)
                        return None, "시연 영상이 너무 크거나 내려받기가 오래 걸려 분석하지 않았습니다."
                    f.write(chunk)
        kind = video_kind(tmp.read_bytes()[:16])
        if not kind:
            tmp.unlink(missing_ok=True)
            return None, "시연 영상 파일 형식을 확인할 수 없어 분석하지 않았습니다."
        final = dest_dir / f"demo{kind}"
        tmp.rename(final)
        return final, ""
    except Exception as e:  # noqa: BLE001
        return None, f"시연 영상을 내려받지 못했습니다: {str(e)[:120]}"
