#!/usr/bin/env python3
"""Local-only career MVP. Run: python3 server.py [--port 8765] [--data-dir PATH]."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import platform
import re
import secrets
import subprocess
import sys
import threading
import uuid
from urllib.parse import parse_qs, unquote, urlsplit

from extract import ExtractError, MAX_FILE, extract_text
import importers
from forms import answer_sections, check_answers, count, days_until, measure, limit_state, parse_questions, replace_answer
from sources import KEY_KINDS, board_api, fetch_jobs, match_job, safe_url
from reader_review import summary as reader_summary
from materials import Materials
from materials_map import MaterialsMap
from store import Store, now
from workspace import Workspace, drain_spool
from career import Career
from writing import Writing
from career_keywords import CareerKeywords
from career_experiences import CareerExperiences
from experience_catalog import ExperienceCatalog
from career_discovery import CareerDiscovery
from career_pipeline import CareerPipeline
from interviews import ConflictError
from release_info import VERSION as APP_VERSION

ROOT = Path(__file__).resolve().parent
MAX_BODY = 1024 * 1024
MAX_MATERIAL_SELECTION = 40
# Application assets have fixed formats. Windows registry MIME associations must
# not turn JavaScript/CSS into a type rejected by the browser's nosniff policy.
STATIC_TYPES = {'.html':'text/html; charset=utf-8', '.css':'text/css; charset=utf-8',
                '.js':'text/javascript; charset=utf-8', '.svg':'image/svg+xml',
                '.png':'image/png', '.jpg':'image/jpeg', '.jpeg':'image/jpeg',
                '.ico':'image/vnd.microsoft.icon', '.webp':'image/webp',
                '.woff':'font/woff', '.woff2':'font/woff2'}
TASK_LABELS = {'connect': 'Codex 연결 확인', 'sync': '새 공고 받기', 'evaluate': '나와 맞는 정도 살펴보기',
               'application': '지원서 초안 작성', 'assistant': '비서 답변', 'memory': '대화에서 기억 정리', 'import_job': '붙여 넣은 공고 정리',
               'fit': '글자 수 맞추기', 'interview': '면접 준비 자료 만들기', 'followup': '문의 메일 초안 쓰기', 'cross_check': '이력 사실 대조',
               'import_folder': '폴더에서 이력 찾기', 'keyword_analysis':'Codex 강점·직무 분석', 'job_discovery':'키워드로 맞춤 공고 찾기', 'experience_analysis':'Codex 경험 자동 정리'}
# Short, friendly Korean messages for errors users can hit from the UI.
FRIENDLY = {'Task queue is full; try again later': '지금 처리 중인 작업이 많아요. 잠시 후 다시 시도해 주세요.',
            'Server is shutting down': '앱을 종료하는 중이에요. 다시 실행한 뒤 이용해 주세요.',
            'Unsupported source kind': '지원하지 않는 공고 가져오기 방식이에요.',
            'Manual sources do not support sync; paste a job instead': '직접 등록한 곳은 자동으로 받아올 수 없어요. 공고를 붙여 넣어 주세요.',
            'Unsupported sync interval': '선택할 수 없는 업데이트 주기예요.',
            'Unknown profile field': '저장할 수 없는 항목이 포함돼 있어요.',
            'Invalid memory kind or scope': '기억 유형이나 범위를 다시 선택해 주세요.',
            'Codex is busy; retry login after the current task': '지금 작업이 끝난 뒤 다시 로그인해 주세요.',
            'Codex returned an empty or invalid draft': 'Codex가 초안을 끝까지 만들지 못했어요. 다시 시도해 주세요.',
            'Codex returned an empty or oversized answer': 'Codex 답변을 받지 못했어요. 다시 시도해 주세요.',
            'Use a supported Greenhouse or Lever public board URL': 'Greenhouse 또는 Lever 채용 페이지 주소를 넣어 주세요.',
            'Use an http(s) URL without credentials': 'https://로 시작하는 주소를 넣어 주세요.',
            'Board URL must use HTTPS on the standard port': 'https://로 시작하는 채용 페이지 주소를 넣어 주세요.'}


class DuplicateJob(Exception):
    """Raised when a posting already exists; the HTTP layer replies 409 with the existing job id."""
    def __init__(self, job):
        super().__init__('이미 넣어 둔 공고예요: ' + f"{job.get('company') or '회사 미확인'} · {job.get('title') or '공고'}")
        self.job = job


def friendly(message):
    message = str(message)
    if message in FRIENDLY:
        return FRIENDLY[message]
    if re.fullmatch(r'\w+: expected .*', message):
        return '입력한 내용의 길이나 형식을 확인해 주세요. (' + message.split(':')[0] + ')'
    return message
SYNC_INTERVALS = (0, 60, 180, 360, 720, 1440)  # minutes; 0 turns automatic sync off
FIT_ORDER = {'high': 4, 'medium': 3, None: 2, 'unknown': 2, 'low': 1}
EVALUATE_BATCH = 8
EVALUATE_LIMIT = 24
CREDENTIAL_FIELDS = ('saramin_key', 'wanted_client_id', 'wanted_client_secret')
# Application pipeline. 'drafted' is open but nothing was sent, so it never counts as waiting.
PIPELINE = ('drafted', 'applied', 'document_passed', 'interview', 'offer', 'hired', 'rejected', 'no_response', 'withdrawn')
FINAL = ('hired', 'rejected', 'no_response', 'withdrawn')
FOLLOW_UP_DAYS = 10
FIT_ATTEMPTS = 3
CLICHES = ('열정', '시너지', '최선을 다하겠습니다', '성장하는 인재', '누구보다', '밑거름', '일익을 담당', '글로벌 인재', '소통하는 인재')
PROMISE_ENDING = re.compile(r'(입사|합류|근무)\s*(한\s*)?(후|뒤|하게\s*된다면|하면)[^.!?\n]{0,120}(겠습니다|하겠다|할\s*것입니다|싶습니다)[.!?]?\s*$')


def ending_promises(body):
    """True when the last sentence of an answer is an 'after joining I will…' promise."""
    sentences = [s for s in re.split(r'(?<=[.!?])\s+', (body or '').strip()) if s.strip()]
    return bool(sentences) and bool(PROMISE_ENDING.search(sentences[-1].strip()))


# Work-style profile (E): used by the fit review's culture dimension and the eligibility gate.
WORK_STYLE_FIELDS = ('status', 'dealbreakers', 'culture', 'energizing', 'draining')


def job_key(company, title):
    """Normalized company+title so the same posting pasted twice is recognized (spacing, brackets, legal suffixes)."""
    def norm(value):
        value = re.sub(r'\(주\)|㈜|주식회사|\(유\)|유한회사|inc\.?|co\.?,?\s*ltd\.?|corp\.?|llc', '', str(value or ''), flags=re.I)
        value = re.sub(r'\[[^\]]*\]|\([^)]*\)', ' ', value)
        return re.sub(r'[^0-9a-z가-힣]+', '', value.casefold())
    return norm(company) + '|' + norm(title)


def canonical_url(url):
    parts = urlsplit(url or '')
    if not parts.netloc:
        return ''
    query = '&'.join(sorted(p for p in parts.query.split('&') if p and not p.lower().startswith(('utm_', 'ref=', 'source='))))
    return (parts.netloc.lower().removeprefix('www.') + parts.path.rstrip('/') + ('?' + query if query else '')).lower()
CREDENTIALS_FILE = 'credentials.json'


def string(data, key, maximum=1000, required=False):
    value = data.get(key, '')
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise ValueError(f'{key}: expected {"nonempty " if required else ""}text, at most {maximum} characters')
    return value.strip()


class NativeCodex:
    """Compatibility facade, deliberately incapable of running AI from the web."""
    def status(self):
        return {'connected':False,'mode':'native','models':[],
                'error':'AI 작업은 Codex 데스크톱에서 수행합니다.'}
    def connect(self): return self.status()
    def close(self): pass


def native_pick_folder():
    """Open a platform dialog only for an explicit, validated pick-folder request."""
    system = platform.system()
    if system == 'Darwin':
        # Standard Additions needs no Finder/System Events automation permission.
        script = '''activate
try
    return POSIX path of (choose folder with prompt "이력 자료가 있는 폴더를 골라 주세요")
on error number -128
    return ""
end try'''
        argv = ['/usr/bin/osascript', '-e', script]
    elif system == 'Windows':
        script = '''$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = '이력 자료가 있는 폴더를 골라 주세요'
$dialog.ShowNewFolderButton = $false
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.ShowInTaskbar = $false
$owner.Opacity = 0
$owner.Width = 1
$owner.Height = 1
try {
    $owner.Show()
    $owner.Activate()
    if ($dialog.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
        [Console]::Write($dialog.SelectedPath)
    }
} finally {
    $dialog.Dispose()
    $owner.Dispose()
}'''
        argv = ['powershell.exe', '-NoProfile', '-STA', '-Command', script]
    else:
        return {'folder': '', 'unsupported': True,
                'message': '이 운영체제에서는 폴더 선택 창을 지원하지 않아요. 폴더 경로를 직접 입력해 주세요.'}
    try:
        result = subprocess.run(argv, shell=False, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, encoding='utf-8',
                                check=True, timeout=180)
        return {'folder': result.stdout.rstrip('\r\n')}
    except subprocess.TimeoutExpired:
        message = '폴더 선택 시간이 초과됐어요. 다시 선택하거나 폴더 경로를 직접 입력해 주세요.'
    except (OSError, subprocess.SubprocessError, UnicodeError):
        message = '폴더 선택 창을 열지 못했어요. 다시 시도하거나 폴더 경로를 직접 입력해 주세요.'
    return {'folder': '', 'unsupported': True, 'message': message}


# Only the two enum-selected booleans below vary; no request values enter either script.
_MAC_MATERIALS_SCRIPT = '''ObjC.import('AppKit');
var app = $.NSApplication.sharedApplication;
app.setActivationPolicy($.NSApplicationActivationPolicyRegular);
app.activateIgnoringOtherApps(true);
var panel = $.NSOpenPanel.openPanel;
panel.allowsMultipleSelection = true;
panel.canChooseDirectories = __FOLDERS__;
panel.canChooseFiles = __FILES__;
panel.canCreateDirectories = false;
panel.message = '이력 자료를 골라 주세요 (최대 40개)';
var paths = [];
if (panel.runModal === $.NSModalResponseOK) {
    var urls = panel.URLs;
    for (var i = 0; i < urls.count; i++) {
        paths.push(ObjC.unwrap(urls.objectAtIndex(i).path));
    }
}
JSON.stringify(paths);'''

# IFileOpenDialog extends IFileDialog/IModalWindow. Keep the complete vtable order,
# including unused slots, so GetResults works on both 32- and 64-bit Windows.
_WINDOWS_MATERIALS_SCRIPT = '''$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public static class CareerRoomMaterialsPicker {
    [ComImport, Guid("d57c7288-d4ad-4768-be02-9d969532d960"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IFileOpenDialog {
        [PreserveSig] int Show(IntPtr owner);
        void SetFileTypes(uint count, IntPtr filters);
        void SetFileTypeIndex(uint index);
        void GetFileTypeIndex(out uint index);
        void Advise(IntPtr events, out uint cookie);
        void Unadvise(uint cookie);
        void SetOptions(uint options);
        void GetOptions(out uint options);
        void SetDefaultFolder(IShellItem item);
        void SetFolder(IShellItem item);
        void GetFolder(out IShellItem item);
        void GetCurrentSelection(out IShellItem item);
        void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
        void GetFileName(out IntPtr name);
        void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
        void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
        void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
        void GetResult(out IShellItem item);
        void AddPlace(IShellItem item, int alignment);
        void SetDefaultExtension([MarshalAs(UnmanagedType.LPWStr)] string extension);
        void Close(int result);
        void SetClientGuid(ref Guid guid);
        void ClearClientData();
        void SetFilter(IntPtr filter);
        void GetResults(out IShellItemArray items);
        void GetSelectedItems(out IShellItemArray items);
    }
    [ComImport, Guid("b63ea76d-1f85-456f-a19c-48159efa858b"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IShellItemArray {
        void BindToHandler(IntPtr context, ref Guid handler, ref Guid iid, out IntPtr result);
        void GetPropertyStore(int flags, ref Guid iid, out IntPtr store);
        void GetPropertyDescriptionList(IntPtr key, ref Guid iid, out IntPtr descriptions);
        void GetAttributes(uint flags, uint mask, out uint attributes);
        void GetCount(out uint count);
        void GetItemAt(uint index, out IShellItem item);
        void EnumItems(out IntPtr items);
    }
    [ComImport, Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IShellItem {
        void BindToHandler(IntPtr context, ref Guid handler, ref Guid iid, out IntPtr result);
        void GetParent(out IShellItem parent);
        void GetDisplayName(uint kind, out IntPtr name);
        void GetAttributes(uint mask, out uint attributes);
        void Compare(IShellItem other, uint hint, out int order);
    }
    public static string[] Pick(bool folders) {
        var dialog = (IFileOpenDialog)Activator.CreateInstance(Type.GetTypeFromCLSID(
            new Guid("dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7")));
        IShellItemArray items = null;
        var owner = new System.Windows.Forms.Form();
        owner.TopMost = true;
        owner.ShowInTaskbar = false;
        owner.Opacity = 0;
        owner.Width = 1;
        owner.Height = 1;
        try {
            owner.Show();
            owner.Activate();
            uint options;
            dialog.GetOptions(out options);
            // FOS_ALLOWMULTISELECT | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST;
            // FOS_PICKFOLDERS for folders, FOS_FILEMUSTEXIST for files.
            dialog.SetOptions(options | 0x200u | 0x40u | 0x800u | (folders ? 0x20u : 0x1000u));
            dialog.SetTitle("이력 자료를 골라 주세요 (최대 40개)");
            int result = dialog.Show(owner.Handle);
            if (result == unchecked((int)0x800704C7)) return new string[0];
            Marshal.ThrowExceptionForHR(result);
            dialog.GetResults(out items);
            uint count;
            items.GetCount(out count);
            var paths = new List<string>();
            for (uint i = 0; i < count; i++) {
                IShellItem item;
                items.GetItemAt(i, out item);
                IntPtr name = IntPtr.Zero;
                try {
                    item.GetDisplayName(0x80058000u, out name); // SIGDN_FILESYSPATH
                    paths.Add(Marshal.PtrToStringUni(name));
                } finally {
                    if (name != IntPtr.Zero) Marshal.FreeCoTaskMem(name);
                    Marshal.ReleaseComObject(item);
                }
            }
            return paths.ToArray();
        } finally {
            if (items != null) Marshal.ReleaseComObject(items);
            Marshal.ReleaseComObject(dialog);
            owner.Dispose();
        }
    }
}
'@ -ReferencedAssemblies System.Windows.Forms,System
$paths = @([CareerRoomMaterialsPicker]::Pick(__FOLDERS__))
[Console]::Write((ConvertTo-Json -InputObject $paths -Compress))'''


def materials_picker_error(kind, message):
    return {'kind': kind, 'paths': [], 'unsupported': True, 'message': message}


def materials_picker_result(kind, paths):
    if not isinstance(paths, list) or any(not isinstance(p, str) or not p or '\0' in p for p in paths):
        return materials_picker_error(kind, '선택 결과를 확인하지 못했어요. 폴더나 파일을 다시 선택해 주세요.')
    if len(paths) > MAX_MATERIAL_SELECTION:
        return materials_picker_error(kind, '폴더와 파일은 한 번에 최대 40개까지 선택할 수 있어요. 개수를 줄여 다시 선택해 주세요.')
    return {'kind': kind, 'paths': paths}


def native_pick_materials(kind):
    """Explicit native multiselect; JSON preserves newlines, Unicode and path whitespace."""
    if kind not in ('folders', 'files'):
        raise ValueError('kind는 folders 또는 files로 선택해 주세요.')
    system = platform.system()
    folders = kind == 'folders'
    if system == 'Darwin':
        script = _MAC_MATERIALS_SCRIPT.replace('__FOLDERS__', 'true' if folders else 'false').replace(
            '__FILES__', 'false' if folders else 'true')
        argv = ['/usr/bin/osascript', '-l', 'JavaScript', '-e', script]
        path_type = PurePosixPath
    elif system == 'Windows':
        script = _WINDOWS_MATERIALS_SCRIPT.replace('__FOLDERS__', '$true' if folders else '$false')
        argv = ['powershell.exe', '-NoProfile', '-STA', '-Command', script]
        path_type = PureWindowsPath
    else:
        return materials_picker_error(kind, '이 운영체제에서는 다중 선택 창을 지원하지 않아요. 폴더 경로 직접 입력이나 파일 내용 미리보기를 사용해 주세요.')
    try:
        result = subprocess.run(argv, shell=False, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, encoding='utf-8',
                                check=True, timeout=180)
        paths = json.loads(result.stdout)
        response = materials_picker_result(kind, paths)
        if not response.get('unsupported') and any(not path_type(p).is_absolute() for p in paths):
            raise ValueError('Expected absolute paths')
        return response
    except subprocess.TimeoutExpired:
        message = '자료 선택 시간이 초과됐어요. 선택 창을 닫고 다시 시도해 주세요.'
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError):
        message = '자료 선택 창을 열거나 결과를 확인하지 못했어요. 다시 시도하거나 폴더 경로 직접 입력·파일 내용 미리보기를 사용해 주세요.'
    return materials_picker_error(kind, message)


def new_data_directory(directory):
    """Only an absent/empty data folder without an established owner may create a DB."""
    directory = Path(directory)
    if directory.is_symlink():
        return False
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        return False
    # The GUI creates instance.lock before its first DB. That lock is not prior-use proof.
    # A removed GUI/skill data folder can still have owner markers immediately above it.
    if directory.name == 'data':
        owners = [directory.parent]
        if directory.parent.name == '.career-room':
            owners.append(directory.parent.parent)
        markers = ('launcher.json', 'instance.json', '.personal-assistant-workspace',
                   '.career-room-project.json', '.career-room-owned.json', 'career-project.json')
        if any((owner / name).exists() or (owner / name).is_symlink()
               for owner in owners for name in markers):
            return False
    return True


class CareerApp:
    def __init__(self, data_dir, bridge=None, static_dir=None, product='career'):
        if product not in ('career', 'space'): raise ValueError('Unknown product')
        self.product = product
        self.store = Store(data_dir, create=new_data_directory(data_dir))
        self.pool = self.assistant_pool = None
        try:
            from update_guard import file_lock, registry, active_leases
            with file_lock(registry(data_dir)/'registry.lock',timeout=5):
                self.store.recovery_permitted = not any(identifier != self.store.runtime_lease.identifier for identifier in active_leases(data_dir))
                if self.store.recovery_permitted:
                    CareerKeywords(self.store).recover()
                    CareerExperiences(self.store).recover()
                    CareerDiscovery(self.store).recover()
                    CareerPipeline(self.store).recover()
                    try:
                        if self.store.get('settings', 'import').get('status') == 'reading':
                            self.store.put('settings', dict(self.store.get('settings', 'import'), status='scanned',
                                                            error='앱이 다시 시작돼 파일 읽기가 멈췄어요. 파일을 골라 다시 시도해 주세요.'))
                    except KeyError:
                        pass
            self.bridge = bridge if bridge is not None else NativeCodex()
            self.workspace = Workspace(data_dir, product=product)
            self.workspace.ensure()
            drain_spool(data_dir,self.store)
            ExperienceCatalog(self.store).migrate()
            self.workspace.export(self.store)
            from updates import UpdateManager
            self.updates=UpdateManager(data_dir,self.workspace.path,
                                      **({} if getattr(sys,'frozen',False) else {'kind':'app','install_root':ROOT}))
            self.update_close_callback=None
            self.static_dir = Path(static_dir or ROOT / 'static').resolve()
            self.token = secrets.token_urlsafe(32)
            self.instance_id = secrets.token_hex(16)
            self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='career')
            self.assistant_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='memory')
            self.slots = threading.BoundedSemaphore(12)
            self.bridge_lock = threading.Lock()
            self.keyword_bridges = set()
            self.keyword_bridge_lock = threading.Lock()
            self.folder_picker_lock = threading.Lock()
            self.closing = threading.Event()
            self.evaluating = threading.Lock()
            self.scheduler = threading.Thread(target=self.schedule, name='career-sync', daemon=True)
            # Native Codex refreshes sources on request; no automatic worker starts.
        except BaseException:
            # close() needs a fully initialized app, so unwind only acquired resources.
            for pool in (self.assistant_pool, self.pool):
                if pool is not None:
                    with suppress(BaseException):
                        pool.shutdown(wait=True)
            with suppress(BaseException):
                self.store.close()
            raise

    def settings(self):
        try:
            saved = self.store.get('settings', 'current')
        except KeyError:
            saved = {}
        return {'auto_sync_minutes': 0, 'auto_evaluate': False}

    def credentials(self):
        path = self.store.directory / CREDENTIALS_FILE
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            return {k: v for k, v in data.items() if k in CREDENTIAL_FIELDS and isinstance(v, str)} if isinstance(data, dict) else {}
        except (FileNotFoundError, ValueError):
            return {}

    def save_credentials(self, values):
        """Owner-only file outside SQLite so project backups never copy API keys."""
        path = self.store.directory / CREDENTIALS_FILE
        temp = path.with_name(path.name + '.tmp')
        descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump(values, handle, ensure_ascii=False)
        os.replace(temp, path)
        os.chmod(path, 0o600)

    def memory_signature(self):
        memories = self.store.active_memories(shared_only=True)
        return f"{len(memories)}:{max((m.get('updated_at', '') for m in memories), default='')}"

    def schedule(self):
        """Sync due sources while the app runs. No OS-level background job is created."""
        while not self.closing.wait(60):
            try:
                self.sync_due()
            except Exception:
                pass

    def sync_due(self, current=None):
        minutes = self.settings()['auto_sync_minutes']
        if not minutes:
            return []
        current = current or datetime.now(timezone.utc)
        started = []
        for source in self.store.list('sources'):
            if source['kind'] == 'manual' or source.get('status') == 'syncing':
                continue
            last = source.get('last_synced') or source.get('last_attempt')
            if last and current - datetime.fromisoformat(last) < timedelta(minutes=minutes):
                continue
            try:
                self.store.update('sources', source['id'], last_attempt=current.isoformat())
                self.sync_source(source)
                started.append(source['id'])
            except OverflowError:
                break
        return started

    def bridge_call(self, method, *args):
        with self.bridge_lock:
            if self.closing.is_set():
                raise RuntimeError('Server is shutting down')
            return getattr(self.bridge, method)(*args)

    def submit(self, kind, function, application_id=None, conversation_id=None, detail=''):
        if self.closing.is_set():
            raise OverflowError('Server is shutting down')
        if not self.slots.acquire(blocking=False):
            raise OverflowError('Task queue is full; try again later')
        try:
            task = self.store.create('tasks', kind=kind, label=TASK_LABELS.get(kind, '작업'), detail=detail,
                                     status='queued', error='', application_id=application_id)
            def run():
                try:
                    if self.closing.is_set():
                        raise RuntimeError('Server is shutting down')
                    self.store.update('tasks', task['id'], status='running')
                    if application_id:
                        self.store.update('applications', application_id, status='running')
                    if conversation_id:
                        self.store.update('conversations', conversation_id, status='running')
                    result = function()
                    self.store.update('tasks', task['id'], status='done', result=result)
                except Exception as exc:
                    error = friendly(exc)[:2000]
                    self.store.update('tasks', task['id'], status='error', error=error)
                    if application_id:
                        self.store.update('applications', application_id, status='error', error=error)
                    if conversation_id:
                        self.store.update('conversations', conversation_id, status='error', error=error, memory_status='error', memory_error=error)
                finally:
                    self.slots.release()
            (self.assistant_pool if kind in ('assistant','memory') else self.pool).submit(run)
            return task
        except Exception:
            self.slots.release()
            raise

    def analyze_keywords(self, keywords, analysis_id):
        from codex_bridge import CodexBridge
        bridge=CodexBridge(self.store.directory)
        with self.keyword_bridge_lock:
            self.keyword_bridges.add(bridge)
        try:
            result=keywords.run_analysis(analysis_id,lambda _:bridge,stop_event=self.closing)
            # State polling must not carry all private evidence in the task list.
            return {k:result[k] for k in ('analysis_id','status')}
        finally:
            with self.keyword_bridge_lock:
                self.keyword_bridges.discard(bridge)

    def queue_experiences(self, result=None):
        domain=CareerPipeline(self.store)
        ids=None if result is None else [r['id'] for r in result.get('documents',[])+result.get('already_documents',[])]
        if result is not None and not ids:
            return dict(CareerExperiences(self.store).status(),pipeline=domain.status())
        state,launch=domain.enqueue(ids,retry=result is None)
        if launch:
            try: self.launch_pipeline(domain)
            except Exception as exc:
                domain.fail(exc,state['generation'])
                for job in domain._experience_jobs(domain._row()):
                    if job['status']=='queued': CareerExperiences(self.store).fail(job['id'],str(exc))
        return dict(CareerExperiences(self.store).status(),pipeline=domain.status())

    def launch_pipeline(self, domain):
        def run():
            from codex_bridge import CodexBridge
            bridges=[]
            def factory():
                bridge=CodexBridge(self.store.directory)
                bridges.append(bridge)
                with self.keyword_bridge_lock:self.keyword_bridges.add(bridge)
                return bridge
            try:return domain.run(factory,self.closing)
            finally:
                for bridge in bridges:
                    bridge.close()
                    with self.keyword_bridge_lock:self.keyword_bridges.discard(bridge)
        return self.submit('experience_analysis',run,detail='경험 정리 → 키워드 → 맞춤 공고')

    def resume_career_search(self):
        domain=CareerPipeline(self.store)
        state,launch=domain.resume_search()
        if launch:
            try:self.launch_pipeline(domain)
            except Exception as exc:domain.fail(exc,state['generation'])
        return domain.status()

    def discover_jobs(self, discovery, discovery_id):
        from codex_bridge import CodexBridge
        bridge=CodexBridge(self.store.directory)
        with self.keyword_bridge_lock:
            self.keyword_bridges.add(bridge)
        try:
            result=discovery.run(discovery_id,bridge,stop_event=self.closing)
            return {k:result[k] for k in ('discovery_id','status','found_count')}
        finally:
            with self.keyword_bridge_lock:
                self.keyword_bridges.discard(bridge)

    def state(self):
        writing=Writing(self.store,Career(self.store))
        try:self.store.get('settings','career_discovery_preferences')
        except KeyError:discovery_preferences=None
        else:
            from career_fit import CareerFit
            discovery_preferences=CareerFit(self.store).get()
        profile = self.store.profile()
        keywords = CareerKeywords(self.store).get()
        signature = self.memory_signature()
        from career_fit import CareerFit, signature as fit_signature, decorate, recommendation_rank
        criteria_signature = fit_signature(self.store)
        jobs = []
        for row in self.store.list('jobs'):
            if not row.get('active', True):
                continue
            match = match_job(profile, row, keywords)
            ai = row.get('ai')
            if ai:
                ai = dict(ai, stale=ai.get('profile_revision') != profile['revision'] or ai.get('memory_signature') != signature)
            recommendation=row.get('recommendation')
            if recommendation:
                recommendation=decorate(recommendation,keywords['revision'],criteria_signature)
            jobs.append(dict(row, recommendation=recommendation, ai=ai, match=match, reasons=match['reasons'], missing=match['missing']))
        # Eligibility failures sink to the bottom regardless of score; then fit band, weighted score, keywords.
        jobs.sort(key=lambda j: (recommendation_rank(j.get('recommendation')),
                                 (j.get('recommendation') or {}).get('search_created_at',''),
                                 -(j.get('recommendation') or {}).get('rank',0),
                                 (j['ai'] or {}).get('gate') != 'fail',
                                 j['match']['_rank'] if keywords['items'] else 0,
                                 FIT_ORDER.get((j['ai'] or {}).get('fit'), 2),
                                 (j['ai'] or {}).get('overall') or 0, j['match']['_rank']), reverse=True)
        for job in jobs:
            job['match'] = {k: v for k, v in job['match'].items() if k != '_rank'}
            job['match'].pop('method', None)  # Same explanatory sentence for every job; the UI shows it once.
            # List view needs only a preview; the full posting is fetched on demand (GET /api/jobs/<id>).
            text_value = job.get('description') or ''
            job['description'] = text_value[:600]
            job['description_truncated'] = len(text_value) > 600
            job.pop('original_text', None)
        keys = self.credentials()
        memory_page=self.store.memory_page()
        return dict(product_mode=self.product, memory_page={k:v for k,v in memory_page.items() if k!='memories'}, experience_catalog=ExperienceCatalog(self.store).summary(), material_pipeline=CareerPipeline(self.store).status(), discovery_preferences=discovery_preferences, keyword_preferences=keywords, materials=Materials(self.store).summary(), workspace=self.workspace.info(), profile=profile, jobs=jobs, memories=memory_page['memories'], conversations=[r for r in self.store.list('conversations') if r.get('origin')!='codex' and r.get('purpose') not in ('interview_practice','confirmed_experience')],
                    sources=[dict(s, last_sync=s.get('last_synced'), status=s.get('status', 'idle')) for s in self.store.list('sources')],
                    applications=[dict({k: v for k, v in a.items() if k not in ('profile_snapshot', 'job_snapshot', 'markdown', 'reader_review_by_question', 'writing_quality_by_question', 'writing_quality')},
                                       job_snapshot={k: (a.get('job_snapshot') or {}).get(k, '') for k in ('title', 'company', 'deadline', 'url')},
                                       text=a.get('markdown', ''), reader_review=reader_summary(a, store=self.store), writing_quality=writing.summary(a), pipeline_view=self.pipeline_view(a),
                                       answer_checks=check_answers(a.get('markdown', ''), parse_questions(a.get('questions', ''))))
                                  for a in self.store.list('applications') if not a.get('hidden')],
                    settings=dict(self.settings(), has_saramin=bool(keys.get('saramin_key')),
                                  has_wanted=bool(keys.get('wanted_client_id') and keys.get('wanted_client_secret')),
                                  pending_evaluations=sum(1 for j in jobs if not j['ai'] or j['ai']['stale'])),
                    tasks=self.store.list('tasks')[:100], codex=self.bridge.status())

    def with_readiness(self, state):
        state['readiness'] = self.readiness(state['profile'])
        state['version'] = APP_VERSION
        cross = self.cross_state()
        imp = self.import_state()
        state['import'] = {k: imp.get(k) for k in ('status', 'folder', 'files', 'candidates', 'failed', 'read', 'error')}
        # One Codex connection serves every AI task in turn; tell the user what is running and what waits.
        ai_kinds = ('application', 'assistant', 'memory', 'evaluate', 'import_job', 'fit', 'interview', 'followup', 'cross_check', 'import_folder')
        active = [t for t in state['tasks'] if t.get('kind') in ai_kinds and t.get('status') in ('queued', 'running')]
        running = next((t for t in active if t['status'] == 'running'), None)
        state['queue'] = {'running': {'label': running.get('label', ''), 'detail': running.get('detail', '')} if running else None,
                          'waiting': sum(1 for t in active if t['status'] == 'queued')}
        state['cross_check'] = {'conflicts': cross.get('conflicts', []), 'checked_at': cross.get('checked_at'), 'error': cross.get('error', ''),
                                'stale': cross.get('profile_revision') != state['profile'].get('revision') or cross.get('memory_signature') != self.memory_signature()}
        return state

    def evaluate_jobs(self, model=''):
        """Codex fit review for new or stale jobs. Keyword order remains as fallback."""
        if not self.evaluating.acquire(blocking=False):
            return {'evaluated': 0, 'skipped': 'already running'}
        try:
            profile = self.store.profile()
            signature = self.memory_signature()
            pending = [j for j in self.store.list('jobs') if j.get('active', True) and (not j.get('ai')
                       or j['ai'].get('profile_revision') != profile['revision'] or j['ai'].get('memory_signature') != signature)][:EVALUATE_LIMIT]
            count = 0
            for start in range(0, len(pending), EVALUATE_BATCH):
                if self.closing.is_set():
                    break
                batch = pending[start:start + EVALUATE_BATCH]
                brief = [{'job_id': j['id'], 'title': j.get('title', ''), 'company': j.get('company', ''), 'location': j.get('location', ''),
                          'deadline': j.get('deadline', ''), 'description': j.get('description', '')[:4000]} for j in batch]
                memories = self.store.retrieve_memories(' '.join(j['title'] + ' ' + j['description'][:500] for j in brief), shared_only=True, limit=40, budget=16000)
                result = self.bridge_call('evaluate_jobs', dict(profile, resume=profile.get('resume', '')[:20000], personal_memory=memories), brief, model)
                ids = {j['id'] for j in batch}
                for item in result['evaluations']:
                    if not isinstance(item, dict) or item.get('job_id') not in ids or item.get('fit') not in ('high', 'medium', 'low', 'unknown'):
                        continue
                    clean = lambda key: [str(x).strip()[:300] for x in item.get(key, []) if isinstance(x, str) and x.strip()][:6]
                    gate = item.get('gate') if item.get('gate') in ('pass', 'check', 'fail') else 'check'
                    scores = {k: max(0, min(100, int(v))) for k, v in (item.get('scores') or {}).items()
                              if k in ('skills', 'experience', 'culture', 'career') and isinstance(v, (int, float))}
                    # Same weighting as the reference framework: skills 30, experience 25, culture 15, career 30.
                    overall = round(sum(scores.get(k, 0) * w for k, w in (('skills', .30), ('experience', .25), ('culture', .15), ('career', .30)))) if len(scores) == 4 else None
                    self.store.update('jobs', item['job_id'], ai={'fit': item['fit'], 'reasons': clean('reasons'), 'gaps': clean('gaps'),
                                      'gate': gate, 'gate_quote': str(item.get('gate_quote') or '')[:500], 'gate_reason': str(item.get('gate_reason') or '')[:300],
                                      'scores': scores, 'overall': overall,
                                      'unverified': clean('unverified'), 'evaluated_at': now(), 'profile_revision': profile['revision'],
                                      'memory_signature': signature})
                    ids.discard(item['job_id'])
                    count += 1
            return {'evaluated': count}
        finally:
            self.evaluating.release()

    def find_duplicate(self, url='', company='', title='', text='', exclude=None):
        """Same URL, same normalized company+title, or identical pasted text among active jobs."""
        wanted_url, wanted_key = canonical_url(url), job_key(company, title) if company and title else ''
        body = re.sub(r'\s+', '', text or '')[:4000]
        for job in self.store.list('jobs'):
            if job['id'] == exclude or not job.get('active', True):
                continue
            if wanted_url and canonical_url(job.get('url')) == wanted_url:
                return job
            if wanted_key and job.get('company') not in ('', '정리 중') and job_key(job.get('company'), job.get('title')) == wanted_key:
                return job
            if body and len(body) > 80 and re.sub(r'\s+', '', job.get('original_text') or job.get('description') or '')[:4000] == body:
                return job
        return None

    def duplicate_error(self, job):
        return DuplicateJob(job)

    def import_job(self, data):
        """Save the pasted posting immediately, then let Codex structure it. Nothing is fetched from the URL."""
        raw = string(data, 'raw', 60000, True)
        url = safe_url(string(data, 'url', 2048))
        if not url:
            found = re.search(r'https?://[^\s<>"]+', raw)
            try:
                url = safe_url(found.group(0).rstrip('.,)')) if found else ''
            except ValueError:
                url = ''
        body = raw.replace(url, '').strip() if url else raw
        if len(body) < 40:
            raise ValueError('공고 링크만으로는 내용을 가져올 수 없어요. 공고 페이지의 본문(주요업무·자격요건 등)을 복사해 함께 붙여 넣어 주세요.')
        duplicate = self.find_duplicate(url=url, text=body)
        if duplicate and not data.get('allow_duplicate'):
            raise self.duplicate_error(duplicate)
        first_line = next((line.strip() for line in body.splitlines() if line.strip()), '붙여 넣은 공고')[:120]
        job = self.store.create('jobs', title=first_line, company='정리 중', location='', url=url, description=body[:100000],
                                deadline='', source_id=None, active=True, fetched_at=now(), parse_status='pending', origin='paste')
        if not self.bridge.status().get('connected'):
            self.store.update('jobs', job['id'], parse_status='manual', company='')
            return 201, self.store.get('jobs', job['id'])
        def parse():
            try:
                result = self.bridge_call('parse_job', body, url, '')
            except Exception as exc:
                self.store.update('jobs', job['id'], parse_status='error', parse_error=friendly(exc)[:500], company='')
                raise
            if not result.get('is_job_posting'):
                self.store.update('jobs', job['id'], parse_status='not_job', company='')
                return {'job_id': job['id'], 'is_job_posting': False}
            fields = {k: str(result.get(k) or '').strip()[:6000 if k == 'description' else 300] for k in ('title', 'company', 'location', 'deadline', 'description')}
            fields['description'] = fields['description'] or body[:100000]
            fields['title'] = fields['title'] or first_line
            # A different link can still be the same posting (another portal, a tracking URL). Keep it, but mark it.
            duplicate = self.find_duplicate(company=fields['company'], title=fields['title'], exclude=job['id'])
            self.store.update('jobs', job['id'], **fields, original_text=body[:100000], parse_status='done',
                              duplicate_of=duplicate['id'] if duplicate else None)
            if self.settings()['auto_evaluate']:
                try:
                    self.submit('evaluate', self.evaluate_jobs)
                except OverflowError:
                    pass
            return {'job_id': job['id']}
        try:
            task = self.submit('import_job', parse, detail=first_line[:60])
        except OverflowError:
            self.store.update('jobs', job['id'], parse_status='manual', company='')
            return 201, self.store.get('jobs', job['id'])
        return 202, dict(self.store.get('jobs', job['id']), task_id=task['id'])

    def import_file(self, name, data):
        try:
            text = extract_text(name, data)
        except ExtractError:
            raise
        except Exception:
            raise ExtractError('파일을 읽는 중 문제가 생겼어요. PDF로 저장한 뒤 다시 선택하거나 내용을 붙여 넣어 주세요.') from None
        return {'name': name, 'text': text, 'characters': len(text)}

    def readiness(self, profile):
        """What a first-time user still needs, in order. The UI shows only the next missing step."""
        codex = self.bridge.status()
        has_materials = bool(profile.get('resume', '').strip()) or bool(self.store.active_memories(True)) or Materials(self.store).has_shared_material()
        steps = [
            {'id': 'resume', 'done': has_materials, 'title': '취업 자료 준비',
             'hint': '이력서, 공유 기억 또는 취업용 참고자료 원문을 등록하세요.'},
            {'id': 'role', 'done': bool(profile.get('role', '').strip()), 'title': '희망 직무 적기',
             'hint': '예: 마케팅, 프론트엔드 개발, 회계 사무'},
            {'id': 'job', 'done': any(j.get('active', True) for j in self.store.list('jobs')), 'title': '관심 공고 하나 넣기',
             'hint': '잡코리아·사람인 등에서 공고 본문을 복사해 붙여 넣어요.'},
        ]
        if codex.get('mode') == 'native':
            codex_step = {'state': 'native', 'message': 'AI 작업은 Codex 앱에서 진행합니다. 웹 로그인은 필요하지 않습니다.'}
        elif codex.get('connected'):
            codex_step = {'state': 'ready', 'message': 'Codex 연결 완료'}
        elif 'Codex 실행 파일을 찾지 못했습니다' in str(codex.get('error') or ''):
            codex_step = {'state': 'install', 'message': 'Codex 앱이 필요해요. 설치한 뒤 이 화면으로 돌아오세요.'}
        elif codex.get('account_type') and codex.get('account_type') != 'chatgpt':
            codex_step = {'state': 'login', 'message': 'ChatGPT 계정으로 로그인해야 해요.'}
        elif codex.get('error') and '연결 확인 중' not in str(codex.get('error')):
            codex_step = {'state': 'login', 'message': 'ChatGPT 계정 로그인이 필요해요. 유료 플랜(Plus 이상)이어야 쓸 수 있어요.'}
        else:
            codex_step = {'state': 'checking', 'message': 'Codex 연결을 확인하고 있어요.'}
        return {'steps': steps, 'codex': codex_step, 'has_materials': has_materials,
                'complete': all(s['done'] for s in steps) and codex_step['state'] in ('ready', 'native')}

    # ---- Application pipeline, answer fitting, follow-up, interview prep --------------------------------

    def fit_to_limit(self, application_id, number, model=''):
        """Resize one answer until it fits its limit, re-counting in code each time. Never trusts the model's count."""
        application = self.store.get('applications', application_id)
        questions = parse_questions(application.get('questions', ''))
        question = next((q for q in questions if q['number'] == number), None)
        section = next((s for s in answer_sections(application.get('markdown', '')) if s['number'] == number), None)
        if not question or not question.get('limit') or not section:
            raise ValueError('글자 수 제한이 적힌 문항과 그 답변을 찾지 못했어요. 문항에 "500자 이내"처럼 제한을 적어 주세요.')
        limit = question['limit']
        if limit.get('ambiguous') or limit.get('value') is None:
            raise ValueError('이 분량 조건은 Codex에서 확인해 수정해 주세요. 원문과 명시된 최소·최대 조건을 함께 전달하세요.')
        unit = 'bytes' if limit['unit'] == 'bytes' else 'without_spaces' if limit['without_spaces'] else 'with_spaces'
        answer, cut_first, used = section['body'], '', None
        best = None  # Closest in-limit result; the loop keeps trying for 90-100% but never returns something worse.
        for _ in range(FIT_ATTEMPTS):
            _, used = measure(answer, limit)
            if used <= limit['value'] and (best is None or used > best[1]):
                best = (answer, used, cut_first)
            if limit['value'] * 0.9 <= used <= limit['value']:
                break
            result = self.bridge_call('fit_answer', application['profile_snapshot'], application['job_snapshot'],
                                      question['text'], answer, limit['value'], unit, application.get('model', ''))
            answer, cut_first = result['answer'].strip(), result.get('cut_first', '').strip()
        _, used = measure(answer, limit)
        if used <= limit['value'] and (best is None or used > best[1]):
            best = (answer, used, cut_first)
        if best is not None:
            answer, used, cut_first = best
        if used > limit['value']:
            # Hard guarantee: never hand back an over-limit answer. Trim whole sentences from the end.
            sentences = re.split(r'(?<=[.!?。다요])\s+', answer)
            while len(sentences) > 1 and measure(' '.join(sentences), limit)[1] > limit['value']:
                sentences.pop()
            answer = ' '.join(sentences)
            _, used = measure(answer, limit)
        if used > limit['value']:
            raise ValueError('분량을 제한 안으로 줄이지 못했어요. 직접 한두 문장을 줄여 주세요.')
        if limit_state(used,limit) != 'ok':
            raise ValueError('수정 답변이 명시된 최소 분량을 충족하지 못했습니다. 저장하지 않았습니다.')
        latest = self.store.get('applications', application_id)
        fitted = dict(latest.get('fitted', {}), **{str(number): {'used': used, 'limit': limit, 'cut_first': cut_first, 'at': now()}})
        self.store.update('applications', application_id, markdown=replace_answer(latest['markdown'], number, answer), fitted=fitted)
        return {'number': number, 'used': used, 'limit': limit['value']}

    def review(self, application_id):
        """Reviewer pass (3 + C). Only exact-match edits inside answer bodies are applied; the checklist is re-derived locally too."""
        application = self.store.get('applications', application_id)
        markdown = application.get('markdown', '')
        result = self.bridge_call('review_draft', application['profile_snapshot'], application['job_snapshot'],
                                  application.get('questions', ''), markdown, application.get('model', ''))
        bodies = [s['body'] for s in answer_sections(markdown)]
        applied, skipped = [], []
        for edit in result.get('edits', [])[:8]:
            find, replace = str(edit.get('find') or '').strip(), str(edit.get('replace') or '').strip()
            # Guard: the text must exist once and only inside an answer, so research/evidence sections are never rewritten.
            if not find or not replace or find == replace or markdown.count(find) != 1 or not any(find in b for b in bodies):
                skipped.append({'find': find[:200], 'reason': str(edit.get('reason') or '')[:200]})
                continue
            markdown = markdown.replace(find, replace, 1)
            bodies = [s['body'] for s in answer_sections(markdown)]
            applied.append({'find': find[:500], 'replace': replace[:500], 'reason': str(edit.get('reason') or '')[:200]})
        labels = {'facts': '자료에 없는 사실 없음', 'names': '회사명·직무명 정확', 'consistency': '문항 간 모순·반복 없음', 'questions': '모든 문항에 답함',
                  'specificity': '구체적 사례·행동·결과', 'cliches': '상투어 없음', 'company_claims': '회사 관련 주장 근거', 'tone': '과장·과도한 겸손 없음',
                  'generic': '회사 이름만 바꿔도 통하는 문장 없음', 'ending': '문항에 맞는 마무리 (포부는 입사 후 행동, 경험은 결과)', 'length': '글자 수 제한'}
        checklist = {c['id']: {'status': c['status'], 'note': str(c.get('note') or '')[:300]}
                     for c in result.get('checklist', []) if isinstance(c, dict) and c.get('id') in labels and c.get('status') in ('pass', 'fail', 'check')}
        found = [w for w in CLICHES if any(w in b for b in bodies)]
        if found:  # Deterministic check overrides the model's own verdict.
            checklist['cliches'] = {'status': 'fail', 'note': '남아 있는 표현: ' + ', '.join(found)}
        elif 'cliches' in checklist and checklist['cliches']['status'] == 'fail' and applied:
            checklist['cliches'] = {'status': 'pass', 'note': '검토에서 고친 뒤 남은 상투어 없음'}
        # Same "after joining I will…" closing on every answer reads templated (pilot feedback, 2026-09-29).
        promise_endings = [i + 1 for i, b in enumerate(bodies) if ending_promises(b)]
        if len(bodies) >= 2 and len(promise_endings) >= 2 and len(promise_endings) == len(bodies):
            checklist['ending'] = {'status': 'fail', 'note': f'문항 {", ".join(map(str, promise_endings))}이 모두 입사 후 다짐으로 끝나요. 경험 문항은 결과와 배운 점으로 끝내 보세요.'}
        stretches = [{k: str(s.get(k) or '')[:400] for k in ('quote', 'why', 'suggestion')} for s in result.get('stretches', [])[:6]
                     if isinstance(s, dict) and s.get('quote') and s['quote'] in markdown]
        self.store.update('applications', application_id, markdown=markdown, review={
            'applied': applied, 'skipped': skipped, 'stretches': stretches, 'checklist': checklist, 'labels': labels, 'at': now()})
        return {'applied': len(applied), 'stretches': len(stretches)}

    def refresh_length_check(self, application_id):
        application = self.store.get('applications', application_id)
        review = application.get('review')
        if not review:
            return
        rows = [r for r in check_answers(application.get('markdown', ''), parse_questions(application.get('questions', ''))) if r['limit']]
        if rows:
            over = [str(r['number']) for r in rows if r['state'] == 'over']
            review['checklist']['length'] = {'status': 'fail' if over else 'pass',
                                             'note': ('문항 ' + ', '.join(over) + ' 제한 초과') if over else '모든 제한 문항이 제한 안'}
            self.store.update('applications', application_id, review=review)

    def auto_fit(self, application_id):
        application = self.store.get('applications', application_id)
        fixed = []
        for row in check_answers(application.get('markdown', ''), parse_questions(application.get('questions', ''))):
            # A maximum alone does not impose an invented minimum fill ratio.
            if row['state'] == 'over':
                try:
                    fixed.append(self.fit_to_limit(application_id, row['number']))
                except Exception as exc:
                    fixed.append({'number': row['number'], 'error': friendly(exc)[:300]})
        return fixed

    # ---- Import existing material ---------------------------------------------------------------------

    def import_state(self):
        return Materials(self.store).import_state()

    def save_import_state(self, **fields):
        return Materials(self.store).save_import_state(**fields)

    def import_v04(self, folder):
        """Structured v0.4 archive: already reviewed by the user, imported directly with corrections kept."""
        memory_dir = importers.find_v04(folder)
        if not memory_dir:
            raise ValueError('이 폴더에서 이전 버전 자료실(career-memory)을 찾지 못했어요.')
        data = importers.read_v04(memory_dir)
        rows, skipped, _ = importers.convert_v04(data)
        existing = {m.get('legacy_id') for m in self.store.list('memories') if m.get('legacy_id')}
        new_rows = [r for r in rows if r['legacy_id'] not in existing]
        by_legacy = {}
        with self.store.lock, self.store.db:
            for r in new_rows:
                ident = uuid.uuid5(uuid.NAMESPACE_URL, 'import-v04:' + r['legacy_id']).hex
                by_legacy[r['legacy_id']] = ident
            known = {m.get('legacy_id'): m['id'] for m in self.store.list('memories') if m.get('legacy_id')}
            for r in new_rows:
                replaced_by = r.pop('legacy_replaced_by')
                supersedes = r.pop('legacy_supersedes')
                row = dict(r, id=by_legacy[r['legacy_id']], created_at=now(), updated_at=now(), subject='self',
                           status='superseded' if replaced_by else 'active',
                           superseded_by=by_legacy.get(replaced_by) or known.get(replaced_by) or '',
                           supersedes=next((by_legacy.get(s) or known.get(s) for s in supersedes if by_legacy.get(s) or known.get(s)), ''))
                self.store.db.execute('INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO NOTHING',
                                      ('memories', row['id'], json.dumps(row, ensure_ascii=False)))
        self.workspace.export(self.store)
        return {'imported': len(new_rows), 'already': len(rows) - len(new_rows), 'skipped': skipped[:20],
                'corrections': sum(1 for f in data['facts'] if f.get('supersedes')), 'folder': str(memory_dir)}

    def scan_import_folder(self, folder):
        return Materials(self.store).scan_import_folder(folder)

    def scan_import_sources(self, folders, files):
        if (not isinstance(folders, list) or not isinstance(files, list)
                or not 1 <= len(folders) + len(files) <= MAX_MATERIAL_SELECTION
                or any(not isinstance(p, str) or not p or '\0' in p for p in folders + files)):
            raise ValueError('폴더와 파일 경로를 목록으로 넣어 주세요. 한 번에 1개 이상, 최대 40개까지 선택할 수 있어요.')
        return Materials(self.store).scan_import_sources(folders, files)

    def pick_materials(self, kind):
        if kind not in ('folders', 'files'):
            raise ValueError('kind는 folders 또는 files로 선택해 주세요.')
        picker = getattr(self, 'materials_picker', None)
        if picker is not None:
            paths = picker(kind)
            return materials_picker_result(kind, [] if paths is None else paths)
        return native_pick_materials(kind)

    def import_documents(self, data):
        result=Materials(self.store).import_documents(data)
        # Import remains successful even if analysis is unavailable; originals are durable.
        try: result['experiences']=self.queue_experiences(result)
        except Exception as exc: result['experience_error']=friendly(exc)[:500]
        return result

    def propose_from_folder(self, paths):
        """Read the chosen files, ask Codex for candidates, keep only candidates whose quote is really in the file."""
        state = self.import_state()
        folder = state.get('folder')
        if not folder:
            raise ValueError('먼저 폴더를 골라 목록을 확인해 주세요.')
        allowed = {i['path']: i for i in state.get('files', []) if i['status'] == 'ready'}
        chosen = [p for p in paths if p in allowed][:40]
        documents, texts, failed, hashes = [], {}, [], {}
        for rel in chosen:
            try:
                body, digest = importers.read_folder_file(folder, rel)
            except (ExtractError, OSError, ValueError) as exc:
                failed.append({'path': rel, 'reason': friendly(exc)[:200]})
                continue
            texts[rel], hashes[rel] = body, digest
            documents.append({'doc': rel, 'doc_type': importers.classify(rel, body), 'text': body[:12000]})
        known = [m['content'][:200] for m in self.store.active_memories()][:150]
        candidates = []
        for start in range(0, len(documents), 6):
            result = self.bridge_call('propose_memories', documents[start:start + 6], known, '')
            for c in result.get('candidates', [])[:40]:
                doc, quote = c.get('doc'), str(c.get('quote') or '').strip()
                squash = lambda s: re.sub(r'\s+', '', s)
                if doc not in texts or not quote or squash(quote) not in squash(texts[doc]) or not str(c.get('content') or '').strip():
                    continue  # Drop anything the model cannot show verbatim in the user's own file.
                doc_type = next(d['doc_type'] for d in documents if d['doc'] == doc)
                # Anything taken from a file that looks like a job posting starts unchecked: it is usually not the user's history.
                candidates.append({'id': uuid.uuid4().hex, 'doc': doc, 'doc_type': doc_type, 'quote': quote[:400], 'content': c['content'].strip()[:400],
                                   'kind': c.get('kind') if c.get('kind') in ('fact', 'experience', 'goal', 'preference', 'context') else 'fact',
                                   'confidence': 'low' if doc_type == 'posting' else c.get('confidence', 'medium'), 'sha256': hashes[doc], 'status': 'pending'})
        self.save_import_state(status='proposed', candidates=candidates, failed=failed, read=len(documents))
        return {'candidates': len(candidates), 'read': len(documents), 'failed': len(failed)}

    def confirm_import(self, data):
        state = self.import_state()
        accept = set(data.get('accept') or []); reject = set(data.get('reject') or [])
        edits = data.get('edits') if isinstance(data.get('edits'), dict) else {}
        saved = 0
        imported = set(state.get('imported_hashes', []))
        for c in state.get('candidates', []):
            if c['status'] != 'pending':
                continue
            if c['id'] in accept:
                content = str(edits.get(c['id']) or c['content']).strip()[:2000]
                self.store.save_memory({'kind': c['kind'], 'scope': 'shared', 'content': content, 'supersedes': '',
                                        'source': f"폴더 가져오기 · {c['doc']}", 'source_quote': c['quote'], 'import_sha256': c['sha256']})
                c['status'] = 'accepted'; saved += 1; imported.add(c['sha256'])
            elif c['id'] in reject:
                c['status'] = 'rejected'; imported.add(c['sha256'])
        self.save_import_state(candidates=state['candidates'], imported_hashes=sorted(imported),
                               status='done' if all(c['status'] != 'pending' for c in state['candidates']) else 'proposed')
        if saved and self.bridge.status().get('connected'):
            try:
                self.submit('cross_check', self.safe_cross_check)
            except OverflowError:
                pass
        self.workspace.export(self.store)
        return {'saved': saved}

    def restore_backup(self, data):
        from backups import restore_data
        result = restore_data(self.store, data)
        self.workspace.export(self.store)
        return result

    def run_cross_check(self):
        profile = self.store.profile()
        memories = [{k: m.get(k) for k in ('id', 'kind', 'content', 'created_at')} for m in self.store.active_memories()][:120]
        result = self.bridge_call('cross_check', {k: profile.get(k, '') for k in ('name', 'role', 'location', 'preferences', 'resume', 'status')},
                                  memories, '')
        active = {m['id'] for m in memories}
        conflicts = []
        for index, c in enumerate(result.get('conflicts', [])[:10]):
            if not isinstance(c, dict) or not c.get('option_a') or not c.get('option_b') or c['option_a'] == c['option_b']:
                continue
            memory_ids = [m for m in re.findall(r'[a-f0-9]{32}', str(c.get('source_a', '')) + ' ' + str(c.get('source_b', ''))) if m in active]
            conflicts.append({'id': f'c{index}', **{k: str(c.get(k) or '')[:400] for k in ('topic', 'option_a', 'source_a', 'option_b', 'source_b', 'note')},
                              'memory_ids': memory_ids, 'status': 'open'})
        self.store.put('settings', dict(self.cross_state(), id='cross_check', conflicts=conflicts, checked_at=now(),
                                        profile_revision=profile['revision'], memory_signature=self.memory_signature(), error=''))
        return {'conflicts': len(conflicts)}

    def safe_cross_check(self):
        try:
            return self.run_cross_check()
        except Exception as exc:
            self.store.put('settings', dict(self.cross_state(), error=friendly(exc)[:300], checked_at=now()))
            raise

    def cross_state(self):
        try:
            return self.store.get('settings', 'cross_check')
        except KeyError:
            return {'id': 'cross_check', 'conflicts': [], 'checked_at': None}

    def resolve_conflict(self, data):
        state = self.cross_state()
        conflict = next((c for c in state.get('conflicts', []) if c['id'] == string(data, 'id', 20, True)), None)
        if not conflict or conflict['status'] != 'open':
            raise ValueError('이미 처리했거나 없는 확인 항목이에요.')
        choice = string(data, 'choice', 10, True)
        if choice not in ('a', 'b', 'other', 'both'):
            raise ValueError('선택지를 다시 골라 주세요.')
        if choice == 'both':
            conflict.update(status='kept', resolution='둘 다 맞음(시점이 다름)')
        else:
            correct = string(data, 'value', 2000, True) if choice == 'other' else conflict['option_' + choice]
            # The user's answer becomes a dated fact; a conflicting memory is superseded (kept in history, not deleted).
            wrong_side = {'a': 'b', 'b': 'a'}.get(choice)
            supersedes = ''
            if wrong_side:
                wrong = re.findall(r'[a-f0-9]{32}', conflict['source_' + wrong_side])
                supersedes = next((m for m in wrong if m in conflict['memory_ids']), '')
            memory = self.store.save_memory({'kind': 'fact', 'scope': 'shared', 'supersedes': supersedes,
                                             'content': f"{conflict['topic']}: {correct}".strip(': '),
                                             'source': '이력 교차 확인에서 사용자 직접 선택'})
            conflict.update(status='resolved', resolution=correct, memory_id=memory['id'])
        conflict['resolved_at'] = now()
        self.store.put('settings', state)
        return state

    def application_action(self, application_id, action, data):
        application = self.store.get('applications', application_id)
        label = f"{application.get('company', '')} · {application.get('title', '')}"
        if action == 'status':
            status = string(data, 'status', 40, True)
            if status not in PIPELINE:
                raise ValueError('선택할 수 없는 진행 상태예요.')
            note = string(data, 'note', 2000)
            if 'request_id' in data and not note:
                return 200, Career(self.store).application_status(application_id, status, string(data, 'request_id', 100, True))
            history = list(application.get('pipeline_history', []))
            history.append({'status': status, 'at': now(), 'note': note})
            return 200, self.store.update('applications', application_id, pipeline=status, pipeline_at=now(), pipeline_history=history)
        if application.get('status') != 'done':
            raise ValueError('초안이 완성된 뒤에 할 수 있어요.')
        if not self.bridge.status().get('connected'):
            raise ValueError('Codex에 연결한 뒤 다시 시도해 주세요.')
        if action == 'fit':
            number = data.get('number')
            if not isinstance(number, int) or number < 1:
                raise ValueError('문항 번호를 확인해 주세요.')
            def fit():
                result = self.fit_to_limit(application_id, number)
                self.refresh_length_check(application_id)
                return result
            task = self.submit('fit', fit, detail=f'{label} · 문항 {number}')
            return 202, dict(task, task_id=task['id'])
        if action == 'followup':
            def followup():
                prompt = ('지원 후 연락이 없는 회사에 보낼 짧고 정중한 한국어 문의 메일 초안을 써 주세요. 제목 한 줄과 본문 5~7문장. '
                          '지원 직무와 지원일을 밝히고, 진행 상황만 묻고, 조르거나 사과하지 마세요. 확인되지 않은 담당자 이름은 [담당자님]으로 두세요.')
                job = application.get('job_snapshot') or {}
                profile = {k: application.get('profile_snapshot', {}).get(k, '') for k in ('name', 'role')}
                output = self.bridge_call('answer', profile, [], [], prompt + '\n회사: ' + job.get('company', '') + '\n직무: ' + job.get('title', '')
                                          + '\n지원일: ' + str(application.get('pipeline_at', ''))[:10], application.get('model', ''))
                self.store.update('applications', application_id, followup_markdown=output.get('answer', ''), followup_at=now())
                return {'application_id': application_id}
            task = self.submit('followup', followup, detail=label)
            return 202, dict(task, task_id=task['id'])
        notes = string(data, 'notes', 5000)
        def interview():
            profile = dict(application['profile_snapshot'],
                           personal_memory=self.store.retrieve_memories(application['job_snapshot'].get('description', '') + ' 면접', shared_only=True))
            output = self.bridge_call('interview_prep', profile, application['job_snapshot'], application.get('markdown', ''), notes, application.get('model', ''))
            if not isinstance(output, str) or not output.strip():
                raise ValueError('Codex가 면접 준비 자료를 끝까지 만들지 못했어요. 다시 시도해 주세요.')
            self.store.update('applications', application_id, interview_markdown=output, interview_at=now(), interview_notes=notes)
            return {'application_id': application_id}
        task = self.submit('interview', interview, detail=label)
        return 202, dict(task, task_id=task['id'])

    def pipeline_view(self, application):
        status = application.get('pipeline', 'drafted')
        changed = application.get('pipeline_at') or application.get('created_at')
        waiting = None
        if status in ('applied', 'document_passed', 'interview') and changed:
            try:
                waiting = (datetime.now(timezone.utc) - datetime.fromisoformat(changed)).days
            except ValueError:
                waiting = None
        deadline = (application.get('job_snapshot') or {}).get('deadline', '')
        left = days_until(deadline)
        return {'status': status, 'final': status in FINAL, 'changed_at': changed, 'days_waiting': waiting,
                'follow_up_due': waiting is not None and waiting >= FOLLOW_UP_DAYS and not application.get('followup_markdown'),
                'deadline': deadline, 'days_left': left, 'urgent': status == 'drafted' and left is not None and 0 <= left <= 7,
                'deadline_passed': status == 'drafted' and left is not None and left < 0}

    def sync_source(self, source):
        self.store.update('sources', source['id'], status='syncing', error='')
        def sync():
            try:
                count = self.store.sync_jobs(source, fetch_jobs(source, self.credentials()))
                self.store.update('sources', source['id'], last_synced=now(), status='synced', error='')
                if self.settings()['auto_evaluate'] and hasattr(self.bridge, 'evaluate_jobs') and self.bridge.status().get('connected'):
                    try:
                        self.submit('evaluate', self.evaluate_jobs)
                    except OverflowError:
                        pass
                return {'count': count}
            except Exception as exc:
                self.store.update('sources', source['id'], status='error', error=str(exc)[:2000])
                raise
        try:
            return self.submit('sync', sync, detail=source.get('name', ''))
        except Exception as exc:
            self.store.update('sources', source['id'], status='error', error=str(exc)[:2000])
            raise

    def post(self, path, data):
        if path.startswith('/api/updates/'):
            operation=path.removeprefix('/api/updates/')
            if operation=='check':
                if data: raise ValueError('조회 요청에는 추가 값을 보내지 마세요.')
                return 200,self.updates.check(force=True)
            if operation=='download':
                if data: raise ValueError('공식 배포 파일만 내려받을 수 있어요. 주소를 직접 보내지 마세요.')
                return 200,self.updates.download()
            if operation=='prepare':
                if set(data)!={'filename','content_base64'} or not isinstance(data['filename'],str) or not data['filename'].lower().endswith('.zip') or not isinstance(data['content_base64'],str):
                    raise ValueError('공식 업데이트 ZIP을 선택해 주세요.')
                import base64,binascii,tempfile
                try: content=base64.b64decode(data['content_base64'],validate=True)
                except (ValueError,binascii.Error): raise ValueError('업데이트 파일을 끝까지 읽지 못했어요.')
                from updates import MAX_OFFLINE_UPLOAD
                if len(content)>MAX_OFFLINE_UPLOAD: raise ValueError('화면에서는 128MiB 이하 파일을 선택해 주세요. 큰 파일은 Codex의 career_update로 검증할 수 있어요.')
                # Close before validation: Windows denies reopening an active
                # NamedTemporaryFile even when its content has been flushed.
                with tempfile.TemporaryDirectory(prefix='career-update-upload-') as directory:
                    package=Path(directory)/'update.zip'
                    package.write_bytes(content)
                    return 200,self.updates.prepare(package)
            if operation=='apply':
                if set(data)!={'transaction_id'}: raise ValueError('검증한 업데이트 ID가 필요해요.')
                if not self.update_close_callback: raise ValueError('네이티브 앱에서 적용해 주세요. 소스 개발 서버는 자동 교체하지 않습니다.')
                result=self.updates.schedule(data['transaction_id'],restart=True)
                self.update_close_callback()
                return 202,result
            if operation=='recover':
                if data: raise ValueError('복구 요청에는 추가 값을 보내지 마세요.')
                # A running app owns a lease; do not claim it was restored in place.
                raise ValueError('앱과 Codex 연결을 종료한 뒤 다시 실행하세요. 시작 전 복구가 먼저 진행됩니다. 스킬은 helper update --action recover로 복구할 수 있어요.')
            raise KeyError(path)
        if path == '/api/career-discovery':
            discovery=CareerDiscovery(self.store)
            if data.get('action') not in ('get','status','start','preferences','save_preferences','save_common'):
                raise ValueError('웹에서는 추천 조건 저장·공고 탐색 시작·상태 조회만 가능해요.')
            if data.get('action') != 'start':
                result=discovery.call(**data)
                if data.get('action') in ('save_preferences','save_common'):self.resume_career_search()
                return 200,result
            if set(data) != {'action','request_id','keyword_revision'}:
                raise ValueError('공고 탐색 요청 형식을 확인해 주세요.')
            result,created=discovery.begin(data['request_id'],data['keyword_revision'])
            if created:
                try:
                    pipeline=CareerPipeline(self.store)
                    if pipeline._row().get('discovery_id')==result['discovery_id']:
                        self.launch_pipeline(pipeline)
                    else:self.submit('job_discovery',lambda:self.discover_jobs(discovery,result['discovery_id']))
                except Exception as exc:
                    discovery.fail(result['discovery_id'],exc)
                    if CareerPipeline(self.store)._row().get('discovery_id')==result['discovery_id']:CareerPipeline(self.store).fail(exc)
                    raise
            return 202,result
        disabled = path in ('/api/assistant','/api/applications','/api/jobs/evaluate','/api/connect','/api/login','/api/codex/connect','/api/codex/login','/api/cross-check','/api/import/read','/api/import/propose','/api/codex/reconnect')
        disabled = disabled or bool(re.fullmatch(r'/api/(?:applications/[a-f0-9]{32}/(?:fit|followup|interview|edit)|conversations/[a-f0-9]{32}/memory-retry|sources/[a-f0-9]{32}/sync)',path))
        if disabled:
            return 410, {'error':'이 작업은 Codex에서 요청해 주세요. 웹은 설정·조회·관리용입니다.','code':'CODEX_ONLY','workspace':self.workspace.info()}
        match = re.fullmatch(r'/api/applications/([a-f0-9]{32})/submitted-version',path)
        if match:
            result=Career(self.store).submitted_version(match[1],data.get('request_id'),data.get('markdown'))
            return 201,result
        if path=='/api/jobs' and 'raw' in data:
            return 410, {'error':'공고 본문을 Codex에 전달해 정리해 주세요.','code':'CODEX_ONLY'}

        if path == '/api/workspace/open':
            return 200, self.workspace.open(self.store)
        if path == '/api/memories/read':
            if not isinstance(data,dict) or set(data)-{'query','offset','limit','assignment','include_personal','record_id'}: raise ValueError('기록 조회 항목을 확인하세요.')
            return 200,self.store.memory_page(**data)
        if path == '/api/memories':
            fields = {k: string(data, k, 20000 if k == 'content' else 500, k in ('kind', 'content', 'scope'))
                      for k in ('kind', 'content', 'scope', 'source', 'supersedes')}
            if fields['kind'] not in ('fact', 'experience', 'goal', 'preference', 'context') or fields['scope'] not in ('shared', 'personal'):
                raise ValueError('Invalid memory kind or scope')
            fields['source'] = fields['source'] or '사용자 직접 입력'
            return 201, self.store.save_memory(fields)
        match = re.fullmatch(r'/api/conversations/([a-f0-9]{32})/memory-retry', path)
        if match:
            conversation = self.store.get('conversations', match[1])
            if conversation.get('memory_status') == 'done': return 200, conversation
            if conversation.get('memory_status') == 'pending':
                raise OverflowError('기억 처리가 이미 진행 중입니다.')
            self.store.update('conversations', match[1], memory_status='pending', memory_error='')
            def retry_memory():
                try:
                    memories = self.store.retrieve_memories(conversation['message'])
                    result = self.bridge_call('extract_memories', memories, conversation['message'], conversation.get('model',''))
                    ids = self.store.apply_extraction(conversation['id'], result['memories'])
                    return {'memory_ids': ids}
                except Exception as exc:
                    self.store.update('conversations', conversation['id'], memory_status='error', memory_error=str(exc)[:2000])
                    raise
            try:
                task = self.submit('memory', retry_memory)
            except Exception as exc:
                self.store.update('conversations', match[1], memory_status='error', memory_error=str(exc)[:2000])
                raise
            return 202, dict(task, task_id=task['id'])
        if path == '/api/assistant':
            message = string(data, 'message', 30000, True)
            model = string(data, 'model', 200)
            conversation = self.store.create('conversations', message=message, model=model,
                status='queued', text='', error='', memory_status='pending', memory_error='', memory_ids=[])
            def answer():
                # Serialize personal turns and retrieve at execution time so queued turns see committed corrections.
                profile = self.store.profile()
                memories = self.store.retrieve_memories(message)
                history = [{'message': r['message'], 'assistant_draft': r.get('text','')[:10000], 'created_at': r['created_at']}
                           for r in self.store.list('conversations') if r['created_at'] < conversation['created_at']][:12][::-1]
                self.store.update('conversations', conversation['id'], profile_snapshot=profile, memories_snapshot=memories)
                result = self.bridge_call('answer', profile, memories, history, message, model)
                output = result.get('answer') if isinstance(result,dict) else None
                if not isinstance(output, str) or not output.strip() or len(output.encode('utf-8')) > 2 * 1024 * 1024:
                    raise ValueError('Codex returned an empty or oversized answer')
                # Preserve the usable answer even when extraction validation fails.
                self.store.update('conversations', conversation['id'], text=output, status='done')
                try:
                    self.store.apply_extraction(conversation['id'], result.get('memories'))
                except Exception as exc:
                    self.store.update('conversations', conversation['id'], memory_status='error', memory_error=str(exc)[:2000])
                self.workspace.export(self.store)
                return {'conversation_id': conversation['id']}
            try:
                task = self.submit('assistant', answer, conversation_id=conversation['id'])
            except Exception as exc:
                self.store.update('conversations', conversation['id'], status='error', error=str(exc), memory_status='error', memory_error=str(exc))
                raise
            return 202, dict(conversation, task_id=task['id'])
        if path == '/api/profile':
            allowed = ('name', 'role', 'location', 'preferences', 'resume') + WORK_STYLE_FIELDS
            if any(k not in allowed for k in data):
                raise ValueError('Unknown profile field')
            fields = {k: string(data, k, 200000 if k == 'resume' else 10000) for k in allowed if k in data}
            saved = self.store.save_profile(fields)
            # Re-check facts when the resume changes; cheap, runs in the background, never blocks saving.
            if 'resume' in fields and fields['resume'].strip() and self.bridge.status().get('connected'):
                try:
                    self.submit('cross_check', self.safe_cross_check)
                except OverflowError:
                    pass
            return 200, saved
        if path == '/api/cross-check':
            if not self.bridge.status().get('connected'):
                raise ValueError('Codex에 연결한 뒤 확인할 수 있어요.')
            task = self.submit('cross_check', self.safe_cross_check)
            return 202, dict(task, task_id=task['id'])
        if path == '/api/cross-check/resolve':
            return 200, self.resolve_conflict(data)
        if path == '/api/import/scan':
            if 'folders' in data or 'files' in data:
                if 'folder' in data:
                    raise ValueError('folder와 folders/files는 함께 사용할 수 없어요. 가져오기 방식을 하나만 선택해 주세요.')
                return 200, self.scan_import_sources(data.get('folders', []), data.get('files', []))
            return 200, self.scan_import_folder(string(data, 'folder', 2000, True))
        if path == '/api/import/documents':
            return 201, self.import_documents(data)
        if path == '/api/import/preview':
            return 200, Materials(self.store).preview_import_document(data)
        if path == '/api/materials/text':
            result=Materials(self.store).import_text(data)
            try: result['experiences']=self.queue_experiences(result)
            except Exception as exc: result['experience_error']=friendly(exc)[:500]
            return 201, result
        if path == '/api/career-experiences':
            if data == {'action':'analyze'}: return 202, self.queue_experiences()
            if data == {'action':'status'}: return 200, dict(CareerExperiences(self.store).status(),pipeline=CareerPipeline(self.store).status())
            raise ValueError('경험 정리 요청을 확인해 주세요.')
        if path == '/api/experience-catalog':
            if not isinstance(data,dict): raise ValueError('대표경험 요청을 확인해 주세요.')
            catalog=ExperienceCatalog(self.store)
            catalog.migrate()
            return 200, catalog.call(**data)
        if path == '/api/career-keywords':
            keywords=CareerKeywords(self.store)
            if data.get('action') == 'analyze':
                if set(data) != {'action','request_id'}:
                    raise ValueError('분석 요청 ID를 확인해 주세요.')
                result, launch=keywords.begin(data['request_id'])
                if launch:
                    try:
                        self.submit('keyword_analysis',lambda:self.analyze_keywords(keywords,result['analysis_id']),detail='Codex 강점·직무 분석')
                    except Exception as exc:
                        keywords.fail(result['analysis_id'],str(exc)); raise
                return 202 if launch else 200, result
            result=keywords.call(**data)
            if data.get('action')=='save':self.resume_career_search()
            return 200,result
        if path == '/api/materials/map':
            mapping = MaterialsMap(self.store)
            if data.get('action') == 'read':
                return 200, mapping.read(include_personal=data.get('include_personal', False))
            if data.get('action') in ('search', 'focus'):
                return 200, mapping.navigate(data)
            return 200, mapping.mutate(data)
        if path == '/api/codex-history':
            from workspace import call_tool
            result=call_tool(self.store, 'career_codex_history', data, observe_connection=False)
            if data.get('action')=='import':
                try: result['experiences']=self.queue_experiences(result)
                except Exception as exc: result['experience_error']=friendly(exc)[:500]
            return 200, result
        if path == '/api/materials/read':
            from workspace import call_tool
            return 200, call_tool(self.store, 'career_materials', dict(
                action='read', document_id=string(data, 'document_id', 100, True),
                chunk_index=data.get('chunk_index', 0), include_personal=data.get('include_personal', False)),
                observe_connection=False)
        if path == '/api/import/v04':
            return 200, self.import_v04(string(data, 'folder', 2000, True))
        if path == '/api/import/propose':
            if not self.bridge.status().get('connected'):
                raise ValueError('Codex에 연결한 뒤 폴더 내용을 정리할 수 있어요.')
            paths = [p for p in data.get('paths', []) if isinstance(p, str)]
            if not paths:
                raise ValueError('가져올 파일을 하나 이상 골라 주세요.')
            self.save_import_state(status='reading', error='')
            def propose():
                try:
                    return self.propose_from_folder(paths)
                except Exception as exc:
                    self.save_import_state(status='error', error=friendly(exc)[:300])
                    raise
            task = self.submit('import_folder', propose, detail=f'{len(paths)}개 파일')
            return 202, dict(task, task_id=task['id'])
        if path == '/api/import/confirm':
            return 200, self.confirm_import(data)
        if path == '/api/import/reset':
            state = self.import_state()
            return 200, self.save_import_state(status='idle', candidates=[], files=[], folder='', error='',
                                               imported_hashes=state.get('imported_hashes', []))
        if path == '/api/sources':
            kind = string(data, 'kind', required=True)
            if kind not in ('manual', 'greenhouse', 'lever') + KEY_KINDS:
                raise ValueError('Unsupported source kind')
            query = string(data, 'query', 200)
            if kind in KEY_KINDS:
                url = {'saramin': 'https://www.saramin.co.kr', 'wanted': 'https://www.wanted.co.kr'}[kind]
                query = query or self.store.profile().get('role', '')
            else:
                url = safe_url(string(data, 'url', 2048), optional=kind == 'manual')
            if kind in ('greenhouse', 'lever'):
                board_api(kind, url)
            source = self.store.create('sources', name=string(data, 'name', 200, True), kind=kind, url=url, query=query, last_synced=None, status='idle', error='')
            return 201, source
        match = re.fullmatch(r'/api/sources/([a-f0-9]{32})/sync', path)
        if match:
            source = self.store.get('sources', match[1])
            if source['kind'] == 'manual':
                raise ValueError('Manual sources do not support sync; paste a job instead')
            task = self.sync_source(source)
            return 202, dict(task, task_id=task['id'])
        if path == '/api/settings' and (data.get('auto_sync_minutes',0)!=0 or data.get('auto_evaluate',False)):
            return 410, {'error':'공고 갱신과 AI 평가는 Codex 요청 시 실행합니다.','code':'CODEX_ONLY'}
        if path == '/api/settings':
            fields = {}
            if 'auto_sync_minutes' in data:
                if data['auto_sync_minutes'] not in SYNC_INTERVALS:
                    raise ValueError('Unsupported sync interval')
                fields['auto_sync_minutes'] = data['auto_sync_minutes']
            if 'auto_evaluate' in data:
                if not isinstance(data['auto_evaluate'], bool):
                    raise ValueError('auto_evaluate must be true or false')
                fields['auto_evaluate'] = data['auto_evaluate']
            self.store.put('settings', dict(self.settings(), **fields, id='current'))
            return 200, self.settings()
        if path == '/api/credentials':
            # Secrets are stored only in the local data directory and never returned by the API.
            saved = self.credentials()
            for key in CREDENTIAL_FIELDS:
                value = string(data, key, 500)
                if value:
                    saved[key] = value
            for key in data.get('clear', []) if isinstance(data.get('clear'), list) else []:
                if key in CREDENTIAL_FIELDS:
                    saved.pop(key, None)
            self.save_credentials(saved)
            return 200, {'has_saramin': bool(saved.get('saramin_key')),
                         'has_wanted': bool(saved.get('wanted_client_id') and saved.get('wanted_client_secret'))}
        if path == '/api/jobs/evaluate':
            if not self.bridge.status().get('connected'):
                raise ValueError('Codex에 연결한 뒤 적합도 평가를 요청해 주세요.')
            model = string(data, 'model', 200)
            task = self.submit('evaluate', lambda: self.evaluate_jobs(model))
            return 202, dict(task, task_id=task['id'])
        if path == '/api/jobs':
            if 'raw' in data:
                return self.import_job(data)
            fields = {k: string(data, k, 100000 if k == 'description' else 2048, k in ('title', 'company', 'description'))
                      for k in ('title', 'company', 'location', 'url', 'description', 'deadline')}
            fields['url'] = safe_url(fields['url'])
            duplicate = self.find_duplicate(url=fields['url'], company=fields['company'], title=fields['title'])
            if duplicate and not data.get('allow_duplicate'):
                raise self.duplicate_error(duplicate)
            return 201, self.store.create('jobs', **fields, source_id=None, active=True, fetched_at=now())
        if path == '/api/applications':
            job = self.store.get('jobs', string(data, 'job_id', 32, True))
            questions = string(data, 'questions', 30000)
            model = string(data, 'model', 200)
            emphasis = string(data, 'emphasis', 2000).strip()
            profile = dict(self.store.profile(), personal_memory=self.store.retrieve_memories(job.get('description','')+' '+questions, shared_only=True))
            if not profile.get('resume', '').strip() and not profile['personal_memory']:
                raise ValueError('이력·경험을 입력하거나 비서와 대화로 공유 기억을 남긴 뒤 지원서 작성을 요청해 주세요.')
            application = self.store.create('applications', job_id=job['id'], title=job['title'], company=job['company'],
                profile_snapshot=profile, job_snapshot=job, profile_revision=profile['revision'], questions=questions, emphasis=emphasis,
                model=model, status='queued', markdown='', error='')
            def generate():
                # The emphasis request travels with the job so the drafter judges it against the posting instead of obeying blindly.
                output = self.bridge_call('generate', profile, dict(job, emphasis=emphasis) if emphasis else job, questions, model)
                if not isinstance(output, str) or not output.strip():
                    raise ValueError('Codex returned an empty or invalid draft')
                if len(output.encode('utf-8')) > 2 * 1024 * 1024:
                    raise ValueError('Codex draft exceeds 2 MiB limit')
                self.store.update('applications', application['id'], status='done', markdown=output)
                # Reviewer first (content), then length (limits are fixed last so edits cannot push answers over).
                try:
                    reviewed = self.review(application['id'])
                except Exception as exc:
                    reviewed = {'error': friendly(exc)[:300]}
                    self.store.update('applications', application['id'], review={'error': reviewed['error'], 'checklist': {}, 'at': now()})
                fixed = self.auto_fit(application['id'])
                self.refresh_length_check(application['id'])
                return {'application_id': application['id'], 'reviewed': reviewed, 'fitted': fixed}
            try:
                task = self.submit('application', generate, application['id'], detail=f"{job.get('company', '')} · {job.get('title', '')}")
            except Exception as exc:
                self.store.update('applications', application['id'], status='error', error=str(exc))
                raise
            return 202, dict(application, application_id=application['id'], task_id=task['id'])
        match = re.fullmatch(r'/api/applications/([a-f0-9]{32})/(status|fit|followup|interview)', path)
        if match:
            return self.application_action(match[1], match[2], data)
        match = re.fullmatch(r'/api/applications/([a-f0-9]{32})/(hide|restore|edit)', path)
        if match:
            application = self.store.get('applications', match[1])
            if match[2] in ('hide', 'restore'):
                return 200, self.store.update('applications', match[1], hidden=match[2] == 'hide', hidden_at=now())
            number = data.get('number')
            body = string(data, 'body', 20000, True)
            if not isinstance(number, int) or not any(s['number'] == number for s in answer_sections(application.get('markdown', ''))):
                raise ValueError('고칠 문항을 찾지 못했어요. 화면을 새로고침해 주세요.')
            # Keep every edit; the latest text is what copy, checks and interview prep use.
            history = list(application.get('edit_history', []))[-19:]
            history.append({'number': number, 'at': now(), 'before': next(s['body'] for s in answer_sections(application['markdown']) if s['number'] == number)})
            self.store.update('applications', match[1], markdown=replace_answer(application['markdown'], number, body),
                              edit_history=history, edited_at=now())
            self.refresh_length_check(match[1])
            return 200, {'number': number}
        match = re.fullmatch(r'/api/jobs/([a-f0-9]{32})/(hide|restore)', path)
        if match:
            self.store.get('jobs', match[1])
            return 200, self.store.update('jobs', match[1], active=match[2] == 'restore', hidden_by_user=match[2] == 'hide', hidden_at=now())
        if path == '/api/tasks/clear':
            # Remove finished task rows only; running work and all user data stay untouched.
            removed = 0
            with self.store.lock, self.store.db:
                for task in self.store.list('tasks'):
                    if task.get('status') in ('done', 'error'):
                        self.store.db.execute('DELETE FROM records WHERE kind=? AND id=?', ('tasks', task['id']))
                        removed += 1
            return 200, {'removed': removed}
        if path == '/api/codex/login':
            if not self.bridge_lock.acquire(blocking=False):
                raise OverflowError('Codex is busy; retry login after the current task')
            try:
                return 200, self.bridge.login()
            finally:
                self.bridge_lock.release()
        if path == '/api/codex/reconnect':
            task = self.submit('connect', lambda: self.bridge_call('connect'))
            return 202, dict(task, task_id=task['id'])
        raise KeyError(path)

    def close(self):
        self.closing.set()
        # Disconnect active generation before joining workers, waking bridge event waiters.
        self.bridge.close()
        with self.keyword_bridge_lock:
            keyword_bridges=list(self.keyword_bridges)
        for bridge in keyword_bridges: bridge.close()
        self.pool.shutdown(wait=True)
        self.assistant_pool.shutdown(wait=True)
        self.bridge.close()  # A connect already in flight may have finished during shutdown.
        self.store.close()


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.0 closes connections, including rejected oversized/ambiguous bodies.
    server_version = 'CareerLocal/1.0'

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, fmt, *args):
        pass  # Do not log application content or URLs containing private queries.

    def reply(self, status, body, content_type='application/json; charset=utf-8', download=False):
        if content_type.startswith('application/json'):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if download:
            self.send_header('Content-Disposition', 'attachment; filename="application.md"')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def checked(self, write=False):
        port = self.server.server_address[1]
        allowed_hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
        if port == 80:
            allowed_hosts.update({'127.0.0.1', 'localhost'})
        hosts = self.headers.get_all('Host', [])
        if len(hosts) != 1 or hosts[0] not in allowed_hosts:
            self.reply(403, {'error': 'Invalid Host'})
            return False
        origins = self.headers.get_all('Origin', [])
        if origins and (len(origins) != 1 or origins[0] != 'http://' + hosts[0]):
            self.reply(403, {'error': 'Invalid Origin'})
            return False
        if self.headers.get('Sec-Fetch-Site') not in (None, 'none', 'same-origin'):
            self.reply(403, {'error': 'Cross-site requests are forbidden'})
            return False
        tokens = self.headers.get_all('X-Career-Token', [])
        if write and (len(tokens) != 1 or not hmac.compare_digest(tokens[0].encode(), self.server.app.token.encode())):
            self.reply(403, {'error': 'Missing or invalid X-Career-Token'})
            return False
        return True

    def do_GET(self):
        if not self.checked():
            return
        try:
            path = urlsplit(self.path).path
            if path == '/api/health':
                return self.reply(200, {'app':'career-room', 'instance':self.server.app.instance_id})
            if path == '/api/session':
                return self.reply(200, {'token': self.server.app.token})
            if path == '/api/state':
                return self.reply(200, self.server.app.with_readiness(self.server.app.state()))
            if path == '/api/updates':
                return self.reply(200,self.server.app.updates.status())
            versions_match = re.fullmatch(r'/api/applications/([a-f0-9]{32})/versions(?:/([a-f0-9]{32}))?', path)
            if versions_match:
                store = self.server.app.store
                app = store.get('applications', versions_match[1])
                if app.get('hidden'):
                    raise KeyError(path)
                with store.lock:
                    if versions_match[2]:
                        version = store.get('application_versions', versions_match[2])
                        if version.get('application_id') != app['id']:
                            raise KeyError(path)
                        # A selected immutable version only; never add all originals to /api/state.
                        return self.reply(200, {key: version[key] for key in
                            ('id','application_id','kind','version_number','markdown','answers','confirmed_at','captured_at','created_at','missing_questions')
                            if key in version})
                    rows = store.db.execute("""SELECT id, json_extract(data,'$.kind'),
                        json_extract(data,'$.version_number'), json_extract(data,'$.confirmed_at'),
                        json_extract(data,'$.captured_at'), json_extract(data,'$.created_at')
                        FROM records WHERE kind='application_versions'
                        AND json_extract(data,'$.application_id')=? ORDER BY rowid DESC""", (app['id'],)).fetchall()
                    return self.reply(200, {'versions': [dict(zip(
                        ('id','kind','version_number','confirmed_at','captured_at','created_at'), row)) for row in rows]})
            evidence_match = re.fullmatch(r'/api/applications/([a-f0-9]{32})/evidence/([a-zA-Z0-9_-]{1,200})', path)
            if evidence_match:
                store = self.server.app.store
                app = store.get('applications', evidence_match[1])
                if app.get('hidden'):
                    raise KeyError(path)
                career = Career(store); writing = Writing(store, career)
                number = (parse_qs(urlsplit(self.path).query).get('question') or [''])[0]
                entry = writing.details(app).get(number, {})
                refs = [ref for claim in entry.get('claims', []) for ref in claim.get('refs', [])
                        if ref.get('evidence_id') == evidence_match[2]]
                if not refs or entry.get('status') == 'stale':
                    raise KeyError(path)
                ctx = career._context(entry['context_id'])
                if ctx.get('job_snapshot', {}).get('id') != app.get('job_id'):
                    raise KeyError(path)
                career._check_selected_evidence(ctx, refs, writer=writing)
                source = ctx['evidence_catalog'][evidence_match[2]]
                if source.get('scope') == 'personal':
                    raise KeyError(path)
                return self.reply(200, dict(evidence_id=evidence_match[2],
                    source_type=source.get('source_type', ''),document_id=source.get('document_id', ''),
                    memory_id=source.get('memory_id', ''),url=source.get('url', ''),
                    title=source.get('source', {}).get('title') or source.get('kind', '연결된 근거'),
                    quotes=list(dict.fromkeys(ref['quote'] for ref in refs))))
            writing_match = re.fullmatch(r'/api/applications/([a-f0-9]{32})/writing-quality', path)
            if writing_match:
                store=self.server.app.store
                app=store.get('applications',writing_match[1])
                if app.get('hidden'):
                    return self.reply(404, {'error':'지원서를 찾을 수 없어요.'})
                writing=Writing(store,Career(store));quality=writing.summary(app)
                return self.reply(200,dict(writing_quality=quality,
                    writing_quality_by_question=writing.details(app,quality)))
            match = re.fullmatch(r'/api/applications/([a-f0-9]{32})/download', path)
            job_match = re.fullmatch(r'/api/jobs/([a-f0-9]{32})', path)
            if job_match:
                job = self.server.app.store.get('jobs', job_match[1])
                return self.reply(200, {k: job.get(k, '') for k in ('id', 'title', 'company', 'description', 'original_text', 'url')})
            if path == '/api/backup':
                # Full export: require the session token too, not only the Host/Origin checks used for other reads.
                supplied = (parse_qs(urlsplit(self.path).query).get('token') or [''])[0]
                if not hmac.compare_digest(supplied.encode(), self.server.app.token.encode()):
                    return self.reply(403, {'error': '화면을 새로고침한 뒤 다시 시도해 주세요.'})
                raw, manifest = importers.export_backup(self.server.app.store, APP_VERSION)
                self.send_response(200)
                self.send_header('Content-Type', 'application/zip')
                self.send_header('Content-Length', str(len(raw)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Disposition', 'attachment; filename="career-room-backup-' + manifest['created_at'][:10] + '.zip"')
                self.end_headers()
                if self.command != 'HEAD':
                    self.wfile.write(raw)
                return
            if path == '/api/hidden':
                app = self.server.app
                return self.reply(200, {'jobs': [{k: j.get(k, '') for k in ('id', 'title', 'company', 'hidden_at')} for j in app.store.list('jobs') if j.get('hidden_by_user')],
                                        'applications': [{k: a.get(k, '') for k in ('id', 'title', 'company', 'hidden_at')} for a in app.store.list('applications') if a.get('hidden')]})
            if match:
                application = self.server.app.store.get('applications', match[1])
                if application['status'] != 'done':
                    return self.reply(409, {'error': 'Draft is not ready'})
                return self.reply(200, application['markdown'].encode('utf-8'), 'text/markdown; charset=utf-8', True)
            if path.startswith('/api/'):
                raise KeyError(path)
            relative = unquote(path).lstrip('/') or 'index.html'
            root = self.server.app.static_dir
            target = (root / relative).resolve()
            if not target.is_relative_to(root) or any(part.startswith('.') for part in Path(relative).parts):
                return self.reply(403, {'error': 'Forbidden path'})
            if target.suffix.lower() not in STATIC_TYPES or not target.is_file():
                raise KeyError(path)
            if target.stat().st_size > 10 * 1024 * 1024:
                raise ValueError('Static file too large')
            return self.reply(200, target.read_bytes(), STATIC_TYPES[target.suffix.lower()])
        except (KeyError, FileNotFoundError):
            self.reply(404, {'error': 'Not found'})
        except ValueError as exc:
            self.reply(400, {'error': str(exc)})
        except Exception:
            self.reply(500, {'error': 'Internal server error'})

    do_HEAD = do_GET

    def do_POST(self):
        if not self.checked(True):
            return
        try:
            if self.headers.get('Transfer-Encoding'):
                return self.reply(400, {'error': 'Transfer-Encoding is not supported'})
            lengths = self.headers.get_all('Content-Length', [])
            if len(lengths) != 1 or not lengths[0].isdigit():
                return self.reply(411, {'error': 'A single Content-Length is required'})
            size = int(lengths[0])
            path = urlsplit(self.path).path
            if path == '/api/backup/restore':
                if size > 300 * 1024 * 1024:
                    return self.reply(413, {'error': '백업 파일이 너무 커요.'})
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError('파일을 끝까지 받지 못했어요. 다시 시도해 주세요.')
                return self.reply(200, self.server.app.restore_backup(raw))
            if path == '/api/import-file':
                # Raw file bytes; the file name comes in a URL-encoded header. Nothing is stored on disk.
                if size > MAX_FILE:
                    return self.reply(413, {'error': '20MB 이하 파일만 가져올 수 있어요.'})
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError('파일을 끝까지 받지 못했어요. 다시 시도해 주세요.')
                name = unquote(self.headers.get('X-File-Name', ''))[:255]
                return self.reply(200, self.server.app.import_file(name, raw))
            if size > (180*1024*1024 if path=='/api/updates/prepare' else MAX_BODY):
                return self.reply(413, {'error': '보낸 내용이 너무 길어요. 1MB 이하로 줄여 주세요.'})
            if self.headers.get_content_type() != 'application/json':
                return self.reply(415, {'error': 'Use application/json'})
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError('Incomplete request body')
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError('JSON object required')
            if path in ('/api/pick-folder', '/api/pick-materials'):
                app = self.server.app
                if path == '/api/pick-materials' and data.get('kind') not in ('folders', 'files'):
                    raise ValueError('kind는 folders 또는 files로 선택해 주세요.')
                if not app.folder_picker_lock.acquire(blocking=False):
                    return self.reply(409, {'error': '자료 선택 창이 이미 열려 있어요. 열린 창에서 선택하거나 취소한 뒤 다시 시도해 주세요.'})
                try:
                    if path == '/api/pick-materials':
                        result = app.pick_materials(data['kind'])
                    else:
                        picker = getattr(app, 'folder_picker', None)
                        result = {'folder': picker() or ''} if picker else native_pick_folder()
                finally:
                    app.folder_picker_lock.release()
                return self.reply(200, result)
            status, response = self.server.app.post(path, data)
            self.reply(status, response)
        except ConflictError as exc:
            self.reply(409, {'error':str(exc),'current_state':exc.current_state})
        except DuplicateJob as exc:
            self.reply(409, {'error': str(exc), 'duplicate_job_id': exc.job['id']})
        except (ValueError, UnicodeError) as exc:
            self.reply(400, {'error': friendly(exc)[:500]})
        except KeyError:
            self.reply(404, {'error': '찾는 항목이 없어요. 화면을 새로고침해 주세요.'})
        except OverflowError as exc:
            self.reply(429, {'error': friendly(exc)})
        except Exception:
            self.reply(500, {'error': '요청을 처리하지 못했어요. 연결 설정에서 Codex 상태를 확인해 주세요.'})


class LocalServer(ThreadingHTTPServer):
    daemon_threads = False
    block_on_close = True
    allow_reuse_address = True
    # A reload can queue several scripts while the accept thread is scheduled.
    # Windows may refuse those connections with the default backlog of five.
    # Pending sockets are separate from the existing 24 active-handler limit.
    request_queue_size = 64

    def __init__(self, port, app):
        self.app = app
        self.connections = threading.BoundedSemaphore(24)
        super().__init__(('127.0.0.1', port), Handler)

    def process_request(self, request, client_address):
        if not self.connections.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.connections.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connections.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--data-dir', type=Path, default=ROOT / '.data')
    parser.add_argument('--product', choices=('career','space'), default='career')
    args = parser.parse_args()
    args.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    app = CareerApp(args.data_dir, NativeCodex(), product=args.product)
    server = None
    try:
        server = LocalServer(args.port, app)
        print(f'Career web: http://127.0.0.1:{server.server_address[1]}', flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if server:
            server.server_close()
        app.close()


if __name__ == '__main__':
    main()
