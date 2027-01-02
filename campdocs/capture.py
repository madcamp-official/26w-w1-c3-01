"""Headless Chromium on the host: follow links / clickable elements and screenshot distinct pages."""
from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse

from .redact import body_shape, redact_text, redact_url

WEB_VIEWPORT = {"width": 1280, "height": 800}
MOBILE_VIEWPORT = {"width": 390, "height": 844}

_CLICKABLE_JS = r"""
() => {
  const sel = 'a[href], button, [role=button], [role=link], [role=tab], [role=menuitem], flt-semantics[role=button], flt-semantics[role=link], flt-semantics[role=tab]';
  const out = [];
  const seen = new Set();
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    if (r.bottom < 0 || r.top > window.innerHeight * 2.5) continue;
    const label = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '').trim().slice(0, 40);
    const href = el.tagName === 'A' ? el.href : '';
    const key = label + '|' + href + '|' + Math.round(r.x) + ',' + Math.round(r.y);
    if (seen.has(key)) continue;
    seen.add(key);
    const t = (el.getAttribute('type') || '').toLowerCase();
    if (t === 'submit' || /logout|로그아웃|delete|삭제|탈퇴/i.test(label)) continue;
    out.push({x: r.x + r.width / 2, y: r.y + r.height / 2, label, href});
  }
  return out.slice(0, 30);
}
"""


def _private_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return True
    if not infos:
        return True
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return True
    return False


def check_public_url(url: str, *, resolve: bool = True) -> str | None:
    """Reason (Korean) why a deploy URL may not be opened, or None."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return "배포 주소는 http:// 또는 https:// 로 시작해야 합니다."
    if resolve and _private_host(p.hostname):
        return "배포 주소가 내부 네트워크 주소이거나 찾을 수 없는 주소입니다."
    return None


def _norm(url: str, hash_routing: bool) -> str:
    if hash_routing:
        u = url
        if "#" in u and not urlparse(u).fragment.startswith("/"):
            u = urldefrag(u)[0]
    else:
        u = urldefrag(url)[0]
    p = urlparse(u)
    path = p.path.rstrip("/") or "/"
    return p._replace(path=path, query="").geturl()


class Capturer:
    def __init__(self, out_dir: Path, prefix: str, base_url: str, mobile: bool, max_pages: int,
                 time_budget: float, allow_hosts: set[str] | None = None):
        self.out_dir, self.prefix, self.base_url = out_dir, prefix, base_url
        self.mobile, self.max_pages, self.deadline = mobile, max_pages, time.monotonic() + time_budget
        self.origin = "{0.scheme}://{0.netloc}".format(urlparse(base_url))
        self.allow_hosts = allow_hosts or set()
        self.ctx = None
        self.pages: list[dict] = []
        self._hashes: set[str] = set()
        self._keys: set[str] = set()
        self.errors: list[str] = []
        self.network: list[dict] = []     # observed API requests (values removed)
        self._pending = {}
        self._finished = set()
        self._blocked_hosts = set()
        self.progress = lambda phase: None
        self.current_path = "/"

    # -- network recording: XHR/fetch only; URL query values, headers and bodies never kept, only their shape
    def _on_response(self, resp):
        try:
            if resp.request.resource_type in ("xhr", "fetch", "eventsource", "websocket"):
                if len(self._pending) < 80:
                    self._pending[resp.request] = (resp, self.current_path)
        except Exception:  # noqa: BLE001
            pass

    def _on_finished(self, req):
        if req in self._pending:
            self._finished.add(req)

    def _drain(self):
        pending, self._pending = self._pending, {}
        finished, self._finished = self._finished, set()
        for req, (resp, page_path) in pending.items():
            try:
                headers = {k.lower(): v for k, v in (req.headers or {}).items()}
                ctype = (resp.headers or {}).get("content-type", "")
                body = ""
                # A response event only promises headers. Never wait for EOF in body().
                size = (resp.headers or {}).get("content-length", "")
                if (req in finished and req.resource_type in ("xhr", "fetch")
                        and size.isdecimal() and len(size) <= 6 and 0 < int(size) <= 200_000
                        and "stream" not in ctype.lower() and "ndjson" not in ctype.lower()
                        and any(t in ctype.lower() for t in ("json", "text", "xml", "graphql"))):
                    try:
                        raw = resp.body()
                        body = body_shape(raw[:200_000], ctype)
                    except Exception:  # noqa: BLE001
                        body = ""
                post = req.post_data if req.method not in ("GET", "HEAD") else None
                rec = {"method": req.method, "url": redact_url(req.url), "status": resp.status,
                       "content_type": ctype.split(";")[0], "resource": req.resource_type,
                       "request_shape": body_shape(post, headers.get("content-type", "")) if post else "",
                       "response_shape": body, "auth_header": "authorization" in headers,
                       "cookie": "cookie" in headers, "page": page_path,
                       "same_origin": req.url.startswith(self.origin)}
                key = (rec["method"], rec["url"].split("?")[0], rec["page"])
                if not any((r["method"], r["url"].split("?")[0], r["page"]) == key for r in self.network):
                    self.network.append(rec)
            except Exception:  # noqa: BLE001
                continue

    def _ms(self, cap_ms: int) -> int:
        """A wait that never runs past the capture budget (which is the job's capture share)."""
        return int(max(1, min(cap_ms, (self.deadline - time.monotonic()) * 1000)))

    # network guard: the page is untrusted; it may only reach its own origin and public hosts
    def _route(self, route):
        url = route.request.url
        p = urlparse(url)
        if p.scheme in ("data", "blob", "about"):
            return route.continue_()
        origin = f"{p.scheme}://{p.netloc}"
        if origin == self.origin:
            return route.continue_()
        if p.scheme not in ("http", "https", "ws", "wss"):
            return route.abort()
        host = p.hostname or ""
        if host in self.allow_hosts:
            return route.continue_()
        if host in self._blocked_hosts or time.monotonic() >= self.deadline:
            return route.abort()
        # Synchronous DNS here stalls Playwright's event loop for every tile on a map.
        # Cache only denials. A previous public answer must never bypass a fresh check.
        public = threading.Event()

        def resolve():
            if not _private_host(host):
                public.set()

        lookup = threading.Thread(target=resolve, daemon=True)
        lookup.start()
        lookup.join(self._ms(1000) / 1000)
        if lookup.is_alive() or not public.is_set():
            self._blocked_hosts.add(host)
            self.progress("외부 호스트 차단 (DNS 지연 또는 비공개 주소)")
            return route.abort()
        return route.continue_()

    def _settle(self, page):
        self.progress("페이지 로딩")
        try:
            # Leave at least half the remaining time for the shot on streaming pages.
            page.wait_for_load_state("networkidle", timeout=max(1, self._ms(16000) // 2))
        except Exception:
            pass
        page.wait_for_timeout(min(700, self._ms(700)))
        self.progress("응답 처리")
        self._drain()
        self.progress("화면 요소 확인")
        # Flutter web: turn on the semantics tree so its widgets become clickable DOM nodes
        try:
            page.evaluate("""() => { const p = document.querySelector('flt-semantics-placeholder');
                              if (p) { p.click(); return true; } return false; }""")
        except Exception:
            pass

    def _signature(self, page) -> tuple[str, str]:
        try:
            text = page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 5000)")
        except Exception:
            text = ""
        try:
            title = page.title()
        except Exception:
            title = ""
        return title, text

    def _blank(self, page) -> bool:
        """Nothing rendered: no visible text and no visual element (canvas covers Flutter)."""
        try:
            return page.evaluate("""() => {
              if ((document.body && document.body.innerText || '').trim().length > 0) return false;
              for (const el of document.querySelectorAll('img,canvas,svg,video,flt-glass-pane,flutter-view,iframe,input,button')) {
                const r = el.getBoundingClientRect(); if (r.width > 20 && r.height > 20) return false; }
              return true; }""")
        except Exception:
            return False

    def _shot(self, page, parent: str | None, how: str) -> dict | None:
        if self._blank(page):
            page.wait_for_timeout(self._ms(2500))
            if self._blank(page):
                self.errors.append("화면이 비어 있습니다.")
                return None
        title, text = self._signature(page)
        self.progress("스크린샷 촬영")
        try:
            png = page.screenshot(full_page=not self.mobile, timeout=self._ms(15000))
        except Exception as e:  # noqa: BLE001
            self.errors.append(f"스크린샷 촬영 실패 ({type(e).__name__})")
            return None
        h = hashlib.sha1(png).hexdigest()
        tkey = hashlib.sha1((page.url.split('?')[0] + "|" + text).encode()).hexdigest()
        text_key = hashlib.sha1(text.encode()).hexdigest() if len(text) > 40 else None
        if h in self._hashes or tkey in self._keys or (text_key and text_key in self._keys):
            return None
        self._hashes.add(h)
        self._keys.add(tkey)
        if text_key:
            self._keys.add(text_key)
        n = len(self.pages) + 1
        name = f"{self.prefix}_{n:02d}.png"
        (self.out_dir / name).write_bytes(png)
        path = urlparse(page.url).path or "/"
        frag = urlparse(page.url).fragment
        if frag.startswith("/"):
            path = "#" + frag.split("?")[0]
        info = {"id": f"p{n}", "file": name, "url": redact_url(page.url), "path": redact_text(path),
                "title": redact_text(title.strip()[:80]), "text": redact_text(" ".join(text.split())[:600]),
                "parent": parent, "via": how, "viewport": "mobile" if self.mobile else "web"}
        self.current_path = info["path"]
        self.pages.append(info)
        self.progress("저장")
        return info

    def _goto(self, page, url) -> bool:
        if time.monotonic() >= self.deadline:
            self.errors.append("캡처 시간 초과")
            return False
        try:
            self.current_path = urlparse(url).path or "/"
        except ValueError:
            pass
        for attempt in range(2):
            try:
                self.progress("페이지 이동" if not attempt else "페이지 연결 재시도")
                page.goto(url, wait_until="domcontentloaded", timeout=self._ms(25000))
                break
            except Exception as e:  # noqa: BLE001
                # The local bridge can reset an initial GET just after startup.
                # Never copy Playwright's full URL or query values into the log.
                match = re.search(r"net::ERR_[A-Z_]+", str(e))
                code = match.group() if match else type(e).__name__
                if (not attempt and self.prefix == "screen" and url == self.base_url
                        and code in ("net::ERR_EMPTY_RESPONSE", "net::ERR_CONNECTION_RESET")
                        and self.deadline - time.monotonic() > 0.5):
                    time.sleep(0.2)
                    continue
                self.errors.append(f"페이지 이동 실패 ({code})")
                return False
        self._settle(page)
        return True

    def _crawl(self, page):
        if not self._goto(page, self.base_url):
            return
        hash_routing = "#/" in page.url
        first = self._shot(page, None, "start")
        start_url = page.url
        queue: list[tuple[str, str | None]] = []
        visited = {_norm(start_url, hash_routing)}
        parent_of_start = first["id"] if first else None

        def collect_links(parent_id):
            self.progress("링크 확인")
            try:
                hrefs = page.evaluate("() => Array.from(document.querySelectorAll('a[href]')).map(a => a.href)")
            except Exception:
                hrefs = []
            for href in hrefs:
                if not href.startswith(self.origin):
                    continue
                if any(href.lower().split("?")[0].endswith(ext) for ext in (".pdf", ".zip", ".png", ".jpg", ".svg", ".json", ".xml")):
                    continue
                key = _norm(href, hash_routing or "#/" in href)
                if key not in visited:
                    visited.add(key)
                    queue.append((href, parent_id))

        collect_links(parent_of_start)
        while queue and len(self.pages) < self.max_pages and time.monotonic() < self.deadline:
            href, parent = queue.pop(0)
            if not self._goto(page, href):
                continue
            info = self._shot(page, parent, "link")
            collect_links(info["id"] if info else parent)
        # pages without plain links (buttons, SPA state, Flutter canvas): click around from the start page
        if len(self.pages) < self.max_pages and time.monotonic() < self.deadline and self.ctx is not None:
            pg = self.ctx.new_page()
            try:
                _click_explore_impl(self, pg, start_url, parent_of_start)
            except Exception as e:  # noqa: BLE001
                self.errors.append(f"클릭 탐색 실패 ({type(e).__name__})")
            finally:
                self.progress("브라우저 정리")
                pg.close()


def _click_explore_impl(cap: Capturer, page, start_url: str, parent_id: str | None):
    """Click each visible clickable element of the start page once; keep screens that are new."""
    if not cap._goto(page, start_url):
        return
    targets = page.evaluate(_CLICKABLE_JS)
    for i in range(len(targets)):
        if len(cap.pages) >= cap.max_pages or time.monotonic() > cap.deadline:
            return
        if i > 0 and not cap._goto(page, start_url):
            return
        current = page.evaluate(_CLICKABLE_JS)
        if i >= len(current):
            continue
        t = current[i]
        if t["href"] and not t["href"].startswith(cap.origin):
            continue
        cap.progress("클릭 탐색")
        try:
            page.mouse.click(t["x"], t["y"])
        except Exception:
            continue
        cap._settle(page)
        cap._shot(page, parent_id, "click:" + (t["label"] or "?"))


def capture_site(out_dir: Path, prefix: str, base_url: str, mobile: bool, max_pages: int, time_budget: float,
                 allow_hosts: set[str] | None = None, network: list | None = None,
                 progress=None) -> tuple[list[dict], list[str]]:
    """Screenshots of distinct pages. `network` (a list) receives the observed API requests."""
    from playwright.sync_api import sync_playwright
    cap = Capturer(out_dir, prefix, base_url, mobile, max_pages, time_budget, allow_hosts=allow_hosts)
    if progress:
        cap.progress = lambda phase: progress(phase, cap.pages, cap.network)
    out_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(chromium_sandbox=True)
        except Exception:
            browser = p.chromium.launch()
        vp = MOBILE_VIEWPORT if mobile else WEB_VIEWPORT
        ctx = browser.new_context(viewport=vp, device_scale_factor=2 if mobile else 1, is_mobile=mobile,
                                  has_touch=mobile, locale="ko-KR", accept_downloads=False,
                                  service_workers="block")
        ctx.route("**/*", cap._route)
        ctx.on("response", cap._on_response)
        ctx.on("requestfinished", cap._on_finished)
        cap.ctx = ctx
        page = ctx.new_page()
        page.set_default_timeout(15000)
        try:
            cap._crawl(page)
        except Exception as e:  # noqa: BLE001
            cap.errors.append(f"화면 탐색 실패 ({type(e).__name__})")
        finally:
            try:
                cap._drain()
            except Exception:  # noqa: BLE001
                pass
            cap.progress("브라우저 정리")
            ctx.close()
            browser.close()
    if network is not None:
        network.extend(cap.network)
    return cap.pages, cap.errors
