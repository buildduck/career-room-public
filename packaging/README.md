# CareerRoom v0.13.0 전환·배포 후보

[커리어룸 공개 소스](https://github.com/buildduck/career-room-public)에서 직접 빌드하는 방법을 설명합니다. `prepared_not_published`는 로컬에서 만든 배포 후보의 상태입니다. GitHub의 소스 ZIP은 설치용 ZIP이나 서명된 업데이트가 아닙니다.

기본 작업 경로는 Codex의 `career-room` 스킬입니다. 자료 등록·조회, 지원서 작성·검토·저장, 면접 준비를 GUI 없이 수행합니다. 웹은 자료를 일괄 가져오고 저장된 내용·구조를 확인하는 선택적 보조 화면입니다. `shared` 자료와 `personal` 자료를 구분하고 기존 나의 공간·나의 비서 데이터와 백업을 보존합니다.

배포 후보는 서로 다른 실행 환경을 지원합니다.

| 배포본 | 사용자 실행 환경 | 포함 범위 |
|---|---|---|
| `CareerRoom-skill.zip` | Python 3.11 이상과 Codex | 스킬·helper·표준 라이브러리 기반 로컬 런타임·법적 고지. GUI·웹 서버·소스 체크아웃이 필요하지 않습니다. |
| 네이티브 Mac/Windows ZIP | Codex와 해당 OS | Python·Tk가 포함된 앱과 네이티브 MCP. 사용자에게 Python 설치를 요구하지 않습니다. 생성된 스킬의 Python helper를 직접 실행할 때는 Python 3.11 이상이 필요합니다. |
| 공개 소스 ZIP | 개발·검토용 Python 환경 | 명시된 코드·스킬·화면·문서·테스트만 포함합니다. Git 이력과 사용자 DB를 포함하지 않습니다. |

설치본 빌더는 게시·OS 코드 서명·공증·원격 전송을 수행하지 않으며 기존 후보를 덮어쓰지 않습니다. 아래 배포 준비 CLI는 제품 업데이트에 Ed25519 서명을 추가하지만 OS 서명·공증과는 별개입니다. 실제 사용자 자료를 후보에 넣지 않습니다.

## 스킬만 배포하기

프로젝트 폴더에서 실행합니다. PyInstaller와 Tk는 필요하지 않습니다.

```sh
python3 build_skill.py --output /tmp/career-skill-candidate/CareerRoom-skill.zip
```

기본 출력은 `output/CareerRoom-skill.zip`입니다. `--output`에는 새 ZIP 파일명 또는 출력 폴더를 지정합니다. ZIP 루트의 `career-room/`에는 다음 파일만 들어갑니다.

- `SKILL.md`, `agents/openai.yaml`, `scripts/career_room.py`
- `scripts/runtime/`의 빌더 허용 목록: 자료·지원서·백업·전환·업데이트 도구와 `release_info.py`, `release_feed.py` 등을 포함합니다.
- `LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES.md`, `START.md`, `SKILL_RELEASE_MANIFEST.json`

매니페스트에는 버전 0.13.0, 최소 Python 3.11, 미게시 상태와 파일별 SHA256이 기록됩니다. runtime은 프로젝트 루트의 명시된 소스에서 가져옵니다. 소스 `skills/career-room/`에 런타임 복사본을 생성하지 않으며, 그 폴더에 우연히 존재하는 추가 파일도 가져오지 않습니다. 누락·빈 파일·심볼릭 링크·GUI/server import·개인 경로·인증 패턴이 있으면 출력을 만들기 전에 실패합니다. 개인정보 패턴 검사는 공개 소스 exporter와 같습니다.

설치할 때 ZIP의 `career-room/` 전체를 선택한 Codex 작업 폴더의 `.agents/skills/career-room/`에 보관합니다. 전역 스킬을 자동으로 바꾸지 않습니다. **처음 사용하는 경우에만** 실제 스킬 helper의 `setup`으로 비어 있거나 아직 없는 새 커리어룸 프로젝트를 준비합니다. 아래 경로와 입력 파일은 Codex가 실제 값으로 준비합니다.

```sh
python3 /path/to/career-room/scripts/career_room.py setup --project /path/to/new-career-project
python3 /path/to/career-room/scripts/career_room.py tools
python3 /path/to/career-room/scripts/career_room.py call --project /path/to/new-career-project --tool career_materials --input /path/to/tool-input.json
```

`setup`과 로컬 `call` 성공은 로컬 자료 접근 검증입니다. MCP 등록·Codex 신뢰·AI 실행 성공은 별도로 확인합니다.

## 기존 자료 전환

**업데이트 기능과 운영 공개키가 없는 0.12.0·0.12.1 및 이전 통합판**은 새 설치 ZIP으로 한 번 전환합니다. **운영 공개키가 탑재된 0.12.2~0.12.7**은 기존 앱·스킬의 업데이트 경로로 서명된 업데이트 ZIP을 검증·적용할 수 있습니다. 정식 게시 전 온라인 조회·다운로드는 제공되지 않으며, 일반 설치 ZIP을 업데이트 입력에 넣지 않습니다. 원본 버전별 실제 호환성은 해당 배포 후보의 인수 보고서로 확인합니다. 기존 실행 파일·자료·프로젝트를 먼저 보존하고, 진행 중인 앱·Codex 작업과 연결을 정상 종료합니다.

- 앱: 새 ZIP을 완전히 풀어 실행하고 시작 창의 **기존 자료 폴더 연결**에서 `career.sqlite3`가 있는 실제 폴더를 선택합니다. 이미 저장된 정상 연결은 재사용합니다. 런처 기본 폴더와 실제 자료 폴더는 다를 수 있습니다. CLI의 `--existing-data`가 실제 DB 폴더이며 `--data-dir`는 런처 기본 폴더입니다.
- 스킬: 새 ZIP의 helper로 아래 `diagnose → transition`을 사용합니다. 기존 전환을 `setup --data-dir`로 대체하지 않습니다. `diagnose`가 반환한 기존 `project`를 재사용하며, 등록 프로젝트가 없는 경우에만 진단이 제안한 경로를 사용합니다.

```sh
python3 /path/to/career-room/scripts/career_room.py diagnose --data-dir /path/to/actual-data
python3 /path/to/career-room/scripts/career_room.py transition --project /path/from/diagnosis --data-dir /path/to/actual-data --backup-output /path/to/backups/new-transition-0.13.0
```

`--backup-output`은 ZIP이 아닌 **새 백업 폴더**입니다. 부모 폴더는 이미 존재해야 하며 자료·프로젝트 밖이어야 합니다. 생략하면 도구가 같은 조건의 새 경로를 정합니다. 전환은 백업 파일과 DB 스냅샷을 검증한 뒤 원래 DB를 그대로 연결합니다. 운영할 두 번째 DB를 복제하거나 자료를 다시 가져오지 않습니다. 끊긴 연결·없는 DB·손상 DB를 빈 DB로 대체하지 않습니다.

성공 응답의 `data_dir`, `project`, `backup.path`, `backup.verified`, `local_access_verified`를 확인합니다. 기존 나의 비서·나의 공간·사용자 수정 스킬/규칙/설정은 보존하고 갱신 제안은 따로 남깁니다. 자료 재등록과 처음 사용 튜토리얼 반복은 필요 없습니다. `mcp_connection_verified=false`·`trust_verified=false`는 설치 실패가 아니라 아직 Codex에서 실제 확인하지 않았다는 뜻입니다. 같은 프로젝트를 다시 열고 실제 MCP의 새 실행 버전과 자료 조회를 확인합니다.

전환 후 앱은 **설정 → 버전 및 업데이트**, 스킬은 `$career-room`의 `career_update(status/check/download/prepare/apply)`를 사용합니다. MCP에 `recover` action은 없으며 복구는 helper의 `update --project <실제 프로젝트> --action recover`입니다. 서명된 업데이트 목록이 게시되기 전에는 온라인 다운로드를 완료할 수 없지만 제공받은 공식 서명 업데이트 ZIP은 검증할 수 있습니다. 사용자에게 GitHub 로그인·토큰·공개키/비밀키 입력을 요구하지 않습니다.

## 네이티브 macOS

빌드 대상 아키텍처의 새 Python 환경을 사용합니다. Mac은 Python 3.12.14 이상과 OpenSSL 3.5.8 이상을 요구하며 이전 3.12.3/3.0.13 환경은 거부합니다. 대상 OS에서 빌드합니다. 교차 빌드는 지원하지 않습니다.

```sh
python3 -m venv /tmp/career-build-venv
/tmp/career-build-venv/bin/python -m pip install 'PyInstaller==6.22.3' 'cryptography==48.0.0'
/tmp/career-build-venv/bin/python build_release.py --runtime-notices /tmp/career-runtime-notices --output /tmp/career-native-candidate
```

현재 Mac 후보용 환경은 Python 3.12.14/OpenSSL 3.5.8/Tcl·Tk 9.0입니다. `--runtime-notices` 폴더에는 [정확한 CPython 3.12.14 포함 소프트웨어 고지](https://raw.githubusercontent.com/python/cpython/v3.12.14/Doc/license.rst)를 `CPYTHON-3.12.14-NOTICES.txt`로 보관하고, `SOURCES.json`에 파일명을 키로 실제 `source` URL과 `sha256`을 기록합니다. 빌드가 원문 해시와 공식 릴리스 URL을 검증합니다. 고지가 없거나 다르면 네이티브 빌드 전에 실패합니다. 빌드는 고지를 인터넷에서 자동 다운로드하지 않습니다.

`THIRD_PARTY_LICENSES.txt`는 실제 설치 Python의 LICENSE와 정확한 릴리스 고지, 현재 Tcl/Tk 버전의 고지를 포함합니다. [Tcl 9.0](https://raw.githubusercontent.com/tcltk/tcl/core-9-0-branch/license.terms)과 [Tk 9.0](https://raw.githubusercontent.com/tcltk/tk/core-9-0-branch/license.terms)의 전체 원문·해시가 보존된 8.6 원문과 같음을 확인했으며, 출력에는 실제 9.0 버전과 출처를 표시합니다. Mac을 Python 3.14.8/Tk 8.6으로 표기하지 않습니다. Python 3.12 패키지에는 3.14 전용 Zstandard 고지를 추가하지 않습니다.

빌드·spec·dist·캐시는 `/tmp/career-package-build-*`에서 생성 후 정리합니다. Mac은 `--windowed --onedir`와 실제 아키텍처의 `--target-architecture`를 사용합니다. `CareerRoom.app`은 `ditto`로 압축해 번들 내부 심볼릭 링크를 보존합니다. ZIP 루트에 `START.md`, 프로젝트 법적 고지와 수집된 런타임 라이선스가 추가됩니다.

## 네이티브 Windows

Windows CI는 Python 3.14.8과 해당 설치본 Tcl/Tk를 사용합니다. 프로젝트의 정확한 3.14.8 고지와 설치본 LICENSE를 포함하며 Mac 버전을 적용하지 않습니다. Windows PC에서 Tk가 포함된 Python으로 실행합니다.

```powershell
py -m venv "$env:TEMP\career-build-venv"
& "$env:TEMP\career-build-venv\Scripts\python.exe" -m pip install PyInstaller==6.22.3 cryptography==48.0.0
& "$env:TEMP\career-build-venv\Scripts\python.exe" build_release.py --output dist-release
```

Windows는 `--console`로 빌드해 같은 실행 파일의 stdio MCP를 지원합니다. 일반 실행 시 콘솔 창이 보일 수 있습니다. `--windowed`는 MCP 표준 입출력을 사용할 수 없어 이 경로에 적용하지 않습니다. ZIP의 `CareerRoom/`에는 실행 파일·`_internal`·시작 안내·법적 고지가 들어갑니다. 사용자는 ZIP을 전부 풉니다. Microsoft Visual C++ 런타임 DLL은 번들에서 제외하며 필요한 경우 [Microsoft 공식 x64 런타임](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist)을 설치합니다.

## 네이티브 포함 범위와 실행 검증

```text
python build_release.py [--output ZIP파일또는폴더] [--runtime-notices 폴더] [--skip-smoke]
```

기본 출력은 `output/CareerRoom-{macos|windows}-{arm64|x86_64}.zip`입니다. 임시 소스에는 `SOURCE_FILES`, `STATIC_FILES`, `SKILL_FILES`만 복사하고 `SKILL_RUNTIME_FILES`의 소스 파일을 임시 `skills/career-room/scripts/runtime/`에 개별 복사합니다. PyInstaller `--add-data`는 정적 파일·스킬·생성된 런타임 파일을 하나씩 지정합니다. 프로젝트 전체나 원본 `skills` 폴더를 재귀적으로 넣지 않습니다.

`workspace.career_skill_files()`는 임시 런타임의 읽을 수 있는 `.py`를 사용해 전용 프로젝트에 helper와 모든 런타임을 설치합니다. frozen 모듈에 원본 `.py`가 없어도 설치할 수 있어야 합니다. 사용자 수정 파일은 소유 해시가 맞는 경우에만 갱신하며, 기존 나의 비서 호환 경로와 사용자 데이터는 유지합니다.

기본 빌드는 패키징된 런처의 `--self-test --self-test-output PATH`로 종료 코드 0과 비어 있지 않은 성공 JSON을 확인합니다. 이어 같은 실행 파일의 `--memory-connector --mcp --data-dir 임시경로`로 `initialize`, `tools/list`, `career_list(kind="applications")`, `career_materials(action="status")`를 호출합니다. 필수 도구는 부분 집합으로 검사하고 전체 도구 수를 고정하지 않습니다. 실제 호출로 `career.py`·`materials.py`의 모듈 포함 여부와 빈 저장소 조회를 검사합니다.

자체 점검은 임시 데이터만 사용하고 실제 Codex 인증을 읽지 않습니다. API 키와 Python 경로 오버라이드 환경변수는 제거합니다. 런처 자체 점검에는 로컬 HTTP 서버가 사용될 수 있지만 실제 AI·브라우저·GUI는 필요하지 않습니다. `--skip-smoke`는 결과에 `smoke: "skipped"`로 표시하며 실행 검증 완료로 취급하지 않습니다. 출력 JSON의 `runtime`과 `runtime_notice_sources`에는 실제 버전 및 고지별 출처·SHA256이 담깁니다.

결과 트리와 ZIP에서 DB·인증 파일·로그·개인 입력의 금지 경로를 검사합니다. SQLite 라이브러리는 DB 파일과 구분합니다. 패턴 검사·합성 테스트는 실제 사용자 신뢰, 로그인, AI 작성, Windows GUI 실행이나 라이선스 전체 검토를 대신하지 않습니다. 앱이 차단될 때 OS 보안 정책을 우회하도록 안내하지 않습니다.

## 공개 소스와 빌드 없는 검증

```sh
python3 packaging/export_public_source.py --output /tmp/career-public-candidate/career-room
python3 -m unittest discover -s tests -p 'test_release.py' -v
python3 -m unittest discover -s tests -p 'test_public_export.py' -v
python3 -m unittest discover -s tests -p 'test_skill_release.py' -v
python3 -m unittest discover -s tests -p 'test_skill_only.py' -v
```

공개 허용 목록에는 두 빌더, 공통 `materials.py`, 스킬 helper, 관련 테스트, 이 문서와 [처음 사용 튜토리얼](처음사용_튜토리얼.md)을 명시합니다. 내보낸 `.gitignore`도 두 패키징 문서를 포함합니다. Git 이력·개인 폴더·runtime DB·생성된 스킬 runtime 사본은 포함하지 않습니다. 소스 ZIP만 풀어 스킬 ZIP을 다시 빌드할 수 있어야 합니다.

`test_skill_release.py`는 ZIP을 소스와 무관한 폴더에 풀고 실제 helper로 setup·자료 스캔·shared/personal 가져오기·원문 조회·지원 문맥 조회를 수행합니다. GUI/server import와 소켓을 차단하고, 원문 가져오기가 개인 사실 등록이나 MCP 연결 관찰을 만들지 않는지 검사합니다. 별도 테스트는 읽을 수 있는 모듈 `.py`를 제거한 네이티브 유사 환경에서 프로젝트 스킬 설치 후 helper를 실행합니다. 실제 네이티브 빌드·Windows CI 결과는 해당 버전과 커밋의 별도 보고서로 확인합니다. 검사 명령이 있다는 이유로 진행 중인 검증을 완료로 표시하지 않습니다.

새 버전 실행 전에 기존 앱을 종료하고 자료와 백업을 보존합니다. 자료 등록·스킬 설치·설정 파일 생성은 자동 AI 분석이나 외부 지원 제출 완료를 뜻하지 않습니다.

## 관리자: 서명한 배포 후보 준비

아래는 **실행 절차**이며 0.13.0의 빌드·서명·게시 완료 기록이 아닙니다. `packaging/prepare_release.py`는 이미 빌드한 Mac·Windows·스킬 설치 ZIP을 입력받아 새 로컬 후보 폴더만 만듭니다. 네트워크·업로드·Release 생성·공개 기능이 없고 결과는 항상 `no_publish=true`, `prepared_not_published`입니다. CLI에 `--publish`나 `--no-publish` 옵션을 추가할 필요가 없습니다.

운영 비밀키와 복호화 암호는 소스 트리·배포 ZIP·CI secrets·CI artifact·로그에 넣지 않습니다. 관리자 로컬의 외부 암호화 PEM과 명시한 암호 입력원만 사용합니다. 제품과 CI 검증 환경에 포함하는 것은 **공개 검증키만**입니다. 일반 사용자에게 키를 받지 않습니다. `publisher.py`는 키 보관·진단 도구이며 빌드할 때 운영 키를 다시 생성하지 않습니다.

세 설치본의 버전·배포 ID·sequence와 내장 공개키/배포처가 같아야 합니다. 아래 예시는 이번 미게시 후보의 `index_sequence=2`이며 앱 sequence `13000`와 별개입니다. 기존 정상 목록이 있으면 그보다 큰 순번과 `--previous-index`, `--previous-signatures`를 전달합니다. 예시 경로는 실제 확인한 입력과 아직 존재하지 않는 출력 폴더로 바꿉니다. 비밀 파일은 소유자만 읽는 권한을 사용합니다.

```sh
python3 packaging/prepare_release.py prepare \
  --mac-zip /path/to/build/CareerRoom-macos-arm64.zip \
  --windows-zip /path/to/build/CareerRoom-windows-x86_64.zip \
  --skill-zip /path/to/build/CareerRoom-skill.zip \
  --source-zip /path/to/reviewed-source.zip \
  --output /path/to/new-release-candidate-0.13.0 \
  --version 0.13.0 \
  --baseline-installer darwin:arm64=/path/to/original-macos-0.12.2.zip \
  --baseline-installer win32:x86_64=/path/to/original-windows-0.12.2.zip \
  --baseline-installer darwin:arm64=/path/to/original-skill-0.12.2.zip \
  --baseline-installer win32:x86_64=/path/to/original-skill-0.12.2.zip \
  --repository buildduck/career-room-public \
  --index-sequence 2 --expires-days 90 \
  --signer careerroom-release-2026-01=/path/outside-source/signing-key.pem \
  --password-file careerroom-release-2026-01=/path/outside-source/passphrase.txt \
  --summary '기존 자료와 사용자 설정을 보존하는 0.13.0 전환 후보'
```

`--baseline-installer PLATFORM:ARCH=ZIP`은 원본 구버전 설치 ZIP을 실제로 읽어 버전·해시를 검증 기록에 연결합니다. 시험할 Windows 버전마다 추가하고, 같은 스킬 ZIP은 Mac·Windows를 각각 등록합니다. 검증 JSON을 수동 편집하지 않습니다. `--source-zip`은 선택 항목이며 검토한 공개 소스만 전달합니다. 서명 암호는 예시의 `--password-file KEY_ID=FILE` 대신 `--password-stdin-key KEY_ID` 또는 `--keychain-service KEY_ID=SERVICE`와 `--keychain-account KEY_ID=ACCOUNT`로 지정할 수 있습니다. 같은 signer에 입력원을 중복 지정하거나 암호 값을 명령행·환경변수에 넣지 않습니다. 도구가 Keychain 항목을 자동으로 만들지는 않습니다.

출력에는 설치 ZIP 3종, `CareerRoom-macos-arm64-update.zip`, `CareerRoom-windows-x86_64-update.zip`, `CareerRoom-skill-update.zip`, 목록·서명, `SHA256SUMS.txt`, `validation.json`, `CHECKLIST.md`가 들어갑니다. 준비 도구가 복사한 설치 ZIP 이름은 `CareerRoom-macos-arm64.zip`, `CareerRoom-windows-x86_64.zip`, `CareerRoom-skill.zip`입니다. 공개 소스를 전달하면 `CareerRoom-source.zip`도 포함됩니다.

`validation.json`의 실제 `checks`와 해시를 읽습니다. 목록·패키지 서명 검증과 스킬 런타임의 공개키 확인은 네이티브 실행 파일 내부 공개키 검증이나 실제 설치 성공을 대신하지 않습니다. 준비 CLI는 네이티브를 실행하지 않습니다. Windows CI·Mac 네이티브·전환·실패 복구 결과를 버전과 소스 커밋에 연결하고, 진행 중이거나 미확인인 항목을 그대로 남깁니다. Ed25519 서명은 macOS 공증·Windows 코드 서명·OS 경고 해제를 뜻하지 않습니다.


## 관리자: 실제 인수 결과까지 한 번에 대조

서명 후보를 준비한 뒤 최종 사전검사를 실행합니다. 이 검사는 네트워크·게시·서명키를 사용하지 않습니다. 파일만 맞거나 예전 버전의 테스트가 성공한 상태를 배포 준비 완료로 표시하지 않습니다.

```sh
python3 packaging/release_preflight.py \
  --candidate /path/to/release-candidate-0.13.0 \
  --mac-report /path/to/macos-production-0.12.2.json \
  --windows-report /path/to/windows-production-0.12.2.json \
  --windows-report /path/to/windows-production-0.12.6.json \
  --skill-report /path/to/macos-skill-production-0.12.2.json \
  --skill-report /path/to/windows-skill-production-0.12.2.json \
  --output /path/to/new-release-preflight.json
```

Windows 보고서는 확인할 원본 버전마다 추가합니다. 후보의 설치·업데이트·소스 ZIP, 서명 목록, 해시, 현재 허용 소스, Mac·Windows의 실제 앱 및 스킬 인수 보고서를 대조합니다. 서명·버전·해시가 틀리거나 OS별 결과가 빠지면 비영 종료하며, 이전 출력은 덮어쓰지 않습니다. 성공도 `prepared_not_published`이며 실제 무인증 온라인 다운로드 확인과 구분합니다.

각 OS의 실제 인수는 다음 CLI로 실행합니다. 해당 OS에서만 네이티브 실행이 가능하며 실제 사용자 자료 대신 임시 합성 자료를 만듭니다. 최초에 지인에게 전달한 원본 ZIP의 버전·해시를 수정하지 않습니다.

```sh
python3 packaging/verify_production_update.py --installed-zip /path/to/original-app.zip --update-package /path/to/CareerRoom-platform-arch-update.zip --report /path/to/new-native-report.json
python3 packaging/verify_skill_update.py --installed-zip /path/to/original-skill.zip --update-package /path/to/CareerRoom-skill-update.zip --report /path/to/new-skill-report.json
```

정상 교체·새 런타임 응답과 실패 주입·외부 복구를 구분해서 기록합니다. 사용자 수정 파일은 보존하고 갱신 제안본을 남기므로 일부 완료 상태가 정상일 수 있습니다. 새 MCP 연결 관측과 helper 실행 관측도 구분합니다. Windows private CI는 서명된 ZIP과 공개키만 사용하며, 운영 비밀키나 개인 DB를 받지 않습니다.

## 관리자: 승인 후 게시 순서와 고정 조회 경로

공개 소스와 서명된 설치 파일·업데이트 목록은 별도로 관리합니다. 아래 작업은 실제 배포를 결정한 경우에만 진행합니다.

1. 허용 목록으로 정제한 공개 소스를 새 Git 이력으로 준비하고 후보의 버전·해시·검증 결과를 대조합니다. 원래 비공개 개발 저장소의 이력을 복사하거나 공개 전환하지 않습니다.
2. 제품 저장소의 공개와 변경 불가 Release 사용을 승인된 범위에서 준비합니다. 버전 태그 `v0.13.0`의 Release 초안에 설치·업데이트 ZIP, 검토한 소스, 목록·서명과 해시를 모두 첨부한 뒤 검증합니다. 필수 파일이 빠진 초안을 일반 사용자용 최신 배포로 안내하지 않습니다.
3. 검증한 버전별 Release를 한 번에 게시하고 실행 파일·태그·asset을 고정합니다. 업데이트 목록의 asset URL은 `https://github.com/buildduck/career-room-public/releases/download/v0.13.0/<파일명>`입니다. 게시 후 같은 버전의 파일·태그를 덮어쓰지 않고 수정은 새 버전으로 만듭니다. CI의 만료되는 artifact URL은 제품 업데이트 주소로 쓰지 않습니다.
4. 모든 Release asset의 존재·크기·해시를 확인한 뒤 `updates` 브랜치의 `stable/release-index.json`과 `stable/release-index-signature.json`을 **같은 커밋**으로 갱신합니다. 해당 발행 시점 목록·서명은 버전 Release에도 보존합니다. 실행 파일을 게시하기 전에 새 목록부터 노출하지 않습니다.
5. 공개 후 별도 환경에서 무인증 목록 조회 → 서명/대상 검증 → 다운로드 → 적용/복구 → 원래 자료와 새 MCP 버전을 실제 확인합니다. 그전에는 일반 사용자용 온라인 업데이트의 전체 흐름을 완료했다고 보고하지 않습니다.

클라이언트는 고정 저장소의 `updates` 브랜치 커밋 SHA를 확인한 뒤 **동일한 40자리 SHA**로 두 raw 파일을 받습니다. 아래 `<동일한-40자리-SHA>`는 실제 확인한 커밋으로 바뀌며 사용자 입력 URL을 받지 않습니다.

```text
https://api.github.com/repos/buildduck/career-room-public/commits/updates
https://raw.githubusercontent.com/buildduck/career-room-public/<동일한-40자리-SHA>/stable/release-index.json
https://raw.githubusercontent.com/buildduck/career-room-public/<동일한-40자리-SHA>/stable/release-index-signature.json
```

`/releases/latest`만으로 최신 실행 파일을 결정하지 않습니다. 소스가 공개되어 있어도 공식 업데이트 목록이 없으면 404가 표시될 수 있습니다. 캐시된 배포 정보가 있어도 오류·만료·철회 상태에서는 온라인 다운로드를 허용하지 않습니다.

## 관리자: 90일 목록 갱신·철회·키 폐기

목록은 기본 90일 유효입니다. 만료 전에 검토하고 재서명하며, 만료 7일 전 갱신 여부를 확인하는 운영 기준을 둡니다. 이 문서가 자동 갱신이나 예약 작업을 만들지는 않습니다. **목록 순번만 증가시키고 앱 버전·게시된 ZIP은 그대로 유지**할 수 있습니다. 모든 갱신은 이전 목록·서명을 인증하고 더 큰 `index_sequence`를 사용해 새 출력 폴더를 만듭니다.

```sh
python3 packaging/prepare_release.py resign \
  --index /path/to/previous/release-index.json \
  --signatures /path/to/previous/release-index-signature.json \
  --output /path/to/new-index-renewal \
  --repository buildduck/career-room-public \
  --index-sequence 3 --expires-days 90 \
  --signer careerroom-release-2026-01=/path/outside-source/signing-key.pem \
  --password-file careerroom-release-2026-01=/path/outside-source/passphrase.txt
```

- `withdraw`: 위 `resign` 대신 사용하고 `--release-id <목록에 있는 실제 배포 ID>`를 추가합니다. `withdrawn_release_ids`에 철회 사실을 남깁니다.
- `revoke`: `resign` 대신 사용하고 `--revoke-key-id <실제 키 ID>`를 추가합니다. `revoked_key_ids`를 갱신하며 폐기할 키 자체가 아닌 유효한 신뢰키로 서명해야 합니다. 정상 교체는 다음 공개키를 내장한 전환본과 필요한 연결 서명을 먼저 준비합니다.

두 작업도 로컬 후보 준비뿐입니다. 검증·승인 후 목록과 서명을 `updates` 브랜치의 같은 커밋으로 게시하며 이전 철회·폐기 목록을 지우지 않습니다. 기존 사용자의 실행 코드를 원격으로 강제 되돌리거나 오프라인 사용자에게 즉시 철회를 전달할 수는 없습니다. 만료·키 폐기 중에도 기존 자료 사용을 막지 않으며, 신뢰키 유출 후 자동 복구를 보장하지 않습니다.

## 간단 PDF 안내서 생성

실제 가상 데모 화면 캡처와 해시가 일치할 때 6페이지 안내서를 만듭니다. Windows·Mac·스킬만 사용하기·기존 사용자 업데이트로 바로 이동하는 PDF 링크와 선택 가능한 요청문을 포함합니다. 개발 환경에 ReportLab과 Pretendard TTF 폰트가 필요하며 앱 런타임에는 추가하지 않습니다.

```sh
python3 packaging/build_quick_guide.py --fonts /path/to/Pretendard-fonts --output /tmp/career-guide/CareerRoom_처음사용_가이드.pdf
```

이전 PDF를 덮어쓰지 않습니다. 생성 후 실제 페이지를 렌더링해 글자·이미지·링크를 확인합니다.
