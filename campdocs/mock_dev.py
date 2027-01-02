"""Local fixture inputs for the mock development pipeline."""
import shutil
from pathlib import Path

from .config import ROOT
from .github import parse_github_url

FIXTURES = ROOT / "tests" / "fixtures"
REPO = FIXTURES / "repos" / "react-express"
REPO_DESCRIPTION = "Mock 개발용 캠퍼스 중고장터 예제"
WARNING = "Mock 모드: 저장소와 화면은 로컬 예제 자료이며 외부 링크는 가져오지 않습니다."
FAIL_REPO = "https://github.com/campdocs/mock-fail"
FAIL_MESSAGE = "Mock 모드: 작업 실패 예제를 요청했습니다."
STAGE_SECONDS = 2.2  # the progress page polls every two seconds
SCREEN_LABEL = "Mock 예제 화면"


def repo_info(url: str) -> dict:
    owner, repo = parse_github_url(url)
    return {"owner": owner, "repo": repo, "html_url": f"https://github.com/{owner}/{repo}",
            "description": REPO_DESCRIPTION, "mock": True}


def commit_history() -> dict:
    date = "2025-01-06"
    timestamp = date + "T10:00:00+09:00"
    subject = "중고장터 예제 화면과 API 추가"
    return {"count": 1, "authors": [{"name": "CampDocs Mock", "commits": 1}],
            "first": timestamp, "last": timestamp, "span_days": 1,
            "days": [{"date": date, "count": 1, "subjects": [subject]}],
            "biggest": [{"date": date, "subject": subject, "changed": 3}]}


def capture(assets: Path) -> dict:
    name = "mock_home.png"
    shutil.copyfile(FIXTURES / "mock" / name, assets / name)
    page = {"id": "p1", "file": name, "path": "/", "title": "캠퍼스 중고장터",
            "text": "안 쓰는 물건을 같은 학교 학생과 거래하세요.", "via": "start", "via_ko": SCREEN_LABEL}
    return {"info": {"ok": True, "reason": "", "stages": [], "plan": [], "leftover_processes": 0},
            "captures": [page], "network": [], "screen_source": "run", "screen_note": "", "network_count": 0}
