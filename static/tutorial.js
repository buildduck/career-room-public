'use strict';
(() => {
  // Local onboarding uses the existing authenticated material APIs. AI work stays in Codex.
  const quickstart = 'https://learn.chatgpt.com/docs/quickstart';
  const steps = [
    {title:'자료 등록', place:'이 화면에서', lead:'이력서·자소서·경험 기록을 모아 둔 폴더를 가져오세요.',
      points:['아래 버튼을 누르고 「폴더 고르기 → 목록 확인」으로 파일을 찾으세요.',
        '쓸 파일만 체크하고, 「취업 자료」를 선택한 뒤 「선택 자료 불러오기」를 누르세요.',
        '파일이 없으면 했던 일과 맡은 역할을 직접 적고 「기본 정보 저장」을 누르세요.'],
      actions:[{label:'자료 폴더 가져오기',view:'profile',focus:'import-panel',primary:true},{label:'파일 없이 직접 적기',view:'profile',focus:'profile-form'}],
      note:'원본 파일은 바꾸지 않아요. 취업 자료는 Codex 작성에 사용하고, 「개인 보관」 자료는 자동 활용에서 제외해요.',
      extra:{title:'어떤 자료를 넣으면 되나요?',points:['기존 이력서, 자소서, 포트폴리오나 프로젝트 기록부터 넣으세요. 모든 자료를 처음부터 정리할 필요는 없어요.',
        '이미지로만 된 PDF는 내용을 붙여 넣으세요. 읽지 못한 파일은 목록이나 오류에 표시돼요.',
        '자료는 이 컴퓨터에 저장됩니다. Codex가 읽은 내용은 AI 처리에 쓰일 수 있으니 민감한 파일은 먼저 제외하세요.']}},
    {title:'Codex 열기',place:'Codex 앱에서',lead:'커리어룸 폴더를 열고, 복사한 요청을 채팅에 보내세요.',
      points:['이미 Codex에 로그인했다면 아래 「Codex 프로젝트 열기」를 누르세요.',
        'Codex에서 열린 폴더가 커리어룸인지 확인하고 새 채팅을 시작하세요.',
        '「요청문 복사」로 아래 문장을 복사해 보내세요. Codex가 실제 자료 조회 결과를 알려줍니다.'],
      open:true, path:true,
      prompts:[{label:'첫 채팅에 붙여넣기',text:'$career-room\n등록한 취업 자료를 실제로 조회하고, 어떤 자료를 사용할 수 있는지 짧게 알려 줘. 첫 지원서를 쓰려면 내가 다음에 무엇을 주면 되는지 하나씩 안내해 줘. 조회가 실패하면 완료라고 말하지 말고 해결해 줘.'}],
      note:'프로젝트 열기는 로그인·자료 조회·권한 승인 완료를 뜻하지 않아요. 권한 요청은 내용을 확인한 뒤 선택하세요.',
      extra:{title:'Codex가 처음이거나 열리지 않나요?',points:['처음이라면 공식 설치 안내에서 운영체제에 맞는 데스크톱 앱을 설치하고 ChatGPT 계정으로 로그인하세요. 제품 선택 메뉴가 있으면 Codex를 선택하세요.',
        '그다음 이 안내로 돌아와 「Codex 프로젝트 열기」를 누르세요. 자동으로 열리지 않으면 아래 경로를 복사해 Codex의 폴더 열기에서 선택하세요.'],
        links:[{label:'공식 설치·로그인 안내',href:quickstart}],
        os:{Mac:'Mac에서는 커리어룸 GUI 배포본의 CareerRoom.app을 실행해 이 안내로 돌아올 수 있어요.',Windows:'Windows에서는 ZIP을 모두 풀고 CareerRoom.exe를 실행하세요. _internal 폴더도 함께 두세요. 자동 열기가 안 되면 프로젝트 경로를 복사해 Codex에서 폴더를 선택하세요.'}}},
    {title:'첫 지원서 작성',place:'Codex 채팅에서',lead:'공고와 문항만 주세요. 저장된 자료를 바탕으로 작성해요.',
      points:['공고 링크를 붙이고, 지원서 파일을 첨부하세요. 파일이 없으면 모든 문항과 글자 수 제한을 적으세요.',
        '아래 요청문의 [ ] 부분을 바꾸고 Codex에 보내세요. 자료에 없는 핵심 정보만 추가로 물어봅니다.',
        '문항별 답변을 읽고 수정할 점을 말하세요. 각 코드 블록의 복사 버튼으로 답변 본문만 가져갈 수 있어요.'],
      prompts:[{label:'지원서 작성 요청',text:'$career-room\n공고: [공고 링크 또는 본문]\n지원서: [파일 첨부 또는 모든 문항과 각 글자 수 제한]\n\n등록한 최신 취업 자료를 근거로 모든 문항을 작성하고, 처음 읽는 사람이 이해하는지 검토한 뒤 저장해 줘. 없는 경험이나 성과는 만들지 마. 모르는 핵심 정보만 최대 3개로 묶어 물어봐 줘. 저장된 최종 본문 그대로 각 답변을 별도의 복사 가능한 코드 블록에 담아 보여 줘. 제목·글자 수·확인사항은 블록 밖에 두고 실제 저장 결과를 알려 줘.'}],
      note:'이 웹에는 AI 작성 채팅이 없어요. 이후 작성·수정은 같은 커리어룸 Codex 프로젝트에서 진행하세요.',
      extra:{title:'복사할 답변은 이렇게 나와요',points:['문항 제목과 설명은 코드 블록 밖에, 최종 답변 본문만 블록 안에 표시됩니다. 웹의 지원서 화면에서도 문항별 본문을 복사할 수 있어요.'],example:true}},
    {title:'문항 수정·검토',place:'Codex 채팅에서',lead:'「2번만 더 쉽게 써 줘」처럼 원하는 수정을 말하세요.',
      points:['회사명이나 방금 작성한 지원서를 말하면 돼요. 지원서 ID를 찾을 필요는 없어요.',
        '고칠 문항과 이유를 알려 주세요. 다른 문항은 유지하고, 수정한 답변만 다시 검토·저장합니다.'],
      prompts:[{label:'한 문항만 고치기',text:'$career-room\n방금 작성한 지원서의 2번 문항만 고쳐 줘.\n수정 이유: [예: 처음 읽는 사람이 프로젝트와 내 역할을 이해하기 어려움]\n\n기존 근거로 설명을 보충하고 없는 배경·성과는 만들지 마. 다른 문항은 유지해 줘. 수정된 답변을 검토·저장하고, 저장된 최종 본문만 코드 블록으로 보여 줘.'}],
      actions:[{label:'저장된 지원서 확인',view:'applications'}],
      note:'독자 관점 검토는 기본 작성 과정에 포함돼요. AI 검토는 실제 채용 담당자의 평가나 합격 보장이 아닙니다.'},
    {title:'답변 복사·제출본 보관',place:'지원 사이트 · Codex',lead:'답변 본문만 복사하고, 실제로 제출한 문장을 따로 보관하세요.',
      points:['Codex의 문항별 코드 블록을 복사해 지원 사이트에 붙여 넣고 글자 수를 확인하세요.',
        '실제 제출 후 아래 요청을 보내세요. 사이트에서 문장을 바꿨다면 제출한 본문도 함께 주세요.',
        '제출본은 이후 초안을 고쳐도 바뀌지 않아요. 웹의 지원서 화면에서 저장된 답변과 제출본을 확인할 수 있어요.'],
      prompts:[{label:'Codex에서 제출본 보관',text:'$career-room\n방금 작성한 지원서를 실제로 제출했어.\n제출한 본문: [현재 저장본과 같음 / 외부에서 수정해 제출한 문항별 본문]\n\n실제 제출한 문장을 제출본으로 따로 보관해 줘. 이후 초안을 고쳐도 이 제출본은 유지하고 실제 저장 결과를 알려 줘.'}],
      actions:[{label:'지원서에서 답변 확인',view:'applications'}],
      note:'커리어룸은 회사에 자동 제출하지 않아요. 실제 제출은 사용자가 지원 사이트에서 진행합니다.'},
    {title:'면접·다음 지원',place:'같은 Codex 프로젝트에서',lead:'같은 자료로 면접을 연습하고 다음 지원도 이어가세요.',
      points:['아래 요청으로 저장된 자소서에 맞는 예상 질문과 핵심 답변을 준비하세요.',
        '질문을 하나씩 받고 답하면 짧은 피드백을 받을 수 있어요. 모의 답변과 AI 예시는 실제 경력으로 자동 등록하지 않아요.',
        '다음에는 새 공고와 문항만 주세요. 새 경험이나 정정할 정보도 같은 프로젝트에서 알려 주세요.'],
      prompts:[{label:'면접 준비·연습 시작',text:'$career-room\n[회사명] 지원서로 면접을 준비해 줘. 실제 제출본이 있으면 우선 쓰고, 없으면 현재 초안 기준이라고 알려 줘. 최신 정정과 제출 당시 문장은 구분해 줘. 자기소개·지원 동기·대표 경험·예상 질문을 준비하고 저장한 뒤, 질문을 하나씩 내고 내 답변에 짧게 피드백해 줘. 실제 연습 세션과 기억 차단을 확인해 줘. 모의 답변이나 AI 예시는 실제 경력으로 자동 등록하지 마.'}],
      note:'안내를 읽은 것과 실제 작성·저장 성공은 달라요. 실제 작성·저장 성공 여부는 Codex 결과로 확인하세요.'}
  ];
  const skillSteps = [
    {title:'스킬·자료 준비',place:'Codex에서 · 웹 없이',lead:'스킬을 설치한 폴더에서 자료 등록부터 요청하세요.',
      points:['소스 폴더에서 Python 3.11 이상으로 README의 setup 명령을 실행하고, 만들어진 프로젝트를 Codex에서 여세요. 별도 스킬 ZIP을 사용한다면 프로젝트의 .agents/skills/career-room/에 풀어 주세요.',
        '그 폴더를 Codex에서 열고 아래 요청문의 자료 폴더 경로를 바꿔 보내세요.',
        'Codex가 파일 목록을 보여 주면 사용할 파일을 고르세요. 명령과 입력 파일은 Codex가 준비합니다.'],
      prompts:[{label:'웹 없이 준비·등록 요청',text:'$career-room\n자료 폴더: [가져올 자료 폴더 경로]\n\n기존 커리어룸 연결이 있으면 재사용하고, 없으면 지금 연 폴더 안의 비어 있거나 없는 새 커리어룸 하위 폴더를 준비해 줘. 설치된 스킬의 setup과 call로 진행해 줘. 원래 데이터와 기존 설정은 보존하고 전역 설정은 바꾸지 마.\n지정한 자료 폴더만 조회해 파일 목록을 보여 줘. 내가 사용할 파일과 취업 활용·개인 보관 범위를 선택하면 그 조회 결과로 가져와 줘. 필요한 명령과 입력 파일은 네가 준비해 줘. 실제 등록 결과와 앞으로 열 커리어룸 프로젝트 경로를 알려 줘. 원문과 확인된 사실을 구분하고 없는 경험은 만들지 마.'}],
      note:'취업 자료는 지원서 근거에 사용하고, 개인 보관은 자동 활용에서 제외해요. 원본 파일은 바꾸지 않아요.'},
    {title:'커리어룸 폴더 열기',place:'Codex에서',lead:'준비 결과에 나온 커리어룸 폴더에서 작업을 이어가세요.',
      points:['Codex가 알려 준 새 커리어룸 프로젝트 경로를 복사해 Codex의 폴더 열기에서 선택하세요.',
        '새 채팅에 아래 요청을 보내 실제 자료 조회를 확인하세요. 명령을 직접 입력할 필요는 없어요.'],
      prompts:steps[1].prompts,
      note:'설정 파일이 있다는 것만으로 조회 성공이나 권한 승인 완료라고 판단하지 않아요. Codex가 실제 결과를 확인합니다.'}
  ];
  function getStep(index, mode) { return mode === 'skill' && index < 2 ? skillSteps[index] : steps[index]; }
  function hasMaterials(s) {
    return !!(s.materials?.counts?.shared || s.readiness?.has_materials || s.profile?.resume?.trim() ||
      (s.memories || []).some(m => m.status === 'active' && m.scope === 'shared'));
  }
  function isFresh(s) { return s.product_mode !== 'space' && !s.demo?.synthetic && !hasMaterials(s) && !(s.jobs?.length || s.applications?.length || s.workspace?.confirmed); }
  function progressKey(path) {
    // Do not persist a private filesystem path or any user content in the guide.
    let hash = 2166136261;
    for (const c of path) hash = Math.imul(hash ^ c.charCodeAt(0), 16777619);
    return 'careerroom.tutorial.v2.' + (hash >>> 0).toString(16);
  }
  function markdown() {
    const out=[
      "# 커리어룸 처음 사용하기",
      "",
      "커리어룸은 내 기록에서 근거를 찾아 지원서를 쓰고 면접을 준비하는 도구입니다. 이 화면에서는 자료를 정리하고, 초안 작성과 수정은 Codex에서 진행합니다. 소스에서 시작할 때는 `buildduck/career-room-public`의 README를 따라 주세요.",
      "",
      "## 기존 사용자 전환",
      "",
      "**0.12.0 또는 통합 나의 비서에서 쓰던 자료가 있으면 아래 1~6의 초기 설정을 반복하지 마세요.** 기존 버전은 새 설치 ZIP으로 한 번 수동 전환해야 합니다.",
      "",
      "1. 기존 앱·Codex의 진행 중인 작업을 마치고 해당 연결을 정상 종료합니다. 새 설치 ZIP을 받아 별도 위치에 완전히 풀고 새 앱을 실행하세요. 기존 앱·자료·프로젝트는 보존합니다. Windows는 실행 파일과 `_internal` 폴더를 함께 둡니다.",
      "2. 시작 창에서 **기존 자료 폴더 연결**을 누르고 `career.sqlite3`가 들어 있는 실제 자료 폴더를 선택하세요. 이력서 원본 폴더나 DB 파일 하나가 아니라 기존 DB를 포함한 폴더입니다. 이미 정상 연결된 경로가 있으면 그대로 재사용합니다. 기존 사용자는 **처음 사용 · 새 자료 만들기**를 선택하지 않습니다.",
      "3. 전환 도구가 복구 백업을 만들고 검증한 뒤 **같은 원래 데이터**로 커리어룸을 준비합니다. 자료를 다시 제출하거나 가져올 필요가 없고 운영할 DB를 복제하지 않습니다. 나의 공간·나의 비서 프로젝트와 개인 보관 범위·직접 고친 설정도 보존합니다. DB가 없거나 연결이 끊겼으면 빈 자료로 시작하지 말고 원래 위치를 확인하세요.",
      "4. 준비된 커리어룸 프로젝트를 Codex에서 열고 새 MCP의 버전과 기존 자료 조회를 확인하세요. 설치 완료와 MCP 재연결·신뢰 승인은 별개입니다. 전환 후 다음 업데이트부터 설정 화면 또는 아래 `$career-room` 업데이트 요청을 사용합니다.",
      "",
      "스킬만 사용한다면 새 ZIP의 스킬을 설치한 작업 폴더에서 Codex에 요청하세요. 새 전환본의 helper가 필요하며 예전 helper에 없는 명령을 시도하지 않습니다.",
      "",
      "```text",
      "$career-room",
      "0.12.0 또는 나의 비서에서 쓰던 자료를 그대로 연결해 0.12.2 전환을 진행해 줘.",
      "기존 실제 자료 폴더: [career.sqlite3가 들어 있는 폴더의 절대 경로]",
      "",
      "새 스킬 helper의 diagnose로 자료와 기존 프로젝트 경로를 확인하고, 반환된 프로젝트로 transition을 진행해 줘.",
      "복구 백업 검증 후 같은 원래 DB를 사용하고 자료 재등록·튜토리얼 반복·운영 DB 복제는 하지 마.",
      "기존 나의 공간·나의 비서·수정한 스킬과 설정은 보존해 줘. DB나 연결에 문제가 있으면 새 빈 DB를 만들지 마.",
      "실제 자료 경로와 백업 경로·검증 결과를 알려 주고, 로컬 조회와 MCP 연결 확인을 구분해 줘.",
      "```",
      "",
      "`transition`의 백업은 새 폴더에 보관됩니다. 명령과 경로는 Codex가 준비하며 [정확한 helper 인수](README.md#기존-자료-전환)를 따릅니다. 아래 1~6은 **처음 사용하는 사람의 자료 등록 안내**입니다.",
      "",
      "## 1. 흩어진 취업 자료 모으기",
      "",
      "처음에는 「내 자료로 시작하기」를, 이후에는 「자료 추가」를 누르세요. 이력서·이전 자소서·포트폴리오·프로젝트 기록·증빙 등 사용할 자료를 가능한 한 많이 모아 두면 다음 지원에 재사용할 수 있습니다. 미리 파일을 정리할 필요 없이 「모아 둔 폴더에서 가져오기」로 시작하세요. 여러 폴더나 파일을 한 번에 고를 수 있습니다. Mac은 ⌘, Windows는 Ctrl을 누른 채 선택하세요. 경험을 직접 적어도 됩니다. 처음에는 “이런 걸 해 봤다” 정도로 두루뭉술하게 적어도 괜찮습니다. 문장·날짜·성과를 지금 다 갖출 필요 없이, 사용하면서 Codex와 함께 경험과 이력을 조금씩 정리해 나가세요.",
      "",
      "「이전 Codex 대화에서 가져오기」에서는 프로젝트 이름을 검색하고 최근 항목을 확인할 수 있습니다. 프로젝트를 골라 찾기를 누르기 전에는 대화 본문을 읽지 않습니다. 필요한 사용자 메시지만 골라 원문과 출처를 확인하세요. 가상 데모에서는 준비된 샘플 파일·폴더로 체험하세요.",
      "",
      "## 2. 선택한 자료를 한곳에 정리",
      "",
      "목록에서 쓸 파일만 선택하고 저장하세요. 저장 전에 「폴더 더 고르기」·「파일 더 고르기」로 다른 위치의 자료도 합칠 수 있습니다. 폴더·개별 파일 선택은 합계 40개까지, 전체 목록은 200개까지 확인하며 원문 저장은 한 번에 40개·합계 80MB까지입니다. 목록에 보이는 자료가 40개를 넘으면 저장 후 같은 폴더를 다시 골라 나머지를 선택하세요. 전체 목록 제한으로 빠진 자료는 더 작은 하위 폴더나 해당 파일을 따로 선택해야 합니다. 저장 후 모인 자료의 종류·파일명·원래 위치를 확인하세요. 같은 파일은 중복 등록하지 않고 바뀐 자료는 이전 버전과 연결합니다. 원본 파일은 바꾸지 않습니다.",
      "",
      "저장 전에 「지원서에 활용 / 개인 보관」을 선택하세요. 지원서에 활용은 AI 작성에 사용한다는 뜻이며 공개 게시를 뜻하지 않습니다. 개인 보관 자료는 지원서 자동 활용에서 제외합니다. Codex 대화는 개인 보관이 기본입니다. 기존 개인 보관 자료는 지원서 활용으로 다시 요청해도 기존 범위를 유지합니다. 실제 저장·중복 건수와 보관 범위를 결과에서 확인하세요. 저장한 원문은 Codex가 역할·행동·결과가 담긴 경험으로 자동 정리합니다. 내 자료의 ‘경험’에서 원문 보기·내용 수정이 가능합니다. 독립 검증된 경력으로 확정하지 않으며 Codex 사용량을 사용합니다. 새 자료는 경험 정리 → 의미 기반 키워드 반영까지 자동으로 진행됩니다. 「추천 조건 확인하기」에서 경력·희망 직무·지역을 한 번 확인하면 공고 찾기까지 이어져요. 모르는 항목은 미정으로 두어도 됩니다. 키워드 화면에서 우선·보통·제외를 바꾸고 저장하면 최신 조건으로 검색만 다시 이어집니다. 기존 정정과 우선·제외·삭제한 키워드, 실제 경력·직무·지역은 보존되며 새 제안은 기존 선택을 덮지 않습니다. 공고 0건도 정상 완료입니다.",
      "",
      "## 3. 요청문 복사 후 Codex 열기",
      "",
      "「이제 Codex 열기」에서 「첫 요청문 복사하기」를 먼저 누른 뒤 「Codex에서 폴더 열기」를 누르세요. 열린 커리어룸 폴더의 새 채팅에 복사한 요청을 보내고 Codex에서 계속하세요. 자동 열기가 안 되면 같은 화면의 프로젝트 경로를 복사해 Codex의 폴더 열기에서 선택하세요. 웹으로 돌아올 필요는 없습니다.",
      "",
      "- **Mac**: 받은 GUI 배포본의 CareerRoom.app을 실행하세요.",
      "- **Windows**: ZIP을 모두 풀고 CareerRoom.exe를 실행하세요. _internal 폴더도 함께 두세요.",
      "[설치·로그인 공식 안내](https://learn.chatgpt.com/docs/quickstart)",
      "",
      "## 4. 첫 요청 보내기",
      "",
      "미리 복사한 요청문을 Codex에 붙여 넣어 보내세요. 실제 자료 조회 결과는 Codex 답변으로 확인합니다. 폴더 열기와 요청문 복사만으로 로그인·MCP 호출·훅 신뢰가 확인되는 것은 아닙니다. 연결이 이미 확인된 경우에는 같은 화면에 지원서 작성 요청문을 보여 줍니다.",
      "",
      "```text",
      "$career-room",
      "등록한 취업 자료를 실제로 조회하고, 어떤 자료를 사용할 수 있는지 짧게 알려 줘. 첫 지원서를 쓰려면 내가 다음에 무엇을 주면 되는지 하나씩 안내해 줘. 조회가 실패하면 완료라고 말하지 말고 해결해 줘.",
      "```",
      "",
      "## 5. 공고와 문항으로 작성 시작",
      "",
      "이제 같은 Codex 프로젝트에서 공고 링크와 지원서 파일 또는 모든 문항·글자 수 제한을 주세요. 이름이나 직무 등 추가 정보는 필요한 순간에 보충하면 됩니다.",
      "",
      "```text",
      "$career-room",
      "공고: [공고 링크 또는 본문]",
      "지원서: [파일 첨부 또는 모든 문항과 각 글자 수 제한]",
      "",
      "등록한 최신 취업 자료를 근거로 모든 문항을 작성하고, 처음 읽는 사람이 이해하는지 검토한 뒤 저장해 줘. 없는 경험이나 성과는 만들지 마. 모르는 핵심 정보만 최대 3개로 묶어 물어봐 줘. 저장된 최종 본문 그대로 각 답변을 별도의 복사 가능한 코드 블록에 담아 보여 줘. 제목·글자 수·확인사항은 블록 밖에 두고 실제 저장 결과를 알려 줘.",
      "```",
      "",
      "답변은 문항별 코드 블록으로 나옵니다. 본문만 복사해 지원 사이트에 붙여 넣으세요. 수정·면접도 같은 채팅에서 요청하세요. 실제 제출은 사용자가 진행하며, 제출본은 명시적으로 요청할 때 따로 보관합니다.",
      "",
      "## 6. 나중에 이어가기",
      "",
      "「나중에 하기」로 언제든 나갈 수 있습니다. 도움말의 처음 사용 안내에서 이어가거나 「자료 추가」로 바로 가져올 수 있습니다. 이전·취소·오류 뒤에도 선택과 입력은 현재 페이지에 유지됩니다. 새로고침·종료 전에는 저장하세요. 설정을 마쳤거나 실제 도구 호출이 확인되면 반복 안내는 숨기며 도움말은 계속 사용할 수 있습니다.",
      "",
      "## 처음 사용: 웹 없이 스킬만 사용하기",
      "",
      "소스 폴더에서 Python 3.11 이상으로 README의 setup 명령을 실행하고, 만들어진 프로젝트를 Codex에서 여세요. 별도 스킬 ZIP을 사용한다면 프로젝트의 .agents/skills/career-room/에 풀어 주세요.",
      "",
      "```text",
      "$career-room",
      "자료 폴더: [가져올 자료 폴더 경로]",
      "",
      "처음 사용하는 경우에만 지금 연 폴더 안의 비어 있거나 없는 새 커리어룸 하위 폴더를 준비하고 설치된 스킬의 setup과 call로 진행해 줘. 기존 나의 비서·커리어룸 자료가 있으면 새 DB를 만들거나 다시 가져오지 말고 위 기존 사용자 전환을 먼저 진행해 줘. 원래 데이터와 기존 설정은 보존하고 전역 설정은 바꾸지 마.",
      "지정한 자료 폴더만 조회해 파일 목록을 보여 줘. 내가 사용할 파일과 취업 활용·개인 보관 범위를 선택하면 그 조회 결과로 가져와 줘. 필요한 명령과 입력 파일은 네가 준비해 줘. 실제 등록 결과와 앞으로 열 커리어룸 프로젝트 경로를 알려 줘. 원문과 확인된 사실을 구분하고 없는 경험은 만들지 마.",
      "```",
      "",
      "설치 결과에 나온 커리어룸 폴더를 Codex에서 열고 위 4번부터 이어가세요.",
      "",
      "AI 작업에는 Codex 계정의 이용 조건과 사용 한도가 적용됩니다. 가상 자료로 웹 데모를 둘러볼 때는 Codex 로그인이나 API 키가 필요 없습니다.",
      "",
      "## 기존 자료를 유지하며 업데이트",
      "",
      "0.12.2 전환 뒤에는 앱의 「설정 → 버전 및 업데이트」에서 확인하고, 스킬만 사용한다면 Codex에 아래처럼 요청하세요. 스킬은 웹을 열지 않고 `career_update`로 조회·다운로드·검증·적용을 진행합니다.",
      "",
      "```text",
      "$career-room 업데이트를 확인하고, 기존 자료와 내가 수정한 설정을 유지해서 적용해 줘.",
      "```",
      "",
      "적용 전 복구 지점을 만들고, 사용 중인 작업은 강제 종료하지 않아요. 직접 고친 설정은 유지하며 새 제안본을 따로 보여 줍니다. 설치 뒤에는 Codex에서 새 MCP 버전과 같은 기존 자료의 조회를 확인하세요. 일부 설정을 보존한 `partial`은 전체 적용 완료와 구분합니다.",
      "",
      "GitHub에서 내려받은 소스 ZIP을 앱 업데이트에 사용하지 마세요. 공식 업데이트가 게시되면 서명된 업데이트 ZIP을 검증한 뒤 적용하세요. 온라인 조회에서 미게시 안내가 나오면 기존 자료와 설정을 유지하세요.",
      "",
      "## 필요할 때만 웹을 열어요",
      "",
      "- **홈**: Codex 작성 시작, 자료 상태, 최근 지원서.",
      "- **내 자료**: 경험 하나를 선택해 읽거나 수정하고, 원문 자료와 내 정보를 확인해요. 경험 상세에서 근거를 확인하고, 연결 지도도 열 수 있어요.",
      "- **지원서**: 회사 → 문항을 선택해 본문만 복사해요. 버전 보기에서 초안·제출본·이전 버전을 구분해요.",
      "- **공고 찾기**: 추천 결과를 먼저 확인하고, 추천 조건 수정에서 실제 경력·희망 직무·지역을 고쳐요. 바꾸지 않은 조건과 이력서 원문은 유지돼요.",
      "- **사용 안내**: 필요한 과제만 고르거나 초기 설정을 다시 볼 수 있어요. 설정을 반복 완료할 필요는 없어요.",
      ""
    ];
    return out.join('\n');
  }
  function mount(root, {copyText, notify, entry, returnBar, navigate, openProject,
    pickFolder, scanFolder, previewDocument, readFile, saveText, saveDocuments, refreshMaterials,
    listHistoryProjects, scanHistory, readHistory, importHistory, mountKeywords, mountPreferences}) {
    // History callbacks return the existing /api/codex-history response shapes;
    // the parent supplies each action. A scope-aware saveText declares its third
    // argument (or supportsScope=true), preventing a legacy resume appender from
    // accidentally saving personal text into the shared resume.
    // Only non-sensitive navigation is persisted. Unsaved text stays in this page.
    const screens = ['guide','welcome','source','edit','files','history','saved','preferences','codex','prompt','done'];
    let state={}, screen='welcome', key='', initialized=false, record={}, busy=false;
    let draft='', fileName='', folder='', scan=null, selected=new Set(), receipt=null;
    let origin='paste', copied=false, opened=false, entrySignature='', adding=false;
    let viewEpoch=0, picking=false, historyPosition=0, tutorialIntent=false, replaying=false;
    let preferencesController=null;
    let sources={folders:[],files:[]};
    let fileScope='', textScope='', manualFolders='', manualFiles='', setupComplete=false, sourceReturn='home';
    const emptyHistory=()=>({projects:null,warnings:[],filter:'',projectId:'',query:'',scan:null,chosen:new Set(),raw:new Map(),scope:'personal'});
    let past=emptyHistory();
    const node=(tag,cls,value)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(value!=null)e.textContent=value;return e;};
    const go=view=>navigate ? navigate(view) : (location.hash=view);
    const button=(label,fn,cls='button')=>{const b=node('button',cls,label);b.type='button';b.addEventListener('click',fn);return b;};
    const panel=node('article','onboarding-panel');panel.setAttribute('aria-labelledby','tutorial-step-title');
    const top=node('div','onboarding-top');
    const back=button('이전',()=>previous(),'onboarding-back');
    const stage=node('span','onboarding-stage');
    const leave=button('나중에 하기',()=>{if(busy)return;record.dismissed=true;save();go('home');},'onboarding-skip');
    top.append(back,stage,leave);
    const progress=node('div','onboarding-progress');progress.setAttribute('role','progressbar');progress.setAttribute('aria-label','초기 설정 단계');progress.setAttribute('aria-valuemin','0');progress.setAttribute('aria-valuemax','3');
    for(let i=0;i<3;i++)progress.append(node('span'));
    root.replaceChildren(top,progress,panel);
    function save() {
      if(!key)return;
      record={version:3,seen:true,screen,dismissed:record.dismissed===true};
      if(setupComplete)record.completed=true;
      try{localStorage.setItem(key,JSON.stringify(record));}catch{/* Navigation also works without local storage. */}
    }
    function inlineError(message) {
      let box=panel.querySelector('.onboarding-error');
      if(!box){box=node('p','onboarding-error');box.setAttribute('role','alert');box.tabIndex=-1;panel.append(box);}
      box.textContent=message;box.focus();
    }
    async function run(control,label,fn) {
      if(busy)return;
      busy=true;panel.setAttribute('aria-busy','true');const original=[...control.childNodes];control.textContent=label;
      panel.querySelector('.onboarding-error')?.remove();
      const controls=[...root.querySelectorAll('button,input,textarea,select')];const disabled=controls.map(c=>c.disabled);controls.forEach(c=>c.disabled=true);
      try{await fn();}catch(e){inlineError(e.message||'완료하지 못했어요. 입력한 내용은 그대로 있어요. 다시 시도해 주세요.');}
      finally{busy=false;controls.forEach((c,i)=>c.disabled=c.dataset.previewLoading!==undefined?c.dataset.previewLoading==='true':disabled[i]);control.replaceChildren(...original);panel.removeAttribute('aria-busy');back.disabled=false;leave.disabled=false;}
    }
    function title(value,lead) {
      const h=node('h1','',value);h.id='tutorial-step-title';h.tabIndex=-1;panel.append(h,node('p','onboarding-lead',lead));
    }
    function help(summary,content) {const d=node('details','onboarding-help');d.append(node('summary','',summary));if(content)d.append(node('p','',content));panel.append(d);return d;}
    function footer(label,fn,disabled=false) {
      const f=node('div','onboarding-footer'),b=button(label,()=>fn(b));b.disabled=disabled;f.append(b);panel.append(f);return b;
    }
    function visual(kind) {
      const art=node('div','onboarding-art onboarding-generated-art '+kind);art.setAttribute('aria-hidden','true');
      const image=node('img','onboarding-illustration');
      image.src=kind==='welcome-art'?'/art/career-archive-v1.webp':'/art/career-connections-v1.webp';
      image.alt='';image.width=768;image.height=512;image.decoding='async';
      art.append(image);
      panel.append(art);
    }
    function previous() {
      if(busy)return;
      if(screen==='source'){
        if(sourceReturn==='saved'&&(receipt||hasMaterials(state))){show('saved',true,'replace');return;}
        if(sourceReturn==='welcome'&&!setupComplete){show('welcome',true,'replace');return;}
        go('home');return;
      }
      const current=history.state?.careerTutorial;
      if(location.hash==='#tutorial'&&current?.key===key&&current.position>0){history.back();return;}
      const prev={edit:'source',files:'source',history:'source',saved:'source',preferences:'saved',codex:hasMaterials(state)||receipt?'saved':'source',prompt:'codex',done:'codex'};
      show(prev[screen]||'welcome',true,'replace');
    }
    function rememberHistory(replace=false) {
      if(!initialized||location.hash!=='#tutorial')return;
      const current=history.state?.careerTutorial;
      const position=current?.key===key?current.position||0:0;
      historyPosition=replace?position:position+1;
      const data={...history.state,careerTutorial:{key,screen,position:historyPosition}};
      history[replace?'replaceState':'pushState'](data,'',location.href);
    }
    function show(next,focus=true,historyMode='push') {
      const same=next===screen;viewEpoch++;
      screen=next;
      if(screen==='guide')replaying=false;
      const n=['welcome','source','edit','files','history'].includes(screen)?0:['saved','preferences'].includes(screen)?1:['codex','prompt'].includes(screen)?2:3;
      stage.textContent=screen==='guide'?'사용 안내':adding?(screen==='saved'?'자료 추가 · 저장 결과':'자료 추가'):n===0?'초기 설정 1 / 3 · 내 자료 모으기':n===1?'초기 설정 2 / 3 · 내게 맞게 정리':'Codex에서 이어가기';
      progress.hidden=adding||screen==='guide';progress.setAttribute('aria-valuenow',String(n));progress.setAttribute('aria-valuetext',stage.textContent);
      [...progress.children].forEach((s,i)=>s.classList.toggle('filled',i<n));
      back.hidden=['guide','welcome'].includes(screen);back.disabled=busy;leave.disabled=busy;leave.textContent=screen==='guide'?'홈으로':'나중에 하기';
      preferencesController?.unmount();preferencesController=null;
      panel.replaceChildren();panel.dataset.screen=screen;
      if(screen==='guide')renderGuide();
      if(screen==='welcome') {
        visual('welcome-art');
        panel.append(node('p','onboarding-eyebrow','처음 한 번, 내 자료를 준비하는 시간'));
        title('취업 자료, 한곳에 모아둘까요?','이력서와 프로젝트 기록을 넣으면, 내 경험을 다시 꺼내 쓰기 쉬워져요. 다음 지원서는 Codex에서 작성해요.');
        const route=node('p','onboarding-route');route.append(node('span','','자료 모으기'),node('span','','→'),node('span','','한곳에 정리'),node('span','','→'),node('span','','Codex에서 작성'));panel.append(route);
        footer('내 자료로 시작하기',()=>{sourceReturn='welcome';show('source');});
        panel.append(button('파일 없이 시작하기',()=>{sourceReturn='welcome';origin='paste';show('edit');},'onboarding-text-button onboarding-start-empty'));
        panel.append(node('p','onboarding-reassurance','원본은 그대로 · 자료는 이 컴퓨터에 저장'));
        const d=help('웹 없이 스킬만 쓰고 싶어요');d.append(node('p','','이미 스킬을 설치했다면 Codex에서 자료 등록부터 요청할 수 있어요.'));
        const p=skillSteps[0].prompts[0];copyButton('스킬 시작 요청 복사',p.text,d);const pre=node('pre','onboarding-code',p.text);d.append(pre);
      }
      if(screen==='source') {
        const demoOnly=state.demo?.synthetic===true;
        title('흩어진 취업 자료를 한곳에 모을게요.','이력서·자소서·포트폴리오·프로젝트 기록·증빙까지, 쓸 자료를 가능한 한 많이 가져오세요. 미리 정리하지 않아도 괜찮아요.');
        if(hasMaterials(state)) {
          const existing=node('div','onboarding-existing');existing.append(node('span','onboarding-tick','✓'),node('div','','이미 등록된 취업 자료가 있어요.'));
          panel.append(existing);
        }
        const choices=node('div','onboarding-choices');
        const fileInput=node('input');fileInput.type='file';fileInput.accept='.pdf,.hwp,.hwpx,.docx,.txt,.md';fileInput.hidden=true;fileInput.id='tutorial-file';
        const file=button('',()=>chooseFolder(file,'files'),'onboarding-choice');file.dataset.folderPicker='true';file.disabled=picking;file.append(node('span','onboarding-choice-icon','↥'),node('span','', '이력서·자소서 파일 고르기'),node('small','','여러 파일 선택 · PDF · 한글 · 워드 · TXT · MD'),node('span','onboarding-chevron','›'));
        fileInput.addEventListener('change',()=>{const chosen=fileInput.files[0];if(!chosen)return;run(file,'파일을 읽고 있어요…',async()=>{const text=await readFile(chosen);if(!text.trim())throw new Error('읽을 수 있는 글이 없어요. 스캔한 파일이라면 내용을 직접 붙여 넣어 주세요.');draft=text;fileName=chosen.name;origin='file';show('edit');}).finally(()=>{fileInput.value='';});});
        const folders=button('',()=>{},'onboarding-choice');folders.replaceChildren(node('span','onboarding-choice-icon','▤'),node('span','','모아 둔 폴더에서 가져오기'),node('small','','추천 · 여러 폴더를 한 번에 선택'),node('span','onboarding-chevron','›'));
        folders.dataset.folderPicker='true';folders.disabled=picking;
        folders.addEventListener('click',()=>chooseFolder(folders));
        const paste=button('',()=>{if(!draft){origin='paste';fileName='';}show('edit');},'onboarding-choice');paste.append(node('span','onboarding-choice-icon','✎'),node('span','','파일 없이 직접 적기'),node('small','','했던 일과 맡은 역할부터 적어도 좋아요'),node('span','onboarding-chevron','›'));
        paste.disabled=demoOnly;
        const historyEntry=button('',()=>{
          show('history');if(!past.projects&&typeof listHistoryProjects==='function')loadHistory();
        },'onboarding-choice');historyEntry.id='tutorial-history-source';historyEntry.setAttribute('aria-label','이전 Codex 대화에서 가져오기');historyEntry.disabled=demoOnly;
        historyEntry.append(node('span','onboarding-choice-icon','↶'),node('span','','이전 Codex 대화에서 가져오기'),node('small','','프로젝트를 고르고 필요한 이야기만 선택'),node('span','onboarding-chevron','›'));
        choices.append(folders,file,fileInput,paste,historyEntry);
        const sourceHost=panel;
        sourceHost.append(choices);
        sourceHost.append(node('p','help','Mac은 ⌘, Windows는 Ctrl을 누른 채 여러 개를 고르세요. 연속된 항목은 Shift로 선택할 수 있어요.'));
        if(scan)sourceHost.append(button('고른 자료 목록으로 돌아가기',()=>show('files'),'onboarding-text-button'));
        panel.append(node('p','onboarding-reassurance','선택한 자료만 읽고, 원래 파일은 그대로 둬요. 민감한 서류는 목록에서 제외해 주세요.'));
        const manual=node('details','onboarding-help onboarding-manual-folder');manual.append(node('summary','','폴더 선택 창이 안 열리나요?'));sourceHost.append(manual);folderForm(manual);
        multiPathForm(manual);
        const readOne=button('파일 하나씩 내용 확인하기',()=>fileInput.click(),'onboarding-text-button');readOne.disabled=demoOnly;fileInput.disabled=demoOnly;manual.append(readOne);
        if(demoOnly)panel.append(node('p','help','가상 데모에서는 준비된 샘플 파일·폴더로 체험해 주세요.'));
        const pickerStatus=node('p','help onboarding-picker-status',picking?'폴더 선택창이 열려 있어요. 선택창에서 취소하거나, 다른 방법으로 자료를 넣어도 돼요.':'');pickerStatus.setAttribute('role','status');sourceHost.append(pickerStatus);
        if(hasMaterials(state))footer('등록된 자료로 계속하기',()=>{adding=false;receipt=null;show('saved');});
      }
      if(screen==='edit') {
        title(origin==='file'?'읽어 온 내용이 맞나요?':'떠오르는 경험부터 적어 볼까요?',origin==='file'?'빠진 내용이나 민감한 정보만 확인해 주세요.':'처음에는 “이런 걸 해 봤다” 정도로 두루뭉술하게 적어도 괜찮아요.');
        if(fileName)panel.append(node('p','onboarding-file-name',fileName));
        const label=node('label','onboarding-field',origin==='file'?'확인할 내용':'경험 기록');
        const area=node('textarea');area.id='tutorial-text';area.rows=8;area.maxLength=200000;area.value=draft;area.placeholder='예시\n동아리 행사 준비를 도왔어요.\n수업에서 팀 프로젝트를 했어요.\n아르바이트하면서 불편한 점을 바꿔 봤어요.\n\n지금은 기억나는 만큼만 편하게 적어 주세요.';
        area.addEventListener('input',()=>{draft=area.value;updateTextButton();});
        label.append(area);panel.append(label);
        const hint=node('p','help onboarding-writing-hint',origin==='file'?'이전으로 돌아가도 확인 중인 내용은 이 페이지에 남아요.':'문장·날짜·성과를 지금 다 갖출 필요는 없어요. 사용하면서 Codex와 함께 내 경험과 이력을 조금씩 정리해 나가요.');hint.id='tutorial-writing-hint';area.setAttribute('aria-describedby',hint.id);panel.append(hint);
        if(origin==='paste')panel.append(node('p','help','이전으로 돌아가도 쓴 내용은 이 페이지에 남아요. 페이지를 닫기 전에는 저장해 주세요.'));
        scopeChoice('text',textScope,value=>{textScope=value;updateTextButton();});
        footer('이 내용 저장하기',b=>run(b,'저장하고 있어요…',async()=>{
          if(state.demo?.synthetic)throw new Error('가상 데모에서는 준비된 샘플 파일·폴더로 체험해 주세요.');
          if(!draft.trim())throw new Error('내 경험을 한 줄 이상 적어 주세요.');
          if(!textScope)throw new Error('자료를 어디에 활용할지 선택해 주세요.');
          if(typeof saveText!=='function'||textScope==='personal'&&saveText.length<3&&saveText.supportsScope!==true)
            throw new Error('개인 보관 저장을 아직 사용할 수 없어요. 입력한 내용은 유지돼요.');
          const r=await saveText(draft,fileName,textScope);
          const actual=importReceipt(r,textScope);
          const legacySaved=r.saved==null&&r.count==null&&r.characters===draft.length&&textScope==='shared';
          if(!actual.saved&&!actual.already&&!legacySaved)throw new Error('저장 결과를 확인하지 못했어요. 입력한 내용은 유지돼요.');
          if(textScope==='personal'&&actual.scope!=='personal')throw new Error('개인 보관 범위를 확인하지 못했어요. 입력한 내용은 유지돼요.');
          receipt=actual;receipt.text=true;receipt.characters=r.characters??draft.length;
          draft='';fileName='';show('saved');
        }),!draft.trim()||!textScope);
        help('저장하면 실제 경력으로 확정되나요?','아니요. 원문을 보관하고 Codex가 경험으로 자동 정리해요. 내 자료의 ‘정리한 경험’에서 원문과 비교하고 고칠 수 있어요.');
      }
      if(screen==='files') {
        title('쓸 자료만 골라 주세요.','저장할 파일과 활용 범위를 선택하세요. 원본 파일은 바꾸지 않아요.');
        panel.append(node('p','onboarding-folder-name',folder));
        panel.append(node('p','help','여러 위치의 자료를 함께 확인하고, 저장할 것만 골라 주세요.'));
        const add=node('div','button-row');
        const moreFolders=button('폴더 더 고르기',()=>chooseFolder(moreFolders,'folders'),'button secondary small');
        const moreFiles=button('파일 더 고르기',()=>chooseFolder(moreFiles,'files'),'button secondary small');
        for(const b of [moreFolders,moreFiles]){b.dataset.folderPicker='true';b.disabled=picking;add.append(b);}panel.append(add);
        const pickerStatus=node('p','help onboarding-picker-status',picking?'선택창에서 추가할 자료를 골라 주세요.':'');pickerStatus.setAttribute('role','status');panel.append(pickerStatus);
        const list=node('div','onboarding-files');const files=scan?.files||[];
        const eligible=files.filter(f=>['ready','duplicate'].includes(f.status));
        if(!files.length)panel.append(node('p','onboarding-empty','읽을 수 있는 파일이 없어요. 다른 폴더를 고르거나 직접 적어 주세요.'));
        const labelMap={duplicate:'이미 가져온 자료',sensitive:'민감한 서류로 보여 제외',too_large:'20MB 초과',unsafe:'읽을 수 없는 경로',limit:'개수 제한'};
        if(files.some(f=>f.status==='limit'))panel.append(node('p','help onboarding-scan-limit','일부 자료만 목록에 표시됐어요. 같은 폴더를 다시 골라도 뒤쪽 파일이 추가되지는 않아요. 더 작은 하위 폴더나 빠진 파일을 따로 선택해 주세요.'));
        if(eligible.length>40)panel.append(node('p','help','한 번에 40개까지 저장할 수 있어요. 나머지는 이후에 더 가져올 수 있어요.'));
        files.forEach((f,index)=>{
          const item=node('div','tutorial-import-file'),row=node('label','onboarding-file-row'),check=node('input');
          check.type='checkbox';check.checked=selected.has(f.path);check.disabled=!eligible.includes(f);
          check.addEventListener('change',()=>{check.checked?selected.add(f.path):selected.delete(f.path);updateFileButton();});
          const text=node('span');text.append(node('strong','',f.name||f.path));
          if(f.folder)text.append(node('small','',f.folder));
          if(f.status!=='ready')text.append(node('small','',f.reason||labelMap[f.status]||f.status));
          row.append(check,text);item.append(row);
          if(eligible.includes(f)) {
            const preview=node('div','tutorial-import-preview');preview.id=`tutorial-file-preview-${index}`;preview.hidden=true;
            const status=node('p','help tutorial-import-preview-status');status.setAttribute('role','status');
            const read=button('내용 미리 보기',async()=>{
              if(!preview.hidden){preview.hidden=true;preview.replaceChildren();read.textContent='내용 미리 보기';read.setAttribute('aria-label',`${f.name||f.path} 내용 미리 보기`);read.setAttribute('aria-expanded','false');return;}
              const ticket=scan?.scan_id,epoch=viewEpoch;
              read.disabled=true;read.dataset.previewLoading='true';status.textContent='원문을 확인하고 있어요…';
              try {
                if(typeof previewDocument!=='function')throw new Error('내용 미리 보기를 아직 사용할 수 없어요.');
                const result=await previewDocument({scan_id:ticket,path:f.path});
                if(screen!=='files'||viewEpoch!==epoch||scan?.scan_id!==ticket)return;
                if(typeof result?.text!=='string'||typeof result.truncated!=='boolean')throw new Error('원문을 확인하지 못했어요. 다시 시도해 주세요.');
                const note=result.truncated?'추출한 내용의 앞부분만 보여요. 원문 전체가 저장 대상이에요.':'파일에서 추출한 내용이에요.';
                preview.replaceChildren(node('p','help',note),node('pre','onboarding-code tutorial-import-preview-text',result.text));
                preview.hidden=false;read.textContent='미리 보기 닫기';read.setAttribute('aria-label',`${f.name||f.path} 미리 보기 닫기`);read.setAttribute('aria-expanded','true');status.textContent='';
              } catch(e) {
                if(screen==='files'&&viewEpoch===epoch&&scan?.scan_id===ticket)status.textContent=e.message||'원문을 확인하지 못했어요. 다시 시도해 주세요.';
              } finally {read.dataset.previewLoading='false';if(!busy)read.disabled=false;}
            },'onboarding-text-button tutorial-import-preview-button');
            read.setAttribute('aria-label',`${f.name||f.path} 내용 미리 보기`);read.setAttribute('aria-expanded','false');read.setAttribute('aria-controls',preview.id);
            item.append(read,status,preview);
          }
          list.append(item);
        });panel.append(list);
        help('일부 파일을 읽지 못하면 어떻게 하나요?','선택 목록은 그대로 유지돼요. 오류에 나온 파일을 선택 해제하고 나머지를 다시 저장하세요. 이미지로만 된 PDF는 내용을 직접 적기로 추가할 수 있어요.');
        if(scan?.v04)help('이전 자료실의 정리된 이력도 있나요?','원문 파일은 여기서 가져올 수 있어요. 기존 사실과 정정 관계까지 옮기려면 기본 정보·자료에서 「이전 자료실 그대로 가져오기」를 사용하세요.');
        scopeChoice('files',fileScope,value=>{fileScope=value;updateFileButton();});
        const submit=footer('선택 자료 저장하기',b=>run(b,'선택 자료를 읽고 저장해요…',async()=>{
          if(!selected.size||selected.size>40)throw new Error('한 번에 1~40개를 선택해 주세요.');
          if(!fileScope)throw new Error('자료를 어디에 활용할지 선택해 주세요.');
          const r=await saveDocuments({paths:[...selected],scope:fileScope,scan_id:scan.scan_id});
          receipt=importReceipt(r,fileScope);
          if(!receipt.saved&&!receipt.already)throw new Error('저장된 자료가 없어요. 선택한 목록을 확인하고 다시 시도해 주세요.');
          if(!receipt.failed){selected.clear();scan=null;sources={folders:[],files:[]};}show('saved');
        }),!selected.size);
        const summary=node('p','tutorial-import-summary');summary.setAttribute('role','status');summary.setAttribute('aria-live','polite');submit.parentElement.prepend(summary);
        updateFileButton();
      }
      if(screen==='history')renderHistory();
      if(screen==='saved') {
        if(!receipt&&!hasMaterials(state)){show('source',focus,'replace');return;}
        const usable=hasMaterials(state)||receipt?.documents>0||receipt?.text&&receipt.scope==='shared';
        title(usable?'내 자료로 준비를 시작했어요.':receipt?.scope==='personal'?'자료를 개인 보관했어요.':'자료 저장 결과를 확인하세요.',usable?'자료를 바탕으로 Codex에서 바로 작성할 수 있어요. 경험 정리와 공고 추천은 필요할 때 확인하세요.':'개인 보관 자료는 지원서 작성에 자동으로 사용하지 않아요.');
        if(usable) {
          const flow=node('section','onboarding-flow');flow.setAttribute('aria-label','내 자료 자동 정리');
          const live=node('p','onboarding-pipeline-status');live.setAttribute('role','status');live.setAttribute('aria-live','polite');
          const stages=node('ol','onboarding-flow-stages');
          for(const [phase,label] of [['experiences','경험 정리'],['organize','경험으로 묶기'],['keywords','키워드 추출'],['jobs','맞춤 공고']]) {const item=node('li','',label);item.dataset.phase=phase;stages.append(item);}
          flow.append(live,stages);panel.append(flow);
          const choices=node('div','onboarding-next-links');
          for(const [label,href] of [['경험·원문 확인','#profile?tab=keywords'],['중요한 경험 고르기','#profile?tab=keywords'],['추천 공고 보기','#jobs']]) {const link=node('a','',label);link.href=href;choices.append(link);}
          panel.append(choices);
        }
        const summary=node('div','onboarding-saved');
        summary.setAttribute('role','status');
        const actualLabel=receipt?.scope==='personal'?'개인 보관':receipt?.scope==='shared'?'지원서에 활용':receipt?.scope==='mixed'?'각 원문의 보관 범위 유지':'활용 범위 미확인';
        summary.append(node('strong','',receipt?.text?`원문 ${receipt.characters.toLocaleString('ko-KR')}자 · ${actualLabel}`:receipt?`새로 저장 ${receipt.saved}개`:'등록된 취업 자료 사용'));
        if(Number.isInteger(receipt?.saved)&&Number.isInteger(receipt?.already))summary.append(node('p','help',`새로 저장 ${receipt.saved}개 · 이미 보관 ${receipt.already}개`));
        if(receipt?.personal)summary.append(node('p','help',`개인 보관 ${receipt.personal}개는 취업 활용에서 제외했어요.`));
        if(receipt?.failed)summary.append(node('p','help',`읽기·저장 실패 ${receipt.failed}개는 저장 건수에서 제외했어요.`));
        if(receipt?.skipped)summary.append(node('p','help',`제외 ${receipt.skipped}개는 저장 건수에 포함하지 않았어요.`));
        if(receipt?.already)summary.append(node('p','help','이미 있는 자료는 기존 보관 범위를 유지했어요.'));
        if(receipt?.requestedScope==='shared'&&receipt.scope==='personal')summary.append(node('p','help','이미 개인 보관한 원문이어서 기존 범위를 유지했어요. 지원서에 자동 활용하지 않아요.'));
        panel.append(summary,node('section','onboarding-library'));renderLibrary();
        if(usable){const preview=node('section','onboarding-experience-preview');preview.hidden=true;panel.append(preview);renderExperiencePreview();}
        panel.append(button('자료 더 가져오기',()=>{sourceReturn='saved';adding=true;show('source');},'button secondary onboarding-add'));
        if(scan)panel.append(button('고른 자료 목록으로 돌아가기',()=>show('files'),'onboarding-text-button'));
        if(receipt?.refresh_warning) {
          const status=node('p','help onboarding-refresh-warning','저장은 완료됐어요. 전체 목록은 연결이 복구되면 다시 확인해요.');panel.append(status);
          const retry=button('목록 다시 확인',()=>run(retry,'목록을 확인하고 있어요…',async()=>{await refreshMaterials();receipt.refresh_warning=false;show('saved');}),'onboarding-text-button onboarding-refresh-retry');panel.append(retry);
        }
        help('어떻게 정리되나요?','파일 종류·원래 위치·사용 범위와 이전 버전을 연결해 원문을 보관해요. 같은 파일은 중복 등록하지 않아요. 경험과 성과를 사실로 확정하는 단계는 아니며, Codex가 작성할 때 필요한 근거를 확인해요. 자료 정정과 전체 조회는 「내 자료」에서 할 수 있어요.');
        if(usable)panel.append(node('p','help onboarding-keyword-summary'));
        const review=()=>navigate?navigate('profile'):go('profile');
        if(adding||!usable) {
          const primary=footer('내 자료에서 확인하기',review);primary.dataset.go='profile';
          if(usable)primary.parentElement.append(button('Codex에서 이어가기',()=>show('codex'),'button secondary'));
        } else {
          const primary=footer('Codex에서 작성 시작하기',()=>show('codex'));
          primary.classList.add('onboarding-codex-primary');
          const live=node('p','help onboarding-footer-status');live.setAttribute('role','status');primary.parentElement.prepend(live);
          const recovery=button('정리 오류 확인·다시 시도',()=>go('profile?tab=keywords'),'button secondary onboarding-recovery');recovery.hidden=true;primary.parentElement.append(recovery);
          primary.parentElement.append(button('정리한 경험 살펴보기',()=>go('profile?tab=keywords'),'button secondary'));
          primary.parentElement.append(button('공고 추천 조건 설정',()=>mountPreferences?show('preferences'):go('jobs'),'onboarding-text-button'));
        }
        updateSaved();
      }
      if(screen==='preferences') {
        title('어떤 공고를 찾아볼까요?','처음 한 번만 확인해 주세요. 아직 미정인 항목은 비워 두고 나중에 바꿔도 괜찮아요.');
        const host=node('section','onboarding-preferences');panel.append(host);
        if(mountPreferences)preferencesController=mountPreferences(host,()=>show('saved'));
        else panel.append(button('추천 조건 확인하기',()=>go('jobs')));
      }
      if(screen==='codex') {
        title('요청문을 복사하고 Codex를 여세요.','복사한 요청을 열린 커리어룸 프로젝트의 새 채팅에 보내세요. 이후에는 Codex에서 계속하면 돼요.');
        const prompt=state.workspace?.confirmed?steps[2].prompts[0].text:steps[1].prompts[0].text;
        panel.append(node('pre','onboarding-code onboarding-first-prompt',prompt));
        const copyStatus=node('p','onboarding-copy-state');copyStatus.setAttribute('role','status');panel.append(copyStatus);
        const copy=button('첫 요청문 복사하기',()=>run(copy,'복사하고 있어요…',async()=>{
          await copyText(prompt);copied=true;copy.classList.add('secondary');open.classList.remove('secondary');copyStatus.textContent='복사했어요. 이제 아래 버튼으로 Codex를 열고 새 채팅에 붙여 넣으세요.';
        }));panel.append(copy);
        const card=node('div','onboarding-app');card.append(node('span','onboarding-codex-mark','✳'),node('div','','내 Codex · 커리어룸'));panel.append(card);
        const result=node('p','tutorial-open-result');result.setAttribute('role','status');panel.append(result);
        const open=footer('Codex에서 폴더 열기',b=>run(b,'Codex를 여는 중…',async()=>{const r=await openProject();opened=true;result.textContent=r.opened===true?'열기를 요청했어요. Codex에서 폴더를 확인하고 복사한 요청을 보내세요. 실제 자료 조회는 아직 확인되지 않았어요.':`직접 폴더를 열어 주세요. ${r.message||'자동 열기를 지원하지 않는 환경이에요.'}`;fallback.open=r.opened!==true;open.classList.add('secondary');next.hidden=false;}));
        open.classList.add('secondary');
        const next=button('폴더를 열었어요 · 다음',()=>show('prompt'),'onboarding-text-button onboarding-next');next.hidden=!opened;open.parentElement.append(next);
        const fallback=help('자동으로 안 열리나요?');fallback.classList.add('tutorial-path');fallback.append(node('p','','Codex의 폴더 열기에서 아래 경로를 선택하세요.'));
        const path=node('code','tutorial-project-path',state.workspace?.path||'프로젝트 경로를 확인하고 있어요.');fallback.append(path);copyButton('프로젝트 경로 복사',()=>state.workspace?.path||'',fallback);
        if(!opened)fallback.append(button('직접 폴더를 열었어요',()=>show('prompt'),'button secondary'));
        const install=help('Codex를 아직 설치하지 않았어요');install.append(node('p','','요청문을 먼저 복사한 뒤 공식 안내에서 앱을 설치하고 로그인하세요. Codex에서 아래 프로젝트 경로를 열어 이어가면 돼요.'));
        const a=node('a','text-link','설치·로그인 안내 열기');a.href=quickstart;a.target='_blank';a.rel='noopener noreferrer';install.append(a);
        panel.append(node('p','help onboarding-connection',state.workspace?.confirmed?'이전에 Codex 도구 연결이 확인됐어요. 이번 자료 조회는 다음 단계에서 확인해요.':'폴더 열기는 로그인이나 연결 확인을 완료 처리하지 않아요.'));
        open.disabled=!state.workspace?.path;
      }
      if(screen==='prompt') {
        title('이 한 문장부터 보내세요.','복사한 뒤, 방금 연 Codex 채팅에 붙여 넣어 보내세요.');
        const prompt=state.workspace?.confirmed?steps[2].prompts[0].text:steps[1].prompts[0].text;
        panel.append(node('pre','onboarding-code onboarding-first-prompt',prompt));
        const status=node('p','onboarding-copy-state');status.setAttribute('role','status');panel.append(status);
        const copy=footer('첫 요청문 복사하기',b=>run(b,'복사하고 있어요…',async()=>{await copyText(prompt);copied=true;status.textContent='복사했어요. Codex 채팅에 붙여 넣고 보내세요.';copy.classList.add('secondary');next.hidden=false;}));
        const next=button('Codex에 보냈어요',()=>show('done'),'button onboarding-next');next.hidden=!copied;copy.parentElement.append(next);if(copied)copy.classList.add('secondary');
        help('복사가 안 되나요?','위 요청문을 직접 선택해 복사할 수 있어요.');
        const manual=button('직접 복사해 보냈어요',()=>show('done'),'onboarding-text-button');panel.querySelector('.onboarding-help').append(manual);
        panel.append(node('p','help','자료 조회 성공 여부는 Codex의 실제 답변으로 확인하세요.'));
      }
      if(screen==='done') {
        setupComplete=true;
        visual('done-art');title('이제 공고와 문항만 주세요.','다음부터는 같은 Codex 프로젝트에서 바로 시작하면 돼요.');
        const sample=node('div','onboarding-message');sample.append(node('span','','공고 링크와 지원 문항을 함께 보내세요'),node('p','','내 자료로 작성하고 저장해 달라고 요청하면 돼요.'));panel.append(sample);
        copyButton('지원서 작성 요청 복사',steps[2].prompts[0].text,panel);
        panel.append(node('p','help','복사한 요청의 [ ]를 공고 링크와 문항으로 바꿔 Codex에 보내세요. 저장되면 홈의 최근 작성 결과와 지원서에서 볼 수 있어요.'));
        const results=node('a','text-link','저장된 결과는 지원서에서 확인하기');results.href='#applications';panel.append(results);
        const connected=node('p','help onboarding-connection');connected.textContent=state.workspace?.confirmed?'Codex 도구 호출이 확인됐어요.':'아직 이 화면에서 자료 조회 성공을 확인하지 못했어요. Codex 답변을 확인해 주세요.';panel.append(connected);
        footer('커리어룸 홈으로',()=>{record.dismissed=true;save();go('home');});
        const more=help('수정·복사·면접은 어떻게 하나요?');
        [steps[3],steps[4],steps[5]].forEach(s=>{const d=node('details');d.append(node('summary','',s.title),node('p','',s.lead));copyButton('요청문 복사',s.prompts[0].text,d);d.append(node('pre','onboarding-code',s.prompts[0].text));more.append(d);});
      }
      if(initialized){save();if(historyMode!=='none')rememberHistory(!focus||same||historyMode==='replace');}updateEntry();
      if(focus){const h=panel.querySelector('h1');h?.focus({preventScroll:true});window.scrollTo({top:0,behavior:'instant'});}
    }
    function copyButton(label,value,host) {
      const result=node('p','help');result.setAttribute('role','status');
      const b=button(label,()=>run(b,'복사 중…',async()=>{const v=typeof value==='function'?value():value;if(!v)throw new Error('복사할 내용을 불러오지 못했어요.');await copyText(v);result.textContent='복사했어요.';}),'button secondary');host.append(b,result);
    }
    function guideLink(label,href,host) {const a=node('a','text-link',label);a.href=href;host.append(a);return a;}
    function renderGuide() {
      title('무엇을 도와드릴까요?','지금 필요한 일만 골라 보세요. 초기 설정을 다시 마칠 필요는 없어요.');
      const tasks=node('div','tutorial-guide-tasks');tasks.setAttribute('aria-label','과제별 사용 안내');panel.append(tasks);
      const task=(id,heading,description)=>{
        const section=node('section','tutorial-guide-task');section.dataset.task=id;
        const h=node('h2','',heading);h.id='tutorial-guide-'+id;section.setAttribute('aria-labelledby',h.id);
        section.append(h,node('p','',description));tasks.append(section);return section;
      };
      const add=task('materials','자료 추가','파일·폴더나 직접 쓴 경험, 이전 Codex 대화 중 필요한 것만 가져오세요.');
      add.append(button('자료 추가하기',addMaterials,'button secondary'));
      const write=task('write','Codex 작성','요청문을 복사한 뒤 커리어룸 프로젝트를 열고 공고와 문항을 보내세요.');
      write.append(button('Codex 작성 안내',startHandoff,'button secondary'));
      const results=task('copy','결과 복사','지원서에서 회사를 고르고 문항별 답변 본문을 복사하세요. 실제 제출한 문장은 제출본으로 따로 보관해요.');
      guideLink('지원서에서 답변 확인','#applications',results);
      const recovery=task('errors','오류 해결','저장 결과와 실패한 단계를 먼저 확인하세요. 저장된 자료를 다시 가져올 필요는 없어요.');
      const details=node('details','tutorial-guide-details');details.append(node('summary','','어디서 문제가 생겼나요?'));
      const fixes=node('ul');
      for(const [title,description,href] of [
        ['자료 읽기·저장','선택 목록과 오류를 확인하고 실패한 파일만 다시 시도하세요.','#profile?tab=files'],
        ['경험 정리','완료한 자료와 중단된 단계를 확인하세요. 원문은 보관돼 있어요.','#profile?tab=keywords'],
        ['공고 찾기','저장된 조건·키워드와 검색 상태를 확인하세요. 기존 공고도 볼 수 있어요.','#jobs'],
        ['Codex·연결·백업','설정에서 실제 연결 상태와 복구 방법을 확인하세요.','#settings']
      ]) {const row=node('li');guideLink(title,href,row);row.append(node('p','',description));fixes.append(row);}
      details.append(fixes);recovery.append(details);
      const skill=task('skill','스킬 사용','웹 없이도 설치한 career-room 스킬로 자료 등록·작성·수정을 이어갈 수 있어요.');
      const skillHelp=node('details','tutorial-guide-details');skillHelp.append(node('summary','','스킬만 사용하는 방법'));
      skillHelp.append(node('p','',skillSteps[0].points[0]),node('p','','스킬을 설치한 폴더를 Codex에서 열고, 아래 요청의 자료 폴더 경로를 바꿔 보내세요. 사용할 파일과 활용 범위는 직접 선택해요.'));
      copyButton('스킬 시작 요청 복사',skillSteps[0].prompts[0].text,skillHelp);
      skillHelp.append(node('pre','onboarding-code',skillSteps[0].prompts[0].text),node('p','help',skillSteps[0].note));skill.append(skillHelp);
      const setup=node('div','tutorial-guide-setup');setup.append(node('p','','처음 흐름부터 확인하고 싶다면'),button('초기 설정 다시 보기',replaySetup,'onboarding-text-button'));panel.append(setup);
      panel.append(node('p','help','전체 사용법은 아래 MD 다운로드에서도 확인할 수 있어요.'));
    }
    function renderExperiencePreview() {
      const host=panel.querySelector('.onboarding-experience-preview');if(!host)return;
      const metadata=state.experience_catalog||{};
      // The ordinary state endpoint provides counts only. Optional cached item
      // metadata must explicitly belong to shared, visible experiences; no raw
      // source, personal scope expansion, catalog fetch or AI call is needed.
      const items=(Array.isArray(metadata.items)?metadata.items:[]).filter(item=>item&&item.scope==='shared'&&['active','pending'].includes(item.status)&&typeof item.id==='string'&&item.id&&typeof item.title==='string'&&item.title.trim()).slice(0,3);
      const count=metadata.include_personal!==true&&Number.isInteger(metadata.representatives)&&metadata.representatives>0?metadata.representatives:items.length;
      const signature=JSON.stringify([count,items.map(item=>[item.id,item.title])]);
      if(host.dataset.signature===signature)return;host.dataset.signature=signature;
      host.replaceChildren();host.hidden=!count;if(!count)return;
      host.append(node('h2','','경험 미리보기'),node('p','help',`정리된 경험 ${count}개 · 원문과 비교하거나 고치는 일은 필요할 때 하면 돼요.`));
      if(items.length){const list=node('ul');for(const item of items){const row=node('li');guideLink(item.title,'#profile?tab=keywords&experience='+encodeURIComponent(item.id),row);list.append(row);}host.append(list);}
      guideLink('경험에서 살펴보기','#profile?tab=keywords',host);
    }
    function renderLibrary() {
      const host=panel.querySelector('.onboarding-library');if(!host)return;
      const docs=(state.materials?.documents||[]).filter(d=>d.status==='active'&&d.scope==='shared');
      const resume=!!state.profile?.resume?.trim();
      const memories=(state.memories||[]).filter(m=>m.status==='active'&&m.scope==='shared').length;
      const personal=state.materials?.counts?.personal||0;
      const pending=receipt?.refresh_warning===true;
      const signature=JSON.stringify([docs,resume,memories,personal,pending]);if(host.dataset.signature===signature)return;host.dataset.signature=signature;
      const expanded=host.querySelector('details')?.open===true;host.replaceChildren();
      const heading=docs.length?`취업 자료 ${docs.length}개`:resume?'등록한 원문 1건':memories?`확인한 이력·경험 ${memories}건`:'자료 목록 확인';
      host.append(node('h2','',pending?'전체 목록 다시 확인 필요':heading));
      if(pending)host.append(node('p','help',`아래는 마지막으로 확인한 취업 자료 ${docs.length}개예요. 새 저장 내역은 위에서 확인해 주세요.`));
      const types={resume:'이력서',past_application:'이전 자소서',posting:'공고·모집요강',other:'경험·참고 자료'};
      const counts=new Map();docs.forEach(d=>{const type=types[d.doc_type]||'경험·참고 자료';counts.set(type,(counts.get(type)||0)+1);});
      if(counts.size)host.append(node('p','help',[...counts].map(([type,n])=>`${type} ${n}개`).join(' · ')));
      const list=node('ul','onboarding-materials');
      docs.forEach(d=>{const source=d.source||{},path=source.path||'이름 없는 자료',row=node('li','onboarding-material-row');
        row.append(node('strong','',source.title||path.split(/[\\/]/).pop()),node('span','onboarding-material-type',types[d.doc_type]||'경험·참고 자료'),node('small','',`원래 위치: ${source.project||`${source.folder?source.folder+' / ':''}${path}`}`));list.append(row);});
      if(docs.length){const details=node('details','onboarding-help');details.open=expanded;details.append(node('summary','',`파일명·원래 위치 확인 (${docs.length}개)`),list);host.append(details);}
      if(resume)host.append(node('p','help','직접 입력하거나 파일에서 등록한 원문도 함께 준비됐어요.'));
      if(memories)host.append(node('p','help',`확인한 취업용 이력·경험 ${memories}건도 함께 참고해요.`));
      if(personal)host.append(node('p','help',`개인 보관 ${personal}개는 취업 활용에서 제외해요.`));
      if(!docs.length&&!resume&&!memories)host.append(node('p','help','저장된 자료의 전체 목록을 확인하고 있어요.'));
    }
    function updateTextButton() {const b=panel.querySelector('.onboarding-footer button');if(b)b.disabled=!draft.trim()||!textScope;}
    function scopeChoice(kind,value,onChange,host=panel) {
      const field=node('fieldset','tutorial-scope');field.append(node('legend','','활용 범위'));
      for(const [scope,label] of [['shared','지원서에 활용'],['personal','개인 보관']]) {
        const row=node('label','onboarding-file-row'),radio=node('input');radio.type='radio';radio.name='tutorial-'+kind+'-scope';radio.value=scope;radio.checked=value===scope;
        radio.addEventListener('change',()=>{if(radio.checked)onChange(scope);});row.append(radio,node('span','',label));field.append(row);
      }
      field.append(node('p','help','지원서에 활용: AI 작성에 사용하며 공개 게시를 뜻하지 않아요. 개인 보관: 지원서 자동 활용에서 제외해요.'));host.append(field);
    }
    function importReceipt(result,scope) {
      if(!result||typeof result!=='object')throw new Error('저장 결과를 확인하지 못했어요. 선택과 입력은 유지돼요.');
      const count=value=>Array.isArray(value)?value.length:Number.isInteger(value)&&value>=0?value:0;
      const docs=[...(result.documents||[]),...(result.already_documents||[])];
      const actualScopes=new Set(docs.map(d=>d.scope).filter(s=>['shared','personal'].includes(s)));
      const unknownAlready=count(result.already)>(result.already_documents||[]).length;
      const actualScope=unknownAlready?null:actualScopes.size===1?[...actualScopes][0]:actualScopes.size>1?'mixed':['shared','personal'].includes(result.scope)?result.scope:null;
      return {scope:actualScope,requestedScope:scope,saved:count(result.saved??result.count??result.documents),already:count(result.already),
        documents:docs.filter(d=>d.scope==='shared').length,personal:docs.filter(d=>d.scope==='personal').length,
        failed:count(result.failed),skipped:count(result.skipped),refresh_warning:result.refresh_warning};
    }
    function historyWarnings(host,result) {
      if(result.limited)host.append(node('p','help','일부 기록만 확인했어요. 빠진 이야기는 찾을 말이나 프로젝트를 바꿔 확인하세요.'));
      for(const warning of result.warnings||[])host.append(node('p','help',typeof warning==='string'?warning:warning.message||'일부 기록을 확인하지 못했어요.'));
    }
    function loadHistory() {
      const b=panel.querySelector('.tutorial-history-reload');if(!b)return;
      return run(b,'프로젝트 목록을 확인해요…',async()=>{
        if(state.demo?.synthetic)throw new Error('가상 데모에서는 준비된 샘플 파일·폴더로 체험해 주세요.');
        if(typeof listHistoryProjects!=='function')throw new Error('대화 가져오기를 아직 사용할 수 없어요. 다른 자료를 추가하거나 나중에 다시 시도해 주세요.');
        const result=await listHistoryProjects();
        if(!Array.isArray(result?.projects))throw new Error('프로젝트 목록을 확인하지 못했어요. 다시 시도해 주세요.');
        past.projects=[...result.projects].sort((a,b)=>(Date.parse(b.last_updated)||0)-(Date.parse(a.last_updated)||0));
        past.warnings=result.warnings||[];show('history',false,'replace');
      });
    }
    function renderHistory() {
      title('어느 프로젝트의 이야기를 가져올까요?','프로젝트를 고른 뒤 찾기를 눌러야 해당 프로젝트의 대화 본문을 읽어요.');
      panel.append(node('p','help','내가 쓴 메시지만 참고자료로 가져와요. 실제 경력으로 자동 확정하지 않아요.'));
      const reload=button(past.projects?'프로젝트 목록 새로 확인':'프로젝트 목록 확인',loadHistory,'button secondary tutorial-history-reload');panel.append(reload);
      if(!past.projects){panel.append(node('p','help','목록은 작업 폴더 이름·최근 시각만 확인하며 대화 본문은 읽지 않아요.'));return;}
      historyWarnings(panel,past);
      if(!past.projects.length){panel.append(node('p','help','가져올 수 있는 프로젝트가 없어요. 내보낸 대화 파일은 파일 가져오기로 추가할 수 있어요.'));return;}
      const filterLabel=node('label','onboarding-field','프로젝트 검색'),filter=node('input');filter.id='tutorial-history-filter';filter.type='search';filter.value=past.filter;filter.placeholder='프로젝트 이름 또는 경로';filterLabel.append(filter);panel.append(filterLabel);
      const list=node('div','tutorial-history-projects');list.setAttribute('aria-label','최근 프로젝트');panel.append(list);
      const results=node('section','tutorial-history-results');
      const queryLabel=node('label','onboarding-field','이야기에서 찾을 말 · 선택'),query=node('input');query.id='tutorial-history-query';query.maxLength=200;query.value=past.query;query.placeholder='비워 두면 최근 기록부터 확인해요.';query.addEventListener('input',()=>past.query=query.value);queryLabel.append(query);
      const find=button('이 프로젝트에서 찾기',()=>run(find,'선택한 프로젝트에서 찾고 있어요…',async()=>{
        if(!past.projectId)throw new Error('검색할 프로젝트를 골라 주세요.');
        if(typeof scanHistory!=='function')throw new Error('대화 찾기를 아직 사용할 수 없어요.');
        const result=await scanHistory({project_id:past.projectId,query:past.query.trim(),limit:30});
        if(!result?.scan_id||!Array.isArray(result.candidates))throw new Error('대화 목록을 확인하지 못했어요. 다시 찾아 주세요.');
        past.scan=result;past.scanProjectId=past.projectId;past.scanQuery=past.query.trim();past.chosen.clear();past.raw.clear();renderCandidates(results);
      }),'button secondary');find.disabled=!past.projectId;
      const selectedProject=node('p','help tutorial-history-selected');selectedProject.setAttribute('role','status');
      const renderProjects=()=>{
        list.replaceChildren();
        const names=new Map();past.projects.forEach(p=>names.set(p.label,(names.get(p.label)||0)+1));
        const visible=past.projects.filter(p=>`${p.label||''} ${p.project||''}`.toLocaleLowerCase().includes(past.filter.toLocaleLowerCase()));
        visible.forEach(p=>{
          const row=node('div','tutorial-history-project'),path=String(p.project||''),parts=path.split(/[\\/]/).filter(Boolean);
          const name=p.label||parts[parts.length-1]||'이름 없는 프로젝트';
          const choose=button(name,()=>{past.projectId=p.project_id;find.disabled=false;renderProjects();renderCandidates(results);},'button secondary tutorial-history-project-choice');
          choose.setAttribute('aria-pressed',String(past.projectId===p.project_id));row.append(choose);
          const date=String(p.last_updated||'시각 미확인').slice(0,19).replace('T',' ');
          row.append(node('p','help',`${date} · ${p.sessions||0}개 대화${names.get(p.label)>1?' · '+(parts[parts.length-2]||'최상위 폴더'):''}`));
          const detail=node('details','onboarding-help');detail.append(node('summary','','전체 경로'),node('code','tutorial-project-path',path));row.append(detail);list.append(row);
        });
        if(!visible.length)list.append(node('p','help','검색어와 맞는 프로젝트가 없어요.'));
        const chosen=past.projects.find(p=>p.project_id===past.projectId);
        selectedProject.textContent=chosen?`선택한 프로젝트: ${chosen.label||'이름 없는 프로젝트'}`:'검색할 프로젝트를 직접 선택하세요. 아직 대화 본문은 읽지 않았어요.';
      };
      filter.addEventListener('input',()=>{past.filter=filter.value;renderProjects();});
      panel.append(selectedProject,queryLabel,find,results);renderProjects();renderCandidates(results);
    }
    function renderCandidates(host) {
      host.replaceChildren();const snapshot=past.scan;
      if(!snapshot||past.scanProjectId!==past.projectId)return;
      host.append(node('h2','',`확인할 이야기 ${snapshot.candidates.length}개`));historyWarnings(host,snapshot);
      host.append(node('p','help',past.scanQuery?`찾은 말: ${past.scanQuery}`:'최근 기록을 확인한 결과예요.'));
      if(!snapshot.candidates.length){host.append(node('p','help','찾을 말을 줄이거나 다른 프로젝트를 골라 다시 찾아 주세요.'));return;}
      const list=node('div','tutorial-history-candidates'),count=node('p','help');count.setAttribute('role','status');
      const save=button('선택한 이야기 가져오기',()=>run(save,'선택한 이야기를 저장해요…',async()=>{
        if(!past.chosen.size||past.chosen.size>40)throw new Error('한 번에 1~40개를 선택해 주세요.');
        if(typeof importHistory!=='function')throw new Error('대화 저장을 아직 사용할 수 없어요. 선택은 유지돼요.');
        const result=await importHistory({scan_id:snapshot.scan_id,candidate_ids:[...past.chosen],scope:past.scope,confirmed:true});
        const imported=importReceipt(result,past.scope);
        if(!imported.saved&&!imported.already)throw new Error('저장된 이야기가 없어요. 선택한 항목을 확인해 주세요.');
        receipt=imported;past.scan=null;past.chosen.clear();past.raw.clear();show('saved');
      }));
      const updateCount=()=>{count.textContent=`${past.chosen.size}개 선택 · 최대 40개`;save.disabled=!past.chosen.size||past.chosen.size>40;};
      for(const candidate of snapshot.candidates) {
        const row=node('div','tutorial-history-candidate'),label=node('label','onboarding-file-row'),check=node('input');check.type='checkbox';check.value=candidate.id;check.checked=past.chosen.has(candidate.id);
        const description=node('span');description.append(node('strong','',candidate.title||'제목 없는 대화'),node('small','',`${candidate.timestamp||'시각 미확인'} · ${candidate.length||0}자${candidate.status==='duplicate'?' · 이미 저장한 내용':''}`),node('p','help',candidate.preview||''));
        check.addEventListener('change',()=>{
          if(check.checked&&past.chosen.size>=40){check.checked=false;inlineError('한 번에 40개까지 선택해 주세요.');return;}
          check.checked?past.chosen.add(candidate.id):past.chosen.delete(candidate.id);updateCount();
        });label.append(check,description);row.append(label);
        const raw=node('div','tutorial-history-raw');
        const showRaw=original=>{raw.replaceChildren(node('pre','onboarding-code',original.text),node('p','help',original.limitations||''),node('p','help',`출처: ${original.source?.title||candidate.title||'대화'} · ${original.source?.project||candidate.project||''}`));};
        if(past.raw.has(candidate.id))showRaw(past.raw.get(candidate.id));
        const read=button('원문과 출처 확인',()=>run(read,'선택한 원문을 읽고 있어요…',async()=>{
          if(typeof readHistory!=='function')throw new Error('원문 확인을 아직 사용할 수 없어요.');
          const original=await readHistory({scan_id:snapshot.scan_id,candidate_id:candidate.id});
          if(typeof original?.text!=='string')throw new Error('원문을 확인하지 못했어요. 다시 시도해 주세요.');
          past.raw.set(candidate.id,original);showRaw(original);
        }),'onboarding-text-button');row.append(read,raw);list.append(row);
      }
      scopeChoice('history',past.scope,value=>past.scope=value,host);
      host.append(node('p','help','기본은 개인 보관이에요. 지원서에 쓰려면 직접 범위를 바꾸세요.'),count,save,list);updateCount();
    }
    function updateFileButton() {
      const b=panel.querySelector('.onboarding-footer button'),summary=panel.querySelector('.tutorial-import-summary');
      if(summary){const scope=fileScope==='shared'?'지원서에 활용':fileScope==='personal'?'개인 보관':'활용 범위 미선택';summary.textContent=`선택 ${selected.size}개 · ${scope} (기존 자료는 보관 범위 유지)`;}
      if(b){b.textContent=selected.size>40?'40개 이하로 골라 주세요':selected.size?`선택한 ${selected.size}개 저장하기`:'저장할 자료를 골라 주세요';b.disabled=!selected.size||selected.size>40||!fileScope;}
    }
    async function scanChosen() {
      if(!folder.trim())throw new Error('폴더 경로를 입력해 주세요.');
      await scanSources({folders:[...new Set([...sources.folders,folder.trim()])],files:[...sources.files]});
    }
    async function scanSources(next) {
      if(!next.folders.length&&!next.files.length)throw new Error('가져올 폴더나 파일 경로를 입력해 주세요.');
      if(next.folders.length+next.files.length>40)throw new Error('폴더와 개별 파일을 합해 40개까지 골라 주세요.');
      const identity=f=>`${f.folder||sources.folders[0]||''}\0${f.source_path||f.path}`;
      const prior=new Set((scan?.files||[]).map(identity)),checked=new Set((scan?.files||[]).filter(f=>selected.has(f.path)).map(identity));
      const result=await scanFolder(next.folders.length===1&&!next.files.length?next.folders[0]:next);
      if(!result?.scan_id||!Array.isArray(result.files))throw new Error('파일 목록을 확인하지 못했어요. 이전 선택은 그대로 있어요.');
      scan=result;sources=next;
      folder=next.folders.length===1&&!next.files.length?next.folders[0]:`폴더 ${next.folders.length}개 · 개별 파일 ${next.files.length}개`;
      selected=new Set((scan.files||[]).filter(f=>['ready','duplicate'].includes(f.status)&&(prior.has(identity(f))?checked.has(identity(f)):f.status==='ready')).slice(0,40).map(f=>f.path));
      show('files');
    }
    async function chooseFolder(control,kind='folders') {
      if(picking||busy)return;
      const epoch=viewEpoch,original=[...control.childNodes];picking=true;control.disabled=true;control.textContent='폴더 선택창을 여는 중…';
      const initialScreen=screen;
      panel.querySelectorAll('[data-folder-picker]').forEach(b=>b.disabled=true);
      control.textContent=kind==='files'?'파일 선택창을 여는 중…':'폴더 선택창을 여는 중…';
      const status=panel.querySelector('.onboarding-picker-status');if(status)status.textContent='선택창에서 여러 자료를 골라 주세요. 다른 방법으로 자료를 넣어도 돼요.';
      try {
        const result=await pickFolder(kind);
        // A late chooser result must not replace an experience draft or another screen.
        if(epoch!==viewEpoch||screen!==initialScreen||location.hash!=='#tutorial')return;
        if(result.unsupported){showFolderEntry(result.message);return;}
        const paths=result.paths||(result.folder?[result.folder]:[]);
        if(!paths.length){if(status)status.textContent='자료 선택을 취소했어요. 다른 방법을 골라도 괜찮아요.';return;}
        const next={folders:[...sources.folders],files:[...sources.files]};next[kind]=[...new Set([...next[kind],...paths])];
        if(next.folders.length+next.files.length>40)throw new Error('폴더와 개별 파일을 합해 40개까지 골라 주세요. 먼저 저장한 뒤 더 가져올 수 있어요.');
        await run(control,'파일 목록을 확인해요…',()=>scanSources(next));
      } catch(e) {
        if(epoch===viewEpoch&&screen===initialScreen&&location.hash==='#tutorial')inlineError(e.message);
      } finally {
        picking=false;control.replaceChildren(...original);control.disabled=false;
        panel.querySelectorAll('[data-folder-picker]').forEach(b=>b.disabled=false);
        const currentStatus=panel.querySelector('.onboarding-picker-status');if(currentStatus&&currentStatus!==status)currentStatus.textContent='';
      }
    }
    function folderForm(host) {
      const form=node('form','onboarding-folder-form'),label=node('label','','가져올 폴더 경로'),input=node('input');input.value=folder;input.placeholder='폴더 경로 붙여넣기';input.addEventListener('input',()=>folder=input.value);label.append(input);
      const b=node('button','button secondary','이 폴더 확인하기');b.type='submit';form.append(label,b);form.addEventListener('submit',e=>{e.preventDefault();run(b,'목록을 확인해요…',scanChosen);});host.append(form);
    }
    function multiPathForm(host) {
      const details=node('details','onboarding-help'),summary=node('summary','','여러 폴더·파일 경로로 추가');details.append(summary);
      details.append(node('p','help','폴더와 파일 경로를 한 줄에 하나씩 붙여 넣으세요. 원본은 그대로 두고 목록만 확인해요.'));
      const form=node('form','onboarding-multi-path-form'),folders=node('textarea'),files=node('textarea');
      folders.rows=3;files.rows=3;folders.value=manualFolders;files.value=manualFiles;folders.placeholder='폴더 경로를 한 줄에 하나씩';files.placeholder='파일 경로를 한 줄에 하나씩';
      folders.addEventListener('input',()=>manualFolders=folders.value);files.addEventListener('input',()=>manualFiles=files.value);
      for(const [label,input] of [['가져올 여러 폴더 경로',folders],['가져올 여러 파일 경로',files]]){const l=node('label','onboarding-field',label);l.append(input);form.append(l);}
      const b=node('button','button secondary','이 자료 목록 확인하기');b.type='submit';form.append(b);
      form.addEventListener('submit',event=>{
        event.preventDefault();
        const lines=input=>[...new Set(input.value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean))];
        run(b,'목록을 확인해요…',()=>scanSources({folders:[...new Set([...sources.folders,...lines(folders)])],files:[...new Set([...sources.files,...lines(files)])]}));
      });
      details.append(form);host.append(details);
    }
    function showFolderEntry(message) {show('source',true,'replace');const d=panel.querySelector('.onboarding-manual-folder');d.open=true;const p=node('p','help',message||'이 환경에서 선택창을 열지 못했어요. 폴더 경로를 붙여 넣거나 파일을 직접 골라 주세요.');d.prepend(p);d.querySelector('input')?.focus();}
    function updateEntry() {
      if(returnBar)returnBar.hidden=true;
      if(!entry)return;
      entry.hidden=state.product_mode==='space'||setupComplete||state.workspace?.confirmed===true||record.dismissed===true;
      const sig=JSON.stringify([hasMaterials(state),record.seen]);if(sig===entrySignature)return;entrySignature=sig;
      const info=node('div');info.append(node('strong','',hasMaterials(state)?'Codex에서 지원서 작성을 시작해 보세요.':'초기 설정으로 내 취업 자료부터 모아볼까요?'),node('p','','자료 모으기부터 Codex 시작까지, 하나씩 안내해요.'));
      entry.replaceChildren(info,button(record.seen?'처음 사용 이어하기':'처음 사용 시작하기',()=>{record.dismissed=false;tutorialIntent=location.hash!=='#tutorial';show(screen,false);go('tutorial');}));
    }
    function pipelineStatusText(pipeline) {
      if(!pipeline)return '새 자료는 경험 정리 → 경험으로 묶기 → 키워드 추출 → 맞춤 공고 추천까지 이어져요.';
      const phaseLabel={experiences:'경험 정리',organize:'경험으로 묶기',keywords:'키워드 추출',jobs:'맞춤 공고 추천',done:'완료'}[pipeline.phase]||'자동 분석';
      if(pipeline.status==='error')return `${phaseLabel} 중 오류: ${pipeline.error||pipeline.note||'상태를 확인하고 다시 시도해 주세요.'}`;
      if(pipeline.status==='waiting')return pipeline.note||'추천 조건을 확인하면 자동으로 이어져요.';
      if(pipeline.status==='ready')return pipeline.found_count===0?'자동 진행 완료 · 맞춤 공고 0건':`자동 진행 완료${Number.isInteger(pipeline.found_count)?` · 맞춤 공고 ${pipeline.found_count}건`:''}`;
      if(pipeline.status==='skipped')return '자동 진행이 생략됐어요. 필요하면 기존 분석·공고 찾기 기능을 이용하세요.';
      if(pipeline.status==='prepared')return `${phaseLabel} 준비 완료 · Codex에서 이어가기가 필요해요.`;
      if(['queued','running'].includes(pipeline.status))return `${phaseLabel} ${pipeline.status==='queued'?'대기 중':'진행 중'}${pipeline.note?` · ${pipeline.note}`:''}`;
      return '자동 진행 상태를 확인할 수 없어요.';
    }
    function updateSaved() {
      if(screen!=='saved')return;
      const pipeline=state.material_pipeline, confirmed=state.discovery_preferences?.confirmed===true;
      const preparationFailed=pipeline?.status==='error'&&pipeline.phase!=='jobs';
      const text=pipelineStatusText(pipeline), current=panel.querySelector('.onboarding-pipeline-status');
      if(current)current.textContent=text;
      const footerStatus=panel.querySelector('.onboarding-footer-status');
      if(footerStatus)footerStatus.textContent=preparationFailed?'원문은 보관됐어요. 정리 상태에서 오류를 확인하고 다시 시도해 주세요.':!confirmed?'추천 조건을 확인하면 공고 찾기로 이어져요.':pipeline?.status==='ready'?pipeline.fit_counts?`공고 ${pipeline.found_count}개 · 기본 조건 일치 ${pipeline.fit_counts.match}개`:text:pipeline?.status==='error'?'중단된 단계와 재시도 방법을 확인해 주세요.':pipeline?.status==='waiting'?'편집을 마치고 최신 조건으로 이어가세요.':({experiences:'경험 정리 중',organize:'경험으로 묶는 중',keywords:'강점·직무 키워드 정리 중',jobs:'최신 조건으로 공고 찾는 중'}[pipeline?.phase]||text);
      const recovery=panel.querySelector('.onboarding-recovery');if(recovery)recovery.hidden=!preparationFailed;
      const primary=panel.querySelector('.onboarding-next-action');
      if(primary)primary.textContent=preparationFailed?'정리 오류 확인·다시 시도':!confirmed?'추천 조건 확인하기':pipeline?.status==='ready'?'추천 공고 보기':pipeline?.phase==='jobs'&&['error','waiting'].includes(pipeline.status)?'공고 검색 이어가기':pipeline?.status==='error'?'정리 상태 확인하기':state.keyword_preferences?.items?.length?'중요한 경험 고르기':'경험 정리 확인하기';
      const order=['experiences','organize','keywords','preferences','jobs','done'],at=order.indexOf(pipeline?.phase);
      for(const item of panel.querySelectorAll('.onboarding-flow-stages li')) {
        const index=order.indexOf(item.dataset.phase),done=pipeline?.status==='ready'||at>index;
        item.classList.toggle('is-complete',done);item.setAttribute('aria-current',pipeline?.phase===item.dataset.phase?'step':'false');
      }
      const summary=panel.querySelector('.onboarding-keyword-summary'),items=(state.keyword_preferences?.items||[]).filter(i=>i.priority!=='excluded');
      if(summary)summary.textContent=items.length?`검색 방향 ${items.length}개 · ${items.slice(0,4).map(i=>i.term).join(' · ')}${items.length>4?' 외':''}. 키워드 화면에서 우선순위와 제외 항목을 바꿀 수 있어요.`:'원문에서 강점과 어울리는 직무를 찾고 있어요. 지금 완벽하게 정리할 필요는 없어요.';
    }
    function update(next) {
      state=next;const path=state.workspace?.path;
      if(path&&(!initialized||key!==progressKey(path))) {
        initialized=true;key=progressKey(path);record={};receipt=null;draft='';fileName='';folder='';scan=null;sources={folders:[],files:[]};selected.clear();copied=false;opened=false;adding=false;
        fileScope='';textScope='';manualFolders='';manualFiles='';past=emptyHistory();sourceReturn='home';entrySignature='';
        try{const saved=JSON.parse(localStorage.getItem(key)||'null');if(saved?.version===3)record=saved;else if(saved?.seen)record={seen:true,dismissed:true};}catch{/* Ignore invalid local progress. */}
        const firstLaunch=new URLSearchParams(location.search).get('onboarding')==='first';
        if(firstLaunch){
          record={};
          const address=new URL(location.href);address.searchParams.delete('onboarding');
          history.replaceState(history.state,'',address.pathname+address.search+address.hash);
        }
        setupComplete=record.completed===true||record.screen==='done';
        const returning=setupComplete||record.dismissed||hasMaterials(state)||state.workspace?.confirmed;
        let nextScreen=firstLaunch?'welcome':returning?'guide':screens.includes(record.screen)?record.screen:'welcome';
        if(!firstLaunch&&nextScreen==='welcome'&&(setupComplete||record.dismissed||hasMaterials(state)||state.workspace?.confirmed))nextScreen='source';
        // Drafts and scan tickets are never reconstructed from stale browser-local state.
        if(['edit','files','history'].includes(nextScreen))nextScreen='source';
        if(nextScreen==='saved'&&!hasMaterials(state))nextScreen='source';
        const auto=!record.seen&&!setupComplete&&isFresh(state)&&['','#home'].includes(location.hash);
        show(nextScreen,false);if(auto){tutorialIntent=true;navigate? navigate('tutorial',null,true):(location.hash='tutorial');}
      }
      // Polls update only live status. Never replace forms, selections or the cursor.
      preferencesController?.update(state);
      const connection=panel.querySelector('.onboarding-connection');
      if(connection&&state.workspace?.confirmed)connection.textContent='Codex 도구 호출이 확인됐어요. 실제 자료 조회 결과도 Codex에서 확인하세요.';
      if(screen==='saved') {
        updateSaved();
        if(receipt?.refresh_warning&&Array.isArray(state.materials?.documents)) {
          receipt.refresh_warning=false;
          const warning=panel.querySelector('.onboarding-refresh-warning');if(warning)warning.textContent='저장된 전체 목록을 다시 확인했어요.';
          const retry=panel.querySelector('.onboarding-refresh-retry');if(retry&&document.activeElement!==retry)retry.hidden=true;
        }
        renderLibrary();
        renderExperiencePreview();
      }
      updateEntry();
    }
    function routeChanged() {
      if(location.hash==='#tutorial'&&initialized){
        const owned=history.state?.careerTutorial?.key===key;
        if(!tutorialIntent&&!owned&&!busy&&(setupComplete||record.dismissed||hasMaterials(state)||state.workspace?.confirmed)){
          adding=false;show('guide',false,'replace');
        }
        tutorialIntent=false;record.dismissed=false;save();if(history.state?.careerTutorial?.key!==key)rememberHistory(true);
      }else{tutorialIntent=false;viewEpoch++;}updateEntry();
    }
    window.addEventListener('popstate',event=>{
      if(location.hash!=='#tutorial'||!initialized)return;
      const nav=event.state?.careerTutorial;if(nav?.key!==key||!screens.includes(nav.screen))return;
      const backwards=nav.position<historyPosition;historyPosition=nav.position;
      if(busy){rememberHistory(true);return;}
      let next=nav.screen;
      if(next==='files'&&!scan||next==='edit'&&!draft&&receipt?.text)next='source';
      if(next==='welcome'&&(adding||setupComplete&&!replaying))next=sourceReturn==='saved'&&(receipt||hasMaterials(state))?'saved':'source';
      if(backwards&&next===screen&&nav.position>0){history.back();return;}
      show(next,true,'none');if(next!==nav.screen)rememberHistory(true);
    });
    window.addEventListener('beforeunload',e=>{if(draft.trim()||selected.size||past.chosen.size||busy){e.preventDefault();e.returnValue='';}});
    function addMaterials() {
      if(busy)return;
      sourceReturn=(screen==='saved'||sourceReturn==='saved')&&(receipt||hasMaterials(state))?'saved':'home';
      adding=true;record.dismissed=false;tutorialIntent=location.hash!=='#tutorial';show('source',false,'replace');go('tutorial');
      requestAnimationFrame(()=>{if(location.hash==='#tutorial')panel.querySelector('h1')?.focus({preventScroll:true});});
    }
    function startHandoff() {
      if(busy)return;
      adding=false;record.dismissed=false;tutorialIntent=location.hash!=='#tutorial';show('codex',false,'replace');go('tutorial');
      requestAnimationFrame(()=>{if(location.hash==='#tutorial')panel.querySelector('h1')?.focus({preventScroll:true});});
    }
    function addNote() {
      if(busy)return;
      sourceReturn=hasMaterials(state)?'saved':'home';adding=true;record.dismissed=false;
      if(!draft){origin='paste';fileName='';}
      tutorialIntent=location.hash!=='#tutorial';show('edit',false,'replace');go('tutorial');
      requestAnimationFrame(()=>panel.querySelector('textarea')?.focus({preventScroll:true}));
    }
    function showGuide() {
      if(busy)return;
      adding=false;tutorialIntent=location.hash!=='#tutorial';show('guide',false,'replace');go('tutorial');
      requestAnimationFrame(()=>panel.querySelector('h1')?.focus({preventScroll:true}));
    }
    function replaySetup() {
      if(busy)return;
      adding=false;replaying=true;tutorialIntent=location.hash!=='#tutorial';show('welcome',false);go('tutorial');
      requestAnimationFrame(()=>panel.querySelector('h1')?.focus({preventScroll:true}));
    }
    show('welcome',false);return {update,routeChanged,addMaterials,addNote,startHandoff,showGuide,replaySetup};
  }
  window.CareerTutorial={mount,markdown,hasMaterials,isFresh,progressKey,writingPrompt:steps[2].prompts[0].text};
})();
