"""AI conversation records the user chose to give (consent required): official exports and local session files.

Formats: ChatGPT export (conversations.json or the export .zip), Claude export (conversations.json), Claude Code
session JSONL, Codex session JSONL, Markdown / TXT, pasted text, and public share links when they can really be read.
Everything is redacted before it is stored; only a capped transcript is kept."""
from __future__ import annotations

import io
import json
import re
import urllib.request
import zipfile
from html import unescape
from urllib.parse import urlparse

from .redact import redact_text

SHARE_HOSTS = {"chatgpt.com": "ChatGPT", "chat.openai.com": "ChatGPT", "claude.ai": "Claude"}
HOW_TO_EXPORT = ("공유 링크 대신 파일로 올려 주세요: ChatGPT는 설정 → 데이터 제어 → 데이터 내보내기(conversations.json), "
                 "Claude는 설정 → 개인정보 → 데이터 내보내기(conversations.json), Claude Code는 ~/.claude/projects/ 아래의 "
                 ".jsonl, Codex는 ~/.codex/sessions/ 아래의 .jsonl 파일입니다. 또는 대화 내용을 복사해 붙여 넣어도 됩니다.")


class ChatError(Exception):
    pass


def _text_of(content) -> str:
    """Text parts of a message content in any of the export shapes."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for c in content:
            if isinstance(c, str):
                out.append(c)
            elif isinstance(c, dict):
                if c.get("type") in ("text", "input_text", "output_text") or "text" in c:
                    t = c.get("text")
                    if isinstance(t, str):
                        out.append(t)
                elif c.get("type") == "tool_result":
                    continue
        return "\n".join(out)
    if isinstance(content, dict):
        if "parts" in content:
            return "\n".join(p for p in content["parts"] if isinstance(p, str))
        if "text" in content and isinstance(content["text"], str):
            return content["text"]
    return ""


def _role(r: str) -> str:
    r = (r or "").lower()
    return "사용자" if r in ("user", "human") else ("AI" if r in ("assistant", "ai", "model", "bot") else "")


def _chatgpt(convs: list) -> list[tuple[str, str, str]]:
    out = []
    for conv in convs:
        title = conv.get("title") or ""
        mapping = conv.get("mapping") or {}
        nodes = sorted((n for n in mapping.values() if (n or {}).get("message")),
                       key=lambda n: (n["message"].get("create_time") or 0))
        for n in nodes:
            msg = n["message"]
            role = _role((msg.get("author") or {}).get("role"))
            text = _text_of(msg.get("content"))
            if role and text.strip():
                out.append((title, role, text))
    return out


def _claude(convs: list) -> list[tuple[str, str, str]]:
    out = []
    for conv in convs:
        title = conv.get("name") or ""
        for m in conv.get("chat_messages") or []:
            role = _role(m.get("sender"))
            text = m.get("text") or _text_of(m.get("content"))
            if role and text and text.strip():
                out.append((title, role, text))
    return out


def _jsonl(lines: list[str]) -> tuple[str, list[tuple[str, str, str]]]:
    out, fmt = [], "JSONL"
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        # Claude Code: {"type":"user"|"assistant","message":{"role","content"}}
        if d.get("type") in ("user", "assistant") and isinstance(d.get("message"), dict):
            fmt = "Claude Code JSONL"
            if d.get("isMeta") or d.get("isSidechain"):
                continue
            text = _text_of(d["message"].get("content"))
            if text.strip() and not text.lstrip().startswith("<command-"):
                out.append(("", _role(d["message"].get("role") or d["type"]), text))
            continue
        # Codex: {"type":"response_item","payload":{"type":"message","role","content":[...]}} or older flat items
        payload = d.get("payload") if isinstance(d.get("payload"), dict) else d
        if payload.get("type") == "message" and payload.get("role") in ("user", "assistant"):
            fmt = "Codex JSONL"
            text = _text_of(payload.get("content"))
            if text.strip() and not text.lstrip().startswith(("<environment_context>", "<user_instructions>")):
                out.append(("", _role(payload["role"]), text))
    return fmt, out


def parse_file(name: str, data: bytes) -> tuple[str, list[tuple[str, str, str]], str]:
    """-> (format label, [(conversation title, role, text)], raw text when it is plain Markdown/TXT)."""
    low = name.lower()
    if data[:2] == b"PK":
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise ChatError(f"'{name}' ZIP 파일을 열 수 없습니다.")
        member = next((n for n in z.namelist() if n.endswith("conversations.json")), None)
        if member is None:
            raise ChatError(f"'{name}' 안에 conversations.json이 없습니다(ChatGPT·Claude 공식 내보내기 ZIP만 받습니다).")
        info = z.getinfo(member)
        if info.file_size > 60 * 1024 * 1024:
            raise ChatError(f"'{name}'의 conversations.json이 너무 큽니다.")
        data = z.read(member)
        low = "conversations.json"
    text = data.decode("utf-8", "replace")
    stripped = text.lstrip()
    if low.endswith(".jsonl") or (stripped.startswith("{") and "\n{" in stripped[:20000]):
        fmt, msgs = _jsonl(text.splitlines())
        if msgs:
            return fmt, msgs, ""
    if stripped.startswith("[") or stripped.startswith("{"):
        try:
            d = json.loads(text)
        except ValueError:
            d = None
        if isinstance(d, dict):
            d = d.get("conversations") or [d]
        if isinstance(d, list) and d and isinstance(d[0], dict):
            if "mapping" in d[0]:
                return "ChatGPT 내보내기", _chatgpt(d), ""
            if "chat_messages" in d[0]:
                return "Claude 내보내기", _claude(d), ""
        if low.endswith((".json", ".jsonl")):
            raise ChatError(f"'{name}'은 지원하는 대화 기록 형식이 아닙니다(ChatGPT·Claude 내보내기, Claude Code·Codex JSONL).")
    if low.endswith((".md", ".markdown", ".txt")) or not low.endswith((".json", ".jsonl", ".zip")):
        return "Markdown/TXT" if low.endswith((".md", ".markdown")) else "텍스트", [], text
    raise ChatError(f"'{name}'의 형식을 알 수 없습니다.")


def valid_share_link(url: str) -> str | None:
    """Korean reason when the link is not a supported public share link, else None."""
    p = urlparse(url.strip())
    if p.scheme != "https" or (p.hostname or "") not in SHARE_HOSTS or "/share" not in p.path:
        return "대화 공유 링크는 https://chatgpt.com/share/... 또는 https://claude.ai/share/... 형식이어야 합니다."
    return None


def _walk_messages(d, out: list, depth: int = 0):
    """Conversation messages inside JSON embedded in a share page (export-like shapes only)."""
    if depth > 40 or len(out) > 5000:
        return
    if isinstance(d, list):
        for x in d:
            _walk_messages(x, out, depth + 1)
        return
    if not isinstance(d, dict):
        return
    if isinstance(d.get("mapping"), dict):
        out.extend(_chatgpt([d]))
        return
    if isinstance(d.get("chat_messages"), list):
        out.extend(_claude([d]))
        return
    role = _role((d.get("author") or {}).get("role") if isinstance(d.get("author"), dict) else
                 (d.get("role") or d.get("sender") or ""))
    text = d.get("text") if isinstance(d.get("text"), str) else _text_of(d.get("content"))
    if role and isinstance(text, str) and text.strip():
        out.append(("", role, text))
        return
    for v in d.values():
        if isinstance(v, (dict, list)):
            _walk_messages(v, out, depth + 1)


def share_messages(html: str) -> list[tuple[str, str, str]]:
    """Messages a share page really contains: rendered message elements or embedded conversation JSON.
    An application shell (navigation, sign-in or error text without messages) yields nothing."""
    out: list[tuple[str, str, str]] = []
    marks = list(re.finditer(r"data-message-author-role\s*=\s*[\"'](\w+)[\"']", html))
    for i, m in enumerate(marks):
        chunk = html[m.end(): marks[i + 1].start() if i + 1 < len(marks) else len(html)]
        chunk = re.sub(r"<[^>]*$", "", chunk[chunk.find(">") + 1:])
        chunk = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", chunk)
        text = re.sub(r"\s+", " ", unescape(re.sub(r"(?s)<[^>]+>", " ", chunk))).strip()
        role = _role(m.group(1))
        if role and text:
            out.append(("", role, text[:20000]))
    if out:
        return out
    for sm in re.finditer(r"(?is)<script\b([^>]*)>(.*?)</script>", html):
        attrs, body = sm.group(1), sm.group(2).strip()
        if not body or not ("json" in attrs.lower() or "__NEXT_DATA__" in attrs):
            continue
        try:
            data = json.loads(body)
        except ValueError:
            continue
        _walk_messages(data, out)
    return out


def fetch_share(url: str, timeout: int = 20) -> tuple[list, str]:
    """(messages, error). Only pages that really contain conversation messages are used."""
    host = urlparse(url).hostname or ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (campdocs)", "Accept-Language": "ko,en"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            html = r.read(3_000_000).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "code", None)
        return [], (f"{SHARE_HOSTS.get(host, '')} 공유 링크를 읽을 수 없습니다"
                    f"({'HTTP ' + str(code) if code else '접속 실패'} — 로그인·봇 차단 또는 스크립트로만 보이는 페이지). " + HOW_TO_EXPORT)
    msgs = share_messages(html)
    if not msgs:
        return [], (f"{SHARE_HOSTS.get(host, '')} 공유 링크에서 대화 본문을 읽지 못했습니다(페이지에 대화 메시지가 없음 — "
                    "삭제·비공개 링크이거나 스크립트로만 그려지는 페이지). " + HOW_TO_EXPORT)
    return msgs, ""


def build_transcript(sources: list[dict], max_chars: int) -> dict:
    """sources: [{name, format, messages|text}] -> redacted, capped transcript and per-source stats."""
    parts, stats = [], []
    for s in sources:
        if s.get("messages"):
            lines = []
            last_title = None
            for title, role, text in s["messages"]:
                if title and title != last_title:
                    lines.append(f"## 대화: {title}")
                    last_title = title
                lines.append(f"[{role}] {text.strip()}")
            body = "\n".join(lines)
        else:
            body = s.get("text") or ""
        body = redact_text(body)
        stats.append({"name": redact_text(s["name"])[:80], "format": s["format"], "messages": len(s.get("messages") or []),
                      "chars": len(body)})
        parts.append(f"### 출처: {redact_text(s['name'])[:80]} ({s['format']})\n{body}")
    full = "\n\n".join(parts)
    truncated = len(full) > max_chars
    return {"text": full[:max_chars], "sources": stats, "truncated": truncated, "total_chars": len(full),
            "used_chars": min(len(full), max_chars)}
