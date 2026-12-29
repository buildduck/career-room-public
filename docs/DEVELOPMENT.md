# 개발과 검사

커리어룸 0.13.0 개발 소스는 Python 3.11 이상으로 실행합니다. 소스 실행과 네이티브 설치본, 서명된 업데이트는 각각 별도로 검증합니다. 가상 자료부터 확인하려면 [웹 데모 안내](DEMO.md)를 읽어 주세요.

## 스킬만으로 시작하기

0.13.0의 `career_experience_catalog`는 준비·조각 조회·Codex 정리 결과 검증과 기록·목록·상세·문맥 조회·수정·병합·분리·되돌리기·Markdown 내보내기를 지원합니다. 웹과 스킬은 같은 `experience_catalog.py`를 사용합니다. 원본 memories와 문서는 유지하고, 대표경험·연결·라벨·변경 이력을 별도 기록합니다. 공유 범위, 최신 정정, 요청 중복·동시 수정 검사는 모든 경로에 적용됩니다. 목록은 페이지로 조회하며 지도는 표시량만 제한하고 전체 자료를 검색할 수 있습니다.

새 백업은 `career-room-backup/3`이며 `/1`·`/2`도 읽습니다. 대표경험의 Markdown·사용자가 수정한 파일·충돌 시 생성한 `.incoming` 파일을 함께 보존합니다. 코드 수정 후 기존 EXE가 자동으로 바뀌지는 않으므로 운영체제별 새 배포본 검증을 별도로 진행해야 합니다.

스킬 ZIP에는 Python 표준 라이브러리 실행 도구가 포함됩니다. **Python 3.11 이상과 Codex**가 필요하며, 네이티브 앱·웹 서버·별도 API 키는 기본 자료 등록과 작성 연결의 필수 조건이 아닙니다. AI 작성은 Codex가 수행합니다.

소스를 내려받았다면 [README의 시작 방법](../README.md#내-자료로-시작하기)에 따라 `skills/career-room/scripts/career_room.py`를 직접 실행할 수 있습니다. 별도 스킬 ZIP이 있다면 처음 설치할 작업 폴더의 `.agents/skills/career-room/`에 풀고, 그 작업 폴더를 Codex에서 열어 준비 요청을 보냅니다. 아래는 Codex가 실행할 명령 계약입니다. `<skill-dir>`는 처음 설치한 `career-room` 스킬 폴더입니다. 사용자는 명령 입력이나 JSON 편집 없이 요청만 보내며, Codex가 실제 경로와 입력 파일을 준비해 호출 결과를 확인합니다.

```text
python3 <skill-dir>/scripts/career_room.py setup --project <new empty CareerRoom folder> [--data-dir existing data folder]
python3 <skill-dir>/scripts/career_room.py call --project <project> --tool <name> --input <JSON args file>
python3 <skill-dir>/scripts/career_room.py backup --project <project> --output <new backup ZIP path>
python3 <skill-dir>/scripts/career_room.py restore --project <project> --input <existing backup ZIP path>
```

`setup`의 `--project`는 새 전용 프로젝트 경로입니다. 처음 스킬을 설치한 작업 폴더 안에 비어 있거나 아직 없는 **커리어룸** 하위 폴더를 준비할 수 있습니다. 스킬 설치로 파일이 생긴 일반 작업 폴더 자체를 대상으로 지정하면 거부됩니다. 이미 연결된 커리어룸은 재사용합니다.

`setup`은 새 프로젝트의 `.agents/skills/career-room/`에 스킬과 전체 실행 도구를 복사하고, 그 프로젝트에 로컬 MCP·훅·규칙을 준비합니다. 준비 결과의 `project` 경로를 Codex에서 열어 이후 요청을 이어갑니다. `--data-dir`는 기존 데이터 폴더를 연결할 때 사용합니다. 기존 **나의 비서** 프로젝트와 원래 데이터를 보존하며 전역 스킬·Codex 설정을 수정하지 않습니다. 사용자가 이미 수동으로 사용자 공통 위치에 설치한 스킬도 호출할 수 있으며, 이 경우에도 새 프로젝트 안에서만 준비합니다.

`call`은 웹과 MCP 재연결을 기다리지 않고 동일한 도구를 직접 호출합니다. MCP와 같은 검증과 처리 결과 기록(receipt)을 사용합니다. 입력 JSON 파일은 도구의 현재 스키마에 맞춰 Codex가 작성합니다. 예를 들어 `career_materials`의 상태 조회 입력은 `{"action":"status"}`입니다. 설정 생성·실제 호출·저장·프로젝트 신뢰·훅 승인을 각각 확인합니다.

| `career_materials` action | 용도 |
| --- | --- |
| `status` | 자료 준비 상태 확인 |
| `list` | 저장된 자료 목록 조회 |
| `read` | 선택한 자료의 원문·내용 조회. 개인 원문은 명시 요청에 따른 `include_personal: true`가 필요 |
| `scan` | 사용자가 명시한 `folder` 안의 후보 확인. 반환된 `scan_id`를 다음 가져오기에 사용 |
| `import` | 해당 조회의 `scan_id`, 선택한 상대 경로 `paths`, `shared` 또는 `personal` 범위를 지정해 가져오기 |
| `profile` | 사용자가 제공한 기본 정보 필드 저장 |

다른 폴더 조회로 목록이 바뀌면 이전 `scan_id`의 가져오기는 거부됩니다. 의도한 폴더를 다시 조회하고 새 `scan_id`와 선택 경로를 사용합니다. 개인 원문 읽기에 `include_personal: true`를 사용해도 취업 활용 범위가 `shared`로 바뀌지는 않습니다.

자료 가져오기는 기존의 크기·개수·경로 제한이 있는 안전한 가져오기 도구를 사용합니다. 전체 디스크를 자동 탐색하지 않습니다. 파일의 주장을 검증된 개인 사실로 자동 등록하지 않으며, 출처·확인 시점·본인 역할·한계를 검토한 뒤 활용합니다. `personal` 자료는 커리어 근거에서 제외됩니다.

자료 등록 → 공고·문항에 맞는 `career_context` 조회 → 작성 → 독자 관점 검토 → 문항별 저장 → 필요한 문항 수정 → 실제 제출본 보관 → 면접 준비·연습이 스킬의 주 흐름입니다. 저장 성공 응답의 `copy_ready_markdown`을 그대로 전달합니다. 해당 문항의 최종 본문과 줄바꿈은 보존하고 제목·분량·검토 설명은 본문 코드 블록 밖에 둡니다. 제출본과 연습 발언은 새 경력 사실과 구분합니다.

백업·복원은 GUI 없이 실행합니다. 연결된 MCP의 `career_backup(action=export|restore, path=실제 ZIP 절대 경로)`를 우선 사용하며 MCP가 없으면 위 helper 명령을 사용합니다. 백업 응답은 ZIP `path`·`sha256`·`manifest`, 복원 응답은 `added`·`backup_version`·`created_at`입니다. 출력 ZIP의 부모 폴더는 이미 존재해야 하며 도구 자체는 폴더를 자동 생성하지 않습니다. 백업에는 shared와 personal의 등록된 원문 텍스트·지원 기록이 함께 포함되며 원래 폴더의 자료 파일 자체·앱·스킬은 별도로 보관합니다. 기존 ZIP·링크를 덮어쓰지 않고, 복원은 기존 ID와 내용·범위를 보존하며 빈 기본 정보만 보충합니다. 미완료 AI 요청은 자동 재실행하지 않고 기기 연결 확인·연습 바인딩·런타임 소유권도 옮기지 않습니다. 실제 자료 DB가 없으면 새 DB를 만들지 않습니다.

출력본 회수에는 검증한 `.career-room-project.json`의 실제 `data_dir`와 저장 응답의 `path`를 사용합니다. 새 지원서·제출본·면접 출력은 실제 등록된 커리어룸 프로젝트의 `지원기록/`에 저장합니다. 이전 `<data_dir>/나의 비서/지원기록/` 파일은 보존하고, 과거 결과는 저장 응답의 실제 `path`로 확인합니다. `자료/`에 가져온 원문이 자동 내보내진다고 가정하지 않습니다.

대표경험 정리는 진술·근거 지문이 새로 생기거나 바뀐 항목만 기본 분석하며, `prepare(full=true)`는 명시적인 전체 재분석입니다. `same/separate/review`를 구조화해 연결을 결정하고, 불확실한 이전 형식은 보류합니다. 작성 제외는 원문·진술·라벨·저장 근거에 공통 적용하며 혼합 문서는 허용 인용만 제공합니다. 화면의 페이지 제한은 전체 관계·추천 신호의 집계 제한이 아닙니다. Markdown은 소유 DB 트랜잭션의 커밋 이후 경험별 잠금과 최신 스냅샷으로 생성합니다. 복원에서 현재 소속·정정·제외와 충돌하는 분기 기록은 보류하고 기존 선택을 유지합니다. 수치·역할·부정 표현 자동 검사는 제한된 모순 검사이며 실제 사실이나 모든 문장 의미의 검증은 아닙니다.

## 이전 Codex 대화 가져오기

웹의 **내 자료 → 자료 가져오기 → 이전 Codex 대화**와 로컬 도구 `career_codex_history`가 같은 엔진을 사용합니다. AI나 웹 서버 없이 스킬의 helper `call`로도 실행합니다. `projects → scan → read → import` 순서이며 프로젝트와 항목 선택 없이 전체 계정의 대화를 자동 등록하지 않습니다. `scan`은 사용자 메시지를 찾는 기능이며 내용이 경력에 유용한지는 Codex와 사용자가 확인합니다.

현재 로컬 `$CODEX_HOME`(기본 `~/.codex`)의 `state_<번호>.sqlite` 메타데이터 또는 세션 목록·JSONL을 읽습니다. 이는 Codex의 공개 기록 내보내기 API가 아니므로 향후 내부 형식이 바뀌거나 로컬 기록이 없으면 읽지 못할 수 있습니다. 로그인·인증 파일은 읽지 않습니다. 대화 원본·프로젝트 목록은 수정하지 않고 등록 자료는 출처·시각·해시와 함께 별도 보관합니다. 기본 범위는 개인 보관이며 작업 요청을 완료된 개인 성과로 확정하지 않습니다. 스캔 한도와 형식·읽기 오류는 응답에 표시합니다.

`POST /api/codex-history`는 기존 웹 토큰·Host/Origin 검사를 사용합니다. 스캔은 명시 요청 때만 실행하고 `/api/state`나 주기 갱신에서 과거 원문을 탐색하지 않습니다. `codex_history_scan`의 기기별 경로·스캔 상태는 백업에서 제외하며 선택해서 가져온 `career_documents`는 백업합니다.

테스트는 임시 `CODEX_HOME`과 합성 JSONL만 사용합니다. 테스트에서 실제 Codex 프로젝트 열기·추가를 호출하지 않습니다. 프로젝트 열기는 모의 응답으로 검사해 테스트 폴더가 사용자의 프로젝트 목록에 남지 않게 합니다.

## 선택 GUI와 소스 실행

네이티브 배포 앱에는 Python 런타임이 포함됩니다. 소스 실행에는 Python 3.11 이상이 필요하며 Tk 런처는 Tkinter와 데스크톱 환경도 필요합니다. 웹은 폴더 자료 가져오기와 저장된 이력·경험·증빙·구조 및 결과 조회를 위한 선택 화면입니다.

```sh
python3 launcher.py --product career
python3 server.py --product career --port 8765 --data-dir "개인보관폴더"
```

`career`는 기본 제품입니다. 서버 실행 후 `http://127.0.0.1:8765`를 엽니다. `launcher.py`는 Tk GUI이며 `--port` 옵션이 없습니다. 기존 나의 공간 화면은 **같은 데이터 폴더**로 실행합니다.

```sh
python3 launcher.py --product space --data-dir "개인보관폴더"
python3 server.py --product space --port 8765 --data-dir "개인보관폴더"
```

같은 포트를 사용하는 두 서버는 동시에 실행하지 않습니다. 제품 선택은 화면을 구분하며 데이터 이전·삭제를 뜻하지 않습니다.

## 경험 지도 스타일 빌드

경험 지도는 `materials_map.py`의 메타데이터와 `static/experience-map.js`를 사용합니다. `POST /api/materials/map`은 기존 웹 인증을 유지하며, 위치·중요도·사용자 연결을 settings에 저장합니다. 원문·프로필·개인 사실은 변경하지 않습니다. 개인 범위는 명시적으로 선택해야 표시합니다. 기본 화면은 묶음 중심이며 원문 폴더는 선택하거나 펼쳐 볼 수 있습니다.

이미 컴파일한 `static/experience-map.css`를 배포하므로 앱 실행에 Node.js가 필요하지 않습니다. CSS를 변경할 때만 `ui/`에서 `npm ci && npm run build`를 실행합니다. 공식 Tailwind CSS·CLI 4.3.3을 고정하며 전역 Preflight와 CDN은 사용하지 않습니다.

## 업데이트 배포와 복구

`release_info.py`가 앱·스킬·실제 MCP의 버전, 배포 ID, 도구 계약, 자료 형식을 함께 정의합니다. `updates.py`는 서명 ZIP 검증·준비·일관된 SQLite 복구 지점·전체 코드 교체·실행 검사·복구를 담당합니다. 현재는 자료 형식 1 사이의 호환 업데이트만 허용하며, 미구현 마이그레이션이 필요한 배포는 실행 전에 차단합니다. `update_guard.py`는 자료 폴더와 설치 경로 양쪽의 실행 잠금을 검사합니다. 임시 런타임 잠금에는 개인 자료를 저장하지 않습니다.

`TRUSTED_UPDATE_KEYS`에는 Ed25519 운영 공개키가, `OFFICIAL_RELEASE_REPO`에는 공개 저장소가 설정되어 있습니다. 업데이트 목록은 서명과 배포 검증을 거쳐 별도로 게시합니다. 개인키는 저장소·배포본·로그·전역 설정에 넣지 않습니다. 서명 없는 ZIP이나 임의 공개키를 사용자 화면에서 신뢰하도록 추가하지 않습니다. GitHub Releases 조회는 비동기·24시간 캐시이며, 오프라인 공식 ZIP도 동일한 서명 검증을 거칩니다. 온라인 피드 실패는 자료 작업을 막지 않습니다.

```sh
python packaging/build_update.py --input 배포후보.zip --output 공식업데이트.zip --signing-key /안전한외부경로/서명키.pem --key-id 공식키ID --summary "변경 요약"
```

빌더는 정확한 manifest 바이트에 서명하고 전체 파일의 크기·SHA256·내부 링크를 기록합니다. 테스트는 임시 키로 수행하며 `--allow-untrusted-test-key`는 배포용 서명·실행 우회가 아닙니다. 운영 신뢰 저장소와 맞지 않는 키는 일반 빌드에서 거부합니다. 앱 코드 서명·공증은 ZIP 전자서명과 별도입니다.

독립 `update_runner.py`와 외부 복구 파일은 코드 교체 대상 밖에 남습니다. 앱·MCP가 사용 중이면 최대 60초 대기 후 보류하고 재시도할 수 있습니다. 두 디렉터리 이동 사이에 종료돼도 외부 복구 파일은 실행 가능합니다. 자료·정정·설정은 업데이트 서버로 보내지 않습니다. 기존 사용자용 합치기 복원과 업데이트 스냅샷을 혼용하지 않습니다. 복구는 이전 코드를 되돌리며 새 사용자 쓰기가 있으면 현재 자료와 두 버전을 보존하고 수동 확인 상태로 멈춥니다.

스킬은 `career_room.py update --project <현재 프로젝트> --action status|check|prepare|download|apply|recover`를 사용합니다. prepare는 `--package`, apply는 실제 `--transaction`이 필요합니다. 대화형 MCP의 `career_update`도 같은 엔진을 사용하며, MCP가 유지되는 동안 교체하지 않습니다. 적용 후 실제 새 MCP lease·배포 ID·자료 경로가 일치해야 현재 연결 버전 확인으로 표시합니다. 종료된 MCP의 과거 호출 기록은 현재 연결 성공이 아닙니다. 소스 체크아웃은 updater에서 제외하며 Git 변경을 덮어쓰지 않습니다.

## 검사

전체 검사에는 Node.js와 업데이트 검증용 Python 패키지 `cryptography`가 필요합니다. 프로젝트 가상환경에서 `python3 -m pip install cryptography==48.0.0`을 실행하세요. 변경 범위에 맞춰 검사합니다. 문서·튜토리얼만 수정했다면 JavaScript 문법과 튜토리얼의 표시·복사·Markdown 내려받기를 먼저 확인합니다.

```sh
node --check static/tutorial.js
python3 -m unittest discover -s tests -v
python3 launcher.py --self-test
python3 demo.py --port 8770
```

선택 브라우저 검사는 설치된 Google Chrome과 Node.js, Node에서 불러올 수 있는 Playwright를 사용합니다. UI 스타일용 `ui/` 의존성에는 Playwright가 없습니다. 다음 예시는 macOS 또는 Linux의 별도 임시 폴더에 테스트 도구를 설치합니다. 공고 추천 검사는 로컬 서버와 가상 입력으로 검색·저장·재시작까지 확인합니다.

```sh
tools_dir="$(mktemp -d)"
npm install --prefix "$tools_dir" playwright
export NODE_PATH="$tools_dir/node_modules"
CAREER_FRONTEND_BROWSER=1 python3 -m unittest discover -s tests -p 'test_codex_frontend.py' -v
CAREER_JOURNEY_BROWSER=1 python3 -m unittest discover -s tests -p 'test_career_journey_browser.py' -v
```

브라우저 검사를 제외한 결과는 실제 브라우저 검증으로 보고하지 않습니다. 합성 데모·CI 통과도 실제 Windows PC의 설치·로그인·신뢰·클립보드 검증과 구분합니다.

GitHub의 [소스 검사](../.github/workflows/source-checks.yml)는 각 환경에서 공개 파일을 다시 추출하고 JavaScript 문법을 확인합니다. 서명된 업데이트와 스킬 검증에는 macOS 또는 Windows가 필요합니다. Linux에서 위 전체 명령을 직접 실행하면 운영체제를 확인하는 일부 테스트가 실패합니다.

- macOS에서 `test_updates.py`, `test_skill_update_probe.py`, `test_update_packaging.py`를 실행합니다. macOS의 `ditto`로 앱 루트 구조도 확인합니다.
- 나머지 모듈은 Linux에서 검사합니다.
- Windows에서는 다른 환경에서 건너뛴 파일 선택기 컴파일과 복구 명령 실행을 확인합니다.

이 검사는 설치 파일이나 업데이트를 게시하지 않습니다. Windows·macOS의 실제 실행 파일은 별도 환경에서 확인해야 합니다.

## 배포 파일 만들기

Mac과 Windows는 각 운영체제에서 빌드합니다. 앱 코드와 스킬 실행 도구는 허용 목록으로 복사하고, 네이티브 실행 파일에는 Python 런타임과 필요한 자산을 포함합니다. 스킬 ZIP은 GUI 없이 동작하도록 표준 라이브러리 실행 도구와 스킬 파일을 함께 포함해야 합니다.

```sh
python3 -m pip install PyInstaller==6.22.3 cryptography==48.0.0
python3 build_release.py --output dist-release
```

Windows 네이티브 배포본은 Microsoft 런타임 DLL을 포함하지 않습니다. 누락 메시지가 나오면 [Microsoft 공식 x64 런타임](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist)을 설치합니다. CI 환경에 런타임이 있다는 사실로 새 PC에서의 실행을 보장하지 않습니다.

## 변경 제안

재현 방법·기대 동작·실제 결과를 설명하고 개인 자료 대신 가상 문항과 답변을 사용합니다. 로그·스크린샷·백업에서 개인정보와 인증 값을 제거합니다. 기존 자료·정정 이력·제출본을 보존하고 공개 소스는 비공개 Git 이력을 제외한 새 허용 목록 묶음으로 준비합니다. [공개 전 검토](PUBLICATION.md)를 참고하세요.


## 자료 의미 기반 강점·직무 제안

`career_keywords`는 단어 사전으로 후보를 추출하지 않습니다. 네이티브 Codex는 `extract → chunk(0..total-1) → record`로 모든 자료 조각을 읽고 직접 의미를 분석합니다. 정확한 인용 검증과 전체 처리 후 `ready` 전환은 공통 `career_keywords.py`가 담당합니다. 사용자 선택은 별도 `save`로 보존하며 제안을 경력 사실로 등록하지 않습니다.

GUI의 `/api/career-keywords`에 `action=analyze,request_id`를 보내면 기존 Codex App Server에 전용 구조화 분석을 요청합니다. 기존 로그인과 설정된 모델을 사용하며 모델을 임의 대체하거나 별도 유료 API로 넘어가지 않습니다. 웹 검색·도구·MCP·훅은 이 임시 분석 프로세스에서 비활성화합니다. 일반 웹 채팅·지원서 생성 API는 계속 비활성 상태입니다. `action=analysis,analysis_id`에서 진행과 결과를 조회하며, 전체 원문이나 결과를 `/api/state`에 넣지 않습니다.

개인 보관·과거 정정·공고·모의 답변·AI 작성물은 입력에서 제외하고, 중복 자료는 통합합니다. 16,000자 문단 조각을 약 22,000자 묶음으로 나누어 전부 처리하고, 미처리나 실패를 완료로 바꾸지 않습니다. 자료가 바뀌면 이전 근거를 무효화합니다. 형식·인용 수정 호출은 조각당 최대 한 번이며, 권한 변경·저장 실패는 모델 재호출로 우회하지 않습니다. 복원한 미완료 분석은 오류/재시도 상태로 보관하고 자동 실행하지 않습니다.


## 선택 키워드 → 실제 공고 탐색

`career_discovery.py`의 공통 계약을 사용합니다. GUI `POST /api/career-discovery`는 `start(request_id,keyword_revision)`, `get`, `status(discovery_id)`만 허용하며 상태 조회는 검색을 실행하지 않습니다. 웹의 기존 지원서 생성·평가·채팅 API는 계속 비활성입니다.

네이티브 `career_discover`는 `prepare → Codex 검색·개별 공고 읽기 → record`로 웹 없이 동작합니다. 검색 문맥에는 저장된 우선/보통 키워드와 등록 사이트의 공개 origin만 포함합니다. 이름·연락처·이력서 원문은 검색 프롬프트에 제공하지 않습니다. GUI는 기존 ChatGPT 로그인과 설정 모델, 공개 웹 검색을 사용하며 별도 유료 API로 전환하지 않습니다.

모델이 반환한 주소만으로 저장하지 않습니다. GUI는 App Server의 실제 `webSearch/openPage` 이벤트 주소를 참고하고 미열람 후보는 별도 확인 단계로 보냅니다. 네이티브는 Codex가 실제 연 주소를 넘깁니다. 이벤트 기록과 원문 검증은 구분하며, 이벤트 주소 누락만으로 전체 검색을 실패시키지 않습니다. 양쪽 모두 `job_pages.py`가 최대10개 공개 페이지를 제한적으로 읽어 마감·기간 경과·HTTP 제한과 회사·직무 제목·원문 인용을 검사합니다. 공개 DNS 전체 검사 후 해당 IP로 TLS 연결을 고정하며 각 redirect도 재검사합니다. 인증·쿠키·프록시·JavaScript 실행 없이 최대4개 동시 요청, 페이지1MiB·읽기15초·연결8초·redirect3회입니다. 읽지 못하거나 인용을 대조하지 못한 후보는 추천으로 만들지 않고 notes에 이유를 남깁니다. 인용 대조는 일반 공백 및 눈에 보이지 않는 조판 문자 U+200B/U+2060/U+FEFF만 양쪽에서 제거합니다. 글자·숫자·문장부호와 인용 내용은 바꾸지 않습니다. 이 검사는 사이트의 채용 상태를 독립 보증하지 않습니다. GUI는 실제 날짜·직무 일반명·신입/경력 무관/인턴 검색과 현재 공식 채용 목록을 우선합니다. 첫 검색의 원문 대조 후 기본 조건 일치 공고가 없으면, 제외 주소·확인 실패 사유를 전달해 다른 공개 출처를 최대 한 차례 더 찾습니다. 조건은 완화하지 않으며 확인 필요·조건 불일치 후보는 보존해 구분합니다. 최대 두 검색 회차이며, 회차당 미열람 후보 재확인은 최대 한 번입니다. 상태 조회·새로고침으로 모델 호출을 추가하지 않습니다.

중복 시작은 기존 요청을 반환하고, 같은 요청 ID의 다른 입력은 충돌입니다. URL의 추적 쿼리만 제거해 중복을 합칩니다. 기존 사용자가 수정한 공고 본문과 숨김 상태는 유지하고 추천 메타데이터만 추가합니다. 키워드 revision이 달라지면 오래된 추천으로 표시합니다. 새 공고는 짧은 원문 인용과 원본 링크를 보존하며 AI 평가 점수·합격 확률을 만들지 않습니다. 백업/재시작의 미완료 요청은 error로 보존하며 모델을 자동 재실행하지 않습니다.

실제 검색은 [Codex web search 설정](https://learn.chatgpt.com/docs/config-file/config-basic)과 [App Server](https://learn.chatgpt.com/docs/app-server)를 사용합니다. 등록된 [Greenhouse](https://docs.greenhouse.io/job-board.html)/[Lever](https://github.com/lever/postings-api) 공식 소스 갱신 기능은 유지합니다. 사람인·잡코리아·원티드를 계약 없이 전량 수집하는 구현은 아니며 공개 검색/접근 가능한 개별 페이지 범위로 한정합니다.

### 경력·희망 조건을 반영하는 추천

`career_fit.py`는 settings의 추천 조건 CAS/요청 중복 방지, 명시된 총경력 참고, 최소 검색 문맥, 원문 근거 기반 비교를 공유합니다. `career_discover`와 HTTP의 `preferences`/`save_preferences` 계약이 같습니다. 검색 시작 시 조건·서명을 고정하며 이후 키워드/프로필/자료 정정은 이전 추천을 stale로 표시합니다. HTTP 상태 조회는 원문을 다시 분석하지 않습니다. 모델은 JSON `requirements`에 career(track,min_months,quote), role/location(fit,quote)를 반환합니다. 서버는 독립 조회한 원문과 인용·경력 수치를 대조해 eligibility match/check/mismatch를 저장하고 재정렬합니다. 이전 requirements 없는 결과는 미검토이며 조용히 적합 판정하지 않습니다. 네이티브 구형 record 입력은 미검토로 호환합니다. 검색에는 필요 최소 경력개월·직무·시도 단위 희망 지역만 전달하며 원문 이력/주소/이름/연락처는 전달하지 않습니다. 회사 페이지의 전체 자격·관련 경력 인정 여부까지 자동 검증한 것은 아닙니다.
