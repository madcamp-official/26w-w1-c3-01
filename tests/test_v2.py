"""Unit tests for the V2 logic: selection planning, redaction, schema rules + ERD, API call analysis, screens,
conversation records, the project model and document links. No network, no sandbox."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from campdocs import catalog, chatlog, detect, erd, extract_api, extract_calls, extract_schema, redact, screens  # noqa: E402
from campdocs.assemble import assemble  # noqa: E402
from campdocs.docs import build_docs  # noqa: E402
from campdocs.model import EVIDENCE, Ids, LIST_KEYS  # noqa: E402


def write(root: Path, files: dict):
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="cdv2-"))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)


class TestCatalog(unittest.TestCase):
    def test_role_presets_match_plan(self):
        self.assertEqual(catalog.ROLE_PRESET["nondev"], ["summary", "screen_features", "dataflow", "erd"])
        self.assertEqual(catalog.ROLE_PRESET["planner"], ["plan", "requirements", "rules", "spec", "ia"])
        self.assertEqual(catalog.ROLE_PRESET["designer"], ["ia", "screens", "userflow", "journey"])
        self.assertEqual(set(catalog.ROLE_PRESET["developer"]), {"erd", "db", "api", "arch", "spec", "nfr"})
        self.assertEqual(set(catalog.ROLE_PRESET["successor"]),
                         {"codeguide", "howto", "arch", "spec", "db", "api", "history", "handover"})
        self.assertEqual(set(catalog.ROLE_PRESET["camp"]),
                         {"plan", "spec", "ia", "screens", "erd", "db", "api", "deploy", "retro", "readme"})
        self.assertEqual(catalog.ROLE_PRESET["custom"], [])
        self.assertEqual(len(catalog.KEYS), 23)
        self.assertTrue(all(catalog.DESC[k] for k in catalog.KEYS))

    def test_db_only_needs_no_run_and_no_ai(self):
        steps = {s["step"]: s["decision"] for s in catalog.plan_steps(["erd", "db"], {}, {}, True)}
        self.assertEqual(steps["db"], "run")
        for k in ("run", "media", "commits", "team", "api", "routes") + tuple(catalog.AI_STEPS):
            self.assertEqual(steps[k], "skip", k)

    def test_planner_no_run_designer_run(self):
        p = {s["step"]: s["decision"] for s in catalog.plan_steps(catalog.ROLE_PRESET["planner"], {}, {}, True)}
        d = {s["step"]: s["decision"] for s in catalog.plan_steps(catalog.ROLE_PRESET["designer"], {}, {}, True)}
        self.assertEqual(p["run"], "skip")
        self.assertEqual(d["run"], "run")
        native = {s["step"]: s for s in catalog.plan_steps(catalog.ROLE_PRESET["designer"], {}, {}, False)}
        self.assertEqual(native["run"]["decision"], "skip")

    def test_add_reuses_and_counts(self):
        have = {"db": {"status": "done"}}
        steps = catalog.plan_steps(["erd", "db", "screens", "spec"], have, {}, True)
        by = {s["step"]: s["decision"] for s in steps}
        self.assertEqual(by["db"], "reuse")
        self.assertEqual(by["run"], "run")
        self.assertTrue(catalog.counts_toward_limit(steps))
        only = catalog.plan_steps(["erd", "db"], have, {}, True)
        self.assertFalse(catalog.counts_toward_limit(only))

    def test_units_merge_v1_documents(self):
        files = [u[1] for u in catalog.units(catalog.V1_DEFAULT)]
        self.assertEqual(len(files), 7)
        self.assertIn("03_IA_화면설계서.md", files)
        self.assertIn("04_DB스키마.md", files)
        self.assertEqual([u[1] for u in catalog.units(["ia"])], ["03_IA.md"])


class TestRedact(unittest.TestCase):
    def test_secrets_and_personal_data(self):
        t = ("Authorization: Bearer abcdefghijklmnop1234 email kim@camp.example phone 010-1234-5678 "
             "https://x.io/a?api_key=SECRETKEY123&q=1 token=zzzzzzzzyyyy sk-abcdefghijklmnopqrstuv")
        r = redact.redact_text(t)
        for bad in ("abcdefghijklmnop1234", "kim@camp.example", "010-1234-5678", "SECRETKEY123", "zzzzzzzzyyyy",
                    "sk-abcdefghijklmnopqrstuv"):
            self.assertNotIn(bad, r)

    def test_url_and_shapes(self):
        self.assertNotIn("SECRET", redact.redact_url("https://h.io/p?api_key=SECRET&page=2"))
        shape = redact.body_shape(b'{"email":"a@b.co","phone":"010-1111-2222","n":[1]}', "application/json")
        self.assertIn("email", shape)
        self.assertNotIn("a@b.co", shape)
        self.assertNotIn("1111", shape)


SQL = """
CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE);
CREATE TABLE teams (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE posts (
  id INTEGER PRIMARY KEY,
  author_id INTEGER NOT NULL REFERENCES users(id),
  editor_id INTEGER REFERENCES users(id),
  team_id INTEGER
);
CREATE TABLE profiles (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL UNIQUE REFERENCES users(id));
CREATE TABLE memberships (user_id INTEGER NOT NULL, team_id INTEGER NOT NULL, PRIMARY KEY (user_id, team_id));
CREATE TABLE grants (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, team_id INTEGER NOT NULL,
  FOREIGN KEY (user_id, team_id) REFERENCES memberships (user_id, team_id));
CREATE INDEX idx_posts_author ON posts (author_id);
"""


class TestSchema(Tmp):
    def _model(self):
        write(self.d, {
            "db/schema.sql": SQL,
            "tests/fixture.sql": "CREATE TABLE test_only (id INTEGER PRIMARY KEY);",
            "examples/demo.sql": "CREATE TABLE example_only (id INTEGER PRIMARY KEY);",
            "scripts/check.mjs": "import assert from 'node:assert';\nconst sql = `CREATE TABLE harness (id int primary key)`;",
            "db/old_schema.sql": "CREATE TABLE teams (id INTEGER PRIMARY KEY, legacy TEXT);",
        })
        subprocess.run(["git", "init", "-q", str(self.d)], check=True)
        sc = extract_schema.extract_schema(self.d)
        from campdocs.model import build_tables
        return sc, build_tables(sc, Ids())

    def test_exclusions_and_duplicates(self):
        sc, (tables, rels) = self._model()
        names = {t["name"] for t in tables}
        self.assertEqual(names, {"users", "teams", "posts", "profiles", "memberships", "grants"})
        ex = {(x["name"], x["kind"]) for x in sc["excluded"]}
        self.assertIn(("test_only", "test"), ex)
        self.assertIn(("example_only", "example"), ex)
        self.assertIn(("harness", "test"), ex)
        self.assertIn("teams", {x["name"] for x in sc["excluded"] if x["kind"] == "duplicate"})
        self.assertTrue(all(x["reason"] for x in sc["excluded"]))
        posts = next(t for t in tables if t["name"] == "posts")
        self.assertEqual(posts["indexes"][0]["columns"], ["author_id"])

    def test_multiplicity_from_constraints(self):
        _sc, (tables, rels) = self._model()
        by = {(r["child"], tuple(r["child_columns"])): r for r in rels}
        nn = by[("posts", ("author_id",))]
        self.assertEqual((nn["parent_end"], nn["child_end"]), ("one", "zero_many"))
        nul = by[("posts", ("editor_id",))]
        self.assertEqual((nul["parent_end"], nul["child_end"]), ("zero_one", "zero_many"))
        one = by[("profiles", ("user_id",))]
        self.assertEqual((one["kind"], one["child_end"]), ("1:1", "zero_one"))
        comp = by[("grants", ("user_id", "team_id"))]
        self.assertEqual(comp["parent_columns"], ["user_id", "team_id"])
        loose = by[("posts", ("team_id",))]
        self.assertEqual((loose["parent_end"], loose["child_end"], loose["constraint"]), ("unknown", "unknown", False))
        self.assertFalse(any("one_many" in (r["parent_end"], r["child_end"]) for r in rels))

    def test_erd_lines_touch_rows_and_fewer_crossings(self):
        _sc, (tables, rels) = self._model()
        svg, info = erd.erd_svg(tables, rels)
        self.assertLessEqual(info["crossings"], info["grid_crossings"])
        rows = {m.group(1): (float(m.group(2)), float(m.group(3)))
                for m in re.finditer(r'data-col="([^"]+)" x="([\d.]+)" y="([\d.]+)"', svg)}
        for g in re.finditer(r'data-child="([^"]+)" data-parent="([^"]+)".*?data-x1="([\d.]+)" data-y1="([\d.]+)" '
                             r'data-x2="([\d.]+)" data-y2="([\d.]+)"', svg):
            child, parent = g.group(1), g.group(2)
            t, cols = child.split(".", 1)
            ys = [rows[f"{t}.{c}"][1] + erd.ROW_H / 2 for c in cols.split(",")]
            self.assertAlmostEqual(float(g.group(4)), sum(ys) / len(ys), places=1)
            pt, pcols = parent.split(".", 1)
            ys = [rows[f"{pt}.{c}"][1] + erd.ROW_H / 2 for c in pcols.split(",")]
            self.assertAlmostEqual(float(g.group(6)), sum(ys) / len(ys), places=1)
        for word in ("정확히 하나", "0개 또는 1개", "1개 이상", "0개 이상", "확인 불가"):
            self.assertIn(word, svg)
        small, info2 = erd.erd_svg(tables, rels, ["users", "posts"])
        self.assertEqual(sorted(info2["shown"]), ["posts", "users"])
        self.assertNotIn('data-table="teams"', small)


class TestCalls(Tmp):
    def test_mixed_calls(self):
        write(self.d, {
            "package.json": json.dumps({"dependencies": {"express": "4", "@supabase/supabase-js": "2", "axios": "1", "firebase": "10"}}),
            "server/index.js": "const app=require('express')(); app.get('/api/items/:id',(q,r)=>r.json({}));",
            "src/api.js": """import { createClient } from '@supabase/supabase-js';
import axios from 'axios';
import { gql } from '@apollo/client';
import { collection, getDocs, getFirestore } from 'firebase/firestore';
const supabase = createClient(URL, KEY);
export const load = () => supabase.from('todos').select('id, title').eq('done', false);
export const add = (t) => supabase.from('todos').insert({ title: t });
export const fn = () => supabase.rpc('count_todos', { owner: 1 });
export const login = () => supabase.auth.signInWithPassword({ email, password });
export const up = (f) => supabase.storage.from('avatars').upload('a.png', f);
export const items = () => fetch('/api/items/3');
export const ext = () => axios.get('https://api.example.com/v1/weather');
export const fire = () => getDocs(collection(getFirestore(), 'notes'));
export const Q = gql`query ListTodos { todos { id } }`;
""",
        })
        routes = extract_api.extract_api(self.d)
        r = extract_calls.extract_calls(self.d, routes)
        got = {(c["kind"], c["operation"], c["target"]) for c in r["calls"]}
        for want in [("supabase_table", "select", "todos"), ("supabase_table", "insert", "todos"),
                     ("supabase_rpc", "rpc", "count_todos"), ("supabase_auth", "signInWithPassword", "auth"),
                     ("supabase_storage", "upload", "avatars"), ("http", "GET", "/api/items/3"),
                     ("http", "GET", "https://api.example.com/v1/weather"), ("graphql", "query", "ListTodos")]:
            self.assertIn(want, got)
        self.assertTrue(any(c["kind"] == "firebase_firestore" and c["target"] == "notes" for c in r["calls"]))
        owner = {c["target"]: c["owner"] for c in r["calls"] if c["kind"] == "http"}
        self.assertEqual(owner["/api/items/3"], "self")
        self.assertEqual(owner["https://api.example.com/v1/weather"], "external")
        self.assertFalse(any("/rest/v1" in c["target"] for c in r["calls"]))   # SDK calls stay SDK calls

    def test_none_vs_unsupported(self):
        write(self.d / "a", {"index.js": "console.log('hello')"})
        write(self.d / "b", {"index.js": "const ws = new WebSocket('wss://x'); ws.onmessage = () => {};"})
        self.assertEqual(extract_calls.extract_calls(self.d / "a", [])["status"], "none")
        self.assertEqual(extract_calls.extract_calls(self.d / "b", [])["status"], "unsupported")


class TestScreens(Tmp):
    def test_react_menus_depth(self):
        write(self.d, {
            "package.json": json.dumps({"dependencies": {"react": "18", "react-router-dom": "6", "vite": "5"}}),
            "src/App.jsx": """import {Routes, Route, Link} from 'react-router-dom';
function Nav(){return <nav><Link to="/shop">상점</Link><Link to="/board">게시판</Link><Link to="/me">내 정보</Link></nav>;}
export default function App(){return <><Nav/><Routes>
  <Route path="/" element={<Home/>}/>
  <Route path="/shop" element={<Shop/>}>
    <Route path="items" element={<Items/>}/>
    <Route path="items/:id" element={<Item/>}/>
  </Route>
  <Route path="/board" element={<Board/>}/>
  <Route path="/me" element={<Me/>}/>
</Routes></>;}
""",
            "src/Shop.jsx": "export default function Shop(){return <Link to='/shop/items'>상품 목록</Link>;}",
            "src/Items.jsx": "export default function Items(){return <Link to='/shop/items/1'>상품</Link>;}",
        })
        a = detect.analyze(self.d, use_railpack=False)
        g = screens.analyze(self.d, a)
        keys = {s["key"] for s in g["screens"]}
        self.assertTrue({"/", "/shop", "/shop/items", "/shop/items/:id", "/board", "/me"} <= keys)
        from campdocs.model import build_screens
        scr, flows = build_screens(g, [], Ids())
        depth = {s["key"]: s["depth"] for s in scr}
        self.assertEqual(depth["/"], 0)
        self.assertEqual((depth["/shop"], depth["/board"], depth["/me"]), (1, 1, 1))
        self.assertEqual(depth["/shop/items"], 2)
        self.assertEqual(depth["/shop/items/:id"], 3)
        self.assertTrue(any(f["action"] == "상품 목록" for f in flows))

    def test_kotlin_activity_and_compose(self):
        write(self.d, {
            "settings.gradle.kts": "include(':app')",
            "app/build.gradle.kts": 'plugins { id("com.android.application"); id("org.jetbrains.kotlin.android") }',
            "app/src/main/AndroidManifest.xml": """<manifest><application>
<activity android:name=".LoginActivity"><intent-filter><action android:name="android.intent.action.MAIN"/>
<category android:name="android.intent.category.LAUNCHER"/></intent-filter></activity>
<activity android:name=".HomeActivity"/></application></manifest>""",
            "app/src/main/java/a/LoginActivity.kt": """class LoginActivity : ComponentActivity() {
  fun go() { startActivity(Intent(this, HomeActivity::class.java)) } }""",
            "app/src/main/java/a/HomeActivity.kt": """class HomeActivity : ComponentActivity() {
  override fun onCreate(b: Bundle?) { setContent { App() } } }
@Composable fun App() { val nav = rememberNavController()
  NavHost(nav, startDestination = "feed") {
    composable("feed") { FeedScreen(onOpen = { nav.navigate("detail") }) }
    composable("detail") { DetailScreen() }
  } }
@Composable fun FeedScreen(onOpen: () -> Unit) { Button(onClick = onOpen) { Text("자세히") } }
@Composable fun DetailScreen() { Text("상세") }""",
        })
        a = detect.analyze(self.d, use_railpack=False)
        g = screens.analyze(self.d, a)
        keys = {s["key"] for s in g["screens"]}
        self.assertTrue({"LoginActivity", "feed", "detail"} <= keys)
        edges = {(e["from"], e["to"]) for e in g["edges"]}
        self.assertIn(("LoginActivity", "HomeActivity"), edges) if "HomeActivity" in keys else None
        self.assertIn(("feed", "detail"), edges)
        feed = next(s for s in g["screens"] if s["key"] == "feed")
        self.assertTrue(any(u["label"] == "자세히" for u in feed["ui"]))

    def test_swiftui(self):
        write(self.d, {
            "App.xcodeproj/project.pbxproj": "",
            "App/AppMain.swift": "@main struct AppMain: App { var body: some Scene { WindowGroup { RootView() } } }",
            "App/RootView.swift": """struct RootView: View { var body: some View { TabView {
  HomeView().tabItem { Label("홈", systemImage: "house") }
  SettingsView().tabItem { Label("설정", systemImage: "gear") } } } }
struct HomeView: View { var body: some View { NavigationStack { NavigationLink("상세 보기", destination: DetailView()) } } }
struct DetailView: View { var body: some View { Text("상세") } }
struct SettingsView: View { var body: some View { Toggle("알림", isOn: .constant(true)) } }""",
        })
        a = detect.analyze(self.d, use_railpack=False)
        g = screens.analyze(self.d, a)
        keys = {s["key"] for s in g["screens"]}
        self.assertTrue({"RootView", "HomeView", "DetailView", "SettingsView"} <= keys, keys)
        self.assertIn(("HomeView", "DetailView"), {(e["from"], e["to"]) for e in g["edges"]})
        self.assertEqual(g["root"], "RootView")


class TestChat(unittest.TestCase):
    def test_formats(self):
        gpt = [{"title": "기획", "mapping": {"a": {"message": {"author": {"role": "user"}, "create_time": 1,
                                                             "content": {"parts": ["React를 쓰기로 했다"]}}}}}]
        fmt, msgs, _ = chatlog.parse_file("conversations.json", json.dumps(gpt).encode())
        self.assertEqual((fmt, msgs[0][1]), ("ChatGPT 내보내기", "사용자"))
        cl = [{"name": "c", "chat_messages": [{"sender": "human", "text": "DB를 바꾸자"}]}]
        self.assertEqual(chatlog.parse_file("conversations.json", json.dumps(cl).encode())[0], "Claude 내보내기")
        cc = "\n".join(json.dumps(x) for x in [{"type": "user", "message": {"role": "user", "content": "버그 고쳐줘"}},
                                               {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "고쳤어요"}]}}])
        fmt, msgs, _ = chatlog.parse_file("s.jsonl", cc.encode())
        self.assertEqual((fmt, len(msgs)), ("Claude Code JSONL", 2))
        cx = json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user",
                                                              "content": [{"type": "input_text", "text": "테스트 추가"}]}})
        self.assertEqual(chatlog.parse_file("rollout.jsonl", cx.encode())[0], "Codex JSONL")
        self.assertEqual(chatlog.parse_file("notes.md", "# 회의\n내용".encode())[0], "Markdown/TXT")
        with self.assertRaises(chatlog.ChatError):
            chatlog.parse_file("x.json", b'{"foo": 1}')

    def test_redacted_and_capped(self):
        t = chatlog.build_transcript([{"name": "n", "format": "텍스트", "messages": [],
                                       "text": "키 sk-abcdefghijklmnopqrstuv 메일 a@b.co " + "가" * 500}], 100)
        self.assertNotIn("a@b.co", t["text"])
        self.assertNotIn("sk-abcdefghijklmnopqrstuv", t["text"])
        self.assertTrue(t["truncated"])
        self.assertIsNotNone(chatlog.valid_share_link("https://example.com/share/1"))
        self.assertIsNone(chatlog.valid_share_link("https://chatgpt.com/share/abc"))


class TestModelAndDocs(Tmp):
    def _job(self, **inputs):
        base = {"repo_url": "https://github.com/o/r", "repo_info": {"owner": "o", "repo": "r"}, "members": [],
                "plan_memo": "", "schedule": "", "demo_url": "", "auto_link": True}
        base.update(inputs)
        return {"id": "j", "inputs": base}

    def _cache(self):
        write(self.d, {"db/schema.sql": SQL})
        subprocess.run(["git", "init", "-q", str(self.d)], check=True)
        a = detect.analyze(self.d, use_railpack=False)
        return {"base": {"status": "done", "data": {"analysis": a, "readme": "", "commit": "abc123" * 6 + "ab", "env_hints": []}},
                "db": {"status": "done", "data": extract_schema.extract_schema(self.d)}}

    def test_ids_links_evidence(self):
        cache = self._cache()
        ids = Ids(self.d / "ids.json")
        m = assemble(cache, self._job(), ids, ["erd", "db"])
        ids.save()
        all_ids = {it["id"] for k in LIST_KEYS for it in m.get(k, []) if isinstance(it, dict)}
        for k in LIST_KEYS:
            for it in m.get(k, []):
                self.assertIn(it["evidence"]["kind"], EVIDENCE)
                for f, v in it.items():
                    if f.endswith("_ids"):
                        self.assertTrue(set(v) <= all_ids | {c["id"] for t in m["tables"] for c in t["columns"]})
        # IDs survive a rebuild (add-request) and new items get new IDs
        m2 = assemble(cache, self._job(), Ids(self.d / "ids.json"), ["erd", "db", "api"])
        self.assertEqual({t["name"]: t["id"] for t in m["tables"]}, {t["name"]: t["id"] for t in m2["tables"]})

    def test_docs_only_link_chosen_and_no_input_marks(self):
        cache = self._cache()
        m = assemble(cache, self._job(members=[{"name": "가", "role": "백엔드", "comment": "좋았다"},
                                              {"name": "나", "role": "", "comment": ""}]), Ids(), ["readme", "erd", "retro"])
        m["generated_at"] = "now"
        files = build_docs(m, ["readme", "erd", "retro"], "github", {})
        self.assertEqual(set(files), {"README.md", "docs/04_간소화ERD.md", "docs/07_회고.md"})
        links = re.findall(r"\]\(([^)]+\.md)\)", files["README.md"])
        self.assertEqual(sorted(links), ["docs/04_간소화ERD.md", "docs/07_회고.md"])
        retro = files["docs/07_회고.md"]
        self.assertIn("**가** (백엔드): 좋았다", retro)
        self.assertIn("**나**: 입력 없음", retro)
        self.assertIn("팀 입력 없음", retro)


if __name__ == "__main__":
    unittest.main()
