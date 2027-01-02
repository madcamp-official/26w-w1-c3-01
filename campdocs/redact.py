"""Removes secrets and personal data before anything is stored, sent to the AI or printed.

Deterministic patterns only (this is a safety filter, not a judgment): credentials, tokens, cookies,
key-like query values, e-mail addresses and phone numbers. Network records keep shapes, never values."""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse

MASK = "[제거됨]"

SECRET_PARAM = re.compile(r"(key|token|secret|password|passwd|pwd|auth|session|sig|signature|credential|code|jwt|"
                          r"access|refresh|bearer|cookie|otp|pin)", re.I)
_PATTERNS = [
    # e-mail (plain and percent-encoded '@' as found in URLs/logs)
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[이메일 제거됨]"),
    (re.compile(r"[A-Za-z0-9._%+-]+%(?:25)*40[A-Za-z0-9.%-]+\.[A-Za-z]{2,}"), "[이메일 제거됨]"),
    # JWT
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"), MASK),
    # Authorization / Bearer / Basic values
    (re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + MASK),
    # well-known key formats
    (re.compile(r"\b(sk|pk|rk)[-_](?:live|test|proj|ant)?[-_]?[A-Za-z0-9_-]{16,}"), MASK),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), MASK),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), MASK),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"), MASK),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), MASK),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), MASK),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), MASK),
    (re.compile(r"\bya29\.[A-Za-z0-9_-]{20,}"), MASK),
    # key = value / "key": "value" assignments with secret-like names
    (re.compile(r"(?i)((?:api[_-]?key|apikey|secret|token|password|passwd|pwd|client[_-]?secret|private[_-]?key|"
                r"access[_-]?key|auth[_-]?key|service[_-]?role|anon[_-]?key|cookie|session[_-]?id)\w*"
                r"[\"']?\s*[:=]\s*[\"']?)([^\s\"',;&}]{4,})"), r"\1" + MASK),
    # cookie headers
    (re.compile(r"(?i)((?:set-)?cookie\s*:\s*)[^\n]+"), r"\1" + MASK),
    # key-like query values in URLs
    (re.compile(r"(?i)([?&](?:[\w-]*(?:key|token|secret|password|auth|sig|signature|session|jwt|access)[\w-]*)=)"
                r"[^&#\s\"']+"), r"\1" + MASK),
    # phone numbers (Korean mobile/landline and international)
    (re.compile(r"(?<![\w.])(?:\+82[-. ]?1[016789]|01[016789])[-. ]?\d{3,4}[-. ]?\d{4}(?![\w.])"), "[전화번호 제거됨]"),
    (re.compile(r"(?<![\w.])0\d{1,2}[-. ]\d{3,4}[-. ]\d{4}(?![\w.])"), "[전화번호 제거됨]"),
    (re.compile(r"(?<![\w.])\+\d{1,3}[-. ]?\(?\d{1,4}\)?[-. ]?\d{3,4}[-. ]?\d{3,4}(?![\w.])"), "[전화번호 제거됨]"),
    # long opaque secrets (hex / base64 >= 32 chars)
    (re.compile(r"\b[A-Fa-f0-9]{40,}\b"), MASK),
    (re.compile(r"(?<![\w/.-])(?=[A-Za-z0-9+_-]*\d)(?=[A-Za-z0-9+_-]*[A-Z])[A-Za-z0-9+_-]{40,}={0,2}(?![\w/.-])"), MASK),
]


def redact_text(text: str | None) -> str:
    if not text:
        return text or ""
    out = str(text)
    for pat, rep in _PATTERNS:
        out = pat.sub(rep, out)
    return out


KEEP_KEYS = {"commit", "sha", "hash", "id", "file", "source", "html_url", "path", "rel"}


def redact_obj(obj, _key=None):
    """Recursively redact every string of a JSON-like value (IDs, commit hashes and file paths are kept)."""
    if isinstance(obj, str):
        return obj if _key in KEEP_KEYS else redact_text(obj)
    if isinstance(obj, list):
        return [redact_obj(x, _key) for x in obj]
    if isinstance(obj, dict):
        return {k: redact_obj(v, k) for k, v in obj.items()}
    return obj


def _redact_segment(seg: str) -> str:
    """Redact one path segment after percent-decoding it (possibly multiply encoded)."""
    decoded = seg
    for _ in range(3):
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    cleaned = redact_text(decoded)
    if cleaned != decoded:
        return cleaned
    return redact_text(seg)


def redact_url(url: str) -> str:
    """Keep scheme, host and path; query keys stay, every query value and the fragment's values go."""
    try:
        p = urlparse(url)
    except ValueError:
        return redact_text(url)
    q = [(k, "…") for k, _v in parse_qsl(p.query, keep_blank_values=True)]
    path = "/".join(_redact_segment(s) for s in p.path.split("/"))
    netloc = p.hostname or ""
    if p.port:
        netloc += f":{p.port}"
    frag = p.fragment
    if frag and ("=" in frag or len(frag) > 40):
        frag = frag.split("?")[0] if frag.startswith("/") else ""
    return urlunparse((p.scheme, netloc, path, "", urlencode(q, safe="…"), redact_text(frag)))


def json_shape(value, depth=0):
    """Type shape of a JSON value: keys and types only (no values)."""
    if depth > 4:
        return "…"
    if isinstance(value, dict):
        return {str(k)[:40]: json_shape(v, depth + 1) for k, v in list(value.items())[:25]}
    if isinstance(value, list):
        return [json_shape(value[0], depth + 1)] if value else []
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if value is None:
        return "null"
    return "string"


def body_shape(raw: bytes | str | None, content_type: str = "") -> str:
    """Human-readable shape of a request/response body without any of its values."""
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return f"{content_type or '바이너리'} ({len(raw)}바이트)"
    s = raw.strip()
    if not s:
        return ""
    if s[:1] in "{[":
        try:
            return json.dumps(json_shape(json.loads(s)), ensure_ascii=False)[:600]
        except ValueError:
            pass
    if "application/x-www-form-urlencoded" in content_type or re.fullmatch(r"[\w.%-]+=[^&]*(&[\w.%-]+=[^&]*)*", s):
        keys = [k for k, _ in parse_qsl(s, keep_blank_values=True)]
        if keys:
            return "form: " + ", ".join(keys[:20])
    kind = (content_type or "text").split(";")[0]
    return f"{kind} ({len(s)}자)"
