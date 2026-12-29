import pathlib, sys, tempfile, unittest, json, io
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from launcher import (InstanceLock, data_directory, existing_url, self_test,
                      load_launcher_config, save_launcher_config,
                      resolve_launcher_data, prepare_launcher_data)
from codex_bridge import CodexBridge
from store import Store
from workspace import Workspace
from update_guard import isolated_self_test

class LauncherTest(unittest.TestCase):
    def test_first_browser_launch_is_once_even_with_existing_data_and_changed_port(self):
        from launcher import open_start_page
        with tempfile.TemporaryDirectory() as temp:
            root=pathlib.Path(temp).resolve()
            save_launcher_config(root,data_dir=str(root/'existing'),codex_path='preserved')
            with patch('launcher.webbrowser.open',return_value=True) as browser:
                self.assertTrue(open_start_page(root,'http://127.0.0.1:1111'))
                self.assertEqual(browser.call_args.args[0],'http://127.0.0.1:1111/?onboarding=first#tutorial')
                open_start_page(root,'http://127.0.0.1:2222')
                self.assertEqual(browser.call_args.args[0],'http://127.0.0.1:2222/#home')
            config=load_launcher_config(root)
            self.assertTrue(config['tutorial_presented'])
            self.assertEqual(config['codex_path'],'preserved')
            self.assertEqual(config['data_dir'],str(root/'existing'))

    def test_failed_browser_open_does_not_consume_first_tutorial(self):
        from launcher import open_start_page
        with tempfile.TemporaryDirectory() as temp, patch('launcher.webbrowser.open',return_value=False):
            self.assertFalse(open_start_page(pathlib.Path(temp).resolve(),'http://127.0.0.1:1111'))
            self.assertNotIn('tutorial_presented',load_launcher_config(pathlib.Path(temp).resolve()))

    def test_native_picker_has_foreground_parent_and_restores_topmost_on_cancel_or_error(self):
        from launcher import foreground_picker
        from unittest.mock import Mock
        for result in ('',RuntimeError('synthetic chooser error')):
            parent=Mock();parent.attributes.return_value=False
            chooser=Mock(side_effect=result) if isinstance(result,Exception) else Mock(return_value=result)
            if isinstance(result,Exception):
                with self.assertRaises(RuntimeError):foreground_picker(parent,chooser,title='가상 자료')
            else:self.assertEqual(foreground_picker(parent,chooser,title='가상 자료'),'')
            chooser.assert_called_once_with(parent=parent,title='가상 자료')
            parent.lift.assert_called_once();parent.focus_force.assert_called_once()
            self.assertEqual(parent.attributes.call_args.args,('-topmost',False))

    def test_machine_json_uses_utf8_with_windows_ansi_pipes(self):
        import launcher
        expected={'ok':True,'path':'synthetic/project','preserved_files':['지원서_작업규칙.md']}
        for mode in ('--refresh-project','--self-test'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(prefix='career-console-test-') as temp:
                output=pathlib.Path(temp)/'result.json'
                arguments=['launcher',mode]
                if mode=='--refresh-project':arguments.extend([str(pathlib.Path(temp)/'project'),'--data-dir',str(pathlib.Path(temp)/'data')])
                arguments.extend(['--self-test-output',str(output)])
                out_bytes,err_bytes=io.BytesIO(),io.BytesIO()
                stdout,stderr=io.TextIOWrapper(out_bytes,encoding='cp1252'),io.TextIOWrapper(err_bytes,encoding='cp1252')
                try:
                    with patch.object(sys,'argv',arguments), patch.object(sys,'stdout',stdout), patch.object(sys,'stderr',stderr), patch('workspace.Workspace') as workspace, patch.object(launcher,'self_test',return_value=expected):
                        workspace.return_value.ensure.return_value=expected
                        launcher.main()
                    stdout.flush();stderr.flush()
                    self.assertEqual(json.loads(out_bytes.getvalue().decode('utf-8')),expected)
                    self.assertEqual(json.loads(output.read_text(encoding='utf-8')),expected)
                    self.assertEqual(stderr.encoding,'utf-8')
                finally:stdout.close();stderr.close()

    def test_bundle_resources_and_clean_store(self):
        result=self_test()
        self.assertTrue(result['ok']);self.assertTrue(result['empty_profile'])
    def test_single_instance_and_release(self):
        with tempfile.TemporaryDirectory() as d:
            first,second=InstanceLock(d),InstanceLock(d)
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            first.close()
            self.assertTrue(second.acquire());second.close()
    def test_reject_external_or_stale_instance(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'instance.json'
            for url in ('https://example.com','http://localhost:8765','http://127.0.0.1:8765/?x=1','http://user@127.0.0.1:8765'):
                p.write_text(json.dumps({'url':url,'instance':'fake'}))
                with patch('launcher.build_opener') as net:
                    self.assertIsNone(existing_url(d));net.assert_not_called()
    def test_data_outside_distribution(self):
        self.assertNotEqual(data_directory(),pathlib.Path(__file__).resolve().parents[1]/'.data')
    def test_login_completion_refreshes_without_second_click(self):
        b=CodexBridge('/tmp')
        with patch.object(b,'_refresh') as refresh:
            b._refresh_after_login();refresh.assert_called_once()
        self.assertTrue(b._generate_lock.acquire(blocking=False));b._generate_lock.release()


class LauncherDataTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='career-launcher-test-')
        self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name).resolve()
        self.isolation=isolated_self_test(self.root);self.isolation.__enter__()
        self.addCleanup(self.isolation.__exit__,None,None,None)
        self.base=self.root/'launcher';self.base.mkdir()
        self.data=self.root/'separate-data'

    def create_store(self, data=None):
        data=data or self.data
        store=Store(data,recover=False)
        try:store.put('memories',{'id':'synthetic','content':'가상 기존 기록','scope':'personal'})
        finally:store.close()
        return data

    def test_default_data_dir_semantics_are_preserved_without_creating_store(self):
        self.assertEqual(resolve_launcher_data(self.base),self.base/'data')
        self.assertFalse((self.base/'data').exists())
        self.create_store(self.base/'data')
        self.assertEqual(resolve_launcher_data(self.base),self.base/'data')

    def test_external_data_uses_actual_folder_and_configuration_merges(self):
        self.create_store()
        save_launcher_config(self.base,codex_path='/synthetic/old-codex',custom={'keep':True})
        self.assertEqual(resolve_launcher_data(self.base,self.data),self.data)
        save_launcher_config(self.base,data_dir=str(self.data))
        save_launcher_config(self.base,codex_path='/synthetic/new-codex')
        config=load_launcher_config(self.base)
        self.assertEqual(config['data_dir'],str(self.data))
        self.assertEqual(config['codex_path'],'/synthetic/new-codex')
        self.assertEqual(config['custom'],{'keep':True})
        self.assertEqual(resolve_launcher_data(self.base),self.data)
        self.assertFalse((self.base/'data').exists())

    def test_saved_missing_or_corrupt_external_path_never_falls_back(self):
        self.create_store()
        save_launcher_config(self.base,data_dir=str(self.data),codex_path='keep')
        moved=self.root/'moved';self.data.rename(moved)
        for candidate in (None,moved):
            with self.assertRaisesRegex(ValueError,'빈 DB는 만들지 않습니다'):
                resolve_launcher_data(self.base,candidate)
        self.assertFalse(self.data.exists());self.assertFalse((self.base/'data').exists())
        self.assertEqual(load_launcher_config(self.base)['data_dir'],str(self.data))
        self.data.mkdir();(self.data/'career.sqlite3').write_bytes(b'invalid')
        with self.assertRaises(ValueError):resolve_launcher_data(self.base)
        self.assertEqual(list(self.data.iterdir()),[self.data/'career.sqlite3'])

    def test_prior_launcher_markers_and_project_traces_block_empty_database(self):
        for marker in ('launcher.json','instance.json','.personal-assistant-workspace','career-project.json','나의 비서','커리어룸'):
            with self.subTest(marker=marker):
                path=self.base/marker
                path.write_text('{}',encoding='utf-8')
                with self.assertRaisesRegex(ValueError,'빈 DB는 만들지 않습니다'):
                    resolve_launcher_data(self.base)
                self.assertFalse((self.base/'data').exists());path.unlink()
        data=self.base/'data';data.mkdir();(data/'original.md').write_text('previous installation')
        with self.assertRaises(ValueError):resolve_launcher_data(self.base)
        self.assertFalse((data/'career.sqlite3').exists())

    def test_existing_store_cannot_be_replaced_by_another_valid_store(self):
        self.create_store();other=self.root/'other';self.create_store(other)
        save_launcher_config(self.base,data_dir=str(self.data))
        before=(self.base/'launcher.json').read_bytes()
        with self.assertRaisesRegex(ValueError,'자료 경로'):
            resolve_launcher_data(self.base,other)
        self.assertEqual((self.base/'launcher.json').read_bytes(),before)
        (self.base/'launcher.json').unlink()
        self.create_store(self.base/'data')
        with self.assertRaisesRegex(ValueError,'교체하지 않습니다'):
            resolve_launcher_data(self.base,self.data)

    def test_invalid_pointer_and_symlink_are_not_saved_or_followed(self):
        self.create_store()
        for pointer in ('relative/data','',None,[] ):
            save_launcher_config(self.base,data_dir=pointer)
            with self.assertRaises(ValueError):resolve_launcher_data(self.base)
        (self.base/'launcher.json').unlink()
        linked=self.root/'linked';linked.symlink_to(self.data,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'링크'):resolve_launcher_data(self.base,linked)
        (self.base/'launcher.json').write_bytes(b'not JSON')
        with self.assertRaises(ValueError):save_launcher_config(self.base,codex_path='replacement')
        self.assertEqual((self.base/'launcher.json').read_bytes(),b'not JSON')

    def test_native_transition_creates_verified_backup_once_and_reuses_project(self):
        self.create_store()
        old=Workspace(self.data,product='space');old.ensure(report=False)
        custom=old.path/'AGENTS.md';custom.write_bytes('사용자 나의 비서 규칙\r\n'.encode())
        before=custom.read_bytes()
        save_launcher_config(self.base,codex_path='/synthetic/codex',custom='keep')
        state=prepare_launcher_data(self.base,self.data)
        self.assertTrue(state['backup']['verified'])
        self.assertTrue((pathlib.Path(state['backup']['path'])/'transition.json').is_file())
        snapshot_launcher=next(pathlib.Path(state['backup']['path']).glob('config-*-launcher.json'))
        self.assertEqual(json.loads(snapshot_launcher.read_text())['custom'],'keep')
        save_launcher_config(self.base,data_dir=str(self.data),transition=state)
        with patch('transition.transition') as migrate:
            self.assertEqual(prepare_launcher_data(self.base,self.data),state)
        migrate.assert_not_called()
        self.assertEqual(custom.read_bytes(),before)
        project=pathlib.Path(state['project'])
        self.assertEqual(project,self.data/'커리어룸')
        project.rename(self.root/'moved-project')
        with self.assertRaisesRegex(ValueError,'연결이 끊겼습니다'):
            prepare_launcher_data(self.base,self.data)
        self.assertFalse(project.exists())

    def test_live_connection_is_preserved_instead_of_recovering_its_tasks(self):
        self.create_store()
        store=Store(self.data,recover=False,create=False)
        try:
            store.put('tasks',{'id':'busy','kind':'application','status':'running'})
            with self.assertRaisesRegex(ValueError,'현재 작업을 유지했습니다'):
                prepare_launcher_data(self.base,self.data)
            self.assertEqual(store.get('tasks','busy')['status'],'running')
            self.assertFalse((self.data/'career-project.json').exists())
            self.assertFalse(list(self.root.glob('careerroom-transition-*')))
        finally:store.close()

    def test_already_transitioned_startup_allows_live_codex_connection(self):
        self.create_store()
        state=prepare_launcher_data(self.base,self.data)
        save_launcher_config(self.base,data_dir=str(self.data),transition=state)
        store=Store(self.data,recover=False,create=False)
        try:
            store.put('tasks',{'id':'native-busy','kind':'application','status':'running'})
            with patch('transition.transition') as migrate, patch('update_guard.active_leases',side_effect=AssertionError('normal startup must not enter migration idle guard')):
                self.assertEqual(prepare_launcher_data(self.base,self.data),state)
            migrate.assert_not_called()
            self.assertEqual(store.get('tasks','native-busy')['status'],'running')
            # Validation still precedes the repeat-start shortcut.
            project=pathlib.Path(state['project'])
            project.rename(self.root/'moved-live-project')
            with self.assertRaisesRegex(ValueError,'연결이 끊겼습니다'):
                prepare_launcher_data(self.base,self.data)
            self.assertFalse(project.exists())
        finally:store.close()

    def test_main_routes_existing_data_without_reinterpreting_base_flag(self):
        import launcher
        self.create_store()
        with patch.object(sys,'argv',['launcher','--data-dir',str(self.base),'--existing-data',str(self.data),'--no-browser']), patch.object(launcher,'run_gui') as gui:
            launcher.main()
        gui.assert_called_once_with(self.base,True,'career',self.data)

    def test_gui_entry_opens_actual_external_folder_and_never_base_data(self):
        import launcher
        self.create_store()
        with patch('tkinter.Tk'), patch.object(launcher,'NativeCodex') as bridge, patch.object(launcher,'CareerApp',side_effect=RuntimeError('synthetic stop before app starts')) as constructor:
            with self.assertRaisesRegex(RuntimeError,'synthetic stop'):
                launcher.run_gui(self.base,no_browser=True,existing_data=self.data)
        constructor.assert_called_once_with(self.data,bridge.return_value,product='career')
        self.assertFalse((self.base/'data').exists())
        lock=InstanceLock(self.base)
        self.assertTrue(lock.acquire());lock.close()

    def test_gui_missing_saved_path_stops_before_bridge_or_store(self):
        import launcher
        save_launcher_config(self.base,data_dir=str(self.data))
        with patch('tkinter.Tk'), patch.object(launcher,'NativeCodex') as bridge, patch.object(launcher,'CareerApp') as constructor:
            with self.assertRaisesRegex(ValueError,'빈 DB는 만들지 않습니다'):
                launcher.run_gui(self.base,no_browser=True)
        bridge.assert_not_called();constructor.assert_not_called()
        self.assertFalse(self.data.exists());self.assertFalse((self.base/'data').exists())

if __name__=='__main__':unittest.main()
