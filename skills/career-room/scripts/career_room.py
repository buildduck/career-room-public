#!/usr/bin/env python3
"""GUI-free local CareerRoom tools. Only explicit update checks use the official network feed."""
import argparse
import json
from pathlib import Path
import sys

SKILL_ROOT = Path(__file__).resolve().parents[1]
RUNTIME = SKILL_ROOT/'scripts'/'runtime'
if not RUNTIME.is_dir():
    RUNTIME = SKILL_ROOT.parents[1]  # Source checkout; distributed skill always contains runtime.
if not (RUNTIME/'workspace.py').is_file():
    raise SystemExit('CareerRoom runtime missing. Install the complete CareerRoom-skill ZIP.')
sys.path.insert(0,str(RUNTIME))
from store import Store
from workspace import Workspace, call_tool, atomic_write, drain_spool

POINTER = '.career-room-project.json'

def resolve_project(project):
    supplied = Path(project).expanduser()
    if supplied.is_symlink(): raise ValueError('프로젝트는 링크가 아닌 폴더를 선택하세요.')
    project = supplied.resolve()
    pointer = project/POINTER
    if pointer.is_symlink() or not pointer.is_file():
        raise ValueError('먼저 career_room.py setup으로 이 프로젝트를 준비하세요.')
    value=json.loads(pointer.read_text(encoding='utf-8'))
    if value.get('format')!='career-room-project/1': raise ValueError('Unknown project format')
    data=value.get('data_dir')
    if not isinstance(data,str) or not data.strip() or not Path(data).is_absolute():
        raise ValueError('프로젝트의 실제 자료 절대 경로를 확인할 수 없습니다.')
    data=Path(data)
    if data.is_symlink(): raise ValueError('자료 폴더는 링크를 사용할 수 없습니다.')
    return project,data.resolve()

def require_existing_data(data_dir):
    supplied=Path(data_dir).expanduser()
    if supplied.is_symlink(): raise ValueError('자료 폴더는 링크를 사용할 수 없습니다.')
    data=supplied.resolve()
    database=data/'career.sqlite3'
    if not data.is_dir() or database.is_symlink() or not database.is_file():
        raise ValueError('연결된 자료 DB를 찾을 수 없습니다. 원래 자료 경로를 복구하세요. 빈 DB는 만들지 않습니다.')
    from transition import inspect_data
    inspect_data(data)
    return data

def setup(project, data_dir=None):
    supplied=Path(project).expanduser()
    if supplied.is_symlink(): raise ValueError('프로젝트는 링크가 아닌 폴더를 선택하세요.')
    project=supplied.resolve()
    pointer=project/POINTER
    explicit_data=require_existing_data(data_dir) if data_dir is not None else None
    existing=explicit_data is not None or pointer.exists() or pointer.is_symlink() or (project/'.personal-assistant-workspace').exists()
    if pointer.exists() or pointer.is_symlink():
        project,stored=resolve_project(project)
        data=require_existing_data(stored)
        if explicit_data is not None and explicit_data!=stored:
            raise ValueError('이 프로젝트의 기존 자료 경로를 바꾸지 않습니다.')
    else:
        # Explicitly select a new folder; never take over an unrelated existing project.
        if project.exists() and any(project.iterdir()) and not (project/'.personal-assistant-workspace').is_file():
            raise ValueError('기존 프로젝트를 덮어쓰지 않습니다. 비어 있는 커리어룸 폴더를 선택하세요.')
        supplied_data=explicit_data if explicit_data is not None else project/'.career-room'/'data'
        if supplied_data.is_symlink(): raise ValueError('자료 폴더는 링크를 사용할 수 없습니다.')
        data=supplied_data.resolve()
        if existing: require_existing_data(data)
    if existing:
        from transition import diagnose
        diagnose(data,project)
    # Validate existing stores before writing project files; only the default may create a DB.
    store=Store(data,recover=False,create=not existing)
    try:
        project.mkdir(parents=True,exist_ok=True,mode=0o700)
        marker=project/'.personal-assistant-workspace'
        if not marker.exists(): atomic_write(marker,'1\n')
        ws=Workspace(data,product='career',project_path=project)
        info=ws.ensure()
        if not pointer.exists():
            atomic_write(pointer,json.dumps({'format':'career-room-project/1','data_dir':str(data)},ensure_ascii=False,indent=2))
        drain_spool(data,store)
        # Local dispatch verifies data access. It does NOT claim MCP registration/trust in Codex.
        result=call_tool(store,'career_materials',{'action':'status'},observe_connection=False)
    finally: store.close()
    return {'project':str(project),'data_dir':str(data),'local_access_verified':True,
            'mcp_connection_verified':False,'trust_verified':False,'materials':result,'workspace':info,
            'note':'웹 없이 로컬 자료 조회가 가능합니다. Codex 프로젝트·MCP·훅 신뢰는 직접 확인하세요. MCP가 아직 표시되지 않으면 같은 스킬의 call 경로로 진행할 수 있습니다.'}


def self_test():
    """Exercise the installed runtime with synthetic data, without GUI or web."""
    import tempfile
    import release_info
    from update_guard import isolated_self_test
    with tempfile.TemporaryDirectory(prefix='career-skill-self-test-') as directory, isolated_self_test(directory):
        project = Path(directory) / 'career'
        result = setup(project)
        if not result['local_access_verified']:
            raise ValueError('Local access check failed')
    return dict(ok=True, **release_info.metadata('skill'), web_required=False,
                mcp_connection_verified=False, trust_verified=False)

def main(argv=None):
    # JSON pipes carry Korean paths and user text, regardless of the Windows console locale.
    for stream in (sys.stdin,sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest='action',required=True)
    init=subs.add_parser('setup');init.add_argument('--project',required=True);init.add_argument('--data-dir')
    migrate=subs.add_parser('transition',help='기존 자료 진단·복구 백업·커리어룸 연결 (새 DB 생성 없음)')
    migrate.add_argument('--project',required=True)
    migrate.add_argument('--data-dir',required=True)
    migrate.add_argument('--backup-output',type=Path)
    diagnosis=subs.add_parser('diagnose',help='기존 실제 자료 폴더·프로젝트의 읽기 전용 진단')
    diagnosis.add_argument('--data-dir',required=True)
    diagnosis.add_argument('--project')
    call=subs.add_parser('call');call.add_argument('--project',required=True);call.add_argument('--tool',required=True);call.add_argument('--input',required=True,type=Path)
    schema=subs.add_parser('tools')
    backup=subs.add_parser('backup');backup.add_argument('--project',required=True);backup.add_argument('--output',required=True,type=Path)
    restore=subs.add_parser('restore');restore.add_argument('--project',required=True);restore.add_argument('--input',required=True,type=Path)
    subs.add_parser('self-test')
    refresh=subs.add_parser('refresh-project');refresh.add_argument('--project',required=True)
    update=subs.add_parser('update',help='서명된 업데이트의 상태·검증·적용·복구 (웹 불필요)')
    update.add_argument('--project',required=True)
    update.add_argument('--action',dest='operation',choices=('status','check','prepare','download','apply','recover'),default='status')
    update.add_argument('--package',type=Path)
    update.add_argument('--transaction')
    args=parser.parse_args(argv)
    try:
        if args.action=='self-test': result=self_test()
        elif args.action=='diagnose':
            from transition import diagnose
            result=diagnose(args.data_dir,args.project)
        elif args.action=='transition':
            from transition import transition
            result=transition(args.project,args.data_dir,args.backup_output)
        elif args.action=='refresh-project':
            project,data=resolve_project(args.project)
            require_existing_data(data)
            result=Workspace(data,product='career',project_path=project).ensure(report=False,offer_proposals=True)
        elif args.action=='update':
            from updates import UpdateManager
            project,data=resolve_project(args.project)
            require_existing_data(data)
            manager=UpdateManager(data,project)
            # Subcommand and operation have separate destinations; no Store is opened
            # so recovery works even while the maintenance gate is closed.
            operation=args.operation
            if operation=='status': result=manager.status()
            elif operation=='check': result=manager.check(force=True)
            elif operation=='prepare':
                if args.package is None: raise ValueError('--package에 공식 업데이트 ZIP을 지정해 주세요.')
                result=manager.prepare(args.package)
            elif operation=='download': result=manager.download()
            elif operation=='apply':
                if not args.transaction: raise ValueError('--transaction에 검증 영수증 ID를 지정해 주세요.')
                result=manager.schedule(args.transaction)
            else: result=manager.recover()
        elif args.action=='setup': result=setup(args.project,args.data_dir)
        elif args.action=='tools':
            from workspace import TOOLS
            result={'tools':TOOLS}
        else:
            _,data=resolve_project(args.project)
            require_existing_data(data)
            if args.action=='call':
                if args.input.stat().st_size>1024*1024: raise ValueError('Tool input too large')
                payload=json.loads(args.input.read_text(encoding='utf-8'))
            store=Store(data,recover=False,create=False)
            try:
                if args.action=='backup':
                    from backups import export_file
                    result=export_file(store,args.output)
                elif args.action=='restore':
                    from backups import restore_file
                    result=restore_file(store,args.input)
                else:
                    drain_spool(data,store)
                    result=call_tool(store,args.tool,payload,observe_connection=False)
            finally: store.close()
        print(json.dumps(result,ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({'error':str(exc),'saved':False},ensure_ascii=False),file=sys.stderr)
        raise SystemExit(1)

if __name__=='__main__': main()
