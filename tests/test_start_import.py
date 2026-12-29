import http.client
import io
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import zipfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from extract import ExtractError, extract_text
from server import CareerApp, LocalServer, MAX_BODY, friendly
from career import Career
from interviews import ConflictError


def docx(paragraphs):
    body = ''.join(f'<w:p><w:r><w:t>{p}</w:t></w:r></w:p>' for p in paragraphs)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as z:
        z.writestr('word/document.xml', f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
    return buffer.getvalue()


def hwpx(paragraphs):
    body = ''.join(f'<hp:p><hp:run><hp:t>{p}</hp:t></hp:run></hp:p>' for p in paragraphs)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as z:
        z.writestr('Contents/section0.xml', f'<hs:sec xmlns:hs="urn:s" xmlns:hp="urn:p">{body}</hs:sec>')
    return buffer.getvalue()


def pdf_with_tounicode(text):
    # One page, one Type0-like font whose 2-byte codes map to Hangul through a ToUnicode CMap.
    codes = {ch: i + 1 for i, ch in enumerate(dict.fromkeys(text))}
    cmap = 'begincmap\n%d beginbfchar\n' % len(codes) + ''.join('<%04X> <%04X>\n' % (c, ord(ch)) for ch, c in codes.items()) + 'endbfchar\nendcmap'
    content = 'BT /F1 12 Tf 50 700 Td <' + ''.join('%04X' % codes[ch] for ch in text) + '> Tj ET'
    streams = [cmap.encode(), zlib.compress(content.encode())]
    objects = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               '<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /Contents 6 0 R >>',
               '<< /Type /Font /Subtype /Type0 /BaseFont /X /ToUnicode 5 0 R >>',
               None, None]
    out = b'%PDF-1.4\n'
    for index, value in enumerate(objects, 1):
        if index == 5:
            out += b'5 0 obj\n<< /Length %d >>\nstream\n' % len(streams[0]) + streams[0] + b'\nendstream\nendobj\n'
        elif index == 6:
            out += b'6 0 obj\n<< /Length %d /Filter /FlateDecode >>\nstream\n' % len(streams[1]) + streams[1] + b'\nendstream\nendobj\n'
        else:
            out += f'{index} 0 obj\n{value}\nendobj\n'.encode()
    return out + b'trailer << /Root 1 0 R >>\n%%EOF'


def hwp_fixture(text):
    """Minimal synthetic HWP5 compound document; no local personal sample required."""
    end,free=0xfffffffe,0xffffffff
    header=bytearray(512);header[:8]=bytes.fromhex('d0cf11e0a1b11ae1')
    struct.pack_into('<HHHH',header,24,0x3e,3,0xfffe,9)
    struct.pack_into('<H',header,32,6)
    struct.pack_into('<II',header,44,1,1)
    struct.pack_into('<III',header,56,4096,end,0)
    struct.pack_into('<II',header,68,end,0)
    struct.pack_into('<109I',header,76,0,*([free]*108))
    fat=[free]*128;fat[0]=0xfffffffd;fat[1]=end
    for begin in (2,10):
        for i in range(begin,begin+8):fat[i]=i+1 if i<begin+7 else end
    def entry(name,kind,start=end,size=0,child=free,right=free):
        row=bytearray(128);label=(name+'\0').encode('utf-16-le');row[:len(label)]=label
        struct.pack_into('<H',row,64,len(label));row[66]=kind;row[67]=1
        struct.pack_into('<III',row,68,free,right,child)
        struct.pack_into('<IQ',row,116,start,size)
        return row
    directory=b''.join([entry('Root Entry',5,child=1),entry('FileHeader',2,start=2,size=4096,right=2),
                        entry('BodyText',1,child=3),entry('Section0',2,start=10,size=4096)])
    fileheader=bytearray(4096);fileheader[:17]=b'HWP Document File'
    fileheader[32:36]=bytes([0,0,0,5])
    body=text.encode('utf-16-le')
    record=struct.pack('<I',67|(len(body)<<20))+body if len(body)<4095 else struct.pack('<II',67|(0xfff<<20),len(body))+body
    if len(record)>4096:raise ValueError('Fixture body too large')
    return bytes(header)+struct.pack('<128I',*fat)+directory+bytes(fileheader)+record.ljust(4096,b'\0')


class ExtractTest(unittest.TestCase):
    TEXT = '마케팅 인턴으로 캠페인 데이터를 분석하고 보고서를 작성했습니다.'

    def test_docx_hwpx_pdf_txt(self):
        self.assertIn('캠페인 데이터', extract_text('a.docx', docx([self.TEXT, '두 번째 문단'])))
        self.assertIn('두 번째 문단', extract_text('a.hwpx', hwpx([self.TEXT, '두 번째 문단'])))
        self.assertIn(self.TEXT.replace(' ', '')[:10], extract_text('a.pdf', pdf_with_tounicode(self.TEXT)).replace(' ', ''))
        self.assertEqual(extract_text('a.txt', self.TEXT.encode('cp949')), self.TEXT)

    def test_clear_errors(self):
        with self.assertRaisesRegex(ExtractError, 'PDF, 한글'):
            extract_text('a.xlsx', b'PK123')
        with self.assertRaisesRegex(ExtractError, '손상'):
            extract_text('a.docx', b'not a zip')
        with self.assertRaisesRegex(ExtractError, 'HWP'):
            extract_text('a.hwp', b'not ole file at all' * 10)
        with self.assertRaisesRegex(ExtractError, '글자를'):
            extract_text('a.txt', b'short')

    def test_real_hwp_if_available(self):
        # Explicit optional corpus remains supported; the fallback still runs real HWP binary parsing.
        sample=Path(os.environ.get('CAREER_HWP_SAMPLE_DIR',''))
        files=sorted(sample.glob('*.hwp')) if str(sample) not in ('','.') and sample.is_dir() else []
        raw=files[0].read_bytes() if files else hwp_fixture(self.TEXT*25)
        name=files[0].name if files else 'synthetic-hwp5.hwp'
        text=extract_text(name,raw)
        self.assertGreater(sum('가'<=c<='힣' for c in text),500)
        if not files:self.assertEqual(text,self.TEXT*25)


class Bridge:
    def __init__(self, connected=True):
        self.connected = connected
        self.parsed = []
    def status(self):
        return {'connected': self.connected, 'models': [], 'error': None if self.connected else 'ChatGPT 계정으로 Codex에 로그인해 주세요. API 키로 대체하지 않습니다.', 'account_type': None}
    def connect(self):
        return self.status()
    def close(self):
        pass
    def parse_job(self, text, url='', model=''):
        self.parsed.append((text, url))
        return {'title': '마케팅 인턴', 'company': '예시컴퍼니', 'location': '서울', 'deadline': '2026-10-31',
                'description': '주요업무: 캠페인 운영', 'is_job_posting': True}
    def evaluate_jobs(self, profile, jobs, model=''):
        return {'evaluations': []}


class ImportAndStartTest(unittest.TestCase):
    POSTING = '예시컴퍼니 마케팅 인턴 채용\n주요업무: 캠페인 운영, 성과 분석\n자격요건: 신입 가능\n마감 2026.10.31\nhttps://www.jobkorea.co.kr/Recruit/GI_Read/123'

    def make(self, connected=True):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        bridge = Bridge(connected); app = CareerApp(temp.name, bridge); self.addCleanup(app.close)
        return app, bridge

    def wait(self, app, task_id):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            row = app.store.get('tasks', task_id)
            if row['status'] in ('done', 'error'):
                return row
            time.sleep(.01)
        self.fail('timeout')

    def test_paste_is_saved_first_then_structured_without_fetching(self):
        app,bridge=self.make()
        code,result=app.post('/api/jobs',{'raw':self.POSTING})
        self.assertEqual((code,result['code']),(410,'CODEX_ONLY'))
        self.assertEqual(bridge.parsed,[]);self.assertEqual(app.store.list('jobs'),[])
        api=Career(app.store)
        receipt=api.call('career_job_save',dict(request_id='native-posting',fields=dict(title='마케팅 인턴',company='예시컴퍼니',
            description=self.POSTING,location='서울',deadline='2026-10-31',url='https://www.jobkorea.co.kr/Recruit/GI_Read/123')))
        saved=app.store.get('jobs',receipt['job_id'])
        self.assertEqual((saved['company'],saved['deadline']),('예시컴퍼니','2026-10-31'))
        self.assertEqual(saved['description'],self.POSTING)
        self.assertEqual(bridge.parsed,[])
        self.assertEqual(api.call('career_job_save',dict(request_id='native-posting',fields=dict(title='마케팅 인턴',company='예시컴퍼니',
            description=self.POSTING,location='서울',deadline='2026-10-31',url='https://www.jobkorea.co.kr/Recruit/GI_Read/123')))['job_id'],saved['id'])
        self.assertEqual(len(app.store.list('jobs')),1)
        self.assertEqual(app.post('/api/jobs',{'raw':'https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=1'})[0],410)
        with self.assertRaises(ValueError):api.call('career_job_save',dict(request_id='no-body',fields=dict(company='회사',title='직무',description='')))

    def test_paste_without_codex_keeps_original(self):
        app,bridge=self.make(connected=False)
        self.assertEqual(app.post('/api/jobs',{'raw':self.POSTING})[0],410)
        # Local Codex tools do not depend on the removed web bridge connection.
        receipt=Career(app.store).call('career_job_save',dict(request_id='offline-original',
            fields=dict(company='예시컴퍼니',title='마케팅 인턴',description=self.POSTING)))
        saved=app.store.get('jobs',receipt['job_id'])
        self.assertEqual(saved['description'],self.POSTING)
        self.assertIn('주요업무',saved['description']);self.assertEqual(bridge.parsed,[])

    def test_readiness_steps_and_codex_state(self):
        app, _ = self.make(connected=False)
        ready = app.readiness(app.store.profile())
        self.assertEqual([s['done'] for s in ready['steps']], [False, False, False])
        self.assertEqual(ready['codex']['state'], 'login')
        app.post('/api/profile', {'resume': '이력 내용', 'role': '마케팅'})
        app.post('/api/jobs', {'title': 'A', 'company': 'B', 'description': 'C'})
        self.assertEqual([s['done'] for s in app.readiness(app.store.profile())['steps']], [True, True, True])

    def test_file_import_and_friendly_errors(self):
        app, _ = self.make()
        self.assertIn('캠페인', app.import_file('r.docx', docx([ExtractTest.TEXT]))['text'])
        self.assertEqual(friendly('Task queue is full; try again later'), '지금 처리 중인 작업이 많아요. 잠시 후 다시 시도해 주세요.')
        self.assertIn('(title)', friendly('title: expected nonempty text, at most 500 characters'))


class PickerHTTPTest(unittest.TestCase):
    def setUp(self):
        # Guard every test, including app/server startup, against opening an OS dialog.
        run_patch = patch('server.subprocess.run', side_effect=AssertionError('OS picker must be mocked'))
        self.run = run_patch.start()
        self.addCleanup(run_patch.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = CareerApp(Path(self.temp.name) / 'data')
        self.addCleanup(self.app.close)
        self.server = LocalServer(0, self.app)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.run.assert_not_called()

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(5)
        self.server.server_close()

    def request(self, method='POST', body=b'{}', headers=None, token=True, path='/api/pick-folder'):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        hdr = {'Content-Type': 'application/json'}
        if token:
            hdr['X-Career-Token'] = self.app.token
        hdr.update(headers or {})
        try:
            connection.request(method, path, body=body, headers=hdr)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def completed(self, folder):
        self.run.side_effect = None
        self.run.return_value = subprocess.CompletedProcess([], 0, folder, '')

    def assert_safe_run(self):
        argv = self.run.call_args.args[0]
        kwargs = self.run.call_args.kwargs
        self.assertIsInstance(argv, list)
        self.assertIs(kwargs['shell'], False)
        self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)
        self.assertTrue(kwargs['capture_output'])
        self.assertTrue(kwargs['text'])
        self.assertTrue(kwargs['check'])
        self.assertEqual(kwargs['encoding'], 'utf-8')
        self.assertGreater(kwargs['timeout'], 0)
        self.assertLessEqual(kwargs['timeout'], 180)
        return argv


class NativeFolderPickerTest(PickerHTTPTest):
    def test_darwin_selection_is_explicit_and_uses_static_standard_dialog(self):
        folder = "/tmp/가상 자료/$(touch ignored); `literal` '공백' /"
        self.completed(folder + '\n')
        with patch('server.platform.system', return_value='Darwin'):
            self.assertEqual(self.request('GET', body=None, path='/api/health')[0], 200)
            self.assertEqual(self.request('GET', body=None)[0], 404)
            self.run.assert_not_called()
            self.assertEqual(self.request(body=json.dumps({'folder': folder}).encode()), (200, {'folder': folder}))
        argv = self.assert_safe_run()
        self.assertEqual(argv[:2], ['/usr/bin/osascript', '-e'])
        self.assertEqual(len(argv), 3)
        self.assertTrue(argv[2].startswith('activate\n'))
        self.assertIn('POSIX path of (choose folder', argv[2])
        self.assertIn('on error number -128', argv[2])
        self.assertIn('return ""', argv[2])
        self.assertNotIn('Finder', argv[2])
        self.assertNotIn('System Events', argv[2])
        self.assertNotIn(folder, argv[2])
        self.assertEqual(self.run.call_count, 1)

    def test_cancel_is_normal_on_both_supported_platforms(self):
        for system in ('Darwin', 'Windows'):
            with self.subTest(system=system), patch('server.platform.system', return_value=system):
                self.completed('\n' if system == 'Darwin' else '')
                self.assertEqual(self.request(), (200, {'folder': ''}))
                self.assert_safe_run()
                # A cancellation must release the lock for the next click.
                self.assertEqual(self.request(), (200, {'folder': ''}))

    def test_windows_sta_dialog_preserves_unicode_without_path_interpolation(self):
        folder = "C:\\가상 자료\\$(ignored); `literal` '이력' "
        self.completed(folder)
        with patch('server.platform.system', return_value='Windows'):
            self.assertEqual(self.request(body=json.dumps({'folder': folder}).encode()), (200, {'folder': folder}))
        argv = self.assert_safe_run()
        self.assertEqual(argv[:4], ['powershell.exe', '-NoProfile', '-STA', '-Command'])
        self.assertEqual(len(argv), 5)
        self.assertIn('System.Windows.Forms.FolderBrowserDialog', argv[-1])
        self.assertIn('System.Text.UTF8Encoding($false)', argv[-1])
        self.assertIn('[Console]::Write($dialog.SelectedPath)', argv[-1])
        self.assertIn('finally', argv[-1])
        self.assertIn('$dialog.Dispose()', argv[-1])
        self.assertIn('$owner.TopMost = $true', argv[-1])
        self.assertIn('$dialog.ShowDialog($owner)', argv[-1])
        self.assertIn('$owner.Dispose()', argv[-1])
        self.assertNotIn(folder, argv[-1])

    def test_native_failure_is_helpful_and_releases_lock(self):
        failures = [FileNotFoundError('missing executable'), PermissionError('denied'),
                    subprocess.CalledProcessError(1, ['picker'], stderr='private diagnostic'),
                    subprocess.TimeoutExpired(['picker'], 180),
                    UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'invalid output')]
        with patch('server.platform.system', return_value='Darwin'):
            for failure in failures:
                with self.subTest(failure=type(failure).__name__):
                    self.run.side_effect = failure
                    code, result = self.request()
                    self.assertEqual(code, 200)
                    self.assertEqual(result['folder'], '')
                    self.assertIs(result['unsupported'], True)
                    self.assertIn('경로를 직접 입력', result['message'])
                    self.assertNotIn('private diagnostic', result['message'])
                    if isinstance(failure, subprocess.TimeoutExpired):
                        self.assertIn('시간이 초과', result['message'])
                    self.assert_safe_run()
                    self.completed('/tmp/retry/')
                    self.assertEqual(self.request(), (200, {'folder': '/tmp/retry/'}))

    def test_linux_reports_unsupported_without_launching_anything(self):
        with patch('server.platform.system', return_value='Linux'):
            for _ in range(2):
                code, result = self.request()
                self.assertEqual(code, 200)
                self.assertEqual(result['folder'], '')
                self.assertIs(result['unsupported'], True)
                self.assertIn('경로를 직접 입력', result['message'])
        self.run.assert_not_called()

    def test_injected_gui_or_synthetic_picker_stays_first(self):
        self.app.folder_picker = Mock(side_effect=['/tmp/주입된 폴더', None, 'demo://synthetic-folder'])
        with patch('server.platform.system', side_effect=AssertionError('override must skip platform fallback')):
            for folder in ('/tmp/주입된 폴더', '', 'demo://synthetic-folder'):
                self.assertEqual(self.request(), (200, {'folder': folder}))
        self.assertEqual(self.app.folder_picker.call_count, 3)
        self.run.assert_not_called()

    def assert_concurrent_rejection_and_release(self, override=False):
        entered, release = threading.Event(), threading.Event()
        results = []

        def blocked_picker(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise AssertionError('test did not release picker')
            return '/tmp/선택/' if override else subprocess.CompletedProcess([], 0, '/tmp/선택/\n', '')

        if override:
            picker = self.app.folder_picker = Mock(side_effect=blocked_picker)
        else:
            picker = self.run
            picker.side_effect = blocked_picker
        worker = threading.Thread(target=lambda: results.append(self.request()))
        worker.start()
        try:
            self.assertTrue(entered.wait(2), 'first picker did not start')
            code, result = self.request()
            self.assertEqual(code, 409)
            self.assertIn('이미 열려', result['error'])
            self.assertEqual(picker.call_count, 1)
        finally:
            release.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results, [(200, {'folder': '/tmp/선택/'})])
        self.assertEqual(self.request(), (200, {'folder': '/tmp/선택/'}))
        self.assertEqual(picker.call_count, 2)

    def test_concurrent_native_picker_returns_409_and_releases_lock(self):
        with patch('server.platform.system', return_value='Darwin'):
            self.assert_concurrent_rejection_and_release()

    def test_concurrent_gui_picker_uses_same_lock(self):
        self.assert_concurrent_rejection_and_release(override=True)
        self.run.assert_not_called()

    def test_override_exception_also_releases_lock(self):
        self.app.folder_picker = Mock(side_effect=[RuntimeError('GUI failed'), None])
        self.assertEqual(self.request()[0], 500)
        self.assertEqual(self.request(), (200, {'folder': ''}))
        self.run.assert_not_called()

    def test_picker_requires_validated_request_and_complete_json_body(self):
        cases = [({}, b'{}', False, 403),
                 ({'Host': 'evil.example'}, b'{}', True, 403),
                 ({'Origin': 'https://evil.example'}, b'{}', True, 403),
                 ({'Sec-Fetch-Site': 'cross-site'}, b'{}', True, 403),
                 ({'Transfer-Encoding': 'chunked'}, b'{}', True, 400),
                 ({'Content-Length': 'invalid'}, b'{}', True, 411),
                 ({'Content-Length': str(MAX_BODY + 1)}, b'{}', True, 413),
                 ({'Content-Type': 'text/plain'}, b'{}', True, 415),
                 ({}, b'{', True, 400), ({}, b'[]', True, 400)]
        for headers, body, token, expected in cases:
            with self.subTest(headers=headers, body=body):
                self.assertEqual(self.request(body=body, headers=headers, token=token)[0], expected)
        self.run.assert_not_called()
        self.completed('/tmp/valid/')
        with patch('server.platform.system', return_value='Darwin'):
            self.assertEqual(self.request(), (200, {'folder': '/tmp/valid/'}))


    def test_incomplete_body_is_rejected_before_opening_picker(self):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        try:
            connection.request('POST', '/api/pick-folder', body=b'{', headers={
                'Content-Type': 'application/json', 'Content-Length': '2',
                'X-Career-Token': self.app.token})
            connection.sock.shutdown(socket.SHUT_WR)
            response = connection.getresponse()
            self.assertEqual(response.status, 400)
            self.assertEqual(json.loads(response.read()), {'error': 'Incomplete request body'})
        finally:
            connection.close()
        self.run.assert_not_called()


class NativeMaterialsPickerTest(PickerHTTPTest):
    def request(self, method='POST', body=b'{"kind":"folders"}', headers=None, token=True, path='/api/pick-materials'):
        return super().request(method, body, headers, token, path)

    def test_mac_multiselect_serializes_unicode_newlines_and_literal_shell_characters(self):
        paths = ["/tmp/가상 자료/$(ignored); `literal` '인용' ", '/tmp/두 줄\n자료/문서.md']
        with patch('server.platform.system', return_value='Darwin'):
            for kind in ('folders', 'files'):
                with self.subTest(kind=kind):
                    self.completed(json.dumps(paths, ensure_ascii=False) + '\n')
                    self.assertEqual(self.request(body=json.dumps({'kind': kind, 'ignored': paths}).encode()),
                                     (200, {'kind': kind, 'paths': paths}))
                    argv = self.assert_safe_run()
                    self.assertEqual(argv[:4], ['/usr/bin/osascript', '-l', 'JavaScript', '-e'])
                    self.assertEqual(len(argv), 5)
                    script = argv[-1]
                    self.assertIn("ObjC.import('AppKit')", script)
                    self.assertIn('activateIgnoringOtherApps(true)', script)
                    self.assertIn('panel.allowsMultipleSelection = true', script)
                    self.assertIn('panel.canChooseDirectories = ' + ('true' if kind == 'folders' else 'false'), script)
                    self.assertIn('panel.canChooseFiles = ' + ('false' if kind == 'folders' else 'true'), script)
                    self.assertIn('panel.URLs', script)
                    self.assertIn('JSON.stringify(paths)', script)
                    for forbidden in ('Finder', 'System Events', '__FOLDERS__', '__FILES__', *paths):
                        self.assertNotIn(forbidden, script)

    def test_windows_uses_true_multiselect_com_dialog_for_folders_and_files(self):
        paths = ["C:\\가상 자료\\$(ignored); '인용'.md", '\\\\server\\share\\두 줄\n문서.md']
        with patch('server.platform.system', return_value='Windows'):
            for kind in ('folders', 'files'):
                with self.subTest(kind=kind):
                    self.completed(json.dumps(paths, ensure_ascii=False))
                    self.assertEqual(self.request(body=json.dumps({'kind': kind}).encode()),
                                     (200, {'kind': kind, 'paths': paths}))
                    argv = self.assert_safe_run()
                    self.assertEqual(argv[:4], ['powershell.exe', '-NoProfile', '-STA', '-Command'])
                    self.assertEqual(len(argv), 5)
                    script = argv[-1]
                    for required in ('IFileOpenDialog', 'GetResults(out items)', 'GetItemAt(i, out item)',
                                     '0x200u', '0x40u', '0x800u', 'folders ? 0x20u : 0x1000u',
                                     '0x800704C7', '0x80058000u', 'FreeCoTaskMem(name)',
                                     'ReleaseComObject(dialog)', 'UTF8Encoding($false)',
                                     'owner.TopMost = true', 'dialog.Show(owner.Handle)', 'owner.Dispose()',
                                     'ConvertTo-Json -InputObject $paths -Compress'):
                        self.assertIn(required, script)
                    self.assertIn('::Pick(' + ('$true' if kind == 'folders' else '$false') + ')', script)
                    self.assertNotIn('FolderBrowserDialog', script)
                    self.assertNotIn('__FOLDERS__', script)
                    for path in paths:
                        self.assertNotIn(path, script)

    def test_native_cancellation_is_empty_array_and_releases_lock(self):
        for system in ('Darwin', 'Windows'):
            for kind in ('folders', 'files'):
                with self.subTest(system=system, kind=kind), patch('server.platform.system', return_value=system):
                    self.completed('[]\n')
                    for _ in range(2):
                        self.assertEqual(self.request(body=json.dumps({'kind': kind}).encode()),
                                         (200, {'kind': kind, 'paths': []}))
                    self.assert_safe_run()

    def test_injection_precedes_native_and_does_not_use_legacy_gui_picker(self):
        paths = ['/tmp/가상 폴더', '/tmp/두 줄\n폴더']
        self.app.folder_picker = Mock(side_effect=AssertionError('legacy Tk picker must stay separate'))
        self.app.materials_picker = Mock(side_effect=[paths, None, []])
        with patch('server.platform.system', side_effect=AssertionError('injection must skip native fallback')):
            self.assertEqual(self.request(), (200, {'kind': 'folders', 'paths': paths}))
            self.assertEqual(self.request(body=b'{"kind":"files"}'), (200, {'kind': 'files', 'paths': []}))
            self.assertEqual(self.request(), (200, {'kind': 'folders', 'paths': []}))
        self.assertEqual([c.args for c in self.app.materials_picker.call_args_list], [('folders',), ('files',), ('folders',)])
        self.app.folder_picker.assert_not_called()
        self.run.assert_not_called()

    def test_native_fallback_ignores_existing_tk_single_picker(self):
        self.app.folder_picker = Mock(side_effect=AssertionError('must not collapse to a single folder'))
        paths = ['/tmp/first', '/tmp/second']
        self.completed(json.dumps(paths))
        with patch('server.platform.system', return_value='Darwin'):
            self.assertEqual(self.request(), (200, {'kind': 'folders', 'paths': paths}))
        self.app.folder_picker.assert_not_called()

    def test_invalid_kind_and_get_never_open_any_picker(self):
        self.app.materials_picker = Mock(side_effect=AssertionError('invalid request must not pick'))
        for payload in ({}, {'kind': None}, {'kind': 'folder'}, {'kind': 'FILES'}, {'kind': []}, {'kind': {}}):
            with self.subTest(payload=payload):
                self.assertEqual(self.request(body=json.dumps(payload).encode())[0], 400)
        self.assertEqual(self.request('GET', body=None)[0], 404)
        self.app.materials_picker.assert_not_called()
        self.run.assert_not_called()

    def test_auth_origin_and_complete_json_are_required_before_picker(self):
        self.app.materials_picker = Mock(return_value=[])
        valid = b'{"kind":"folders"}'
        cases = [({}, valid, False, 403), ({'Host': 'evil.example'}, valid, True, 403),
                 ({'Origin': 'https://evil.example'}, valid, True, 403),
                 ({'Sec-Fetch-Site': 'cross-site'}, valid, True, 403),
                 ({'Transfer-Encoding': 'chunked'}, valid, True, 400),
                 ({'Content-Length': 'invalid'}, valid, True, 411),
                 ({'Content-Length': str(MAX_BODY + 1)}, valid, True, 413),
                 ({'Content-Type': 'text/plain'}, valid, True, 415),
                 ({}, b'{', True, 400), ({}, b'[]', True, 400)]
        for headers, body, token, expected in cases:
            with self.subTest(headers=headers, body=body):
                self.assertEqual(self.request(body=body, headers=headers, token=token)[0], expected)
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        try:
            connection.request('POST', '/api/pick-materials', body=b'{', headers={
                'Content-Type': 'application/json', 'Content-Length': '2', 'X-Career-Token': self.app.token})
            connection.sock.shutdown(socket.SHUT_WR)
            response = connection.getresponse()
            self.assertEqual(response.status, 400)
            self.assertEqual(json.loads(response.read()), {'error': 'Incomplete request body'})
        finally:
            connection.close()
        self.app.materials_picker.assert_not_called()
        self.run.assert_not_called()
        self.assertEqual(self.request(), (200, {'kind': 'folders', 'paths': []}))

    def test_limit_rejects_whole_selection_without_truncation(self):
        paths = ['/tmp/자료-' + str(i) for i in range(41)]
        with patch('server.platform.system', return_value='Darwin'):
            for injected in (False, True):
                with self.subTest(injected=injected):
                    if injected:
                        self.app.materials_picker = Mock(return_value=paths)
                    else:
                        self.completed(json.dumps(paths))
                    status, result = self.request()
                    self.assertEqual(status, 200)
                    self.assertEqual(result['paths'], [])
                    self.assertIs(result['unsupported'], True)
                    self.assertIn('40개', result['message'])
                    if injected:
                        self.app.materials_picker.return_value = paths[:40]
                    else:
                        self.completed(json.dumps(paths[:40]))
                    self.assertEqual(self.request(), (200, {'kind': 'folders', 'paths': paths[:40]}))

    def test_bad_native_output_and_launch_failures_are_helpful_and_allow_retry(self):
        failures = [FileNotFoundError('missing'), PermissionError('denied'),
                    subprocess.CalledProcessError(1, ['picker'], stderr='private diagnostic'),
                    subprocess.TimeoutExpired(['picker'], 180),
                    UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'invalid')]
        with patch('server.platform.system', return_value='Darwin'):
            for failure in failures:
                with self.subTest(failure=type(failure).__name__):
                    self.run.side_effect = failure
                    status, result = self.request()
                    self.assertEqual(status, 200)
                    self.assertEqual(result['paths'], [])
                    self.assertIs(result['unsupported'], True)
                    self.assertTrue(result['message'])
                    self.assertNotIn('private diagnostic', result['message'])
                    if isinstance(failure, subprocess.TimeoutExpired):
                        self.assertIn('시간이 초과', result['message'])
                    self.completed('[]')
                    self.assertEqual(self.request(), (200, {'kind': 'folders', 'paths': []}))
            for raw in ('', '{', 'null', '{}', '"/tmp/file"', '[null]', '[""]', '["relative"]', '["/tmp/bad\\u0000"]'):
                with self.subTest(raw=raw):
                    self.completed(raw)
                    status, result = self.request()
                    self.assertEqual(status, 200)
                    self.assertEqual(result['paths'], [])
                    self.assertIs(result['unsupported'], True)

    def test_unsupported_platform_does_not_launch_subprocess(self):
        with patch('server.platform.system', return_value='Linux'):
            status, result = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(result['kind'], 'folders')
        self.assertEqual(result['paths'], [])
        self.assertIs(result['unsupported'], True)
        self.assertIn('직접 입력', result['message'])
        self.run.assert_not_called()

    def test_both_routes_share_one_lock_for_injected_pickers(self):
        for first, other in (('/api/pick-materials', '/api/pick-folder'), ('/api/pick-folder', '/api/pick-materials')):
            with self.subTest(first=first):
                entered, release = threading.Event(), threading.Event()
                results = []
                def blocked(*_):
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError('picker was not released')
                    return ['/tmp/가상'] if first.endswith('materials') else '/tmp/가상'
                picker = Mock(side_effect=blocked)
                self.app.materials_picker = picker if first.endswith('materials') else Mock(return_value=[])
                self.app.folder_picker = picker if first.endswith('folder') else Mock(return_value='')
                worker = threading.Thread(target=lambda: results.append(self.request(path=first)))
                worker.start()
                try:
                    self.assertTrue(entered.wait(3))
                    self.assertEqual(self.request(path=other)[0], 409)
                    self.assertEqual(self.request(path=first)[0], 409)
                    self.assertEqual(picker.call_count, 1)
                finally:
                    release.set()
                    worker.join(5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(results[0][0], 200)
                self.assertEqual(self.request(path=other)[0], 200)
        self.run.assert_not_called()

    def test_native_picker_also_holds_shared_lock(self):
        entered, release = threading.Event(), threading.Event()
        results = []
        def blocked(*_, **__):
            entered.set()
            if not release.wait(5):
                raise AssertionError('picker was not released')
            return subprocess.CompletedProcess([], 0, '[]', '')
        self.run.side_effect = blocked
        with patch('server.platform.system', return_value='Darwin'):
            worker = threading.Thread(target=lambda: results.append(self.request()))
            worker.start()
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.request()[0], 409)
                self.assertEqual(self.request(path='/api/pick-folder')[0], 409)
                self.assertEqual(self.run.call_count, 1)
            finally:
                release.set()
                worker.join(5)
        self.assertEqual(results, [(200, {'kind': 'folders', 'paths': []})])
        self.app.materials_picker = Mock(return_value=[])
        self.assertEqual(self.request()[0], 200)

    def test_override_exception_releases_lock(self):
        self.app.materials_picker = Mock(side_effect=[RuntimeError('synthetic failure'), []])
        self.assertEqual(self.request()[0], 500)
        self.assertEqual(self.request(), (200, {'kind': 'folders', 'paths': []}))
        self.run.assert_not_called()

    def test_aggregate_scan_delegates_and_legacy_folder_remains_compatible(self):
        folders, files = ['/tmp/가상 폴더'], ['/tmp/가상\n문서.md']
        expected = {'scan_id': 'synthetic', 'files': [{'path': 'opaque', 'name': '문서.md', 'folder': '가상'}], 'roots': []}
        with patch('server.Materials') as materials:
            materials.return_value.scan_import_sources.return_value = expected
            self.assertEqual(self.request(path='/api/import/scan', body=json.dumps({'folders': folders, 'files': files}).encode()),
                             (200, expected))
            materials.return_value.scan_import_sources.assert_called_once_with(folders, files)
            self.assertEqual(materials.call_args.args, (self.app.store,))
            materials.return_value.scan_import_sources.reset_mock()
            self.assertEqual(self.request(path='/api/import/scan', body=json.dumps({'files': files}).encode()), (200, expected))
            materials.return_value.scan_import_sources.assert_called_once_with([], files)
        with patch.object(self.app, 'scan_import_folder', return_value=expected) as single:
            self.assertEqual(self.request(path='/api/import/scan', body=b'{"folder":"/tmp/legacy"}'), (200, expected))
            single.assert_called_once_with('/tmp/legacy')
        with patch('server.Materials') as materials:
            for payload in ({'folders': []}, {'files': None}, {'files': 'not-array'}, {'folders': [{}]},
                            {'files': ['/tmp/a'] * 41}, {'folder': '/tmp/legacy', 'files': []}):
                with self.subTest(payload=payload):
                    self.assertEqual(self.request(path='/api/import/scan', body=json.dumps(payload).encode())[0], 400)
            materials.assert_not_called()

    def test_http_picker_aggregate_scan_and_document_import_round_trip(self):
        # This test checks the picker/import boundary, not the independent AI
        # worker. Keep queued work observable without probing a real Codex CLI.
        launch_patch = patch.object(self.app, 'launch_pipeline', return_value=None)
        launch = launch_patch.start()
        self.addCleanup(launch_patch.stop)
        root = (Path(self.temp.name) / 'synthetic-sources').resolve()
        # Windows filenames cannot contain a line feed; keep Unicode and spaces on both OSes.
        separate_name = '두 줄 이력.md' if os.name == 'nt' else '두 줄\n이력.md'
        paths = [root / '폴더 A' / '경험.md', root / '폴더 B' / '경험.md', root / '개별 자료' / separate_name]
        for index, path in enumerate(paths):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f'가상 자료 {index}: 선택한 원문에서 프로젝트의 본인 역할과 협업 경험을 기록합니다.', encoding='utf-8')
        (paths[-1].parent / '선택하지 않은 파일.md').write_text('이 형제 파일은 가져오지 않습니다.', encoding='utf-8')
        selections = {'folders': [str(p.parent) for p in paths[:2]], 'files': [str(paths[-1])]}
        self.app.materials_picker = Mock(side_effect=lambda kind: selections[kind])
        selected = {}
        for kind in ('folders', 'files'):
            status, picked = self.request(body=json.dumps({'kind': kind}).encode())
            self.assertEqual(status, 200)
            selected[kind] = picked['paths']
        status, scan = self.request(path='/api/import/scan', body=json.dumps(selected).encode())
        self.assertEqual(status, 200)
        self.assertEqual(scan['ready'], 3)
        self.assertEqual(len(scan['files']), 3)
        keys = [row['path'] for row in scan['files']]
        self.assertEqual(len(set(keys)), 3)
        self.assertEqual({(row['folder'], row['name']) for row in scan['files']},
                         {(str(path.parent), path.name) for path in paths})
        self.assertTrue(all(key not in {str(path) for path in paths} for key in keys))
        status, saved = self.request(path='/api/import/documents', body=json.dumps({
            'scan_id': scan['scan_id'], 'paths': keys, 'scope': 'shared'}).encode())
        self.assertEqual(status, 201)
        self.assertEqual(saved['saved'], 3)
        self.assertEqual({(row['source']['folder'], row['source']['path'])
                          for row in self.app.store.list('career_documents')},
                         {(str(path.parent), path.name) for path in paths})
        launch.assert_called_once()
        self.run.assert_not_called()


if __name__ == '__main__':
    unittest.main()


class FirstUseHTTPFlowTests(unittest.TestCase):
    """Real local HTTP, files and SQLite; only Codex output is synthetic."""
    BODY = '4인 팀으로 도서관 예약 서비스를 만들며 저는 이용 안내 문서 작성과 중복 예약 테스트를 담당했습니다.'

    def setUp(self):
        from launcher import resolve_launcher_data, save_launcher_config
        self.temp = tempfile.TemporaryDirectory(prefix='career-first-use-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()/'한글 경로 % ! & 공백'
        self.root.mkdir()
        config = self.root/'codex-config'; config.mkdir()
        (config/'config.toml').write_text('# 사용자 설정과 한글 주석\nmodel = "gpt-6.1-sol"\n',encoding='utf-8')
        environment = patch.dict(os.environ,{'CODEX_HOME':str(config),'CAREER_CODEX_BINARY':''})
        environment.start(); self.addCleanup(environment.stop)
        self.connected = True; self.model_calls = []
        test = self
        class SyntheticBridge:
            def __init__(self, *args): pass
            def connect(self, **kwargs):
                return {'connected':test.connected,'error':None if test.connected else 'Codex 로그인을 확인하고 자동 정리 다시 시도를 눌러 주세요.'}
            def experience_suggestions(self, chunk, model, **kwargs):
                test.model_calls.append(('experience',model))
                return {'candidates':[{'content':chunk['text'].strip(),'quote':chunk['text'],'uncertainty':''}]}
            def experience_grouping(self, chunk, model='', **kwargs):
                test.model_calls.append(('organize',model))
                return {'groups':[dict(experience_id='',title='도서관 예약 서비스',
                    claim_ids=[c['id'] for c in chunk['claims']],labels=[],
                    facets={k:'' for k in ('project','organization','period_start','period_end','role')},uncertainty='')]}
            def keyword_suggestions(self, sources, model, **kwargs):
                test.model_calls.append(('keywords',model))
                source=sources[0]
                return {'candidates':[{'term':'문서 작성','category':'skill','reason':'원문에 이용 안내 문서 작성 경험이 있습니다.',
                    'evidence':[{'source_id':source['source_id'],'quote':source['text'][:100]}]}]}
            def close(self): pass
        bridge = patch('codex_bridge.CodexBridge',SyntheticBridge)
        bridge.start(); self.addCleanup(bridge.stop)
        self.launcher = self.root/'launcher'
        self.data = resolve_launcher_data(self.launcher)
        self.app = CareerApp(self.data,Bridge(False))
        save_launcher_config(self.launcher,data_dir=str(self.data),custom={'keep':True})
        self.server = None
        self.addCleanup(self.stop)
        self.start()

    def start(self):
        self.server = LocalServer(0,self.app)
        self.worker = threading.Thread(target=self.server.serve_forever,daemon=True);self.worker.start()
        self.port = self.server.server_address[1]

    def stop(self):
        if self.server is not None:
            self.server.shutdown();self.server.server_close();self.worker.join();self.server=None
            self.app.close()

    def request(self,path,payload=None,expected_status=None):
        connection=http.client.HTTPConnection('127.0.0.1',self.port,timeout=10)
        try:
            headers={'Origin':f'http://127.0.0.1:{self.port}','X-Career-Token':self.app.token,'Content-Type':'application/json'}
            connection.request('GET' if payload is None else 'POST',path,
                None if payload is None else json.dumps(payload,ensure_ascii=False).encode('utf-8'),headers)
            response=connection.getresponse();result=json.loads(response.read())
            if expected_status is None:self.assertLess(response.status,400,result)
            else:self.assertEqual(response.status,expected_status,result)
            return result
        finally:connection.close()

    def wait_for_preparation(self):
        until=time.monotonic()+10
        while time.monotonic()<until:
            status=self.request('/api/career-experiences',{'action':'status'})
            if status.get('pipeline',{}).get('status') in ('waiting','ready','error'):
                return status
            time.sleep(.02)
        self.fail('Synthetic preparation did not finish')

    def test_fresh_install_mixed_files_evidence_and_restart(self):
        from launcher import open_start_page, resolve_launcher_data, load_launcher_config
        first=self.root/'이전 자료';first.mkdir()
        second=self.root/'프로젝트 자료';second.mkdir()
        bodies={first/'이력.md':(self.BODY+' 첫 번째 기록입니다.').encode('utf-8'),
                first/'과거 자소서.txt':(self.BODY+' 두 번째 기록입니다.').encode('cp949'),
                second/'포트폴리오.docx':docx([self.BODY+' 세 번째 기록입니다.']),
                second/'경험.hwpx':hwpx([self.BODY+' 네 번째 기록입니다.']),
                second/'읽을 수 없는.pdf':b'not a pdf'}
        for path,body in bodies.items():path.write_bytes(body)
        with patch('launcher.webbrowser.open',return_value=True) as opened:
            open_start_page(self.launcher,f'http://127.0.0.1:{self.port}')
            self.assertTrue(opened.call_args.args[0].endswith('/?onboarding=first#tutorial'))
        state=self.request('/api/state');self.assertEqual(state['materials']['counts']['shared'],0)
        scan=self.request('/api/import/scan',{'folders':[str(first),str(second)],'files':[]})
        selected=[r['path'] for r in scan['files'] if r['status']=='ready']
        failed=self.request('/api/import/documents',{'scan_id':scan['scan_id'],'paths':selected,'scope':'shared'},expected_status=400)
        self.assertIn('읽을 수 없는.pdf',failed['error'])
        self.assertEqual(self.request('/api/state')['materials']['counts']['shared'],0)
        readable=[r['path'] for r in scan['files'] if r['path'] in selected and r['name']!='읽을 수 없는.pdf']
        result=self.request('/api/import/documents',{'scan_id':scan['scan_id'],'paths':readable,'scope':'shared'})
        self.assertEqual(result['saved'],4)
        status=self.wait_for_preparation()
        self.assertEqual((status['completed'],status['errors']),(4,0))
        self.assertEqual((status['pipeline']['status'],status['pipeline']['phase']),('waiting','preferences'))
        state=self.request('/api/state');memories=state['memories'];self.assertEqual(len(memories),4)
        for memory in memories:
            original=self.request('/api/materials/read',{'document_id':memory['source_document_id'],'chunk_index':0,'include_personal':False})
            self.assertIn(memory['source_quote'],original['text'])
        self.assertEqual(state['keyword_preferences']['items'][0]['term'],'문서 작성')
        self.assertTrue(all(path.read_bytes()==body for path,body in bodies.items()))
        calls=list(self.model_calls);self.stop()
        self.assertEqual(resolve_launcher_data(self.launcher),self.data)
        self.app=CareerApp(self.data,Bridge(False));self.start()
        with patch('launcher.webbrowser.open',return_value=True) as opened:
            open_start_page(self.launcher,f'http://127.0.0.1:{self.port}')
            self.assertTrue(opened.call_args.args[0].endswith('/#home'))
        self.assertEqual(load_launcher_config(self.launcher)['custom'],{'keep':True})
        self.assertEqual(self.model_calls,calls)
        self.assertEqual(len(self.request('/api/state')['memories']),4)

    def test_no_login_keeps_original_then_explicit_retry_finishes(self):
        self.connected=False
        result=self.request('/api/materials/text',{'text':self.BODY,'scope':'shared','request_id':'first-use-note'})
        self.assertEqual(result['saved'],1)
        failed=self.wait_for_preparation()
        self.assertEqual(failed['pipeline']['status'],'error')
        self.assertIn('로그인',failed['pipeline']['error'])
        self.assertEqual(self.model_calls,[])
        stored=self.request('/api/state')['materials']['documents'];self.assertEqual(len(stored),1)
        original=self.request('/api/materials/read',{'document_id':stored[0]['id'],'chunk_index':0,'include_personal':False})
        self.assertEqual(original['text'],self.BODY)
        self.connected=True
        self.request('/api/career-experiences',{'action':'analyze'})
        completed=self.wait_for_preparation()
        self.assertEqual((completed['completed'],completed['errors']),(1,0))
        self.assertEqual(completed['pipeline']['status'],'waiting')
        self.assertEqual(len(self.request('/api/state')['memories']),1)
        # Re-sending a save receipt must not repeat AI or add a second original.
        repeated=self.request('/api/materials/text',{'text':self.BODY,'scope':'shared','request_id':'first-use-note'})
        self.assertEqual(repeated['saved'],1)
        self.assertEqual(len(self.request('/api/state')['materials']['documents']),1)
        self.assertEqual([kind for kind,_ in self.model_calls],['experience','organize','keywords'])

    @unittest.skipUnless(os.environ.get('CAREER_FRONTEND_BROWSER')=='1','opt-in real HTTP browser flow')
    def test_browser_first_run_import_failure_retry_and_source(self):
        self.connected=False
        folder=self.root/'처음 고른 자료';folder.mkdir()
        (folder/'프로젝트 경험.md').write_text(self.BODY,encoding='utf-8')
        (folder/'스캔.pdf').write_bytes(b'not a text pdf')
        self.app.materials_picker=lambda kind:[str(folder)]
        stopping=threading.Event();self.addCleanup(stopping.set)
        def allow_login_after_failure():
            from career_pipeline import CareerPipeline
            while not stopping.wait(.02):
                if (CareerPipeline(self.app.store).status() or {}).get('status')=='error':
                    self.connected=True;return
        monitor=threading.Thread(target=allow_login_after_failure,daemon=True);monitor.start()
        script=r'''
const {chromium}=require('playwright'),assert=require('node:assert/strict');
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});
try{const width=Number(process.env.CAREER_FIRST_USE_WIDTH||1440),mobile=width<=760;
const context=await browser.newContext({viewport:{width,height:mobile?844:1000},isMobile:mobile,hasTouch:mobile});
const page=await context.newPage();page.setDefaultTimeout(10000);
const errors=[],retries=[];page.on('pageerror',e=>errors.push(e.message));
page.on('request',request=>{
  if(new URL(request.url()).pathname==='/api/career-experiences'&&request.method()==='POST'&&request.postDataJSON()?.action==='analyze')retries.push('analyze');
});
const base=process.env.CAREER_FIRST_USE_BASE;
const activate=locator=>mobile?locator.tap():locator.click();
const checked=async(locator,value)=>{if(await locator.isChecked()!==value)await activate(locator);assert.equal(await locator.isChecked(),value);};
const fits=async stage=>{const size=await page.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth}));assert(size.scroll<=size.width+1,`${stage}: page width ${size.scroll} exceeds viewport ${size.width}`);};
await page.goto(base+'/?onboarding=first#tutorial');
await page.getByRole('heading',{name:'취업 자료, 한곳에 모아둘까요?',exact:true}).waitFor();
await fits('welcome');assert(!page.url().includes('onboarding='));
await activate(page.getByRole('button',{name:'내 자료로 시작하기',exact:true}));
await activate(page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}));
await checked(page.locator('input[name=tutorial-files-scope][value=shared]'),true);
await fits('file selection');
const failedSave=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/import/documents'&&r.request().method()==='POST');
await activate(page.getByRole('button',{name:/^선택한 \d+개 저장하기$/}));
assert.equal((await failedSave).status(),400);
await page.locator('.onboarding-error').filter({hasText:'스캔.pdf'}).waitFor();
assert.equal(await page.locator('.onboarding-files input:checked').count(),2);
assert.equal((await page.evaluate(async()=>(await (await fetch('/api/state')).json()).materials.counts.shared)),0);
await checked(page.locator('.onboarding-files label').filter({hasText:'스캔.pdf'}).locator('input'),false);
await activate(page.getByRole('button',{name:/^선택한 \d+개 저장하기$/}));
await page.getByRole('button',{name:'정리 오류 확인·다시 시도',exact:true}).waitFor();
assert((await page.locator('.onboarding-saved').innerText()).includes('새로 저장 1개'));
assert((await page.locator('.onboarding-pipeline-status').innerText()).includes('로그인'));
const beforeRetry=await page.evaluate(async()=>await (await fetch('/api/state')).json());
const saved=beforeRetry.materials.documents;
assert.equal(saved.length,1);assert.equal(beforeRetry.memories.length,0);
assert.equal(retries.length,0,'login recovery must wait for an explicit retry');
await fits('saved and login error');
await activate(page.getByRole('button',{name:'정리 오류 확인·다시 시도',exact:true}));
await page.waitForURL('**/#profile?tab=keywords');
const recovery=page.locator('.experience-catalog-preparation[data-state=error]');
await recovery.waitFor();assert((await recovery.innerText()).includes('로그인'));
assert.equal(retries.length,0,'viewing an error must not restart analysis');
await activate(recovery.getByRole('button',{name:'이어서 정리',exact:true}));
await page.locator('.experience-catalog-name').filter({hasText:'도서관 예약 서비스'}).waitFor();
assert.equal(retries.length,1);
await fits('experience list');
await activate(page.locator('.experience-catalog-name').filter({hasText:'도서관 예약 서비스'}));
const evidence=page.locator('.experience-catalog-detail .experience-source-reference');
await evidence.filter({hasText:'프로젝트 경험.md'}).waitFor();
assert((await evidence.innerText()).includes(process.env.CAREER_FIRST_USE_BODY));
await fits('experience detail');
await activate(evidence.getByRole('button',{name:'프로젝트 경험.md 원문 보기',exact:true}));
await page.waitForFunction(id=>new URLSearchParams(location.hash.split('?')[1]).get('source')===id,saved[0].id);
await page.locator('#material-preview .material-document').waitFor();
await activate(page.locator('#material-preview .material-original > summary'));
assert.equal(await page.locator('#material-preview .material-source').textContent(),process.env.CAREER_FIRST_USE_BODY);
await fits('source reader');
assert.deepEqual(errors,[]);console.log('Real HTTP browser: first tutorial, mixed-file retry, login failure, explicit retry, experience and original evidence passed');
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exit(1)});
'''
        try:
            result=subprocess.run(['node','-e',script],cwd=Path(__file__).resolve().parents[1],
                env=dict(os.environ,CAREER_FIRST_USE_BASE=f'http://127.0.0.1:{self.port}',CAREER_FIRST_USE_BODY=self.BODY),
                text=True,encoding='utf-8',capture_output=True,timeout=90)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            status=self.wait_for_preparation()
            self.assertEqual((status['completed'],status['errors']),(1,0))
            self.assertEqual((status['pipeline']['status'],status['pipeline']['phase']),('waiting','preferences'))
            self.assertEqual([kind for kind,_ in self.model_calls],['experience','organize','keywords'])
            documents=self.app.store.list('career_documents');memories=self.app.store.active_memories()
            self.assertEqual((len(documents),len(memories)),(1,1))
            document,memory=documents[0],memories[0]
            self.assertEqual((document['source']['folder'],document['source']['path']),
                             (str(folder),'프로젝트 경험.md'))
            self.assertEqual((memory['source_document_id'],memory['source_quote']),(document['id'],self.BODY))
            self.assertTrue(any(ref['document_id']==document['id'] and ref['quote']==self.BODY
                                for ref in memory['evidence']))
            original=self.request('/api/materials/read',{'document_id':document['id'],'chunk_index':0,'include_personal':False})
            self.assertEqual(original['text'],self.BODY)
            self.assertEqual((folder/'프로젝트 경험.md').read_bytes(),self.BODY.encode('utf-8'))
            self.assertEqual((folder/'스캔.pdf').read_bytes(),b'not a text pdf')
        finally:
            stopping.set();monitor.join(timeout=2)


class WindowsPickerCompilationTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell COM compiler')
    def test_actual_material_picker_compiles_without_opening_dialog(self):
        from server import _WINDOWS_MATERIALS_SCRIPT
        # Compile the exact production class; do not invoke Pick or display UI in CI.
        script=_WINDOWS_MATERIALS_SCRIPT.split("$paths = @([CareerRoomMaterialsPicker]",1)[0]
        result=subprocess.run(['powershell.exe','-NoProfile','-STA','-Command',script],
            capture_output=True,text=True,encoding='utf-8',timeout=40)
        self.assertEqual(result.returncode,0,result.stderr)
