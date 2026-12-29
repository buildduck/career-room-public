"""Desktop launcher; frozen builds include Python, never user data or Codex credentials."""
from __future__ import annotations
import argparse, json, os, pathlib, platform, queue, sys, tempfile, threading, time, webbrowser
from urllib.request import build_opener, ProxyHandler
from urllib.parse import urlsplit
from server import CareerApp, LocalServer, ROOT, NativeCodex
from transition import checked_path, inspect_data


def data_directory():
    if sys.platform == 'darwin':
        return pathlib.Path.home()/'Library'/'Application Support'/'CareerRoom'
    if sys.platform == 'win32':
        return pathlib.Path(os.environ.get('LOCALAPPDATA', str(pathlib.Path.home()/'AppData'/'Local')))/'CareerRoom'
    return pathlib.Path(os.environ.get('XDG_DATA_HOME', str(pathlib.Path.home()/'.local'/'share')))/'career-room'


def load_launcher_config(directory):
    path = checked_path(pathlib.Path(directory)/'launcher.json')
    if not path.exists(): return {}
    if not path.is_file() or path.stat().st_size > 1024*1024:
        raise ValueError('launcher.json 설정 파일을 확인해 주세요.')
    try: value = json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, UnicodeError) as exc:
        raise ValueError('기존 launcher.json을 읽을 수 없습니다. 원본 설정을 보존하고 확인해 주세요.') from exc
    if not isinstance(value,dict): raise ValueError('launcher.json은 JSON 객체여야 합니다.')
    return value


def save_launcher_config(directory, **changes):
    """Merge preferences: choosing Codex must not discard the data pointer."""
    from workspace import atomic_write
    directory = checked_path(directory)
    value = dict(load_launcher_config(directory), **changes)
    atomic_write(directory/'launcher.json',json.dumps(value,ensure_ascii=False,indent=2))
    if load_launcher_config(directory) != value:
        raise ValueError('런처 설정을 다시 읽어 확인하지 못했습니다.')
    return value


def open_start_page(directory, url, product='career'):
    """Show desktop onboarding once, independent of data and changing browser ports."""
    first = product == 'career' and load_launcher_config(directory).get('tutorial_presented') is not True
    target = url.rstrip('/') + ('/?onboarding=first#tutorial' if first else '/#home')
    opened = webbrowser.open(target)
    if first and opened:
        save_launcher_config(directory, tutorial_presented=True)
    return opened


def foreground_picker(parent, chooser, **kwargs):
    """Give Tk dialogs an explicit raised owner; always restore its prior level."""
    previous = parent.attributes('-topmost')
    try:
        parent.lift()
        parent.attributes('-topmost', True)
        parent.update_idletasks()
        parent.focus_force()
        return chooser(parent=parent, **kwargs)
    finally:
        parent.attributes('-topmost', previous)


def launcher_has_history(directory):
    directory = checked_path(directory)
    markers = ('launcher.json','instance.json','.personal-assistant-workspace',
               '.career-room-project.json','.career-room-owned.json','career-project.json',
               '.career-room','나의 비서','커리어룸','.codex','.agents')
    return any((directory/name).exists() or (directory/name).is_symlink() for name in markers)


def resolve_launcher_data(directory, existing_data=None):
    """--data-dir remains the launcher base; existing_data is the actual DB folder.

    A saved pointer, or any trace of prior use, may never become a new empty DB.
    An explicit connection also cannot replace a working/default or saved store.
    """
    directory = checked_path(directory)
    config = load_launcher_config(directory)
    supplied = pathlib.Path(inspect_data(existing_data)['data_dir']) if existing_data is not None else None
    if 'data_dir' in config:
        value = config['data_dir']
        if not isinstance(value,str) or not value.strip() or not pathlib.Path(value).is_absolute():
            raise ValueError('launcher.json의 실제 자료 절대 경로를 확인해 주세요. 빈 DB는 만들지 않습니다.')
        saved = pathlib.Path(inspect_data(value)['data_dir'])
        if supplied is not None and supplied != saved:
            raise ValueError('이미 연결된 자료 경로를 바꾸지 않습니다. 기존 자료 연결을 유지하세요.')
        return saved
    default = checked_path(directory/'data')
    if supplied is not None:
        if (default/'career.sqlite3').exists() or (default/'career.sqlite3').is_symlink():
            current = pathlib.Path(inspect_data(default)['data_dir'])
            if current != supplied:
                raise ValueError('이 런처의 기존 자료를 다른 자료로 교체하지 않습니다.')
        return supplied
    if (default/'career.sqlite3').exists() or (default/'career.sqlite3').is_symlink():
        return pathlib.Path(inspect_data(default)['data_dir'])
    from server import new_data_directory
    if launcher_has_history(directory) or not new_data_directory(default):
        raise ValueError('기존 자료 경로에서 DB를 찾지 못했습니다. 원래 자료 폴더를 복구하거나 기존 자료 연결로 선택하세요. 빈 DB는 만들지 않습니다.')
    return default


def choose_start_data(root, directory, *, allow_new=True):
    """Choose before any Store opens; an active app never changes its data."""
    import tkinter as tk
    from tkinter import messagebox, filedialog
    dialog = tk.Toplevel(root); dialog.title('커리어룸 시작'); dialog.resizable(False,False)
    dialog.transient(root)
    selected = {'value': False}
    tk.Label(dialog,text='자료를 어떻게 시작할까요?',font=('Helvetica',16,'bold')).pack(padx=28,pady=(24,10))
    tk.Label(dialog,text='기존 나의 비서·커리어룸의 자료를 그대로 연결할 수 있어요.\ncareer.sqlite3가 들어 있는 실제 자료 폴더를 선택하세요.',justify='left').pack(padx=28,pady=8)
    def finish(value):
        selected['value']=value; dialog.destroy()
    def connect():
        chosen=foreground_picker(dialog,filedialog.askdirectory,title='career.sqlite3가 들어 있는 기존 자료 폴더',mustexist=True)
        if not chosen:return
        try:
            data=resolve_launcher_data(directory,chosen)
            info=inspect_data(data)
        except (OSError,ValueError) as exc:
            messagebox.showerror('기존 자료 확인',str(exc),parent=dialog);return
        if messagebox.askokcancel('기존 자료 연결',f'기존 기록 {info["record_count"]}건을 확인했습니다.\n자료 위치: {data}\n\n기존 나의 비서와 수정한 규칙을 보존하고,\n복구 백업을 검증한 뒤 커리어룸을 준비합니다.',parent=dialog):
            finish(data)
    tk.Button(dialog,text='기존 자료 폴더 연결',command=connect,width=30).pack(padx=28,pady=8)
    if allow_new:tk.Button(dialog,text='처음 사용 · 새 자료 만들기',command=lambda:finish(None),width=30).pack(padx=28,pady=8)
    tk.Button(dialog,text='취소',command=dialog.destroy,width=30).pack(padx=28,pady=(8,24))
    dialog.protocol('WM_DELETE_WINDOW',dialog.destroy);dialog.grab_set();root.wait_window(dialog)
    return selected['value']


def prepare_launcher_data(directory, data, product='career'):
    """Only existing installs transition. Fresh installs are created by CareerApp."""
    if not (data/'career.sqlite3').is_file(): return None
    # Revalidate even on repeat starts. A broken pointer never reaches CareerApp.
    from transition import diagnose
    diagnosis=diagnose(data) if product=='career' else inspect_data(data)
    config=load_launcher_config(directory)
    previous=config.get('transition')
    if isinstance(previous,dict) and previous.get('format')=='career-room-transition/1' and previous.get('data_dir')==str(data):
        # Normal web startup can coexist with Codex. Store/CareerApp only recover
        # interrupted records when no other live runtime owns this data.
        return previous
    # Only the initial transition needs an idle installation before backup and
    # workspace migration. Never close another app/MCP connection to proceed.
    from update_guard import registry, file_lock, active_leases
    with file_lock(registry(data)/'registry.lock',timeout=5):
        if active_leases(data):
            raise ValueError('기존 자료를 사용하는 앱 또는 Codex 연결이 열려 있습니다. 현재 작업을 유지했습니다. 작업을 마치고 해당 연결을 닫은 뒤 다시 시작하세요.')
    if product!='career': return None
    from transition import transition
    result=transition(diagnosis['project'],data,launcher_dir=directory)
    backup=result['backup']
    return {'format':'career-room-transition/1','data_dir':str(data),'project':result['project'],
            'backup':{key:backup[key] for key in ('path','verified','manifest_sha256')}}


class InstanceLock:
    def __init__(self, directory):
        self.path = pathlib.Path(directory)/'instance.lock'
        self.file = None
    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.file = self.path.open('a+b')
        self.file.seek(0,2)
        if self.file.tell() == 0:
            self.file.write(b'0'); self.file.flush()
        self.file.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            return True
        except (OSError, BlockingIOError):
            self.file.close(); self.file = None
            return False
    def close(self):
        if self.file:
            if os.name == 'nt':
                import msvcrt
                self.file.seek(0); msvcrt.locking(self.file.fileno(),msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(),fcntl.LOCK_UN)
            self.file.close(); self.file = None


def existing_url(directory):
    """A stale port must never be mistaken for our running app."""
    try:
        data = json.loads((pathlib.Path(directory)/'instance.json').read_text(encoding='utf-8'))
        p = urlsplit(data['url'])
        if p.scheme != 'http' or p.hostname != '127.0.0.1' or not p.port or p.path not in ('','/') or p.query or p.fragment or p.username:
            return None
        with build_opener(ProxyHandler({})).open(data['url']+'/api/health',timeout=2) as r:
            health = json.load(r)
        if health.get('app') == 'career-room' and health.get('instance') == data.get('instance'):
            return data['url']
    except (OSError, ValueError, KeyError):
        pass
    return None


def self_test():
    """Validate the actual bundle without reading any real profile or auth."""
    from update_guard import isolated_self_test
    class OfflineBridge:
        def status(self): return {'connected':False,'models':[],'account_type':None,'plan':None,'error':'self-test'}
        def connect(self): return self.status()
        def close(self): pass
    with tempfile.TemporaryDirectory(prefix='career-self-test-') as d, isolated_self_test(d):
        app = CareerApp(d,OfflineBridge())
        server = LocalServer(0,app)
        worker = threading.Thread(target=server.serve_forever,daemon=True); worker.start()
        try:
            base = f'http://127.0.0.1:{server.server_address[1]}'
            opener = build_opener(ProxyHandler({}))
            for route in ('/','/app.js','/style.css','/tutorial.js','/applications.js','/workspace.css','/experience-map.js','/experience-map.css','/api/state','/api/health'):
                with opener.open(base+route,timeout=5) as r:
                    if r.status != 200: raise RuntimeError(route)
                    data = r.read()
                    if route == '/api/state' and json.loads(data)['jobs']: raise RuntimeError('Bundle contains jobs')
            skill=app.workspace.path/'.agents/skills/career-room/SKILL.md'
            metadata=skill.parent/'agents/openai.yaml'
            if not skill.is_file() or not metadata.is_file():raise RuntimeError('Bundle cannot install career-room skill')
            import release_info
            return dict(release_info.metadata('app'),ok=True,frozen=bool(getattr(sys,'frozen',False)),platform=sys.platform,machine=platform.machine(),static=True,empty_profile=not app.store.profile()['resume'])
        finally:
            server.shutdown(); server.server_close(); worker.join(); app.close()


def run_gui(directory, no_browser=False, product='career', existing_data=None):
    import tkinter as tk
    from tkinter import messagebox, filedialog
    directory=checked_path(directory)
    root = tk.Tk(); root.title('커리어룸 설정·관리'); root.geometry('540x365'); root.minsize(510,350)
    root.configure(bg='#f5f6f1')
    lock = InstanceLock(directory)
    if not lock.acquire():
        url = existing_url(directory)
        if url: open_start_page(directory,url,product)
        else: messagebox.showinfo('커리어룸','커리어룸이 이미 실행 중이거나 시작하고 있습니다. 잠시 후 기존 창을 확인해 주세요.')
        root.destroy(); return
    app, server = None, None
    try:
        directory=checked_path(directory)
        config=load_launcher_config(directory)
        if existing_data is None and 'data_dir' not in config and not (directory/'data'/'career.sqlite3').is_file():
            chosen=choose_start_data(root,directory,allow_new=not launcher_has_history(directory))
            if chosen is False:root.destroy();return
            existing_data=chosen
        data=resolve_launcher_data(directory,existing_data)
        # Recover the selected actual data folder, including external stores.
        from updates import UpdateManager
        if (data/'.updates'/'maintenance.json').exists():
            state=UpdateManager(data).recover()
            if state['status']=='recovery_required':raise RuntimeError(state['message'])
        transition_state=prepare_launcher_data(directory,data,product)
        selected=config.get('codex_path')
        if selected and pathlib.Path(selected).is_file(): os.environ['CAREER_CODEX_BINARY'] = selected
        app = CareerApp(data,NativeCodex(),product=product)
        # Save only after the first Store exists; a config is evidence of prior use.
        if transition_state is None:
            transition_state={'format':'career-room-transition/1','data_dir':str(data),'project':str(app.workspace.path),'new_install':not config and existing_data is None}
        save_launcher_config(directory,data_dir=str(data),transition=transition_state)
        update_close_requested=threading.Event()
        app.update_close_callback=update_close_requested.set
        if app.updates.feed and app.updates.keys:
            threading.Thread(target=app.updates.check,daemon=True).start()
        # Browsers cannot hand a real folder path to a local server; the Tk main thread shows the native picker.
        pick_requests = queue.Queue()
        def folder_picker():
            answer = queue.Queue(maxsize=1)
            pick_requests.put(answer)
            try:
                return answer.get(timeout=300)
            except queue.Empty:
                return ''
        app.folder_picker = folder_picker
        server = LocalServer(0,app)
        worker = threading.Thread(target=server.serve_forever,daemon=True); worker.start()
        url = f'http://127.0.0.1:{server.server_address[1]}'
        instance_path = directory/'instance.json'
        instance_path.write_text(json.dumps({'url':url,'instance':app.instance_id}),encoding='utf-8')
        errors = queue.Queue()
        tk.Label(root,text='커리어룸',font=('Helvetica',25,'bold'),fg='#17333f',bg='#f5f6f1').pack(pady=(28,8))
        status = tk.StringVar(value='자료를 준비한 뒤 Codex에서 지원서를 작성하세요.')
        tk.Label(root,textvariable=status,wraplength=470,font=('Helvetica',12),bg='#f5f6f1',fg='#335b59').pack(pady=8)
        tk.Label(root,text='웹은 설정·결과 확인용입니다.\n이 창을 닫아도 Codex에서 계속 작업할 수 있습니다.',font=('Helvetica',11),bg='#f5f6f1',fg='#657674').pack(pady=10)
        actions = tk.Frame(root,bg='#f5f6f1'); actions.pack(pady=8)
        tk.Button(actions,highlightbackground='#f5f6f1',text='사용 화면 열기',command=lambda:open_start_page(directory,url,product),width=16).grid(row=0,column=0,padx=5,pady=4)
        def open_codex():
            def work():
                try:
                    result=app.workspace.open(app.store)
                    if not result.get('opened'): errors.put(result.get('message','Codex에서 프로젝트를 열어 주세요.'))
                except Exception as exc: errors.put(str(exc))
            threading.Thread(target=work,daemon=True).start()
        tk.Button(actions,highlightbackground='#f5f6f1',text='Codex에서 시작하기',command=open_codex,width=18).grid(row=0,column=1,padx=5,pady=4)
        tk.Button(actions,highlightbackground='#f5f6f1',text='Codex 설치 안내',command=lambda:webbrowser.open('https://developers.openai.com/codex/app'),width=16).grid(row=1,column=0,padx=5,pady=4)
        def select_codex():
            path=foreground_picker(root,filedialog.askopenfilename,title='Codex 실행 파일 선택')
            if path:
                os.environ['CAREER_CODEX_BINARY']=path
                save_launcher_config(directory,codex_path=path)
        tk.Button(actions,highlightbackground='#f5f6f1',text='실행 파일 선택',command=select_codex,width=18).grid(row=1,column=1,padx=5,pady=4)
        closing = False
        def close():
            nonlocal closing
            if closing: return
            running = any(t['status'] in ('queued','running') and t.get('kind') in ('application','assistant','import_job','evaluate') for t in app.store.list('tasks'))
            if running and not messagebox.askyesno('작성 중 종료','진행 중인 AI 작업이 중단됩니다. 종료할까요?'): return
            closing = True; status.set('안전하게 종료하고 있어요…')
            def stop():
                server.shutdown(); server.server_close(); app.close()
                try: instance_path.unlink()
                except FileNotFoundError: pass
                lock.close(); errors.put('__closed__')
            threading.Thread(target=stop,daemon=True).start()
        tk.Button(actions,highlightbackground='#f5f6f1',text='종료',command=close,width=16).grid(row=2,column=1,padx=5,pady=4)
        def poll():
            if update_close_requested.is_set() and not closing:
                transaction=app.updates.current()
                if not transaction or transaction['status']!='waiting_for_idle':
                    update_close_requested.clear()
                # Update does not cancel work. The worker waits for every Store lease.
                elif any(t.get('status') in ('queued','running') for t in app.store.list('tasks')):
                    status.set('작업을 마치면 업데이트할 수 있어요. 진행 중인 작업은 유지합니다.')
                else:
                    close()
            try:
                while True:
                    error = errors.get_nowait()
                    if error == '__closed__': root.destroy(); return
                    messagebox.showerror('연결 확인',error)
            except queue.Empty: pass
            try:
                while True:
                    answer = pick_requests.get_nowait()
                    chosen = foreground_picker(root,filedialog.askdirectory,title='이력 자료가 있는 폴더를 골라 주세요',mustexist=True)
                    answer.put(chosen or '')
            except queue.Empty: pass
            if not closing:
                try:
                    info=app.workspace.info()
                    status.set('Codex 자료 연결 확인됨 · 웹을 닫아도 계속 작업할 수 있습니다.' if info.get('confirmed') else 'Codex에서 전용 프로젝트를 열고 자료 연결을 확인해 주세요.')
                except (OSError,ValueError):
                    # A full disk or an update gate must not stop the Tk poll loop;
                    # the next tick still drains safe-close and file-picker events.
                    status.set('자료 연결 상태를 확인하지 못했어요. 기존 자료는 유지되며 잠시 후 다시 확인합니다.')
            root.after(400,poll)
        root.protocol('WM_DELETE_WINDOW',close)
        if sys.platform == 'darwin': root.createcommand('tk::mac::Quit',close)
        root.after(300,poll)
        if not no_browser:
            root.after(600,lambda:open_start_page(directory,url,product))
        root.mainloop()
    finally:
        if server: server.shutdown(); server.server_close()
        if app and lock.file: app.close()
        lock.close()


def main():
    # Frozen Windows console helpers inherit ANSI pipe encodings. Project
    # refresh must not fail after writing its result just to print Korean JSON.
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8')
    if len(sys.argv)>1 and sys.argv[1]=='--update-runner':
        from update_runner import main as updater_main
        raise SystemExit(updater_main(sys.argv[2:]))
    if len(sys.argv)>1 and sys.argv[1]=='--memory-connector':
        from workspace import main as connector_main
        return connector_main(sys.argv[2:])
    parser = argparse.ArgumentParser()
    parser.add_argument('--self-test',action='store_true')
    parser.add_argument('--self-test-output',type=pathlib.Path)
    parser.add_argument('--data-dir',type=pathlib.Path)
    parser.add_argument('--existing-data',type=pathlib.Path,help='기존 career.sqlite3가 있는 실제 자료 폴더 (--data-dir는 런처 기본 폴더)')
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--product',choices=('career','space'),default='career')
    parser.add_argument('--refresh-project',type=pathlib.Path)
    args = parser.parse_args()
    if args.refresh_project:
        from workspace import Workspace
        result=Workspace(args.data_dir,product='career',project_path=args.refresh_project).ensure(report=False,offer_proposals=True)
        raw=json.dumps(result,ensure_ascii=False)
        if args.self_test_output: args.self_test_output.write_text(raw,encoding='utf-8')
        if sys.stdout: print(raw)
        return
    if args.self_test:
        result = json.dumps(self_test(),ensure_ascii=False)
        if args.self_test_output: args.self_test_output.write_text(result,encoding='utf-8')
        if sys.stdout: print(result)
        return
    directory = args.data_dir or data_directory()
    directory = checked_path(directory)
    directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    try: run_gui(directory,args.no_browser,args.product,args.existing_data)
    except Exception as exc:
        import tkinter as tk
        from tkinter import messagebox
        window=tk.Tk();window.withdraw();messagebox.showerror('커리어룸 시작 실패',str(exc));window.destroy()
        raise

if __name__=='__main__': main()
