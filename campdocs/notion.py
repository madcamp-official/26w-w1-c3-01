"""Read the body text of a public Notion page with the headless browser (Notion renders client-side)."""
from __future__ import annotations

from urllib.parse import urlparse


class NotionError(Exception):
    pass


PRIVATE_MSG = ("노션 페이지를 읽을 수 없습니다. 비공개 페이지이거나 '웹에 게시'가 꺼져 있는 것 같습니다. "
               "노션에서 공유 → 웹에 게시를 켜거나, 회고 내용을 '회고 자유 텍스트' 칸에 붙여 넣어 주세요.")


def valid_notion_url(url: str) -> bool:
    p = urlparse(url.strip())
    host = (p.hostname or "").lower()
    return p.scheme in ("http", "https") and (host in ("notion.so", "www.notion.so") or host.endswith(".notion.site"))


def fetch_notion_text(url: str, timeout_s: int = 45) -> str:
    if not valid_notion_url(url):
        raise NotionError("노션 링크 형식이 아닙니다(notion.so 또는 notion.site 주소).")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(locale="ko-KR")
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=timeout_s * 1000)
            except Exception as e:  # noqa: BLE001
                raise NotionError("노션 페이지에 연결하지 못했습니다. 주소를 확인해 주세요.") from e
            try:
                page.wait_for_selector(".notion-page-content, .notion-page-block, [data-block-id]",
                                       timeout=timeout_s * 1000 * 2 // 3)
            except Exception as e:  # noqa: BLE001
                raise NotionError(PRIVATE_MSG) from e
            # The page title (and a login prompt) also render for private pages: only a published page body counts.
            body_js = """() => { const b = document.querySelector('.notion-page-content');
                                 return b ? b.innerText.trim() : ''; }"""
            body = ""
            for _ in range(8):
                page.wait_for_timeout(1000)
                body = page.evaluate(body_js) or ""
                if body:
                    break
            if len(body.strip()) < 5:
                raise NotionError(PRIVATE_MSG)
            text = page.evaluate("""() => {
                const parts = [];
                const title = document.querySelector('.notion-page-block h1, h1.notion-title, .notion-frame h1');
                if (title) parts.push(title.innerText);
                const body = document.querySelector('.notion-page-content');
                if (body) parts.push(body.innerText);
                return parts.join('\\n\\n');
            }""")
        finally:
            browser.close()
    text = "\n".join(line.rstrip() for line in (text or "").splitlines())
    if len(text.strip()) < 5:
        raise NotionError(PRIVATE_MSG)
    return text.strip()[:20000]
