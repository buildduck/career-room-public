# 커리어룸 · CareerRoom

**자소서를 쓸 때마다 예전 프로젝트 폴더를 다시 뒤지지 않도록.**

커리어룸은 이력서와 프로젝트 기록을 내 컴퓨터에 모으고, 같은 경험을 설명하는 자료를 원문과 연결합니다. 공고와 문항을 Codex에 건네면 저장한 기록을 근거로 답변을 쓰고 면접을 연습할 수 있어요.

[가상 자료로 체험하기](docs/DEMO.md) · [개발 안내](docs/DEVELOPMENT.md) · [English](#english) · [Apache-2.0](LICENSE)

![커리어룸의 내 자료 화면. 가상의 예약서비스 프로젝트에서 맡은 일과 원문을 확인하는 예시](docs/images/profile-import.png)

## 1분 데모

Python 3.11 이상이 있으면 시작할 수 있습니다. 가상 자료만 사용하므로 실제 이력서, Codex 로그인, API 키가 필요 없습니다.

```sh
git clone https://github.com/buildduck/career-room-public.git
cd career-room-public
python3 demo.py --scenario materials --port 8770
```

터미널에 나온 [로컬 주소](http://127.0.0.1:8770/#profile?tab=keywords)를 열고 **내 자료 → 원문 자료**에서 **예약서비스**를 골라 보세요. 이어서 **정리한 경험**에서 어떤 자료가 같은 경험으로 묶였는지 살펴볼 수 있습니다. Windows에서는 `python3` 대신 `py -3`을 사용하세요.

- 지원서와 면접 화면이 궁금하다면 `Ctrl+C`로 종료하고 `python3 demo.py --scenario applications --port 8770`을 실행하세요.
- 데모의 답변과 추천은 미리 작성한 예시입니다. 데모를 종료하면 임시 자료도 삭제됩니다.
- [파일 가져오기부터 공고 추천까지 네 가지 데모](docs/DEMO.md)를 선택할 수 있습니다.

## 어떤 작업에 쓸 수 있나요?

| 하고 싶은 일 | 커리어룸에서 할 수 있는 일 |
| --- | --- |
| 팀 프로젝트에서 내 역할 찾기 | 회고와 발표 자료를 한 경험으로 묶고 원문에서 내 기여와 팀 성과를 구분합니다. |
| 공고에 맞춰 지원서 쓰기 | 문항별로 쓸 경험을 고르고, 근거가 부족한 수치나 표현을 표시해 다시 확인합니다. |
| 한 문항만 고치기 | 이전 버전과 제출한 답변을 남겨 두고 특정 문항을 수정합니다. |
| 면접 준비하기 | 지원서에 쓴 사례로 예상 질문을 만들고, 답변에서 더 설명할 부분을 찾습니다. |

<details>
<summary>지원서 화면 보기 · 가상 예시</summary>

![작성한 답변과 글자 수, 근거, 제출본을 확인하는 화면](docs/images/career-answers.png)

</details>

## 내 자료로 시작하기

처음 쓸 때는 내려받은 소스와 **다른 폴더**에 새 프로젝트를 만드세요. 아래 명령은 소스 폴더 옆에 `MyCareerRoom`을 만들고 그 안에 자료 저장소, 스킬, Codex 프로젝트 설정을 준비합니다. 내 컴퓨터에서 실행할 설정과 훅을 확인한 뒤 신뢰 여부를 결정하세요.

```sh
python3 skills/career-room/scripts/career_room.py setup --project ../MyCareerRoom
```

1. 출력된 프로젝트 폴더를 Codex에서 엽니다. 실제 작성과 검토에는 Codex 로그인이 필요하며 계정의 사용 한도가 적용됩니다.
2. 아래처럼 필요한 자료만 지정하고, 저장하기 전에 후보를 확인합니다.

   > $career-room 프로젝트 회고 폴더에서 취업에 쓸 자료를 찾아 줘. 파일 목록을 먼저 보여 주고 내가 고른 것만 저장해 줘.

3. 공고와 문항을 전달하고 답변의 근거를 확인합니다.

   > $career-room 이 공고의 협업 문항에 쓸 경험을 두 개 골라 줘. 내가 한 일과 팀이 한 일을 구분하고, 원문에서 확인할 수 없는 부분은 먼저 질문해 줘.

웹 화면에서 같은 자료를 보려면 원래 소스 폴더에서 아래 명령을 실행하세요. 웹 서버는 이 컴퓨터에서만 사용합니다.

```sh
python3 server.py --product career --data-dir ../MyCareerRoom/.career-room/data --port 8765
```

**기존 커리어룸·나의 비서 사용자는** 새 프로젝트를 만들기 전에 [기존 자료 연결과 백업](packaging/README.md#기존-자료-전환)을 확인하세요.

## 내 자료는 어디에 저장되나요?

- 위 예시에서는 `MyCareerRoom/.career-room/data`에 저장합니다. 이 폴더와 백업 ZIP은 개인 자료입니다. 공개 저장소에 올리지 마세요.
- **취업 활용** 자료는 지원서 근거로 사용합니다. **개인 보관** 자료는 자동으로 근거에 포함하지 않습니다. 공개 범위와 AI에 직접 건넬 내용을 각각 확인하세요.
- Codex에 읽도록 요청한 내용은 AI 처리 과정에서 전송될 수 있습니다. 지원서를 저장해도 회사로 자동 제출되지는 않습니다.

[개인정보와 보안](SECURITY.md) · [개발 및 테스트](docs/DEVELOPMENT.md) · [패키징](packaging/README.md) · [구성 요소 고지](THIRD_PARTY_NOTICES.md)

## English

CareerRoom is a local workspace for job applications. Connect project notes to their sources, draft answers with Codex, keep submitted versions and practice interviews. The interface is primarily in Korean.

Run `python3 demo.py --scenario materials --port 8770` from the repository with Python 3.11 or newer. Open the printed URL to explore fictional examples without an account or API key. Press `Ctrl+C` to stop. The demo uses prepared answers. AI-assisted writing requires Codex and may send selected material for processing.

## 기여와 라이선스

[이슈](https://github.com/buildduck/career-room-public/issues)에 재현 방법과 기대한 결과를 남겨 주세요. 실제 이력서나 기업 내부 자료 대신 가상의 예시를 사용해 주세요.

0.13.0 개발 버전의 소스와 테스트를 공개합니다. 설치 파일과 서명된 자동 업데이트는 별도 배포 대상입니다. 커리어룸의 자체 코드와 문서는 [Apache License 2.0](LICENSE)을 따릅니다. [NOTICE](NOTICE)
