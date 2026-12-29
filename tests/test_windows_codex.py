import os, sys, pathlib, tempfile, unittest
from unittest import mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codex_bridge
from server import ending_promises


class WindowsCodexDiscovery(unittest.TestCase):
    def test_version_probe_does_not_decode_utf8_diagnostics_as_cp949(self):
        with tempfile.TemporaryDirectory() as d:
            executable=pathlib.Path(d)/'codex.exe';executable.write_bytes(b'MZ')
            def run(*args,**kwargs):
                diagnostic='사용자 설정 확인'.encode('utf-8')
                diagnostic.decode(kwargs.get('encoding','cp949'),errors=kwargs.get('errors','strict'))
                return codex_bridge.subprocess.CompletedProcess(args[0],0,'codex-cli 1.2.3',diagnostic)
            with mock.patch.object(codex_bridge.subprocess,'run',side_effect=run):
                self.assertEqual(codex_bridge.codex_version(str(executable)),(1,2,3))

    def test_missing_codex_points_to_existing_install_and_retry_controls(self):
        bridge=codex_bridge.CodexBridge('/synthetic')
        with mock.patch.object(codex_bridge,'find_codex',return_value=[]), \
             mock.patch.dict(os.environ,{'CAREER_CODEX_BINARY':''}):
            state=bridge.connect(allow_web_search=False)
        self.assertFalse(state['connected'])
        self.assertIn('Codex 데스크톱 앱을 설치',state['error'])
        self.assertIn('자동 정리 다시 시도',state['error'])
        self.assertIn('실행 파일 선택',state['error'])
        self.assertIn('원문',state['error'])
        self.assertNotIn('연결 다시 확인',state['error'])

    def test_only_real_windows_programs_are_candidates(self):
        with tempfile.TemporaryDirectory() as d:
            local = pathlib.Path(d) / 'Local'; appdata = pathlib.Path(d) / 'Roaming'
            relocated = local / 'OpenAI' / 'Codex' / 'bin' / 'abc123' / 'codex.exe'
            relocated.parent.mkdir(parents=True); relocated.write_bytes(b'MZ')
            (appdata / 'npm').mkdir(parents=True)
            (appdata / 'npm' / 'codex').write_text('#!/bin/sh')  # npm's extensionless shim: WinError 193 if started
            (appdata / 'npm' / 'codex.cmd').write_text('@echo off')
            env = {'LOCALAPPDATA': str(local), 'APPDATA': str(appdata), 'ProgramFiles': str(pathlib.Path(d) / 'PF')}
            with mock.patch.object(codex_bridge.shutil, 'which', return_value=None):
                found = codex_bridge.windows_candidates(env)
            self.assertEqual(found[0], str(relocated))
            self.assertIn(str(appdata / 'npm' / 'codex.cmd'), found)
            self.assertFalse(any(c.lower().endswith(os.sep + 'codex') for c in found))

    def test_broken_first_candidate_falls_through(self):
        bridge = codex_bridge.CodexBridge(tempfile.mkdtemp())
        started = []
        def popen(args, **kw):
            started.append(args[0])
            if args[0] == 'bad':
                raise OSError(193, '%1 is not a valid Win32 application')
            raise RuntimeError('stop here')  # second candidate is reached: fall-through works
        with mock.patch.object(codex_bridge, 'find_codex', return_value=['bad', 'good']), \
             mock.patch.object(codex_bridge.subprocess, 'Popen', side_effect=popen):
            state = bridge.connect()
        self.assertEqual(started, ['bad', 'good'])
        self.assertFalse(state['connected'])
        self.assertIn('bad', state['error']); self.assertIn('good', state['error'])


class EndingRule(unittest.TestCase):
    def test_promise_endings(self):
        self.assertTrue(ending_promises('도달률을 정리했습니다. 입사 후 첫 3개월에는 채널 지표를 같은 기준으로 기록하겠습니다.'))
        self.assertFalse(ending_promises('입사 후 계획도 있었지만, 그 결과 지원자가 30% 늘었습니다.'))
        self.assertFalse(ending_promises('그 경험으로 숫자로 먼저 확인하는 습관이 생겼습니다.'))


if __name__ == '__main__':
    unittest.main()
