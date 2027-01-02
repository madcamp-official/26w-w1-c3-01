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

### `CAMPDOCS_AI_PROVIDER=mock` — 아직 쓸 수 없음

```bash
CAMPDOCS_AI_PROVIDER=mock CAMPDOCS_ACCESS_CODE=dev-code ./run.sh
```

이 모드는 `feat/mock-provider` 브랜치에서 구현 중입니다. **`main`에 병합되기 전에는 이 변수가 무시되고 실제 Claude가 호출됩니다.**
병합하는 PR에서 이 절의 "아직 쓸 수 없음"을 지우고 실제 동작에 맞게 고칩니다.

### 지금 되는 방법 — 테스트 대역

```bash
CAMPDOCS_CLAUDE_CMD="python3 $PWD/tests/fake_claude.py" CAMPDOCS_ACCESS_CODE=dev-code ./run.sh
```

- Claude 대신 `tests/fake_claude.py`가 고정된 형식의 답을 돌려줍니다. 문장 내용은 가짜입니다.
- AI 실패 상황은 `FAKE_CLAUDE_MODE=fail`(또는 `quota`, `slow`, `malformed`)을 함께 붙여 확인합니다.
- AI만 대역입니다. GitHub에서 저장소를 받고, 화면이 필요한 결과물은 그 저장소 코드를 격리 환경에서 실행합니다. 믿을 수 있는 저장소로 시험하세요.

## 4. 테스트

### 빠른 테스트 (CI와 동일, 1분 이내)

```bash
cd tests
CAMPDOCS_CLAUDE_CMD=false ../.venv/bin/python -m unittest test_unit test_v2 test_review test_capture_timeout.GuardTests
```

Claude 로그인과 비밀키 없이 돌고, 외부 저장소를 받거나 실행하지 않습니다. Railpack이 없으면 테스트 1개가 건너뜁니다.

### 전체 테스트 (로컬 전용, 약 8분 이상)

격리 실행(srt)과 Chromium으로 끝까지 돌립니다. `./setup.sh`가 끝나 있어야 하며, 예제 프로젝트의 패키지를 내려받으므로 인터넷이 필요합니다.

```bash
cd tests
../.venv/bin/python -m unittest test_unit test_v2 test_review test_capture_timeout test_e2e test_e2e_v2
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
