# 개발 가이드 (2인 협업)

서비스 사용법은 [README.md](README.md), 여기는 코드를 고치는 사람을 위한 안내입니다.

## 1. 설치

Linux x86_64(WSL2 포함)에서 개발합니다.

```bash
sudo apt install git curl python3 python3-venv bubblewrap socat ripgrep   # 한 번만
git clone https://github.com/madcamp-official/26w-w1-c3-01.git
cd 26w-w1-c3-01
./setup.sh
```

- `setup.sh`는 `.tools/`와 `.venv/`를 클론 폴더 안에 만듭니다. 클론(또는 `git worktree`)마다 한 번씩 실행합니다.
- `bubblewrap이 user namespace를 만들 수 없습니다`가 나오면 [README의 문제 해결](README.md#7-문제가-생겼을-때)을 봅니다.
- `claude` CLI 로그인은 실제 AI로 생성해 볼 때만 필요합니다. 설치와 테스트에는 필요 없습니다.

## 2. 로컬 실행

```bash
CAMPDOCS_ACCESS_CODE=dev-code ./run.sh      # http://127.0.0.1:8800/
```

- 결과와 설정은 클론 폴더의 `data/`에 쌓이며 커밋되지 않습니다.
- 두 클론을 동시에 띄우려면 한쪽에 `CAMPDOCS_PORT=8801`을 붙입니다.
- 코드를 고치면 `Ctrl+C` 후 다시 실행합니다(자동 새로고침 없음).
- `run.sh`만 실행하면 **실제 Claude를 부르고 구독 사용량을 씁니다.** 개발 중에는 아래 mock 모드를 쓰세요.

## 3. Claude 없이 개발하기 (mock)

```bash
CAMPDOCS_AI_PROVIDER=mock CAMPDOCS_DATA_DIR="$PWD/data/mock" CAMPDOCS_ACCESS_CODE=dev-code ./run.sh
```

`./setup.sh`는 필요하지만 `claude` CLI와 로그인은 필요 없습니다. 화면 위에 "Mock 모드" 안내가 보이면 적용된 것입니다.

| 항목 | mock 모드의 동작 |
|---|---|
| AI | `tests/fake_claude.py`가 고정된 답을 돌려줍니다. `CAMPDOCS_CLAUDE_CMD`는 쓰지 않습니다. |
| 저장소 | 입력한 GitHub 주소는 형식만 확인하고 받지 않습니다. 항상 `tests/fixtures/repos/react-express`를 분석합니다. |
| 실행·캡처 | 프로젝트를 실행하지 않고 예제 화면 1장을 씁니다. |
| 배포·시연 영상·노션·대화 공유 링크 | 가져오지 않습니다. 올린 녹화에서 화면을 뽑지도 않습니다. |
| 문서 생성 | 실제와 같이 Markdown·PDF·ZIP을 만듭니다(Chromium 사용). |

실패 화면 확인:

- 작업 실패: 저장소 주소에 `https://github.com/campdocs/mock-fail`을 넣습니다.
- AI 실패: `CAMPDOCS_MOCK_AI_MODE=fail`(또는 `quota`, `malformed`)을 붙여 실행합니다. 기본값은 `ok`입니다.

주의:

- 값은 `claude`(기본값) 또는 `mock`입니다. 다른 값이면 서버가 시작되지 않습니다. 변수를 빼면 실제 Claude를 부릅니다.
- mock에서 만든 작업은 실제 모드에서 결과물을 추가할 수 없고, 반대도 같습니다. 위 명령처럼 데이터 폴더를 나누면 섞이지 않습니다.
- 하루 생성 횟수 제한(20회)은 mock에도 적용됩니다. 필요하면 `CAMPDOCS_DAILY_LIMIT=200`을 붙입니다.
- 저장소 분석·격리 실행·캡처를 고칠 때는 mock으로 확인할 수 없습니다. 아래 전체 테스트를 돌리세요.

## 4. 테스트

### 빠른 테스트 (CI와 동일, 1분 이내)

```bash
cd tests
CAMPDOCS_CLAUDE_CMD=false ../.venv/bin/python -m unittest test_unit test_v2 test_review test_mock_provider test_capture_timeout.GuardTests
```

Claude 로그인과 비밀키 없이 돌고, 외부 저장소를 받거나 실행하지 않습니다. Chromium이 필요하며(`./setup.sh`가 설치), Railpack이 없으면 테스트 1개가 건너뜁니다.

### 전체 테스트 (로컬 전용, 약 8분 이상)

격리 실행(srt)과 Chromium으로 끝까지 돌립니다. `./setup.sh`가 끝나 있어야 하며, 예제 프로젝트의 패키지를 내려받으므로 인터넷이 필요합니다.

```bash
cd tests
../.venv/bin/python -m unittest test_unit test_v2 test_review test_mock_provider test_capture_timeout test_e2e test_e2e_v2
```

`campdocs/`의 실행·캡처·격리 코드(`runner.py`, `sandbox.py`, `runplan.py`, `runtimes.py`, `capture*.py`, `worker.py`)나 `setup.sh`를 바꾸면 PR 전에 돌립니다. CI는 이 부분을 검증하지 않습니다.

## 5. 브랜치와 Pull Request (GitHub Flow)

`main`은 항상 실행 가능한 상태로 두고, 직접 커밋·푸시하지 않습니다.

1. 최신 `main`에서 브랜치를 만듭니다.

   ```bash
   git switch main && git pull --ff-only
   git switch -c feat/짧은-설명        # feat/, fix/, chore/, docs/
   ```

2. 작게 커밋하고 푸시한 뒤 PR을 엽니다.

   ```bash
   git push -u origin HEAD
   gh pr create --base main            # 또는 GitHub 웹
   ```

3. CI(`CI / test`)가 통과하고 **상대 팀원이 승인**하면 병합합니다. 병합 후 브랜치를 지웁니다.
4. 작업 중 `main`이 앞서가면 `git fetch origin && git merge origin/main`으로 맞춥니다. 같은 파일을 동시에 크게 고치지 않도록 시작 전에 알려 주세요.

병합은 배포가 아닙니다. CI는 아무것도 배포하지 않습니다.

### 저장소 설정 (관리자 권한으로 한 번)

위 규칙은 설정하지 않으면 강제되지 않습니다. GitHub **Settings → Branches(또는 Rules)** 에서 `main`에 다음을 켭니다.

- Require a pull request before merging, 승인 1명
- Require status checks to pass: `test` (CI가 한 번 실행된 뒤에 목록에 나타납니다)
- Force push와 브랜치 삭제 금지

## 6. 커밋하면 안 되는 것

`.env`, 토큰·API 키, Claude 인증 정보, `data/`, `.tools/`, `.venv/`. CI에는 저장소 비밀값을 추가하지 않습니다.
