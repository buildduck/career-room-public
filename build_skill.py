#!/usr/bin/env python3
"""Build an allowlisted standalone CareerRoom skill candidate, without native/GUI tooling."""
import argparse
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import zipfile

from build_release import (CRYPTOGRAPHY_VERSION, LEGAL_FILES, PROJECT, SKILL_FILES,
                           SKILL_RUNTIME_FILES, VERSION, audit_zip, release_bytes)
from release_info import RELEASE_FILE

ARCHIVE_NAME = 'CareerRoom-skill.zip'
MINIMUM_PYTHON = '3.11'
MANIFEST_NAME = 'SKILL_RELEASE_MANIFEST.json'
# Output name -> reviewed input name. Never walk a source or personal directory.
SKILL_SOURCE_MAP = {
    **{name.removeprefix('skills/career-room/'): name for name in SKILL_FILES},
    **{'scripts/runtime/' + name: name for name in SKILL_RUNTIME_FILES},
    **{name: name for name in LEGAL_FILES},
}
UPDATE_DEPENDENCY = 'cryptography==' + CRYPTOGRAPHY_VERSION
START = '''# CareerRoom skill v{version} · 미게시 후보

Python 3.11 이상과 Codex가 필요합니다. GUI·웹 서버·PyInstaller는 필요하지 않습니다.

1. ZIP을 풀고 안의 career-room 폴더 전체를 처음 열 작업 폴더의 .agents/skills/ 아래에 놓으세요.
   설치 결과는 <처음 열 작업 폴더>/.agents/skills/career-room/SKILL.md입니다.
   SKILL.md, agents, scripts, 라이선스 문서를 함께 보관합니다.
2. 그 작업 폴더를 Codex에서 열고 다음 첫 요청을 보내세요.

```text
$career-room
기존 커리어룸 연결이 있으면 재사용하고, 없으면 지금 연 폴더 안의 비어 있거나 아직 없는 새 커리어룸 하위 폴더를 setup으로 준비해 줘.
새 프로젝트에 스킬·실행 도구와 프로젝트 설정을 준비하고 기존 프로젝트·자료와 전역 설정은 보존해 줘.
설치된 helper의 setup과 call로 실제 자료 상태를 조회하고 준비된 커리어룸 프로젝트 경로를 알려 줘.
웹 없이 시작하고 필요한 명령과 입력 파일은 네가 준비해 실행해 줘.
```

3. setup 결과의 커리어룸 프로젝트 경로를 Codex에서 새로 열어 이후 작업을 이어가세요.
   이 프로젝트에도 스킬·실행 도구가 복사됩니다. 최초 프로젝트·훅·MCP 신뢰를 검토하고
   실제 도구 호출 성공을 확인하세요. 설정 파일 존재만으로 신뢰·AI 실행 성공을 뜻하지 않습니다.
명령과 입력 형식은 SKILL.md 및 scripts/career_room.py --help를 참고하세요.

지원서·면접 작업은 Codex가 수행합니다. helper는 로컬 조회·검증·저장 도구입니다.
웹은 자료 일괄 등록과 저장된 내용·구조를 확인하는 선택적 보조 화면입니다.
자료는 사용자가 지정한 폴더에서 선택해 가져오며 shared·personal 범위를 구분합니다.
자료 가져오기는 사실 확정이나 AI 분석 완료를 뜻하지 않습니다.
기존 나의 공간·나의 비서 자료와 백업을 보존하고, 개인 자료를 배포본에 넣지 마세요.
AI 초안·모의 답변·제출본 보존은 실제 경력 확인·외부 제출·접수 증명이 아닙니다.

로컬 백업·복원도 Codex에 요청합니다. 연결된 career_backup MCP를 우선 사용하고,
MCP가 없으면 helper의 backup --project ... --output ... 또는 restore --project ... --input ...을 사용합니다.
백업 출력의 부모 폴더는 미리 존재해야 하며 기존 ZIP·링크는 덮어쓰지 않습니다.
백업에는 개인 자료도 포함되므로 본인 보관처에만 저장하세요. 복원은 기존 자료를 보존하고
빈 기본 정보만 채우며 미완료 AI 작업을 자동 재실행하지 않습니다. 자연어 요청문과 보관 범위는
SKILL.md의 백업·복원 절차를 참고하세요.
대표경험·근거 연결·라벨·중요도·변경 이력도 함께 보관합니다. 새 백업 형식은 /3이며
/1·/2·/3을 읽습니다. /3을 지원하지 않는 이전 앱에서는 복원할 수 없습니다.
experience-catalog 폴더의 정리본과 .incoming 정리본도 함께 보관합니다.
복원할 위치에 다른 내용의 파일이 있으면 덮어쓰지 않고 .restored-<해시>.md로 보존합니다.
정리본 파일 보존 실패는 DB 복원 결과와 별도로 표시합니다.

이 ZIP은 소스 체크아웃 없이 실행할 런타임을 포함합니다. Python 자체는 포함하지 않습니다.
네이티브 앱 배포본은 별도이며 네이티브 MCP 사용에는 Python 설치가 필요하지 않습니다.
일반 helper의 setup·조회·저장·백업은 Python 표준 라이브러리만 사용합니다.
업데이트 서명 검증 경로를 사용할 때만 같은 Python 환경에 다음 의존성을 설치하세요.

```sh
python -m pip install cryptography=={cryptography_version}
```

이 스킬 ZIP에는 cryptography나 Python 바이너리를 포함하지 않습니다.
업데이트 도구는 의존성이 없으면 설치 명령을 안내해야 하며 일반 helper 실행을 막지 않습니다.
'''.format(version=VERSION, cryptography_version=CRYPTOGRAPHY_VERSION)


def public_checker():
    # Load by path: the third-party "packaging" package can shadow our script directory.
    path = Path(__file__).resolve().parent / 'packaging' / 'export_public_source.py'
    spec = importlib.util.spec_from_file_location('career_skill_public_check', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.privacy_findings


def collect(project=PROJECT):
    """Validate every source byte before creating any output; missing runtime fails closed."""
    project = Path(project).resolve()
    files, findings = {}, []
    check = public_checker()
    for name, source_name in SKILL_SOURCE_MAP.items():
        source = project / source_name
        for part in (source, *source.parents):
            if part == project:
                break
            if part.is_symlink():
                raise ValueError('Symlink skill source is forbidden: ' + source_name)
        if not source.is_file() or not source.stat().st_size:
            raise ValueError('Missing or empty skill source: ' + source_name)
        raw = source.read_bytes()
        findings.extend(check(source_name, raw))
        files[name] = raw
    files['START.md'] = START.encode('utf-8')
    files[RELEASE_FILE] = release_bytes('skill')
    findings.extend(check('START.md', files['START.md']))
    if findings:
        raise ValueError(json.dumps({'privacy_findings': findings}, ensure_ascii=False))
    # Audit privacy before parsing; SyntaxError must not expose a credential-bearing source line.
    for name, raw in files.items():
        if name.endswith('.py'):
            tree = ast.parse(raw, filename=name)
            for node in ast.walk(tree):
                modules = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                           else [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
                if any(module.split('.')[0] in {'server', 'launcher', 'tkinter', 'webbrowser'} for module in modules):
                    raise ValueError('GUI/server dependency in standalone skill: ' + name)
    apache = b'Apache License' in files['LICENSE'] and b'Version 2.0' in files['LICENSE']
    manifest = {
        'format': 'career-room-skill/1', 'version': VERSION,
        'status': 'prepared_not_published', 'minimum_python': MINIMUM_PYTHON,
        'gui_required': False, 'web_server_required': False,
        'base_helper_dependencies': 'stdlib', 'update_dependency': UPDATE_DEPENDENCY,
        'update_dependency_install': 'python -m pip install ' + UPDATE_DEPENDENCY,
        'history_included': False, 'runtime_data_included': False,
        'license_status': 'apache_2_0_prepared_not_published' if apache else 'requires_license_review',
        'spdx_license': 'Apache-2.0' if apache else None,
        'files': {name: hashlib.sha256(raw).hexdigest() for name, raw in sorted(files.items())},
        'limits': 'Pattern checks do not prove the absence of all personal data. Codex login, trust and AI work require separate verification.',
    }
    files[MANIFEST_NAME] = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    return files, manifest


def build(output=None, project=PROJECT):
    if sys.version_info < (3, 11):
        raise ValueError('CareerRoom skill requires Python 3.11 or later')
    project = Path(project).resolve()
    output = Path(output).expanduser() if output else project / 'output' / ARCHIVE_NAME
    if output.suffix.lower() != '.zip':
        output = output / ARCHIVE_NAME
    if output.exists() or output.is_symlink():
        raise FileExistsError('Refusing to overwrite existing skill candidate: ' + str(output))
    files, manifest = collect(project)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation preserves previous candidates, including a concurrent build's ZIP.
    with output.open('xb') as target:
        try:
            with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as bundle:
                for name, raw in sorted(files.items()):
                    info = zipfile.ZipInfo('career-room/' + name, date_time=(2020, 1, 1, 0, 0, 0))
                    info.create_system = 3
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = (0o100755 if name == 'scripts/career_room.py' else 0o100644) << 16
                    bundle.writestr(info, raw)
            target.flush()
        except Exception:
            target.close()
            output.unlink()
            raise
    try:
        audit_zip(output)
    except Exception:
        output.unlink()
        raise
    return {'output': str(output.resolve()), 'version': VERSION, 'status': manifest['status'],
            'minimum_python': MINIMUM_PYTHON, 'files': len(files),
            'gui_required': False, 'web_server_required': False,
            'base_helper_dependencies': 'stdlib', 'update_dependency': UPDATE_DEPENDENCY,
            'update_dependency_install': 'python -m pip install ' + UPDATE_DEPENDENCY,
            'history_included': False, 'runtime_data_included': False,
            'license_status': manifest['license_status'],
            'zip_sha256': hashlib.sha256(output.read_bytes()).hexdigest()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='New ZIP filename or directory (default: ./output/CareerRoom-skill.zip)')
    args = parser.parse_args(argv)
    print(json.dumps(build(args.output), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
