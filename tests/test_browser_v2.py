"""Browser walk-through of the selection form (roles, presets, bulk buttons, empty refusal) and the explore screen."""
import sys, time, io, zipfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
from helpers import AppUnderTest
from campdocs import catalog
from playwright.sync_api import sync_playwright
import unittest


class BrowserSelection(unittest.TestCase):
  def test_selection_screen_and_explore(self):
   app = AppUnderTest()
   url = app.repo("v2-shop", name="shop")
   def expect(c, m):
       self.assertTrue(c, m)
   try:
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1280, "height": 900})
        pg.goto(app.url + "/login"); pg.fill("[name=code]", app.s.access_code); pg.click("button")
        pg.goto(app.url + "/")
        checked = lambda: sorted(pg.eval_on_selector_all("input[name=d]:checked", "els=>els.map(e=>e.value)"))
        expect(checked() == sorted(catalog.V1_DEFAULT), "default = V1 seven")
        pg.fill("#url", url + "/tree/main")
        pg.click("#start button")
        pg.wait_for_selector("#roles")
        for k, t, preset in catalog.ROLES:
            pg.get_by_role("button", name=t, exact=True).click()
            expect(checked() == sorted(preset), f"role {k} preset")
            expect(pg.locator("#jobform input[name=role]").input_value() == k, f"role key {k}")
            pg.click("#roleReturn")
        pg.get_by_role("button", name="개발자", exact=True).click()
        pg.get_by_role("checkbox", name="프로젝트 요약").check(); pg.get_by_role("checkbox", name="API 명세서").uncheck()
        pg.get_by_role("button", name="역할 추천 구성으로 되돌리기").click()
        expect(checked() == sorted(catalog.ROLE_PRESET["developer"]), "reset to role preset")
        pg.get_by_role("button", name="전체 선택").click(); expect(len(checked()) == 23, "select all")
        pg.get_by_role("button", name="전체 해제").click(); expect(checked() == [], "clear all")
        pg.get_by_role("button", name="데이터·API 모두 선택/해제").click(); expect(checked() == ["api", "db", "erd"], "category select")
        pg.get_by_role("button", name="전체 해제").click()
        expect(pg.locator("#jobform [name=repo_url]").input_value() == url, "canonical GitHub URL")
        pg.get_by_role("button", name="문서 생성 시작").click()
        expect("하나 이상" in pg.locator("#selerr").inner_text(), "empty selection refused in browser")
        pg.get_by_role("checkbox", name="간소화 ERD").check(); pg.get_by_role("checkbox", name="API 명세서").check()
        pg.click("#extra")
        pg.locator("#options summary").first.click()
        pg.fill("[name=schedule]", "첫 주 데이터 설계")
        pg.fill("[name=demo_url]", "not-a-url")
        pg.get_by_role("button", name="문서 생성 시작").click()
        pg.wait_for_selector("#chooser .err")
        expect(checked() == ["api", "erd"], "retain rejected selections")
        expect(pg.input_value("[name=schedule]") == "첫 주 데이터 설계", "retain project details")
        pg.fill("[name=demo_url]", "")
        pg.get_by_role("button", name="문서 생성 시작").click()
        pg.wait_for_url("**/jobs/*")
        for _ in range(60):
            if pg.get_by_role("link", name="ZIP 내려받기").count(): break
            time.sleep(1); pg.reload()
        body = pg.locator("body").inner_text()
        expect("만든 결과물: 간소화 ERD, API 명세서" in body, "two chosen deliverables made")
        expect("(생략)" in body, "skipped stage shown")
        expect("첫 주 데이터 설계" in body, "schedule was submitted")
        download_url = pg.get_by_role("link", name="ZIP 내려받기").get_attribute("href")
        archive = pg.request.get(app.url + download_url)
        with zipfile.ZipFile(io.BytesIO(archive.body())) as bundle:
            expect(any(name.endswith(".pdf") for name in bundle.namelist()), "bundle includes PDF")
            expect(any(name.endswith(".md") for name in bundle.namelist()), "bundle includes Markdown")
        before = pg.locator("#explore").inner_text()
        pg.check("input[name=level][value=detail]"); after = pg.locator("#explore").inner_text()
        expect(len(after) > len(before), "detail level shows more")
        pg.select_option("#purpose", "nondev"); first = pg.locator("#sections > section").nth(1).get_attribute("data-keys")
        pg.select_option("#purpose", "developer"); first2 = pg.locator("#sections > section").nth(1).get_attribute("data-keys")
        expect(first != first2, f"purpose reorders ({first} / {first2})")
        expect(pg.locator("#addmore").count() == 1, "add-request card shown")
        link = pg.locator("#explore a[href^='#A-']").first
        if link.count():
            link.click(); expect(pg.url.split("#")[-1].startswith("A-"), "item link navigates")
        b.close()
   finally:
    app.close()


if __name__ == "__main__":
    unittest.main()
