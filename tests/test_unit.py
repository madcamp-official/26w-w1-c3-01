"""Unit tests: URL checks, store, detection, schema/API extraction, AI client, rendering, documents."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from helpers import FAKE_CLAUDE, FIXTURES, FakeGitHub

from campdocs import ai, config, detect, docs, extract_api, extract_schema, github, render
from campdocs.store import Store


def settings(**kw):
    tmp = tempfile.mkdtemp(prefix="campdocs-unit-")
    return config.load({"data_dir": tmp, "access_code": "x", **kw})


class TestGithub(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gh = FakeGitHub()
        cls.gh.add("camp", "ok")
        cls.gh.add("camp", "secret", private=True)
        cls.gh.add("camp", "huge", size_kb=900 * 1024)
        cls.s = settings(github_api=cls.gh.url, repo_max_mb=200)

    @classmethod
    def tearDownClass(cls):
        cls.gh.close()

    def test_parse(self):
        self.assertEqual(github.parse_github_url("https://github.com/a/b.git"), ("a", "b"))
        self.assertEqual(github.parse_github_url("github.com/a/b/tree/main"), ("a", "b"))
        # SSH clone addresses copied from GitHub's "Code" button
        self.assertEqual(github.parse_github_url("git@github.com:a/b.git"), ("a", "b"))
        self.assertEqual(github.parse_github_url("ssh://git@github.com/a/b"), ("a", "b"))
        for bad in ("https://gitlab.com/a/b", "https://example.com", "", "https://github.com/a"):
            with self.assertRaises(github.RepoError):
                github.parse_github_url(bad)

    def test_check(self):
        self.assertEqual(github.check_repo(self.s, "https://github.com/camp/ok")["repo"], "ok")
        cases = {"https://github.com/camp/secret": "비공개", "https://github.com/nobody/x": "존재하지 않는",
                 "https://github.com/camp/missing": "존재하지 않거나 비공개", "https://github.com/camp/huge": "너무 큽니다",
                 "https://gitlab.com/camp/ok": "GitHub 주소가 아닙니다"}
        for url, word in cases.items():
            with self.assertRaises(github.RepoError) as cm:
                github.check_repo(self.s, url)
            self.assertIn(word, str(cm.exception), url)


class TestGithubRateLimited(unittest.TestCase):
    """Without API metadata the size is still checked before queueing (clone under the same cap)."""

    def test_size_checked_by_clone(self):
        from helpers import make_git_repo
        gh = FakeGitHub()
        gh.rate_limited = True
        tmp = Path(tempfile.mkdtemp(prefix="campdocs-rl-"))
        try:
            small = make_git_repo("node-plain", tmp / "git", "camp", "small")
            big = make_git_repo("node-plain", tmp / "git", "camp", "big")
            (big / "blob.bin").write_bytes(os.urandom(3 * 1024 * 1024))
            subprocess.run(["git", "-C", str(big), "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(big), "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "big"],
                           check=True, capture_output=True)
            s = settings(github_api=gh.url, repo_max_mb=1,
                         clone_url_template=f"file://{tmp / 'git'}/{{owner}}/{{repo}}")
            with self.assertRaises(github.RepoError) as cm:
                github.check_repo(s, "https://github.com/camp/big", tmp / "stage1" / "repo")
            self.assertIn("너무 큽니다", str(cm.exception))
            self.assertFalse((tmp / "stage1" / "repo").exists())
            with self.assertRaises(github.RepoError) as cm:
                github.check_repo(s, "https://github.com/camp/absent", tmp / "stage2" / "repo")
            self.assertIn("존재하지 않거나 비공개", str(cm.exception))
            # small checkout, but the size GitHub reports counts deleted files in history and other branches
            for name in ("history", "branch"):
                repo = make_git_repo("node-plain", tmp / "git", "camp", name)
                def git(*args):
                    subprocess.run(["git", "-C", str(repo), "-c", "user.name=a", "-c", "user.email=a@b", *args],
                                   check=True, capture_output=True)
                if name == "branch":
                    git("checkout", "-qb", "assets")
                (repo / "blob.bin").write_bytes(os.urandom(1536 * 1024))
                git("add", ".")
                git("commit", "-qm", "asset")
                if name == "branch":
                    git("checkout", "-q", "-")
                else:
                    git("rm", "-q", "blob.bin")
                    git("commit", "-qm", "drop asset")
                with self.assertRaises(github.RepoError, msg=name) as cm:
                    github.check_repo(s, f"https://github.com/camp/{name}", tmp / name / "repo")
                self.assertIn("너무 큽니다", str(cm.exception))
                self.assertFalse((tmp / name / "repo").exists())
            info = github.check_repo(s, "https://github.com/camp/small", tmp / "stage3" / "repo")
            self.assertTrue(info["prefetched"])
            self.assertTrue((tmp / "stage3" / "repo" / ".git").is_dir())
            # the job takes over the validation clone instead of downloading again
            st = Store(s)
            job, _ = st.try_create({"repo_url": "x", "repo_info": info}, [], prefetched=tmp / "stage3" / "repo")
            self.assertTrue((st.job_dir(job["id"]) / "repo" / ".git").is_dir())
        finally:
            gh.close()
            shutil.rmtree(tmp, ignore_errors=True)


class TestStore(unittest.TestCase):
    def test_queue_limit_expiry(self):
        s = settings(daily_limit=2, retention_days=7)
        st = Store(s)
        a, _ = st.try_create({"repo_url": "a"}, [])
        b, _ = st.try_create({"repo_url": "b"}, [(".png", b"\x89PNG....")])
        c, err = st.try_create({"repo_url": "c"}, [])
        self.assertIsNone(c)
        self.assertIn("내일 다시", err)
        self.assertEqual(st.position(a["id"]), 1)
        self.assertEqual(st.position(b["id"]), 2)
        st.update(a["id"], status="running")
        self.assertEqual(st.position(b["id"]), 1)
        st.update(a["id"], status="done", expires=time.time() - 1)
        self.assertTrue(st.is_expired(st.get(a["id"])))
        self.assertIn(a["id"], st.cleanup_expired())
        self.assertIsNone(st.get(a["id"]))
        self.assertTrue((st.job_dir(b["id"]) / "uploads" / b["uploads"][0]).exists())


    def test_restart_frees_workspace_and_refunds(self):
        s = settings(daily_limit=2)
        st = Store(s)
        a, _ = st.try_create({"repo_url": "a"}, [])
        st.try_create({"repo_url": "b"}, [])
        st.update(a["id"], status="running")
        (st.job_dir(a["id"]) / "ws" / "app" / "node_modules").mkdir(parents=True)
        self.assertEqual(st.used_today(), 2)
        st.recover_after_restart()
        j = st.get(a["id"])
        self.assertEqual(j["status"], "failed")
        self.assertIn("다시 생성", j["error"])
        self.assertFalse((st.job_dir(a["id"]) / "ws").exists())
        self.assertEqual(st.used_today(), 1)  # the team can retry today
        c, err = st.try_create({"repo_url": "a"}, [])
        self.assertIsNotNone(c, err)


class TestBudget(unittest.TestCase):
    def test_phases_fit_inside_the_job_limit(self):
        from campdocs.worker import Budget
        for total, cap in ((23, 0), (60, 3), (2400, 3)):
            s = settings(job_timeout_s=total, ai_call_cap=cap)
            b = Budget(s, 1000.0)
            self.assertEqual(b.end, 1000.0 + total)
            self.assertTrue(1000.0 < b.run_end < b.capture_end <= b.ai_end < b.end, (total, vars(b)))
            if cap == 0:
                self.assertEqual(b.capture_end, b.ai_end)  # no AI share when AI is off
        b = Budget(settings(job_timeout_s=2400), 0.0)
        self.assertGreater(b.run_end, 1500)  # long installs still get most of the default 40 minutes


class TestJobPage(unittest.TestCase):
    def test_ai_failure_names_are_korean(self):
        from campdocs.server import render_job
        job = {"id": "j1", "inputs": {"repo_url": "https://github.com/a/b"}}
        r = {"screen_source_ko": "실행 화면 없음", "screens": [], "screen_note": "", "tables": 0, "endpoints": 0,
             "ai_calls": 1, "ai_cap": 3, "team_source": "none", "files": [], "pdf": "전체문서.pdf",
             "ai_errors": {"ai_plan": "Claude CLI를 찾을 수 없습니다", "ai_retro": "Claude CLI를 찾을 수 없습니다"}}
        st = {"status": "done", "stage_index": 5, "position": 0, "warnings": [], "detected": None, "result": r,
              "expires": time.time() + 3600}
        html = render_job(st, job)
        self.assertIn("AI 작성 실패(기획안·요구사항·기능 명세, 회고)", html)
        for internal in ("ai_plan", "ai_retro"):
            self.assertNotIn(internal, html)
        self.assertIn("주소를 저장해 두세요", html)


class TestDetect(unittest.TestCase):
    def check(self, fixture, kind, must):
        a = detect.analyze(FIXTURES / fixture, use_railpack=False)
        self.assertEqual(a["kind"], kind, fixture)
        for t in must:
            self.assertIn(t, a["techs"], fixture)
        return a

    def test_react_express(self):
        self.check("react-express", "web", ["React", "Express", "Vite", "MongoDB(Mongoose)"])

    def test_fastapi(self):
        self.check("fastapi-web", "web", ["FastAPI", "SQLAlchemy"])

    def test_flutter(self):
        a = self.check("flutter-app", "app", ["Flutter"])
        self.assertEqual(a["app_stack"], "flutter")

    def test_android(self):
        a = self.check("android-kotlin", "app", ["Android", "Kotlin"])
        self.assertEqual(a["app_stack"], "android")

    def test_railpack_detects_without_docker(self):
        rp = detect.railpack_info(FIXTURES / "fastapi-web")
        if rp is None:
            self.skipTest("railpack not installed (run setup.sh)")
        self.assertIn("python", rp["detectedProviders"])


class TestExtract(unittest.TestCase):
    def tables(self, fixture):
        sc = extract_schema.extract_schema(FIXTURES / fixture)
        return {t["name"]: [f["name"] for f in t["fields"]] for t in sc["tables"]}, sc

    def test_mongoose(self):
        t, sc = self.tables("react-express")
        self.assertEqual(t, {"User": ["_id", "email", "password", "nickname", "createdAt"],
                             "Post": ["_id", "title", "body", "price", "author", "comments"],
                             "Comment": ["_id", "text", "writer"]})
        rel = {(r["from"], r["to"], r["via"]) for r in sc["relations"]}
        self.assertIn(("Post", "User", "author"), rel)
        self.assertIn(("Comment", "User", "writer"), rel)

    def test_sqlalchemy(self):
        t, sc = self.tables("fastapi-web")
        self.assertEqual(t, {"users": ["id", "name", "email"],
                             "groups": ["id", "title", "description", "owner_id", "created_at"]})
        self.assertEqual([(r["from"], r["to"]) for r in sc["relations"]], [("groups", "users")])

    def schema_of(self, files):
        with tempfile.TemporaryDirectory() as d:
            for name, text in files.items():
                (Path(d) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(d) / name).write_text(text)
            sc = extract_schema.extract_schema(Path(d))
        return {t["name"]: {f["name"]: f["type"] for f in t["fields"]} for t in sc["tables"]}, sc

    def test_alembic_migrations_applied_in_revision_order(self):
        # hash file names (not an order), later add/alter/rename/drop, batch mode; downgrade() is not applied
        t, sc = self.schema_of({
            "alembic/versions/f00d_add.py": "from alembic import op\nimport sqlalchemy as sa\nrevision='b2'\ndown_revision='a1'\n"
                "def upgrade():\n    op.add_column('bookings', sa.Column('note', sa.Text))\n"
                "    op.add_column('bookings', sa.Column('old', sa.String(5)))\n"
                "    op.alter_column('bookings', 'seat', new_column_name='seat_no', type_=sa.String(10))\n"
                "    with op.batch_alter_table('bookings') as b:\n        b.drop_column('old')\n"
                "    op.drop_table('tmp')\n"
                "def downgrade():\n    op.drop_column('bookings', 'note')\n    op.drop_table('bookings')\n",
            "alembic/versions/0aaa_init.py": "from alembic import op\nimport sqlalchemy as sa\nrevision='a1'\ndown_revision=None\n"
                "def upgrade():\n    op.create_table('people', sa.Column('id', sa.Integer, primary_key=True))\n"
                "    op.create_table('bookings', sa.Column('id', sa.Integer, primary_key=True),\n"
                "        sa.Column('seat', sa.Integer), sa.Column('person_id', sa.Integer))\n"
                "    op.create_table('tmp', sa.Column('id', sa.Integer))\n"
                "    op.create_foreign_key('fk', 'bookings', 'people', ['person_id'], ['id'])\n"
                "def downgrade():\n    op.drop_table('people')\n",
        })
        self.assertEqual(t, {"people": {"id": "Integer"},
                             "bookings": {"id": "Integer", "seat_no": "String(10)", "person_id": "Integer", "note": "Text"}})
        self.assertEqual([(r["from"], r["to"]) for r in sc["relations"]], [("bookings", "people")])

    def test_sql_knex_sequelize_migrations(self):
        t, _ = self.schema_of({
            "db/migrations/V1__init.sql": "CREATE TABLE users (id SERIAL PRIMARY KEY, name TEXT, age INT);\n"
                                          "CREATE TABLE logs (id INT);",
            "db/migrations/V2__more.sql": "ALTER TABLE users ADD COLUMN email VARCHAR(100) NOT NULL, DROP COLUMN age;\n"
                                          "ALTER TABLE users RENAME COLUMN name TO nickname;\nDROP TABLE IF EXISTS logs;",
            "db/migrations/V10__type.sql": "ALTER TABLE users ALTER COLUMN email TYPE TEXT;",
            "knex/migrations/20240101_posts.js": "exports.up = function(knex) {\n  return knex.schema.createTable('posts', t => {\n"
                "    t.increments('id');\n    t.string('title');\n  });\n};\n"
                "exports.down = function(knex) { return knex.schema.dropTable('posts'); };\n",
            "knex/migrations/20240202_more.js": "exports.up = function(knex) {\n  return knex.schema.alterTable('posts', t => {\n"
                "    t.text('body');\n    t.dropColumn('title');\n  });\n};\n"
                "exports.down = function(knex) { return knex.schema.alterTable('posts', t => { t.dropColumn('body'); }); };\n",
            "seq/migrations/20240301-create.js": "module.exports = {\n  up: async (queryInterface, Sequelize) => {\n"
                "    await queryInterface.createTable('Tags', { id: { type: Sequelize.INTEGER, primaryKey: true }, label: { type: Sequelize.STRING } });\n"
                "  },\n  down: async (queryInterface) => { await queryInterface.dropTable('Tags'); }\n};\n",
            "seq/migrations/20240302-add.js": "module.exports = {\n  up: async (queryInterface, Sequelize) => {\n"
                "    await queryInterface.addColumn('Tags', 'color', { type: Sequelize.STRING });\n"
                "    await queryInterface.removeColumn('Tags', 'label');\n  },\n"
                "  down: async (queryInterface) => { await queryInterface.removeColumn('Tags', 'color'); }\n};\n",
        })
        self.assertEqual(t["users"], {"id": "SERIAL", "nickname": "TEXT", "email": "TEXT"})
        self.assertNotIn("logs", t)
        self.assertEqual(t["posts"], {"id": "increments", "body": "text"})
        self.assertEqual(t["Tags"], {"id": "INTEGER", "color": "STRING"})

    def test_room(self):
        t, _ = self.tables("android-kotlin")
        self.assertEqual(t, {"entries": ["id", "title", "content", "createdAt"]})

    def test_no_tables_invented(self):
        t, _ = self.tables("flutter-app")
        self.assertEqual(t, {})

    def test_express_routes(self):
        eps = {(e["method"], e["path"]) for e in extract_api.extract_api(FIXTURES / "react-express")}
        self.assertEqual(eps, {("GET", "/api/health"), ("POST", "/api/users/signup"), ("POST", "/api/users/login"),
                               ("GET", "/api/users/:id"), ("GET", "/api/posts"), ("POST", "/api/posts"),
                               ("GET", "/api/posts/:id"), ("DELETE", "/api/posts/:id"),
                               ("POST", "/api/posts/:id/comments")})
        signup = next(e for e in extract_api.extract_api(FIXTURES / "react-express") if e["path"] == "/api/users/signup")
        self.assertEqual(signup["body"], ["email (추정)", "nickname (추정)", "password (추정)"])
        self.assertTrue(signup["estimated"])

    def test_fastapi_routes(self):
        eps = extract_api.extract_api(FIXTURES / "fastapi-web")
        self.assertEqual({(e["method"], e["path"]) for e in eps},
                         {("GET", "/"), ("GET", "/about"), ("GET", "/api/groups/"), ("POST", "/api/groups/"),
                          ("GET", "/api/groups/{group_id}"), ("DELETE", "/api/groups/{group_id}")})
        post = next(e for e in eps if e["method"] == "POST")
        self.assertIn("GroupCreate", post["body"][0])
        self.assertIn("title: str", post["response"])

    def test_python_router_mounts_follow_imports(self):
        # aliased module, imported router variable, relative import, nested routers, Flask blueprint
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            files = {
                "app/main.py": "from fastapi import FastAPI\nfrom app.routes import booking as calendar\n"
                               "from app.routes.users import router as users_router\nfrom .api import api\n"
                               "app = FastAPI()\napp.include_router(calendar.router, prefix='/api/v1')\n"
                               "app.include_router(users_router, prefix='/v2')\napp.include_router(api, prefix='/nest')\n",
                "app/__init__.py": "",
                "app/routes/__init__.py": "",
                "app/routes/booking.py": "from fastapi import APIRouter\nrouter = APIRouter(prefix='/bookings')\n"
                                         "@router.post('/')\ndef book(): pass\n"
                                         "@router.delete('/{booking_id}')\ndef cancel(booking_id: int): pass\n",
                "app/routes/users.py": "from fastapi import APIRouter\nrouter = APIRouter()\n"
                                       "@router.get('/users')\ndef users(): pass\n",
                "app/api.py": "from fastapi import APIRouter\nfrom . import inner\napi = APIRouter(prefix='/a')\n"
                              "api.include_router(inner.router, prefix='/b')\n",
                "app/inner.py": "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/leaf')\ndef leaf(): pass\n",
                "web/server.py": "from flask import Flask\nimport web.views as v\napp = Flask(__name__)\n"
                                 "app.register_blueprint(v.bp, url_prefix='/shop')\n",
                "web/__init__.py": "",
                "web/views.py": "from flask import Blueprint\nbp = Blueprint('v', __name__, url_prefix='/items')\n"
                                "@bp.route('/<int:item_id>', methods=['GET', 'PUT'])\ndef item(item_id): pass\n",
            }
            for name, text in files.items():
                (r / name).parent.mkdir(parents=True, exist_ok=True)
                (r / name).write_text(text)
            eps = {(e["method"], e["path"]) for e in extract_api.extract_api(r)}
        self.assertEqual(eps, {("POST", "/api/v1/bookings/"), ("DELETE", "/api/v1/bookings/{booking_id}"),
                               ("GET", "/v2/users"), ("GET", "/nest/a/b/leaf"),
                               ("GET", "/shop/<int:item_id>"), ("PUT", "/shop/<int:item_id>")})

    def test_flask_blueprint_prefixes(self):
        # expected paths are what Flask 3.1's url_map gives for this project
        files = {
            "settings.py": "BASE = '/api'\n",
            "app.py": "import os\nfrom flask import Flask\nimport settings\nfrom settings import BASE\n"
                      "import parts\nfrom pkg import again\nfrom factory import init_app\nV = 'v2'\napp = Flask(__name__)\n"
                      "app.register_blueprint(parts.default)\n"
                      "app.register_blueprint(parts.none, url_prefix=None)\n"
                      "app.register_blueprint(parts.empty, url_prefix='')\n"
                      "app.register_blueprint(parts.twice, url_prefix='/one')\n"
                      "app.register_blueprint(parts.twice, url_prefix='/two', name='again')\n"
                      "app.register_blueprint(parts.named, url_prefix=BASE + '/named')\n"
                      "app.register_blueprint(parts.fstr, url_prefix=f'{settings.BASE}/{V}')\n"
                      "app.register_blueprint(parts.env, url_prefix=os.environ.get('P', '/env'))\n"
                      "app.register_blueprint(again, url_prefix='/re')\n"
                      "parts.outer.register_blueprint(parts.kid, url_prefix='/kid')\n"
                      "parts.outer.register_blueprint(parts.kept)\n"
                      "app.register_blueprint(parts.outer, url_prefix='/out')\ninit_app(app)\n",
            "pkg/__init__.py": "from pkg.views import reexported as again\n",
            "pkg/views.py": "from flask import Blueprint\nreexported = Blueprint('x', __name__, url_prefix='/no')\n"
                            "@reexported.get('/x')\ndef x(): return ''\n",
            "factory.py": "import parts\ndef init_app(target):\n"
                          "    target.register_blueprint(parts.made, url_prefix='/made')\n",
            "parts.py": "from flask import Blueprint\n" + "".join(
                f"{n} = Blueprint('{n}', __name__, url_prefix='/own-{n}')\n@{n}.get('/{n}')\ndef f_{n}(): return ''\n"
                for n in ("default", "none", "empty", "twice", "named", "fstr", "env", "outer", "kid", "kept", "made")),
        }
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "pkg").mkdir()
            for name, text in files.items():
                (Path(d) / name).write_text(text)
            eps = {e["path"]: e for e in extract_api.extract_api(Path(d))}
        self.assertEqual(set(eps), {
            "/own-default/default", "/own-none/none", "/empty", "/one/twice", "/two/twice", "/api/named/named",
            "/api/v2/fstr", "/out/outer", "/out/kid/kid", "/out/own-kept/kept", "/made/made", "/re/x",
            "/own-env/env"})  # decided by the environment: cannot be known from code, so it must say so
        self.assertEqual([p for p, e in eps.items() if e["estimated"]], ["/own-env/env"])

    def test_python_imports_stay_inside_the_repository(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / "repo"
            repo.mkdir()
            (Path(d) / "outside.py").write_text("P = '/leaked'\n")
            (repo / "app.py").write_text("from flask import Flask\nfrom ..outside import P\napp = Flask(__name__)\n"
                                         "from views import bp\napp.register_blueprint(bp, url_prefix=P)\n")
            (repo / "views.py").write_text("from flask import Blueprint\nbp = Blueprint('v', __name__)\n"
                                           "@bp.get('/x')\ndef x(): return ''\n")
            eps = extract_api.extract_api(repo)
        self.assertEqual([(e["path"], e["estimated"]) for e in eps], [("/x", True)])

    def test_jpa_spring(self):
        t, sc = self.tables("spring-jpa")
        self.assertEqual(t, {"members": ["id", "email", "nickname"],
                             "Article": ["id", "title", "content", "writer_id", "createdAt"]})
        self.assertEqual([(r["from"], r["to"], r["type"]) for r in sc["relations"]], [("Article", "members", "N:1")])
        eps = extract_api.extract_api(FIXTURES / "spring-jpa")
        self.assertEqual({(e["method"], e["path"]) for e in eps},
                         {("GET", "/api/articles"), ("POST", "/api/articles"), ("GET", "/api/articles/{id}"),
                          ("DELETE", "/api/articles/{id}")})
        self.assertEqual(next(e for e in eps if e["method"] == "POST")["body"], ["ArticleRequest"])
        self.assertEqual(eps[0]["query"], ["keyword"])
        a = detect.analyze(FIXTURES / "spring-jpa", use_railpack=False)
        self.assertEqual(a["kind"], "web")
        self.assertIn("Spring Boot", a["techs"])

    def test_django(self):
        t, sc = self.tables("django-app")
        self.assertEqual(t, {"Club": ["id", "name", "description"],
                             "Membership": ["id", "club_id", "student_name", "joined_at"]})
        eps = {(e["method"], e["path"]) for e in extract_api.extract_api(FIXTURES / "django-app")}
        self.assertEqual(eps, {("GET", "/api/clubs"), ("POST", "/api/clubs"), ("GET", "/api/clubs/{pk}"),
                               ("DELETE", "/api/clubs/{pk}")})

    def test_pages(self):
        paths = {p["path"] for p in extract_api.extract_pages(FIXTURES / "react-express")}
        self.assertEqual(paths, {"/", "/posts", "/login"})


class TestAI(unittest.TestCase):
    def client(self, mode="ok", **kw):
        s = settings(claude_cmd=FAKE_CLAUDE, **kw)
        os.environ["FAKE_CLAUDE_MODE"] = mode
        self.addCleanup(os.environ.pop, "FAKE_CLAUDE_MODE", None)
        return ai.AIClient(s, s.data / "ai.jsonl")

    def test_ok_and_cap(self):
        c = self.client(ai_call_cap=1)
        out = c.call("plan_spec", "x", ai.PLAN_SPEC)
        self.assertIn("features", out)
        with self.assertRaises(ai.AIError) as cm:
            c.call("retro", "x", ai.RETRO)
        self.assertEqual(cm.exception.kind, "cap")
        self.assertEqual(c.calls, 1)

    def test_failures(self):
        for mode, kind in (("fail", "error"), ("quota", "quota"), ("malformed", "malformed")):
            c = self.client(mode)
            with self.assertRaises(ai.AIError) as cm:
                c.call("plan_spec", "x", ai.PLAN_SPEC)
            self.assertEqual(cm.exception.kind, kind, mode)

    def test_job_deadline_bounds_calls(self):
        os.environ["FAKE_CLAUDE_SLEEP"] = "20"
        self.addCleanup(os.environ.pop, "FAKE_CLAUDE_SLEEP", None)
        c = self.client("slow", ai_timeout_s=300)
        c.deadline = time.time() + 2  # less than a useful call: skipped, not counted
        with self.assertRaises(ai.AIError) as cm:
            c.call("plan_spec", "x", ai.PLAN_SPEC)
        self.assertEqual(cm.exception.kind, "deadline")
        self.assertEqual(c.calls, 0)
        c.deadline = time.time() + 6  # a call gets only the time left, not ai_timeout_s
        t = time.time()
        with self.assertRaises(ai.AIError) as cm:
            c.call("plan_spec", "x", ai.PLAN_SPEC)
        self.assertEqual(cm.exception.kind, "timeout")
        self.assertLess(time.time() - t, 9)

    def test_slow_times_out(self):
        os.environ["FAKE_CLAUDE_SLEEP"] = "5"
        self.addCleanup(os.environ.pop, "FAKE_CLAUDE_SLEEP", None)
        c = self.client("slow", ai_timeout_s=1)
        with self.assertRaises(ai.AIError) as cm:
            c.call("plan_spec", "x", ai.PLAN_SPEC)
        self.assertEqual(cm.exception.kind, "timeout")

    def test_missing_cli(self):
        s = settings(claude_cmd="/nonexistent/claude")
        c = ai.AIClient(s, s.data / "ai.jsonl")
        with self.assertRaises(ai.AIError) as cm:
            c.call("plan_spec", "x", ai.PLAN_SPEC)
        self.assertEqual(cm.exception.kind, "unavailable")


def _ctx(**kw):
    base = {"repo": {"owner": "camp", "repo": "demo", "html_url": "https://github.com/camp/demo"},
            "analysis": {"kind": "web", "kind_label": "웹 프로젝트", "techs": ["React"], "subprojects": []},
            "readme": "# 데모\n\n학생들이 쓰는 데모 서비스입니다.", "env_hints": [], "schema": {"tables": [], "relations": []},
            "api": [], "routes": [], "screens": [], "screen_source": "none", "screen_note": "빌드 단계 실패",
            "run": {"ok": False, "reason": "빌드 단계 실패", "stages": [], "plan": []}, "deploy_url": None,
            "team": {"source": "none", "text": "", "notion_error": None},
            "commits": {"count": 2, "authors": [{"name": "a", "commits": 2}], "first": "2026-07-01T10:00:00+09:00",
                        "last": "2026-07-02T10:00:00+09:00", "span_days": 2,
                        "days": [{"date": "2026-07-01", "count": 2, "subjects": ["init"]}], "biggest": []},
            "ai": {"errors": {}}, "images": {}, "generated_at": "2026-12-31 10:00"}
    base.update(kw)
    return base


class TestDocs(unittest.TestCase):
    """Documents rendered from the project model (V1 seven documents as the default selection)."""

    def model(self, team=None, screens=None, ai=None, run=None, schema=None):
        from campdocs import catalog
        from campdocs.assemble import assemble
        from campdocs.model import Ids
        a = detect.analyze(FIXTURES / "build-fail", use_railpack=False)
        cache = {"base": {"status": "done", "data": {"analysis": a, "readme": "# 앱\n\n캠프에서 만든 일정 공유 서비스입니다.",
                                                      "commit": "a" * 40, "env_hints": ["API_KEY"]}},
                 "db": {"status": "done", "data": schema or {"tables": [], "relations": [], "excluded": []}},
                 "run": {"status": "done", "data": run or {"info": {"ok": False, "reason": "빌드 단계 실패: 종료 코드 1", "stages": []},
                                                          "captures": screens or [], "network": [],
                                                          "screen_source": "run" if screens else "none",
                                                          "screen_note": "" if screens else "빌드 단계 실패: 종료 코드 1"}},
                 "team": {"status": "done", "data": team or {"text": "", "source": "none", "notion_error": None}},
                 "commits": {"status": "done", "data": {"count": 0}}}
        for k, v in (ai or {}).items():
            cache[k] = v
        job = {"id": "j", "inputs": {"repo_url": "https://github.com/o/r", "repo_info": {"owner": "o", "repo": "r"}}}
        m = assemble(cache, job, Ids(), catalog.V1_DEFAULT)
        m["generated_at"] = "2026-12-31 10:00"
        return m

    def build(self, m, images=None):
        from campdocs import catalog
        return docs.build_docs(m, catalog.V1_DEFAULT, "flat", images or {})

    def test_ai_failure_marks_and_no_screens(self):
        fail = {"status": "failed", "error": "AI 사용량이 소진되었습니다"}
        out = self.build(self.model(ai={"ai_plan": fail, "ai_retro": fail}))
        self.assertEqual(len(out), 7)
        self.assertIn("AI 작성 실패", out["01_기획안.md"])
        self.assertIn("AI 작성 실패", out["07_회고.md"])
        self.assertIn("팀 입력 없음", out["07_회고.md"])
        self.assertIn("실행 화면 없음", out["06_배포결과물.md"])
        self.assertIn("빌드 단계 실패", out["03_IA_화면설계서.md"])
        self.assertNotIn("AI 작성 실패", out["04_DB스키마.md"])

    def test_team_text_kept_verbatim(self):
        out = self.build(self.model(team={"source": "text", "text": "잘된 점: 매일 회의\n배운 점: 배포", "notion_error": None}))
        self.assertIn("> 잘된 점: 매일 회의", out["07_회고.md"])
        self.assertNotIn("팀 입력 없음", out["07_회고.md"])

    def test_private_notion_notice(self):
        out = self.build(self.model(team={"source": "none", "text": "", "notion_error": "노션 페이지를 읽을 수 없습니다. 텍스트 칸에 붙여 넣어 주세요."}))
        self.assertIn("노션 페이지를 읽을 수 없습니다", out["07_회고.md"])

    def test_relative_images(self):
        cap = [{"id": "p1", "file": "screen_01.png", "path": "/", "title": "홈", "text": "홈", "via": "start"}]
        schema = {"tables": [{"name": "users", "kind": "table", "orm": "SQL", "sources": ["a.sql:1"],
                              "fields": [{"name": "id", "type": "INT", "pk": True, "fk": None, "unique": False,
                                          "nullable": False, "note": "", "estimated": False}], "estimated": False}],
                  "relations": [], "excluded": []}
        out = self.build(self.model(screens=cap, schema=schema), {"erd": "erd.png", "ia": "ia.png"})
        self.assertIn("](images/screen_01.png)", out["03_IA_화면설계서.md"])
        self.assertIn("](images/erd.png)", out["04_DB스키마.md"])
        self.assertIn("](images/screen_01.png)", out["06_배포결과물.md"])

    def test_markdown_render(self):
        html = render.md_to_html("# 제목\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n- 항목 **굵게**\n\n![그림](images/x.png)\n\n> 주의")
        for frag in ("<h1>제목</h1>", "<table>", "<li>항목 <strong>굵게</strong></li>", '<img src="images/x.png"', "<blockquote>"):
            self.assertIn(frag, html)


if __name__ == "__main__":
    unittest.main()


class TestRunPlan(unittest.TestCase):
    def plan(self, fixture):
        from campdocs.runplan import build_plan
        return build_plan(detect.analyze(FIXTURES / fixture, use_railpack=False), settings())

    def test_native_not_run(self):
        p = self.plan("android-kotlin")
        self.assertFalse(p["runnable"])
        self.assertIn("순수 Android", p["reason"])

    def test_flutter_web_mobile(self):
        p = self.plan("flutter-app")
        self.assertTrue(p["runnable"] and p["mobile"])
        svc = p["services"][0]
        self.assertEqual(svc["static_dir"], "build/web")
        self.assertIn("flutter build web --release", svc["build"])

    def test_flutter_sdk_view(self):
        from campdocs.runtimes import flutter_view
        with tempfile.TemporaryDirectory() as d:
            sdk, view = Path(d) / "sdk", Path(d) / "job" / ".flutter"
            (sdk / "bin" / "cache" / "dart-sdk").mkdir(parents=True)
            (sdk / "bin" / "internal").mkdir()
            (sdk / "packages").mkdir()
            (sdk / "bin" / "flutter").write_text("#!/bin/sh\n")
            (sdk / "bin" / "internal" / "shared.sh").write_text("x")
            (sdk / "bin" / "cache" / "engine.stamp").write_text("abc")
            (sdk / "bin" / "cache" / "big.snapshot").write_bytes(b"0" * (2 << 20))
            flutter_view(sdk, view)
            # small files the scripts rewrite are private copies, big things are shared links
            for p in ("bin/flutter", "bin/internal/shared.sh", "bin/cache/engine.stamp"):
                self.assertFalse((view / p).is_symlink(), p)
            for p in ("packages", "bin/cache/dart-sdk", "bin/cache/big.snapshot"):
                self.assertTrue((view / p).is_symlink(), p)
            (view / "bin" / "cache" / "engine.stamp").write_text("changed")
            self.assertEqual((sdk / "bin" / "cache" / "engine.stamp").read_text(), "abc")

    def test_frontend_and_backend(self):
        p = self.plan("react-express")
        names = [s["name"] for s in p["services"]]
        self.assertEqual(p["target"], "client")
        self.assertEqual(names, ["client", "server"])
        self.assertEqual(p["services"][0]["static_dir"], "dist")
        self.assertEqual(p["services"][1]["start"], "npm run start")

    def test_fastapi(self):
        p = self.plan("fastapi-web")
        self.assertIn("uvicorn app.main:app", p["services"][0]["start"])
