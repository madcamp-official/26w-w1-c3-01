"""HTML for the input form (role + deliverable selection) and the result explore screen (levels, purposes,
linked items, evidence with GitHub code links, add-request, screen material edits). No AI here."""
from __future__ import annotations

import json
from html import escape
from pathlib import Path
from string import Template

from . import catalog
from .model import EDITED_KO, EVIDENCE, github_url

UI = Path(__file__).with_name("ui")


def form_body(s, values: dict, err_html: str, qinfo: str, again: str, notice: str = "") -> str:
    """Render one authenticated wizard. Only the final step posts to /jobs."""
    v = values
    sel = v.get("_selection", catalog.V1_DEFAULT)
    role = v.get("role", "")
    categories = []
    for key, title in catalog.CATEGORIES:
        items = "".join(
            f"<div class='option'><label><input type='checkbox' name='d' value='{k}'"
            f"{' checked' if k in sel else ''}><span>{escape(t)}</span><small>{escape(desc)}</small></label></div>"
            for k, t, category, desc in catalog.DELIVERABLES if category == key)
        categories.append(
            f"<fieldset class='cat'><legend>{escape(title)} <output></output></legend>"
            f"<button type='button' class='toggle' aria-label='{escape(title)} 모두 선택/해제'>그룹 선택</button>"
            f"{items}</fieldset>")
    config = {
        "roles": catalog.ROLE_TITLE,
        "presets": catalog.ROLE_PRESET,
        "default": catalog.V1_DEFAULT,
        "rejected": bool(values),
        "limits": {
            "images": [s.upload_max_files, s.upload_max_mb],
            "videos": [s.video_max_files, s.video_max_mb],
            "chat_files": [s.chat_max_files, s.chat_max_mb],
        },
    }
    members = v.get("_members") or []
    rows = ""
    for i in range(max(3, len(members))):
        m = members[i] if i < len(members) else {}
        rows += (f"<tr><td><input type='text' name='member_name' aria-label='팀원 이름' value='{escape(m.get('name', ''))}'></td>"
                 f"<td><input type='text' name='member_role' aria-label='팀원 역할' value='{escape(m.get('role', ''))}'></td>"
                 f"<td><input type='text' name='member_comment' aria-label='팀원 소감' value='{escape(m.get('comment', ''))}'></td></tr>")
    chk = " checked" if v.get("auto_link", "1") else ""
    consent = " checked" if v.get("chat_consent") else ""
    options = f"""<details><summary>프로젝트 정보와 팀원</summary>
<label>배포 주소 <span class='hint'>직접 실행에 실패하거나 네이티브 앱이면 이 주소를 캡처합니다</span></label>
<input type='text' name='deploy_url' placeholder='https://...' value='{escape(v.get("deploy_url", ""))}'>
<label>시연 영상 주소 <span class='hint'>문서에 링크로 싣습니다. 파일로 직접 받을 수 있는 영상 주소(.mp4 등)만 화면 분석에 씁니다</span></label>
<input type='text' name='demo_url' placeholder='https://.../demo.mp4' value='{escape(v.get("demo_url", ""))}'>
<label>팀원별 이름·역할·소감 <span class='hint'>소감은 그 팀원이 적은 경우에만 그 이름으로 회고에 실립니다</span></label>
<table class='members'><thead><tr><th>이름</th><th>역할</th><th>소감</th></tr></thead><tbody id='members'>{rows}</tbody></table>
<p><button type='button' class='small' id='addMember'>팀원 줄 추가</button></p>
<label>개발 일정</label>
<textarea name='schedule' placeholder='예: 1주차 기획, 2주차 구현…'>{escape(v.get("schedule", ""))}</textarea>
<label>기획 메모 <span class='hint'>원래 기획한 요구사항과 우선순위를 한 줄에 하나씩 적어 주세요</span></label>
<textarea name='plan_memo' placeholder='예: 로그인 (우선순위: 높음)'>{escape(v.get("plan_memo", ""))}</textarea>
<label>노션 회고 공개 링크 <span class='hint'>노션에서 '웹에 게시'를 켠 링크</span></label>
<input type='text' name='notion_url' placeholder='https://xxx.notion.site/...' value='{escape(v.get("notion_url", ""))}'>
<label>회고 자유 텍스트 <span class='hint'>잘된 점·아쉬운 점·배운 점·시도할 점을 적어 주세요</span></label>
<textarea name='retro_text'>{escape(v.get("retro_text", ""))}</textarea>

</details><details><summary>스크린샷과 화면 녹화</summary>
<div class='warn'>올린 스크린샷·녹화 속 개인정보(이름, 이메일, 전화번호 등)는 지울 수 없습니다. 화면 자료를 코드의 화면과 자동으로
연결할 때 이미지가 AI(운영자의 Claude)에 보내질 수 있습니다. 원하지 않으면 아래 자동 연결을 끄세요(끄면 이미지를 AI에 보내지 않습니다).
화면 관련 결과물을 고른 경우에만 분석합니다.</div>
<label><input type='checkbox' name='auto_link' value='1'{chk}> 화면 자료를 코드의 화면에 자동 연결(이미지를 AI에 보냄)</label>
<label>스크린샷 이미지 <span class='hint'>PNG/JPG/GIF/WebP, 최대 {s.upload_max_files}장·장당 {s.upload_max_mb}MB</span></label>
<input type='file' name='images' accept='image/png,image/jpeg,image/gif,image/webp' multiple>
<label>화면 녹화 파일 <span class='hint'>MP4/MOV/WebM, 최대 {s.video_max_files}개·각 {s.video_max_mb}MB. 격리 환경에서 대표 화면을 뽑습니다</span></label>
<input type='file' name='videos' accept='video/mp4,video/quicktime,video/webm,video/x-matroska' multiple>

</details><details><summary>AI 대화 기록</summary>
<p class='hint'>ChatGPT·Claude 공식 내보내기(conversations.json 또는 내보내기 ZIP), Claude Code·Codex 대화 파일(.jsonl), Markdown·TXT를 올리거나
붙여 넣을 수 있습니다. 토큰·키·쿠키·이메일·전화번호는 저장하기 전에 지웁니다. 개인 대화를 자동으로 모으지 않습니다.
최대 {s.chat_max_files}개·각 {s.chat_max_mb}MB, 분석에는 앞부분 {s.chat_max_chars:,}자까지만 씁니다.</p>
<label><input type='checkbox' name='chat_consent' value='1'{consent}> 내가 고른 대화 기록을 분석에 쓰는 것에 동의합니다</label>
<input type='file' name='chat_files' accept='.json,.jsonl,.md,.markdown,.txt,.zip' multiple>
<label>대화 붙여 넣기</label><textarea name='chat_text'>{escape(v.get("chat_text", ""))}</textarea>
<label>대화 공유 링크 <span class='hint'>https://chatgpt.com/share/… 또는 https://claude.ai/share/… (읽을 수 있을 때만 씁니다)</span></label>
<input type='text' name='chat_link' value='{escape(v.get("chat_link", ""))}'>
</details>"""
    return Template((UI / "form.html").read_text(encoding="utf-8")).substitute(
        address=escape(v.get("repo_url", "")), role=escape(role), categories="".join(categories),
        options=options, error=err_html, quota=qinfo, again=again, notice=notice, days=f"{s.retention_days:g}",
        catalog=json.dumps(config, ensure_ascii=False).replace("<", r"\u003c"),
        css=(UI / "form.css").read_text(encoding="utf-8"),
        examples=(UI / "examples.js").read_text(encoding="utf-8"),
        script=(UI / "form.js").read_text(encoding="utf-8"),
    )


EXPLORE_CSS = """
.explore .controls{display:flex;gap:18px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
.explore section{border-top:1px solid #e9ecef;padding-top:10px;margin-top:14px}
.explore section.rec h3::after{content:' · 이 목적에 추천';color:#2f9e44;font-size:13px}
.explore .item{border:1px solid #e9ecef;border-radius:8px;padding:8px 10px;margin:6px 0;background:#fff}
.explore .item:target{outline:3px solid #ffd43b}
.ev{display:inline-block;font-size:12px;border-radius:9px;padding:1px 8px;margin:1px;background:#e7f5ff;color:#1864ab}
.ev.run{background:#d3f9d8;color:#2b8a3e}.ev.user{background:#fff3bf;color:#a6730d}.ev.chat{background:#f3d9fa;color:#862e9c}
.ev.estimated{background:#ffe8cc;color:#d9480f}.ev.unknown{background:#e9ecef;color:#495057}.ev.edited{background:#ffc9c9;color:#c92a2a}
.lv-structure,.lv-detail{display:none} .show-structure .lv-structure{display:block} .show-detail .lv-structure,.show-detail .lv-detail{display:block}
tr.lv-detail{display:none} .show-detail tr.lv-detail{display:table-row}
.explore table{border-collapse:collapse;width:100%;font-size:13px}.explore td,.explore th{border:1px solid #e9ecef;padding:3px 6px;text-align:left;vertical-align:top}
.diagram{overflow:auto;border:1px solid #e9ecef;border-radius:6px;background:#fbfbfd;max-height:640px}
.diagram img{max-width:none}
.thumb{max-width:180px;border:1px solid #dee2e6;border-radius:4px}
"""

EXPLORE_JS = """
const PURPOSE = __PURPOSE__;
function setLevel(l){const e=document.getElementById('explore'); e.classList.remove('show-structure','show-detail');
 if(l!=='core') e.classList.add('show-'+l); document.querySelectorAll('input[name=level]').forEach(x=>x.checked=(x.value===l));}
function setPurpose(p){const order=PURPOSE[p]||[]; const box=document.getElementById('sections');
 const secs=Array.from(box.querySelectorAll(':scope > section'));
 const rank=s=>{if(s.dataset.first) return -1; const ks=(s.dataset.keys||'').split(','); let best=999; ks.forEach(k=>{const i=order.indexOf(k); if(i>=0&&i<best) best=i;}); return best;};
 secs.sort((a,b)=>rank(a)-rank(b)||(+a.dataset.pos)-(+b.dataset.pos)); secs.forEach(s=>{box.appendChild(s); s.classList.toggle('rec',rank(s)<999&&rank(s)>=0);});
 document.getElementById('purpose').value=p;}
function redrawErd(){const ts=Array.from(document.querySelectorAll('input[name=erd_t]:checked')).map(x=>x.value);
 const img=document.getElementById('erdimg'); img.src='__ERDURL__?t='+encodeURIComponent(ts.join(','))+'&_='+Date.now();}
document.addEventListener('DOMContentLoaded',()=>{setLevel('core'); setPurpose(document.getElementById('purpose').value);});
"""


class Explore:
    def __init__(self, job: dict, model: dict, s):
        self.job = job
        self.m = model
        self.s = s
        self.sel = model.get("selection") or []
        self.present = set()
        self.jid = job["id"]

    def ev(self, e: dict) -> str:
        if not e:
            return "<span class='ev unknown'>확인 불가</span>"
        k = e.get("kind", "unknown")
        out = f"<span class='ev {k}'>{EVIDENCE.get(k, '확인 불가')}</span>"
        if e.get("edited"):
            out += f"<span class='ev edited'>{EDITED_KO}</span>"
        for r in e.get("refs", [])[:3]:
            url = github_url(self.m, r)
            t = escape(r["file"] + (f":{r['line']}" if r.get("line") else ""))
            out += f" <a class='code' href='{escape(url)}' target='_blank' rel='noopener'><code>{t}</code></a>" if url else f" <code>{t}</code>"
        return out

    def ref(self, item_id: str) -> str:
        it = self._find(item_id)
        label = escape(item_id + (" " + (it.get("name") or it.get("title") or it.get("target") or "") if it else ""))
        return f"<a href='#{escape(item_id)}'>{label}</a>" if item_id in self.present else label

    def refs(self, ids) -> str:
        return ", ".join(self.ref(i) for i in ids) if ids else "-"

    def _find(self, item_id):
        for k in ("features", "screens", "apis", "tables", "components", "requirements", "rules", "nfrs", "media"):
            for it in self.m.get(k, []):
                if it["id"] == item_id:
                    return it
        return None

    def img(self, name):
        return f"/jobs/{self.jid}/assets/{escape(name)}"

    # ---------------------------------------------------------------- sections
    def render(self) -> str:
        m, sel = self.m, set(self.sel)
        groups = []   # (keys, title, html-builder)
        if sel & {"spec", "plan", "requirements", "screen_features", "handover", "summary", "journey", "rules", "nfr", "codeguide"}:
            self.present.update(f["id"] for f in m["features"])
        if sel & {"ia", "screens", "userflow", "journey", "screen_features", "dataflow", "codeguide"}:
            self.present.update(s["id"] for s in m["screens"])
        if sel & {"api", "dataflow", "codeguide"}:
            self.present.update(a["id"] for a in m["apis"])
        if sel & {"erd", "db", "dataflow", "codeguide"}:
            self.present.update(t["id"] for t in m["tables"])
        if sel & {"arch", "codeguide", "handover"}:
            self.present.update(c["id"] for c in m["components"])
        if sel & {"requirements", "rules", "nfr", "spec"}:
            self.present.update(x["id"] for k in ("requirements", "rules", "nfrs") for x in m[k])
        secs = [("summary,plan,readme,deploy,howto", "한눈에 보기", self.s_summary())]
        if sel & {"spec", "plan", "requirements", "screen_features", "handover", "journey", "rules", "nfr"}:
            secs.append(("spec,plan,screen_features,handover,journey", "기능", self.s_features()))
        if sel & {"requirements", "rules", "nfr"}:
            secs.append(("requirements,rules,nfr", "요구사항·규칙·비기능", self.s_reqs()))
        if sel & {"ia", "screens", "userflow", "journey", "screen_features"}:
            secs.append(("ia,screens,userflow,journey,screen_features", "화면·흐름", self.s_screens()))
        if sel & {"api", "dataflow"}:
            secs.append(("api,dataflow", "API·외부 서비스", self.s_apis()))
        if sel & {"erd", "db"}:
            secs.append(("erd,db", "DB", self.s_db()))
        if sel & {"arch", "codeguide", "handover", "howto"}:
            secs.append(("arch,codeguide,handover,howto", "시스템 구성", self.s_components()))
        if sel & {"history", "retro"}:
            secs.append(("history,retro", "개발 이력·회고", self.s_history()))
        html = "".join(f"<section data-keys='{k}' data-pos='{i}'{' data-first=1' if i == 0 else ''}><h3>{escape(t)}</h3>{body}</section>"
                       for i, (k, t, body) in enumerate(secs))
        purposes = "".join(f"<option value='{k}'>{escape(t)}</option>" for k, t, _p in catalog.PURPOSES)
        levels = "".join(f"<label class='pill'><input type='radio' name='level' value='{k}' onchange=\"setLevel('{k}')\""
                         f"{' checked' if k == 'core' else ''}> {escape(t)}</label>" for k, t in catalog.LEVELS)
        js = EXPLORE_JS.replace("__PURPOSE__", json.dumps({k: p for k, _t, p in catalog.PURPOSES})).replace(
            "__ERDURL__", f"/jobs/{self.jid}/erd.svg")
        default_purpose = self.job.get("inputs", {}).get("role") if self.job.get("inputs", {}).get("role") in catalog.ROLE_PRESET and \
            self.job["inputs"]["role"] != "custom" else "developer"
        purposes = purposes.replace(f"value='{default_purpose}'", f"value='{default_purpose}' selected")
        return (f"<style>{EXPLORE_CSS}</style><div class='card explore' id='explore'><h3>프로젝트 탐색</h3>"
                f"<div class='controls'><div role='radiogroup' aria-label='표시 수준'>표시 수준: {levels}</div>"
                f"<label>목적: <select id='purpose' name='purpose' onchange='setPurpose(this.value)'>{purposes}</select></label></div>"
                "<p class='hint'>수준·목적을 바꾸거나 문서를 다시 내려받아도 AI를 다시 부르지 않습니다. 항목의 ID를 누르면 연결된 항목으로 이동합니다.</p>"
                f"<div id='sections'>{html}</div></div><script>{js}</script>")

    def s_summary(self) -> str:
        m, p = self.m, self.m["project"]
        plan = m.get("plan") or {}
        out = "<div class='lv-core'>"
        if plan.get("summary_plain"):
            out += f"<p>{escape(plan['summary_plain'])}</p>"
        out += (f"<p>화면 {len(m['screens'])}개 · 기능 {len(m['features'])}개 · API·외부 호출 {len(m['apis'])}개 · "
                f"DB 테이블 {len(m['tables'])}개 · 구성 요소 {len(m['components'])}개</p>")
        out += f"<p class='hint'>분석한 커밋: <a href='{escape(p['html_url'])}/tree/{escape(p.get('commit') or '')}' target='_blank'>" \
               f"<code>{escape((p.get('commit') or '')[:10])}</code></a></p></div>"
        tasks = [v for v in m["ai"]["tasks"].values() if v["status"] == "failed"]
        for t in tasks:
            out += f"<div class='warn'>AI 작성 실패({escape(t['label'])}): {escape(t['error'])} — 해당 부분은 코드에서 뽑은 정보만 담았습니다.</div>"
        return out

    def s_features(self) -> str:
        out = ""
        for i, f in enumerate(self.m["features"]):
            lv = "lv-core" if i < 5 else "lv-structure"
            out += (f"<div class='item {lv}' id='{escape(f['id'])}'><b>{escape(f['id'])} {escape(f['name'])}</b> {self.ev(f['evidence'])}"
                    f"<div class='lv-structure'>{escape(f['description'] or '')}<br>화면: {self.refs(f['screen_ids'])}"
                    f"<br>API: {self.refs(f['api_ids'])}<br>테이블: {self.refs(f['table_ids'])}</div>"
                    f"<div class='lv-detail'>요구사항: {self.refs(f['requirement_ids'])} · 규칙: {self.refs(f['rule_ids'])}"
                    f" · 우선순위: {escape(f['priority'] or '입력 없음')}"
                    + ("<ol>" + "".join(f"<li>{escape(x)}</li>" for x in f["steps"]) + "</ol>" if f["steps"] else "")
                    + (("예외: " + escape("; ".join(f["exceptions"]))) if f["exceptions"] else "") + "</div></div>")
        return out or "<p>기능 목록 없음</p>"

    def s_reqs(self) -> str:
        m = self.m
        from .docs import ORIGIN_KO, STATUS_KO
        rows = "".join(f"<tr class='{'' if i < 8 else 'lv-detail'}' id='{escape(r['id'])}'><td>{escape(r['id'])}</td><td>{escape(r['title'])}</td>"
                       f"<td>{ORIGIN_KO[r['origin']]}</td><td>{STATUS_KO[r['status']]}</td><td>{escape(r['priority'] or '-')}</td>"
                       f"<td>{self.refs(r['feature_ids'])}</td><td>{self.ev(r['evidence'])}</td></tr>"
                       for i, r in enumerate(m["requirements"]))
        out = ("<table class='lv-core'><tr><th>ID</th><th>요구사항</th><th>구분</th><th>구현</th><th>우선순위</th><th>기능</th><th>근거</th></tr>"
               + rows + "</table>") if rows else "<p>요구사항 없음</p>"
        out += "<div class='lv-structure'><h4>규칙</h4>" + ("".join(
            f"<div class='item' id='{escape(x['id'])}'>{escape(x['id'])} {escape(x['title'])} {self.ev(x['evidence'])}</div>" for x in m["rules"]) or "-")
        out += "<h4>비기능</h4>" + ("".join(
            f"<div class='item' id='{escape(x['id'])}'>{escape(x['id'])} [{escape(x['category'])}] {escape(x['description'])} {self.ev(x['evidence'])}</div>"
            for x in m["nfrs"]) or "-") + "</div>"
        return out

    def s_screens(self) -> str:
        m = self.m
        out = "<div class='lv-core'>"
        run = m.get("run") or {}
        from .docs import SOURCE_KO
        out += f"<p>화면 출처: {escape(SOURCE_KO.get(run.get('screen_source') or 'none', ''))}"
        if run.get("screen_note") and not any(s["images"] for s in m["screens"]):
            out += f" — <b>실제 화면 자료 없음</b>: {escape(run['screen_note'])}"
        out += "</p></div>"
        if "ia" in self.sel or "userflow" in self.sel:
            out += "<div class='lv-structure'><h4>IA(계층)</h4><ul>"
            for s in sorted(m["screens"], key=lambda x: ((x.get("depth") or 0), x["id"])):
                out += f"<li style='margin-left:{(s.get('depth') or 0) * 18}px'>Depth {s.get('depth')} · {self.ref(s['id'])}</li>"
            out += "</ul><h4>화면 이동</h4><table><tr><th>출발</th><th>행동</th><th>도착</th><th>확인</th></tr>" + "".join(
                f"<tr><td>{self.ref(f['from'])}</td><td>{escape(f['action'])}</td><td>{self.ref(f['to'])}</td>"
                f"<td>{'관찰(실행 확인)' if f['observed'] else '코드 확인'}</td></tr>" for f in m["flows"]) + "</table></div>"
        for i, s in enumerate(sorted(m["screens"], key=lambda x: ((x.get("depth") or 0), x["id"]))):
            lv = "lv-core" if i < 6 else "lv-structure"
            imgs = "".join(f"<img class='thumb' src='{self.img(im['file'])}' alt='{escape(s['name'])}'>" for im in s["images"][:2])
            out += (f"<div class='item {lv}' id='{escape(s['id'])}'><b>{escape(s['id'])} {escape(s['name'])}</b>"
                    + (f" <span class='ev edited'>{EDITED_KO}</span>" if s.get("name_edited") else "")
                    + f" <code>{escape(s.get('route') or s['key'])}</code> {self.ev(s['evidence'])}"
                    f"<div class='lv-structure'>{imgs}<br>{escape(s.get('description') or '')}"
                    f"<br>기능: {self.refs(s['feature_ids'])}<br>API: {self.refs(s['api_ids'])}"
                    f"<br>이동: " + (", ".join(f"{escape(a['label'])} → {self.ref(a['to'])}" for a in s["actions"]) or "-") + "</div>"
                    f"<div class='lv-detail'>UI: " + (escape(", ".join(u["type"] + (":" + u["label"] if u.get("label") else "") for u in s["ui"])) or "-")
                    + "</div></div>")
        out += self.s_media_edit()
        return out

    def s_media_edit(self) -> str:
        m = self.m
        if not m["screens"]:
            return ""
        opts = lambda cur: "<option value=''>연결 안 됨</option>" + "".join(  # noqa: E731
            f"<option value='{escape(s['id'])}'{' selected' if cur == s['id'] else ''}>{escape(s['id'] + ' ' + s['name'])}</option>"
            for s in m["screens"])
        rows = ""
        for x in m.get("media", []):
            rows += (f"<tr><td><img class='thumb' src='{self.img(x['file'])}' alt='{escape(x['id'])}'></td><td>{escape(x['id'])}"
                     f"<br>{self.ev(x['evidence'])}</td><td><select name='link_{escape(x['id'])}' aria-label='{escape(x['id'])} 연결'>"
                     f"{opts(x['linked_screen'])}</select></td></tr>")
        names = "".join(f"<tr><td>{escape(s['id'])}</td><td><input type='text' name='name_{escape(s['id'])}' value='{escape(s['name'])}' "
                        f"aria-label='{escape(s['id'])} 화면 이름'></td></tr>" for s in m["screens"])
        return (f"<div class='edit'><h4>화면 이름·화면 자료 연결 고치기</h4><form method='post' action='/jobs/{self.jid}/screens'>"
                + (f"<table><tr><th>자료</th><th>ID</th><th>연결할 화면</th></tr>{rows}</table>" if rows else "")
                + f"<details><summary>화면 이름 고치기</summary><table>{names}</table></details>"
                "<p class='hint'>고친 내용은 AI를 다시 부르지 않고 관련 문서에 '사용자 수정'으로 반영됩니다.</p>"
                "<button>고친 내용 저장</button></form></div>")

    def s_apis(self) -> str:
        from .docs import KIND_KO
        m = self.m
        if not m["apis"]:
            st = m.get("api_status")
            return "<p><b>" + ("분석기 미지원 또는 탐지 실패" if st == "unsupported" else "API 사용 없음") + "</b></p>"
        out = ""
        for i, a in enumerate(m["apis"]):
            lv = "lv-core" if i < 6 else "lv-structure"
            out += (f"<div class='item {lv}' id='{escape(a['id'])}'><b>{escape(a['id'])}</b> {escape(KIND_KO.get(a['kind'], a['kind']))} "
                    f"<code>{escape(str(a['method']))} {escape(a['target'])}</code> · {'자체' if a['owner'] == 'self' else '외부'} "
                    f"{self.ev(a['evidence'])}<div class='lv-structure'>화면: {self.refs(a['screen_ids'])} · 기능: {self.refs(a['feature_ids'])}"
                    f" · 테이블: {self.refs(a['table_ids'])}</div><div class='lv-detail'>요청: {escape(str(a.get('request') or '-'))}"
                    f"<br>응답: {escape(str(a.get('response') or '-'))}<br>인증: {escape(a.get('auth') or '-')}"
                    + "".join(f"<br>실행 확인: {escape(o['method'])} {escape(o['url'])} → {o.get('status')}" for o in a.get("observed", [])[:2])
                    + "</div></div>")
        return out

    def s_db(self) -> str:
        m = self.m
        if not m["tables"]:
            return "<p>DB 정의를 찾지 못했습니다.</p>"
        from .erd import core_tables
        core = core_tables(m["tables"], m["relations"])
        checks = "".join(f"<label class='pill'><input type='checkbox' name='erd_t' value='{escape(t['name'])}'"
                         f"{' checked' if t['name'] in core else ''} onchange='redrawErd()'> {escape(t['name'])}</label>" for t in m["tables"])
        out = (f"<div class='lv-structure'><p>간소화 ERD — 표시할 테이블을 고르면 고른 테이블만으로 다시 그립니다.</p><div>{checks}</div>"
               f"<div class='diagram'><img id='erdimg' src='/jobs/{self.jid}/erd.svg' alt='간소화 ERD'></div></div>")
        for i, t in enumerate(m["tables"]):
            lv = "lv-core" if i < 8 else "lv-structure"
            cols = "".join(f"<tr><td>{escape(c['name'])}</td><td>{escape(str(c['type']))}</td><td>{'PK' if c['pk'] else ''}{' FK→' + escape(c['fk']) if c.get('fk') else ''}</td>"
                           f"<td>{'확인 불가' if c['nullable'] is None else ('NULL' if c['nullable'] else 'NOT NULL')}</td><td>{self.ev(c['evidence'])}</td></tr>"
                           for c in t["columns"])
            out += (f"<div class='item {lv}' id='{escape(t['id'])}'><b>{escape(t['id'])} {escape(t['name'])}</b> ({len(t['columns'])}개 컬럼) {self.ev(t['evidence'])}"
                    f"<div class='lv-structure'>API: {self.refs(t['api_ids'])} · 기능: {self.refs(t['feature_ids'])}"
                    f" · 화면: {self.refs(t.get('screen_ids') or [])}</div>"
                    f"<div class='lv-detail'><table><tr><th>컬럼</th><th>타입</th><th>키</th><th>NULL</th><th>근거</th></tr>{cols}</table></div></div>")
        if m.get("excluded_schemas"):
            out += "<div class='lv-detail'><h4>제외 목록</h4><ul>" + "".join(
                f"<li>{escape(x['name'])} <code>{escape(x['source'])}</code> — {escape(x['reason'])}</li>" for x in m["excluded_schemas"]) + "</ul></div>"
        return out

    def s_components(self) -> str:
        m = self.m
        out = ""
        for c in m["components"]:
            out += (f"<div class='item lv-core' id='{escape(c['id'])}'><b>{escape(c['id'])} {escape(c['name'])}</b> "
                    f"<span class='hint'>{escape(', '.join(c['techs'][:6]))}</span> {self.ev(c['evidence'])}"
                    f"<div class='lv-structure'>{escape(c.get('description') or '')} · API: {self.refs(c['api_ids'][:12])}"
                    f" · 테이블: {self.refs(c['table_ids'][:12])}</div></div>")
        out += "<div class='lv-structure'><h4>연결</h4><ul>" + "".join(
            f"<li>{self.ref(x['from'])} → {self.ref(x['to'])}: {escape(x['label'])} {self.ev(x['evidence'])}</li>" for x in m["connections"]) + "</ul></div>"
        return out

    def s_history(self) -> str:
        m = self.m
        h = m.get("history_summary") or {}
        out = f"<p class='lv-core'>커밋 {h.get('count', 0)}개 · {(h.get('first') or '')[:10]} ~ {(h.get('last') or '')[:10]}</p>"
        out += "<div class='lv-structure'><ul>" + "".join(
            f"<li>{escape(d['date'])} ({d['count']}) {escape(' / '.join(d['subjects'][:3]))}</li>" for d in m["history"][-20:]) + "</ul>"
        from .docs import CONV_KO
        if m.get("conversations"):
            out += "<h4>대화 기록 맥락</h4><ul>" + "".join(
                f"<li>[{CONV_KO[c['kind']]}] {escape(c['summary'])} {self.ev(c['evidence'])}"
                + (" <b>현재 코드와 다름</b>" if c["current_code"] == "different" else "") + "</li>" for c in m["conversations"]) + "</ul>"
        out += "</div>"
        return out


def add_card(job: dict, model: dict, s, counts_fn) -> str:
    """Deliverables not generated yet, grouped by category, with whether a daily slot is needed."""
    sel = set(model.get("selection") or [])
    rest = [k for k in catalog.KEYS if k not in sel]
    if not rest:
        return ""
    cats = []
    for ck, ct in catalog.CATEGORIES:
        items = "".join(
            f"<label class='deliv'><input type='checkbox' name='d' value='{k}'> <b>{escape(catalog.TITLE[k])}</b> "
            f"<span class='hint'>{escape(catalog.DESC[k])}{' · 실행 또는 AI 필요(하루 생성 횟수 1회)' if counts_fn([k]) else ' · 기존 분석만으로 생성(횟수 차감 없음)'}</span></label>"
            for k in rest if catalog.CATEGORY_OF[k] == ck)
        if items:
            cats.append(f"<fieldset class='cat'><legend>{escape(ct)}</legend>{items}</fieldset>")
    return (f"<div class='card' id='addmore'><h3>만들지 않은 결과물 추가 요청</h3><p class='hint'>같은 커밋의 분석 데이터를 그대로 쓰고 "
            "부족한 분석만 더해 만듭니다. 기존 결과물의 ID와 이름은 그대로 유지되고, 보관 기간은 처음 생성 시점부터 계산합니다.</p>"
            f"<form method='post' action='/jobs/{job['id']}/add'>{''.join(cats)}<p><button>추가 요청</button></p></form></div>")
