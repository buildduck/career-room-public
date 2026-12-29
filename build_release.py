#!/usr/bin/env python3
"""Native, allowlisted CareerRoom packaging; never build inside the personal archive."""
import argparse
import ast
import hashlib
from html.parser import HTMLParser
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import sqlite3
import ssl
import stat
import subprocess
import sys
import tempfile
import zipfile
from urllib.parse import unquote, urlsplit

import release_info
from release_info import RELEASE_FILE, VERSION, metadata

APP = 'CareerRoom'
PYINSTALLER_VERSION = '6.22.3'
CRYPTOGRAPHY_VERSION = '48.0.0'
UPDATE_RUNTIME_FILES = ('release_info.py', 'updates.py', 'update_guard.py', 'update_runner.py', 'release_feed.py')
SKILL_RUNTIME_FILES = ('store.py', 'workspace.py', 'career.py', 'interviews.py',
                      'reader_review.py', 'writing.py', 'importers.py', 'extract.py', 'forms.py',
                      'sources.py', 'codex_bridge.py', 'materials.py', 'backups.py', 'codex_history.py', 'career_experiences.py', 'experience_catalog.py', 'experience_grounding.py', 'experience_usage.py', 'career_pipeline.py', 'career_keywords.py', 'career_discovery.py', 'job_pages.py', 'career_fit.py', 'transition.py') + UPDATE_RUNTIME_FILES
SOURCE_FILES = ('launcher.py', 'server.py', 'materials_map.py') + SKILL_RUNTIME_FILES
STATIC_FILES = ('static/index.html', 'static/app.js', 'static/style.css', 'static/tutorial.js',
                'static/workspace.css', 'static/applications.js', 'static/experience-map.js', 'static/experience-map.css',
                'static/career-experiences.js', 'static/experience-guidance.js', 'static/career-keywords.js', 'static/career-keywords.css', 'static/career-discovery.js',
                'static/experience-catalog.js', 'static/experience-catalog.css', 'static/profile-summary.js', 'static/profile-summary.css', 'static/tutorial-guide.css',
                'static/updates.js', 'static/visuals.css', 'static/design-system.css', 'static/applications-design.css', 'static/experience-design.css', 'static/library-design.css',
                'static/career-pages.css',
                'static/art/home-assistant-cards.webp', 'static/art/home-career-document.webp',
                'static/art/career-archive-v1.webp', 'static/art/career-connections-v1.webp')
SKILL_FILES = ('skills/career-room/SKILL.md', 'skills/career-room/agents/openai.yaml',
               'skills/career-room/scripts/career_room.py', 'skills/career-room/references/writing-strategy.md',
               'skills/career-room/references/korean-style.md')
SKILL_RUNTIME_DATA_FILES = tuple('skills/career-room/scripts/runtime/' + name for name in SKILL_RUNTIME_FILES)
LEGAL_FILES = ('LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md')
SKILL_LEGAL_DATA_FILES = tuple('skills/career-room/' + name for name in LEGAL_FILES)
SKILL_GENERATED_DATA_FILES = ('skills/career-room/' + RELEASE_FILE,)
RUNTIME_LICENSE_FILES = tuple('licenses/' + name for name in
                              ('TCL-8.6.txt', 'TK-8.6.txt', 'OPENSSL-3.txt', 'LIBFFI.txt',
                               'ZLIB.txt', 'BZIP2.txt', 'EXPAT.txt', 'SQLITE.txt',
                               'ZSTD.txt', 'CPYTHON-3.14-NOTICES.txt', 'CRYPTOGRAPHY.txt'))
MICROSOFT_RUNTIME_PREFIXES = ('vcruntime', 'msvcp', 'concrt')
CPYTHON_NOTICE_HASHES = {
    '3.12.14': '341832873fd316a37927e79385093fbbfd40a467428480835fe435a80cadf4e5',
    '3.14.8': 'cd6f471c0bfdb099efefc25ddff9b3df8bf62e10428987f1f05e6f2f9e35d563',
}
PROJECT = Path(__file__).resolve().parent
START = '''# CareerRoom v{version} 시작하기 · 미게시 후보

AI 작업의 기준 화면은 Codex Desktop입니다. 로그인과 모델 선택도 Codex에서 합니다.
career-room 스킬이 자료 등록·조회, 지원서 작성·저장, 면접 준비의 기본 경로입니다.
웹은 자료를 일괄 가져오고 저장된 내용·구조를 확인하는 선택적 보조 화면입니다.
처음이라면 웹의 ‘처음 사용 안내’도 참고할 수 있습니다.
이 네이티브 앱 배포본은 Python 설치가 필요하지 않습니다. 별도 CareerRoom-skill.zip만 사용하는 경로에는 Python 3.11 이상이 필요합니다.
AI 작업에는 Codex Desktop 설치와 사용 가능한 계정이 필요합니다.

1. ZIP을 먼저 모두 풀어 주세요.
   - Windows: CareerRoom 폴더 안의 CareerRoom.exe를 실행합니다. _internal은 함께 보관하세요.
     Microsoft Visual C++ 런타임 DLL은 배포본에 포함하지 않습니다.
     VCRUNTIME140.dll 누락 또는 Python DLL을 불러올 수 없다는 메시지가 나오면 Microsoft 공식 x64 런타임을 설치한 뒤 다시 실행하세요.
     공식 안내: https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist
   - Mac: 배포 아키텍처에 맞는 CareerRoom.app을 실행합니다.
   이 시험 배포본은 서명·공증하지 않았습니다. OS나 조직 정책이 실행을 차단할 수 있습니다.
   차단되면 배포자에게 서명된 배포본 또는 실행 가능 여부를 확인하세요.
2. 앱에서 커리어룸 전용 프로젝트 경로를 확인합니다. 기존 나의 공간·나의 비서 데이터와 백업을 보존하세요.
   자료는 Codex 스킬에서 등록하거나 선택적으로 웹에서 일괄 가져올 수 있습니다.
   가져오기 전 shared(지원에 활용할 공통 자료) 또는 personal(개인 전용 자료) 범위를 선택하세요.
   자료 등록은 사실 확정이나 AI 분석 완료를 뜻하지 않습니다.
3. 웹의 Codex 시작 기능을 사용합니다.
   - Mac: Codex 앱에 프로젝트 열기를 요청합니다. 자동 열기 성공을 보장하지 않습니다.
   - Windows: 화면에 표시된 경로를 Codex에서 직접 프로젝트로 추가합니다.
   열리지 않으면 Mac도 같은 경로를 직접 추가하세요.
4. 처음에는 생성된 프로젝트·훅·MCP 설정을 검토하고 Codex의 신뢰 절차를 완료합니다.
   MCP가 연결됐는지 확인하고 자료 조회를 요청하세요. 설정 파일 존재만으로 준비 완료가 아닙니다.
   연결 명령은 패키징된 실행 파일의 --memory-connector --mcp --data-dir 경로를 사용합니다.
   전역 설정이나 보안 정책을 변경할 필요는 없습니다.
5. 전용 프로젝트에 career-room 스킬과 로컬 helper·런타임이 설치됩니다. `$career-room`을 입력하고 공고 링크와 문항·지원서 파일을 주세요.
   자료 조사·지원서 작성과 수정·저장·제출본 등록·면접 준비는 Codex에 요청합니다.
   웹을 닫은 상태에서도 네이티브 MCP로 작업합니다. MCP를 사용할 수 없으면 스킬의 로컬 helper를 사용합니다.
   네이티브 MCP는 Python 설치 없이 사용하며, Python helper를 직접 실행하려면 Python 3.11 이상이 필요합니다.
   Codex에서 실제 호출·저장 성공을 확인하세요. 설정·설치 파일 존재만으로 연결이나 AI 실행을 보장하지 않습니다.
   각 문항의 최종 답변은 본문만 담긴 별도 코드 블록으로 받습니다.
   글자 수·근거·확인 사항은 블록 밖에 표시하고, 수정 요청은 문항 번호를 지정하세요.
   처음 읽는 독자의 관점으로 기본 검토합니다. 검토 최대 2회·자동 수정 1회 후 남은 의문은 확인사항으로 표시합니다.
6. 필요할 때 웹으로 저장 내용·구조를 확인하고 백업을 보관합니다. 문항별 답변 복사는 본문만 복사합니다.
   AI 초안과 모의 답변은 실제 경력이나 제출 완료로 취급하지 않습니다. 제출은 직접 검토하세요.

개인 자료는 로컬에 저장됩니다. Codex의 AI 작업에는 선택한 자료가 전달될 수 있으므로
Codex 계정과 공유 범위를 확인하세요. 백업에는 개인 자료가 포함되니 본인 보관처에 저장하세요.
새 버전 실행 전 이전 앱을 종료하고, 기존 데이터와 백업을 보존하세요.
네이티브 앱에는 업데이트 서명 검증용 cryptography=={cryptography_version}가 포함됩니다.
별도 Python 스킬은 일반 helper 작업에 외부 패키지가 필요하지 않습니다.
스킬 업데이트를 사용할 Python 환경에만 python -m pip install cryptography=={cryptography_version}를 실행하세요.
'''.format(version=VERSION, cryptography_version=CRYPTOGRAPHY_VERSION)


def release_bytes(kind):
    return json.dumps(metadata(kind=kind), ensure_ascii=False, sort_keys=True).encode('utf-8')


def release_name(system=None, machine=None):
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    systems = {'Darwin': 'macos', 'Windows': 'windows'}
    arches = {'aarch64': 'arm64', 'arm64': 'arm64', 'amd64': 'x86_64', 'x86_64': 'x86_64'}
    if system not in systems or machine not in arches:
        raise ValueError(f'Unsupported native build platform: {system}/{machine}')
    return f'{APP}-{systems[system]}-{arches[machine]}.zip'


def forbidden_path(name):
    parts = PurePosixPath(name.replace('\\', '/')).parts
    for part in parts:
        lowered = part.lower()
        if lowered.endswith('.dll') and lowered.startswith(MICROSOFT_RUNTIME_PREFIXES):
            return True
        if lowered in {'.data', 'evidence', 'auth.json', '.codex', '.ssh', '.env', 'logs', 'log', 'fixtures', 'demo-data',
                           'simulated-data', 'synthetic-data', 'run_demo.py'}:
            return True
        if lowered.startswith(('.env.', 'testpersonal', 'test_personal', 'simulated', 'synthetic', 'demo_data')):
            return True
        if lowered.endswith(('.log', '.jsonl', '.sqlite', '.sqlite3', '.db', '.sqlite-wal', '.sqlite-shm', '.db-wal', '.db-shm', '.sqlite3-wal', '.sqlite3-shm')):
            return True
    return False


def validate_entrypoint_assets(stage):
    """Reject entrypoint assets that the explicit package allowlist would omit."""
    class Assets(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attribute = {'script': 'src', 'link': 'href', 'img': 'src', 'source': 'src'}.get(tag)
            value = dict(attrs).get(attribute) if attribute else None
            if not value:
                return
            url = urlsplit(value)
            if url.scheme or url.netloc or not url.path:
                return
            path = PurePosixPath(unquote(url.path).lstrip('/'))
            if '..' in path.parts or '\\' in str(path):
                raise ValueError('Unsafe static entrypoint asset')
            relative = path.as_posix()
            if not relative.startswith('static/'):
                relative = 'static/' + relative
            if relative not in STATIC_FILES or not (Path(stage) / relative).is_file():
                raise ValueError('Static entrypoint asset is not packaged: ' + relative)
    Assets().feed((Path(stage) / 'static/index.html').read_text(encoding='utf-8'))


def stage_sources(project, stage):
    """Copy ONLY reviewed source/static paths; no recursive project copy or glob."""
    project, stage = Path(project), Path(stage)
    stage.mkdir(parents=True, exist_ok=False)
    for relative in SOURCE_FILES + STATIC_FILES + SKILL_FILES:
        source = project / relative
        # Reject a symlink in any component under the project, even if it points inside.
        for component in (source, *source.parents):
            if component == project:
                break
            if component.is_symlink():
                raise ValueError(f'Symlink source is forbidden: {relative}')
        if not source.is_file() or forbidden_path(relative):
            raise ValueError(f'Missing or unsafe allowlisted source: {relative}')
        target = stage / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    validate_entrypoint_assets(stage)
    # Generated only in the build stage; never add recursive runtime copies to source skills/.
    for name, relative in zip(SKILL_RUNTIME_FILES, SKILL_RUNTIME_DATA_FILES):
        target = stage / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(stage / name, target)
    for name, relative in zip(LEGAL_FILES, SKILL_LEGAL_DATA_FILES):
        source = project/name
        if source.is_symlink() or not source.is_file(): raise ValueError('Missing or unsafe legal source: '+name)
        target = stage/relative
        shutil.copyfile(source,target)
    (stage / SKILL_GENERATED_DATA_FILES[0]).write_bytes(release_bytes('skill'))


def native_data_arguments(stage):
    """Bundle explicit files, including source text used to install a standalone skill.

    Frozen modules do not necessarily have readable .py files. workspace.career_skill_files
    reads the staged scripts/runtime sources; no project directory is added wholesale.
    """
    stage = Path(stage)
    arguments = []
    for name in STATIC_FILES + SKILL_FILES + SKILL_RUNTIME_DATA_FILES + SKILL_LEGAL_DATA_FILES + SKILL_GENERATED_DATA_FILES:
        destination = PurePosixPath(name).parent.as_posix()
        arguments.extend(['--add-data', f'{stage / name}{os.pathsep}{destination}'])
    return arguments


def native_dependency_arguments():
    # Include the Rust/OpenSSL backend and metadata even when updater imports are lazy.
    return ['--collect-all', 'cryptography', *[argument for name in ('experience_catalog.py','experience_grounding.py','experience_usage.py') + UPDATE_RUNTIME_FILES
            for argument in ('--hidden-import', Path(name).stem)]]


def native_interpreter_data_arguments():
    # The Codex-provided interpreter loads this public certificate file from
    # SSLContext.__new__. Keep the interpreter's TLS policy intact when frozen.
    certificate = Path(ssl.__file__).with_name('codex-rejected-cas.pem')
    return ['--add-data', f'{certificate}{os.pathsep}.'] if certificate.is_file() else []


def audit_tree(root):
    root = Path(root).resolve()
    for path in root.rglob('*'):
        relative = path.relative_to(root).as_posix()
        if forbidden_path(relative):
            raise ValueError(f'Private data in release: {relative}')
        if path.is_symlink():
            target = path.resolve()
            if not target.is_relative_to(root) or not target.exists():
                raise ValueError(f'Unsafe bundle symlink: {relative}')


def audit_zip(archive):
    with zipfile.ZipFile(archive) as bundle:
        if bundle.testzip() is not None:
            raise ValueError('Corrupt ZIP')
        for entry in bundle.infolist():
            path = PurePosixPath(entry.filename.replace('\\', '/'))
            if path.is_absolute() or '..' in path.parts or ':' in entry.filename or forbidden_path(entry.filename):
                raise ValueError(f'Unsafe ZIP member: {entry.filename}')
            if stat.S_ISLNK(entry.external_attr >> 16):
                target = bundle.read(entry).decode('utf-8')
                if target.startswith(('/', '\\')) or ':' in target:
                    raise ValueError(f'Absolute ZIP symlink: {entry.filename}')
                resolved = list(path.parent.parts)
                for part in PurePosixPath(target.replace('\\', '/')).parts:
                    if part == '..':
                        if len(resolved) <= 1:
                            raise ValueError(f'Escaping ZIP symlink: {entry.filename}')
                        resolved.pop()
                    elif part != '.':
                        resolved.append(part)


def smoke_environment():
    env = os.environ.copy()
    # Launcher self-test uses temporary data and never reads authentication.
    # Preserve user directory configuration; remove only credential/runtime overrides.
    for key in tuple(env):
        if key in {'OPENAI_API_KEY', 'OPENAI_ADMIN_KEY', 'CODEX_API_KEY',
                   'CODEX_AUTH_TOKEN', 'OPENAI_ACCESS_TOKEN', 'CAREER_SELF_TEST_OUTPUT',
                   'PYTHONPATH', 'PYTHONHOME'}:
            env.pop(key)
    return env


def smoke(executable, workspace):
    """Launcher must exit 0 with a JSON object and no GUI/external network for --self-test."""
    smoke_dir = Path(workspace) / 'smoke-work'
    smoke_dir.mkdir()
    report = smoke_dir / 'self-test.json'
    env = smoke_environment()
    result = subprocess.run([str(executable), '--self-test', '--self-test-output', str(report)], cwd=smoke_dir, env=env,
                            capture_output=True, text=True, encoding='utf-8', timeout=60, check=True)
    # Windows --windowed has no stdout; launcher can write this explicit report path.
    raw = report.read_text(encoding='utf-8') if report.is_file() else result.stdout
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError('Self-test must produce JSON via --self-test-output or stdout') from exc
    if not isinstance(payload, dict) or not payload or payload.get('ok') is False:
        raise ValueError('Self-test returned an empty/failed JSON object')
    return payload


def smoke_connector(executable, workspace):
    """Check frozen stdio MCP including career.py import and empty DB read; no user/global config."""
    directory = Path(workspace) / 'connector-work'
    directory.mkdir()
    requests = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
         'params': {'protocolVersion': '2024-11-05', 'capabilities': {},
                    'clientInfo': {'name': 'career-package-smoke', 'version': VERSION}}},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
        {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
         'params': {'name': 'career_list', 'arguments': {'kind': 'applications'}}},
        {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
         'params': {'name': 'career_materials', 'arguments': {'action': 'status'}}},
    ]
    result = subprocess.run([str(executable), '--memory-connector', '--mcp',
                             '--data-dir', str(directory / 'data')],
                            input=''.join(json.dumps(item) + '\n' for item in requests),
                            cwd=directory, env=smoke_environment(), capture_output=True,
                            text=True, encoding='utf-8', timeout=30, check=True)
    try:
        replies = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        if len(replies) != 4 or any(not isinstance(reply, dict) for reply in replies):
            raise ValueError('Expected four MCP replies')
        by_id = {reply['id']: reply for reply in replies}
        if set(by_id) != {1, 2, 3, 4} or any('error' in reply for reply in replies):
            raise ValueError('Invalid MCP reply IDs or RPC error')
        initialized = by_id[1]['result']
        tools = by_id[2]['result']['tools']
        names = {tool['name'] for tool in tools}
        required = {'memory_search', 'memory_pending', 'career_list',
                    'career_application_save', 'career_submitted_version',
                    'career_interview_prepare', 'career_interview_save', 'career_practice', 'career_reader_review',
                    'career_writing_plan', 'career_content_review', 'career_writing_feedback',
                    'career_materials', 'career_backup'}
        if not initialized.get('serverInfo') or not required <= names:
            raise ValueError('Missing required MCP memory/career tools')
        # Listing schemas alone never imports career.py. Invoke its empty-DB read path.
        called = by_id[3]['result']
        if called.get('isError'):
            raise ValueError('career_list returned a tool error')
        content = called['content']
        if len(content) != 1 or content[0].get('type') != 'text':
            raise ValueError('career_list must return one JSON text result')
        if json.loads(content[0]['text']) != {'items': []}:
            raise ValueError('career_list did not return an empty applications collection')
        called = by_id[4]['result']
        content = called['content']
        if called.get('isError') or len(content) != 1 or content[0].get('type') != 'text':
            raise ValueError('career_materials returned a tool error or invalid content')
        materials = json.loads(content[0]['text'])
        if not isinstance(materials, dict) or materials.get('documents') != [] or materials.get('counts') != {'active': 0, 'shared': 0, 'personal': 0, 'superseded': 0}:
            raise ValueError('career_materials did not return an empty materials collection')
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError('Packaged --memory-connector failed stdio MCP readiness') from exc
    return {'ok': True, 'tools': len(tools)}


def runtime_metadata():
    import tkinter
    return {'python': platform.python_version(), 'openssl': ssl.OPENSSL_VERSION,
            'sqlite': sqlite3.sqlite_version, 'tcl': str(tkinter.TclVersion),
            'tk': str(tkinter.TkVersion), 'cryptography': importlib.metadata.version('cryptography')}


def collect_cryptography_notices():
    """Use only license files from the installed, pinned cryptography distribution."""
    distribution = importlib.metadata.distribution('cryptography')
    if distribution.version != CRYPTOGRAPHY_VERSION:
        raise ValueError(f'Use cryptography=={CRYPTOGRAPHY_VERSION}; installed: {distribution.version}')
    result = {}
    for name in ('LICENSE', 'LICENSE.APACHE', 'LICENSE.BSD'):
        matches = [file for file in distribution.files or ()
                   if file.name == name and len(file.parts) == 3
                   and file.parts[0].endswith('.dist-info') and file.parts[1] == 'licenses']
        if len(matches) != 1:
            raise ValueError('Missing installed cryptography license: ' + name)
        path = Path(distribution.locate_file(matches[0]))
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size < 200000:
            raise ValueError('Unsafe installed cryptography license: ' + name)
        raw = path.read_bytes()
        result[f'CRYPTOGRAPHY-{distribution.version}-{name}.txt'] = {
            'raw': raw, 'sha256': hashlib.sha256(raw).hexdigest(),
            'source': f'https://github.com/pyca/cryptography/blob/{distribution.version}/{name} (installed distribution license)',
        }
    return result


def validate_native_runtime(runtime, system):
    if system == 'Darwin':
        python = tuple(int(part) for part in runtime['python'].split('.'))
        match = re.match(r'OpenSSL (\d+)\.(\d+)\.(\d+)', runtime['openssl'])
        openssl = tuple(map(int, match.groups())) if match else ()
        if python < (3, 12, 14) or openssl < (3, 5, 8):
            raise ValueError('Mac build requires refreshed Python >=3.12.14 and OpenSSL >=3.5.8; old runtime excluded')


def collect_runtime_notices(runtime, extra_notices=None):
    """Select actual interpreter notices; never label 3.14/8.6 as the installed Mac runtime.

    Tcl/Tk 9.0 official license.terms was checked against the reviewed 8.6 snapshots:
    the complete bytes and SHA256 are identical. Preserve those bytes with 9.0 attribution.
    A different CPython requires its exact release Doc/license.rst and provenance manifest.
    """
    collected = {}
    def add(name, raw, source):
        collected[name] = {'raw': raw, 'source': source, 'sha256': hashlib.sha256(raw).hexdigest()}

    python = runtime['python']
    name = f'CPYTHON-{python}-NOTICES.txt'
    url = f'https://raw.githubusercontent.com/python/cpython/v{python}/Doc/license.rst'
    if python == '3.14.8' and extra_notices is None:
        raw = project_notices(('licenses/CPYTHON-3.14-NOTICES.txt',))['licenses/CPYTHON-3.14-NOTICES.txt']
    else:
        if extra_notices is None:
            raise ValueError(f'Missing exact CPython {python} notices; provide --runtime-notices with {name} and SOURCES.json')
        directory = Path(extra_notices)
        if directory.is_symlink(): raise ValueError('Symlink runtime notice directory is forbidden')
        source, manifest = directory / name, directory / 'SOURCES.json'
        if source.is_symlink() or manifest.is_symlink(): raise ValueError('Symlink runtime notice is forbidden')
        if not source.is_file() or not manifest.is_file(): raise ValueError('Missing exact runtime notice or SOURCES.json: ' + name)
        if source.stat().st_size > 200000 or manifest.stat().st_size > 200000: raise ValueError('Runtime notice or manifest too large')
        raw = source.read_bytes()
        entry = json.loads(manifest.read_text(encoding='utf-8')).get(name, {})
        if entry.get('source') != url or entry.get('sha256') != hashlib.sha256(raw).hexdigest():
            raise ValueError('Runtime notice provenance/hash mismatch: ' + name)
    if not raw or (python in CPYTHON_NOTICE_HASHES and hashlib.sha256(raw).hexdigest() != CPYTHON_NOTICE_HASHES[python]):
        raise ValueError('Exact CPython release notice hash mismatch: ' + name)
    add(name, raw, url)
    for component, key in (('TCL', 'tcl'), ('TK', 'tk')):
        version = runtime[key]
        if version not in ('8.6', '9.0'):
            raise ValueError('Unreviewed Tcl/Tk notice version: ' + version)
        reviewed = f'licenses/{component}-8.6.txt'
        raw = project_notices((reviewed,))[reviewed]
        expected = json.loads((PROJECT / 'licenses/SOURCES.json').read_text(encoding='utf-8'))[component + '-8.6.txt']['sha256']
        if hashlib.sha256(raw).hexdigest() != expected: raise ValueError('Tcl/Tk notice hash mismatch')
        branch = 'core-' + version.replace('.', '-') + '-branch'
        add(f'{component}-{version}.txt', raw,
            f'https://raw.githubusercontent.com/tcltk/{component.lower()}/{branch}/license.terms')
    reference_names = tuple(name for name in RUNTIME_LICENSE_FILES
                            if not any(part in name for part in ('TCL-', 'TK-', 'CPYTHON-', 'ZSTD', 'CRYPTOGRAPHY')))
    if tuple(map(int, python.split('.')[:2])) >= (3, 14): reference_names += ('licenses/ZSTD.txt',)
    for name, raw in project_notices(reference_names).items(): add(name, raw, 'reviewed project license snapshot')
    installed = (Path(sys.base_prefix) / 'LICENSE.txt',
                 Path(sys.base_prefix) / 'lib' / f'python{sys.version_info.major}.{sys.version_info.minor}' / 'LICENSE.txt')
    for path in installed:
        if path.is_file() and path.stat().st_size:
            add(f'PYTHON-{python}-INSTALLED-LICENSE.txt', path.read_bytes(), 'installed interpreter license')
            break
    else:
        raise ValueError('Missing installed Python license; refusing incomplete runtime notices')
    collected.update(collect_cryptography_notices())
    return collected


def license_text(runtime=None, notices=None):
    runtime = runtime or runtime_metadata()
    notices = notices if notices is not None else collect_runtime_notices(runtime)
    sections = ['CareerRoom bundled runtime notices\n',
                json.dumps(runtime, ensure_ascii=False, sort_keys=True) + '\n']
    for name, entry in notices.items():
        sections.extend(['\n' + name + '\n', 'Source: ' + entry['source'] + '\n',
                         'SHA256: ' + entry['sha256'] + '\n', entry['raw'].decode('utf-8')])
    for name in ('pyinstaller', 'pyinstaller-hooks-contrib', 'altgraph', 'packaging', 'macholib', 'pefile', 'pywin32-ctypes'):
        try:
            distribution = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        sections.append(f'\n{name} {distribution.version}\n')
        for file in distribution.files or ():
            if any(part.lower().startswith(('license', 'copying')) for part in file.parts):
                path = distribution.locate_file(file)
                if path.is_file():
                    sections.append(path.read_text(encoding='utf-8', errors='replace'))
    return '\n'.join(sections)

def project_notices(names=LEGAL_FILES):
    notices = {}
    for name in names:
        source = PROJECT / name
        for part in (source, *source.parents):
            if part == PROJECT:
                break
            if part.is_symlink():
                raise ValueError('Symlink legal notice is forbidden: ' + name)
        if not source.is_file() or not source.stat().st_size:
            raise ValueError('Missing project legal notice: ' + name)
        notices[name] = source.read_bytes()
    return notices


def make_archive(product, destination, system, notices):
    product, destination = Path(product), Path(destination)
    audit_tree(product)
    legal = project_notices()  # Validate before creating any archive.
    # The updater replaces this exact root, not Contents/Resources or _internal.
    (product / RELEASE_FILE).write_bytes(release_bytes('app'))
    if system == 'Darwin':
        # Offline updates contain only the app root; its notices must travel with it.
        (product / 'START.md').write_text(START, encoding='utf-8')
        (product / 'THIRD_PARTY_LICENSES.txt').write_text(notices, encoding='utf-8')
        for name, raw in legal.items():
            (product / name).write_bytes(raw)
        subprocess.run(['ditto', '-c', '-k', '--sequesterRsrc', '--keepParent', str(product), str(destination)], check=True)
        with zipfile.ZipFile(destination, 'a', compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr('START.md', START)
            bundle.writestr('THIRD_PARTY_LICENSES.txt', notices)
            for name, raw in legal.items():
                bundle.writestr(name, raw)
    else:
        with zipfile.ZipFile(destination, 'w', compression=zipfile.ZIP_DEFLATED) as bundle:
            for path in sorted(product.rglob('*')):
                if path.is_symlink():
                    raise ValueError('Windows release cannot contain symlinks')
                if path.is_file():
                    bundle.write(path, (Path(APP) / path.relative_to(product)).as_posix())
            bundle.writestr(f'{APP}/START.md', START)
            bundle.writestr(f'{APP}/THIRD_PARTY_LICENSES.txt', notices)
            for name, raw in legal.items():
                bundle.writestr(f'{APP}/' + name, raw)
    audit_zip(destination)


def executable_mode(system):
    # Windows windowed bootloaders set stdin/stdout to None, breaking stdio MCP.
    return '--console' if system == 'Windows' else '--windowed'


def macos_bundle_spec(source):
    """Set release versions before BUNDLE creates and signs the app, never after."""
    tree = ast.parse(source)
    bundles = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
               and isinstance(node.func, ast.Name) and node.func.id == 'BUNDLE']
    if len(bundles) != 1 or any(keyword.arg == 'info_plist' for keyword in bundles[0].keywords):
        raise ValueError('Expected one generated BUNDLE without an existing info_plist')
    info = {'CFBundleShortVersionString': release_info.VERSION,
            'CFBundleVersion': str(release_info.RELEASE_SEQUENCE)}
    bundles[0].keywords.append(ast.keyword(arg='info_plist', value=ast.parse(repr(info), mode='eval').body))
    return ast.unparse(ast.fix_missing_locations(tree)) + '\n'


def build_native(stage, workspace, system, env):
    """Keep native options intact; macOS builds the reviewed versioned spec."""
    options = [executable_mode(system), '--onedir', '--name', APP,
               '--specpath', str(workspace / 'spec'),
               *(['--target-architecture', {'aarch64': 'arm64'}.get(platform.machine().lower(), platform.machine().lower()),
                  '--osx-bundle-identifier', APP] if system == 'Darwin' else []),
               *native_data_arguments(stage), *native_dependency_arguments(), *native_interpreter_data_arguments(), str(stage / 'launcher.py')]
    command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
               '--distpath', str(workspace / 'dist'), '--workpath', str(workspace / 'work')]
    if system == 'Darwin':
        subprocess.run([sys.executable, '-m', 'PyInstaller.utils.cliutils.makespec', *options],
                       cwd=stage, env=env, check=True)
        spec = workspace / 'spec' / (APP + '.spec')
        spec.write_text(macos_bundle_spec(spec.read_text(encoding='utf-8')), encoding='utf-8')
        command.append(str(spec))
    else:
        command.extend(options)
    subprocess.run(command, cwd=stage, env=env, check=True)


def omit_microsoft_runtime(product):
    """Use the user's official installed runtime; do not redistribute Microsoft's DLLs."""
    removed = []
    for path in sorted(Path(product).rglob('*')):
        if path.is_file() and path.name.lower().endswith('.dll') and path.name.lower().startswith(MICROSOFT_RUNTIME_PREFIXES):
            removed.append(path.name)
            path.unlink()
    return removed


def build(output=None, skip_smoke=False, runtime_notices=None):
    system = platform.system()
    filename = release_name(system)
    actual = importlib.metadata.version('pyinstaller')
    if actual != PYINSTALLER_VERSION:
        raise ValueError(f'Use PyInstaller=={PYINSTALLER_VERSION}; installed: {actual}')
    output = Path(output).expanduser().resolve() if output else PROJECT / 'output' / filename
    if output.suffix.lower() != '.zip':
        output = output / filename
    if output.exists():
        raise FileExistsError(f'Refusing to overwrite existing release: {output}')
    runtime = runtime_metadata()
    validate_native_runtime(runtime, system)
    collected_notices = collect_runtime_notices(runtime, runtime_notices)
    notices = license_text(runtime, collected_notices)
    # Explicit OS temp placement, unaffected by a TMPDIR pointing into the archive.
    base = Path('/tmp') if system == 'Darwin' else Path(tempfile.gettempdir())
    if base.resolve().is_relative_to(PROJECT.resolve()):
        raise ValueError('Build workspace must be outside the project')
    with tempfile.TemporaryDirectory(prefix='career-package-build-', dir=base) as temporary:
        workspace = Path(temporary)
        stage = workspace / 'source'
        stage_sources(PROJECT, stage)
        dist = workspace / 'dist'
        env = os.environ.copy()
        env.pop('PYTHONPATH', None)
        env.pop('PYTHONHOME', None)
        env['PYINSTALLER_CONFIG_DIR'] = str(workspace / 'pyinstaller-config')
        build_native(stage, workspace, system, env)
        product = dist / (f'{APP}.app' if system == 'Darwin' else APP)
        executable = product / ('Contents/MacOS/' + APP if system == 'Darwin' else APP + '.exe')
        if not executable.is_file():
            raise ValueError(f'Missing native executable: {executable}')
        (product / RELEASE_FILE).write_bytes(release_bytes('app'))
        omitted_runtime = omit_microsoft_runtime(product) if system == 'Windows' else []
        audit_tree(product)
        result = None if skip_smoke else smoke(executable, workspace)
        connector = None if skip_smoke else smoke_connector(executable, workspace)
        # Scan again: a misbehaving self-test must not leave personal state in the bundle.
        archive = workspace / filename
        make_archive(product, archive, system, notices)
        output.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation avoids clobbering a release made concurrently.
        with archive.open('rb') as source, output.open('xb') as target:
            shutil.copyfileobj(source, target)
    return {'output': str(output), 'version': VERSION, 'status': 'prepared_not_published',
            'platform': system, 'arch': platform.machine(),
            'runtime': runtime,
            'runtime_notice_sources': {name: {key: value for key, value in entry.items() if key != 'raw'}
                                      for name, entry in collected_notices.items()},
            'pyinstaller': actual, 'smoke': 'skipped' if skip_smoke else 'passed', 'self_test': result, 'connector_self_test': connector,
            'microsoft_runtime': {'bundled': False, 'omitted': omitted_runtime,
                                  'installation': 'https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist'} if system == 'Windows' else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='ZIP filename or output directory (default: ./output)')
    parser.add_argument('--skip-smoke', action='store_true', help='Skip packaged launcher --self-test; reported as skipped')
    parser.add_argument('--runtime-notices', type=Path, help='Exact CPython release notices and SOURCES.json when differing from the reviewed Windows 3.14.8 snapshot')
    args = parser.parse_args(argv)
    print(json.dumps(build(args.output, args.skip_smoke, args.runtime_notices), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
