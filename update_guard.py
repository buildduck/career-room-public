"""Cross-process runtime leases. An updater never kills an active Codex tool.

Every Store holds a locked lease until close. Stale files are reclaimed by testing
the OS lock, rather than guessing from PIDs/heartbeats. Capture spools stay outside
the maintenance gate and can be drained after the update.
"""
from contextlib import contextmanager,ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
import tempfile
import threading
import uuid

_SELF_TEST_ROOTS=set()
_SELF_TEST_LOCK=threading.RLock()


@contextmanager
def isolated_self_test(directory):
    """Only DBs under this newly-created synthetic directory skip install leases."""
    root=Path(directory).resolve()
    with _SELF_TEST_LOCK:_SELF_TEST_ROOTS.add(root)
    try:yield
    finally:
        with _SELF_TEST_LOCK:_SELF_TEST_ROOTS.discard(root)


class UpdateBusy(ValueError):
    pass


@contextmanager
def file_lock(path, timeout=0):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    stream = path.open('a+b')
    try:
        if stream.seek(0, 2) == 0:
            stream.write(b'0'); stream.flush()
        stream.seek(0)
        end=time.monotonic()+timeout
        while True:
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic()>=end:
                    raise UpdateBusy('다른 업데이트 또는 자료 작업이 진행 중이에요. 잠시 후 다시 시도해 주세요.') from exc
                time.sleep(.01)
        yield stream
    finally:
        # Closing the descriptor releases the OS lock on both supported platforms.
        stream.close()


def registry(data_dir):
    return Path(data_dir) / '.updates'


def install_registry(install_root):
    key=hashlib.sha256(str(Path(install_root).resolve()).encode()).hexdigest()
    return Path(tempfile.gettempdir()).resolve()/'careerroom-runtime-locks'/key


class RuntimeLease:
    def __init__(self, data_dir, install_root=None):
        self.root = registry(data_dir)
        self.identifier=uuid.uuid4().hex+'.lock'
        self.path = self.root / 'leases' / self.identifier
        self.contexts=[]
        with _SELF_TEST_LOCK:
            synthetic=any(Path(data_dir).resolve().is_relative_to(root) for root in _SELF_TEST_ROOTS)
        if synthetic:install_root=None
        roots=[self.root]+([install_registry(install_root)] if install_root else [])
        with ExitStack() as stack:
            for root in sorted(roots):stack.enter_context(file_lock(root/'registry.lock',timeout=5))
            if any((root/'maintenance.json').exists() for root in roots):
                raise UpdateBusy('업데이트 교체·복구 중이에요. 기존 입력은 보존되며 완료 후 다시 연결할 수 있어요.')
            try:
                for root in roots:
                    path=root/'leases'/self.identifier
                    context=file_lock(path);stream=context.__enter__()
                    self.contexts.append((context,path))
                    stream.seek(0); stream.truncate()
                    stream.write(json.dumps({'pid': os.getpid(), 'opened_at': time.time()}).encode());stream.flush()
            except Exception:
                self.close();raise

    def close(self):
        for context,path in getattr(self,'contexts',[]):
            context.__exit__(None,None,None)
            try:path.unlink(missing_ok=True)
            except OSError:pass  # A concurrent inspector can hold the file on Windows.
        self.contexts=[]

    def __del__(self):
        self.close()


def active_leases(data_dir):
    """Call with registry.lock held when deciding to start maintenance."""
    return active_in(registry(data_dir))


def active_in(root):
    paths = []
    for path in (Path(root) / 'leases').glob('*.lock'):
        try:
            with file_lock(path):
                pass
            path.unlink(missing_ok=True)
        except (UpdateBusy, PermissionError):
            # Windows can temporarily deny opening/deleting a lease while its
            # owning process closes the handle. Conservatively keep it active;
            # an inspector must neither fail a normal Store open nor infer idle.
            paths.append(path.name)
    return paths


def lease_active(data_dir,identifier):
    if not isinstance(identifier,str) or not re.fullmatch(r'[a-f0-9]{32}\.lock',identifier):return False
    path=registry(data_dir)/'leases'/identifier
    # Python 3.14 Path.is_file() hides access errors as False. Unknown access
    # must not be reported as an inactive MCP connection.
    try: info=path.stat()
    except FileNotFoundError:return False
    except PermissionError:return True
    if not stat.S_ISREG(info.st_mode):return False
    try:
        with file_lock(path):pass
        return False
    except (UpdateBusy, PermissionError):return True
