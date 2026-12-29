"""Detached updater entry point, copied outside the code directory being replaced."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

if not getattr(sys, 'frozen', False):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from updates import UpdateManager, load_json
from update_guard import UpdateBusy, registry


def alive(pid):
    if pid <= 0: return False
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
        kernel.GetExitCodeProcess.restype=wintypes.BOOL
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        kernel.CloseHandle.restype=wintypes.BOOL
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle: return False
        try:
            code = wintypes.DWORD()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
        finally: kernel.CloseHandle(handle)
    try: os.kill(pid, 0); return True
    except ProcessLookupError: return False
    except PermissionError: return True


def main(argv=None):
    # Recovery emits UTF-8 JSON even when Windows pipes default to an ANSI code page.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--transaction', required=True)
    parser.add_argument('--wait-pid', type=int, default=0)
    parser.add_argument('--recover',action='store_true')
    args = parser.parse_args(argv)
    import re
    if not re.fullmatch('[a-f0-9]{32}', args.transaction): raise ValueError('Invalid transaction')
    journal = load_json((registry(args.data_dir) / 'transactions' / args.transaction / 'journal.json').read_bytes())
    manager = UpdateManager(args.data_dir, journal.get('project'), install_root=journal['target'], kind=journal['kind'])
    if args.recover:
        result=manager.recover()
        print(json.dumps(result,ensure_ascii=False))
        return 0 if result['status'] in ('complete','partial','rolled_back','error','verified') else 1
    # Avoid holding a target executable open while replacing it (especially on Windows).
    end = time.monotonic() + 60
    while alive(args.wait_pid):
        if time.monotonic() >= end:
            with manager.locked():
                manager.save(journal, status='verified', message='앱 또는 도구가 아직 실행 중이라 적용을 보류했어요. 종료 후 다시 적용해 주세요.')
            return 2
        time.sleep(.2)
    try:
        result = manager.apply_pending(args.transaction) if journal['status'] in ('verified','waiting_for_idle') else manager.recover()
    except UpdateBusy:
        return 2
    print(json.dumps(result, ensure_ascii=False))
    if result['status'] in ('complete', 'partial') and journal.get('restart') and journal['kind'] == 'app':
        import subprocess
        target = Path(journal['target'])
        executable = target / ('Contents/MacOS/CareerRoom' if sys.platform == 'darwin' else 'CareerRoom.exe')
        subprocess.Popen([str(executable), '--data-dir', str(args.data_dir.parent)], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=os.name != 'nt')
    return 0 if result['status'] in ('complete', 'partial') else 1


if __name__ == '__main__':
    raise SystemExit(main())
