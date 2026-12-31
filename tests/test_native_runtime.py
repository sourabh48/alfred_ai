"""Boundary checks that do not require the long-running native integration drill."""
import os
import json
import re
import socket
import sqlite3
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from alfred_ai.services.ocr_process import ocr_command
from apps.integrations.models import _encrypt_token, _decrypt_token
import alfred_native
from alfred_private_storage import private_directory
from alfred_native import InstanceLock, data_directory, parent_is_running, stop, write_json
from alfred_ai.services.native_web import create_native_server
from scripts.verify_native_runtime import runtime_dashboard


class OfflineStartupTests(TestCase):
    @skipUnless(os.name == 'nt', 'The private memory vault requires Windows key protection')
    def test_startup_maintenance_makes_no_connection_on_a_machine_without_network(self):
        from apps.ml_engine.services.persistent_memory import MemoryStore
        get_user_model().objects.create_user(username='synthetic-offline-owner')
        with TemporaryDirectory(prefix='alfred-offline-synthetic-') as directory, \
                override_settings(ALFRED_MEMORY_DIR=directory, ALFRED_MEMORY_SYNC_PROVIDER='', ALFRED_KNOWLEDGE_GIT_AUTHORIZED=False), \
                patch.object(socket.socket, 'connect', side_effect=OSError('synthetic: no network')) as connect, \
                patch('socket.getaddrinfo', side_effect=OSError('synthetic: no network')) as resolve:
            # Runs once on a fresh folder and again once a memory vault exists.
            for retained in (False, True):
                if retained:
                    MemoryStore(directory)
                with self.subTest(retained=retained):
                    call_command('prune_private_memory', verbosity=0)
                    call_command('sync_private_memory', seconds=5, verbosity=0)
                    call_command('checkpoint_knowledge_hub', seconds=2, verbosity=0)
            connect.assert_not_called()
            resolve.assert_not_called()

    def test_pages_load_no_script_style_or_font_from_the_internet(self):
        root = Path(__file__).resolve().parents[1]
        remote = re.compile(r'''<(?:script|link)\b[^>]*\b(?:src|href)=["'](?:https?:)?//|url\(\s*["']?(?:https?:)?//|@import\s+["'](?:https?:)?//''', re.I)
        found = [str(path.relative_to(root)) for pattern in ('templates/**/*.html', 'apps/*/templates/**/*.html', 'static/**/*.css')
                 for path in root.glob(pattern) if remote.search(path.read_text(encoding='utf-8', errors='ignore'))]
        self.assertEqual(found, [])

    def test_operator_guides_name_the_models_the_code_requires(self):
        from apps.ml_engine.services.local_embeddings import OllamaEmbeddings
        root = Path(__file__).resolve().parents[1]
        for guide in ('docs/NATIVE_WINDOWS.md', 'docs/ACCEPTANCE.md', 'packaging/windows/READ ME.txt'):
            text = (root / guide).read_text(encoding='utf-8')
            for model in (OllamaEmbeddings.model, settings.ALFRED_MEMORY_OLLAMA_MODEL):
                with self.subTest(guide=guide, model=model):
                    self.assertIn(f'ollama pull {model}', text)


class UpgradeSafetyTests(TestCase):
    """Audit 2026-12-22: an update had no way back, and an older ALFRED could open newer data."""
    def upgrade_folder(self):
        """A synthetic data folder whose database says every migration of this ALFRED is applied."""
        import sqlite3
        from django.db.migrations.loader import MigrationLoader
        from django.db.migrations.recorder import MigrationRecorder
        from django.db.utils import ConnectionHandler
        data = Path(self.enterContext(TemporaryDirectory(prefix="alfred-upgrade-synthetic-")))
        alfred_native.runtime_directory(data)
        connection = ConnectionHandler({"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": str(data / "db.sqlite3")}})["default"]
        self.addCleanup(connection.close)
        recorder = MigrationRecorder(connection)
        recorder.ensure_schema()
        for app, name in MigrationLoader(None).disk_migrations:
            recorder.record_applied(app, name)
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE ledger (amount TEXT)"); cursor.execute("INSERT INTO ledger VALUES ('123.45')")
        def amount(path):
            opened = sqlite3.connect(path)
            try:
                return opened.execute("SELECT amount FROM ledger").fetchone()[0]
            finally:
                opened.close()
        return data, connection, recorder, amount

    def test_an_older_alfred_refuses_data_a_newer_one_changed(self):
        data, connection, recorder, _ = self.upgrade_folder()
        alfred_native.before_upgrade(data, connection)  # the same version opens it
        recorder.record_applied("expenses", "9999_from_a_newer_alfred")
        with self.assertRaisesRegex(alfred_native.StartRefused, "newer ALFRED"):
            alfred_native.before_upgrade(data, connection)
        recorder.record_unapplied("expenses", "9999_from_a_newer_alfred")
        recorder.record_applied("an_app_removed_since", "9999_old")  # not a newer version
        alfred_native.before_upgrade(data, connection)

    def test_the_database_is_copied_before_an_upgrade_and_a_retry_keeps_the_original(self):
        data, connection, recorder, amount = self.upgrade_folder()
        folder = data / "artifacts" / "native" / "before-upgrade"
        alfred_native.before_upgrade(data, connection); alfred_native.after_upgrade(data)
        self.assertFalse(folder.exists())  # nothing to upgrade, nothing copied
        last = max(name for app, name in recorder.applied_migrations() if app == "expenses")
        recorder.record_unapplied("expenses", last)
        alfred_native.before_upgrade(data, connection)
        with connection.cursor() as cursor:
            cursor.execute("UPDATE ledger SET amount = 'half upgraded'")
        alfred_native.before_upgrade(data, connection)  # the upgrade failed and ALFRED was started again
        pending, = folder.iterdir()
        self.assertEqual((amount(pending), pending.name.endswith(".pending.sqlite3")), ("123.45", True))
        for day in (1, 2):
            (folder / f"db-2026010{day}T000000Z.sqlite3").write_bytes(b"synthetic older copy")
        alfred_native.after_upgrade(data)
        self.assertEqual(sorted(path.name for path in folder.iterdir()), ["db-20260102T000000Z.sqlite3", pending.name.replace(".pending", "")])

    def test_no_copy_means_no_upgrade(self):
        data, connection, recorder, _ = self.upgrade_folder()
        recorder.record_unapplied("expenses", max(name for app, name in recorder.applied_migrations() if app == "expenses"))
        with patch.object(alfred_native.os, "replace", side_effect=OSError("disk full")), \
                self.assertRaisesRegex(alfred_native.StartRefused, "changed nothing"):
            alfred_native.before_upgrade(data, connection)
        self.assertEqual(list((data / "artifacts" / "native" / "before-upgrade").iterdir()), [])

    def test_a_refused_start_says_why(self):
        with TemporaryDirectory() as directory:
            data = Path(directory)
            child = Mock(); child.poll.return_value = 1
            def refused(*_):
                write_json(alfred_native.runtime_directory(data) / "runtime.json", {"status": "stopped", "error": "Synthetic reason."})
                return child
            with patch.object(alfred_native, "spawn", side_effect=refused), self.assertRaisesRegex(RuntimeError, "Synthetic reason."):
                alfred_native.start(data, 49124, False)

    def test_a_folder_that_cannot_be_used_is_named_without_python_details(self):
        import subprocess, sys
        with TemporaryDirectory() as directory:
            blocked = Path(directory) / "डेटा"  # a Windows account named in Hindi puts such a name in every path
            blocked.write_text("synthetic file where the folder should be")
            environment = {name: value for name, value in os.environ.items() if name not in ("PYTHONIOENCODING", "PYTHONUTF8")}
            result = subprocess.run([sys.executable, alfred_native.__file__, "start", "--no-browser", "--data-dir", str(blocked)],
                                    capture_output=True, encoding="utf-8", env=environment, timeout=60)
            self.assertEqual(result.returncode, 1)
            self.assertIn("ALFRED cannot use its data folder", result.stderr)
            self.assertIn("डेटा", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(blocked.read_text(), "synthetic file where the folder should be")

    def test_a_damaged_database_or_a_lost_key_is_explained_and_never_replaced(self):
        import sqlite3, subprocess, sys
        def used_folder(root):
            data = private_directory(Path(root) / "O'Neil data")
            private_directory(data / "config")
            (data / "config" / "native.env").write_text("DJANGO_SECRET_KEY=synthetic-key-for-a-test-only\n")
            opened = sqlite3.connect(data / "db.sqlite3")
            opened.executescript("CREATE TABLE ledger (amount TEXT); " + "INSERT INTO ledger VALUES (hex(randomblob(900)));" * 60); opened.close()
            (data / "artifacts" / "native" / "static").mkdir(parents=True)
            (data / "artifacts" / "native" / "static" / "app.js").write_text("")
            return data
        def torn(path):
            content = bytearray(path.read_bytes()); content[4096 * 3:4096 * 6] = bytes(4096 * 3); path.write_bytes(content)
        environment = {name: value for name, value in os.environ.items() if not name.startswith(("ALFRED_", "DJANGO_", "DB_", "PYTHONIO"))}
        environment |= {"ALFRED_OLLAMA_PORT": "49126", "ALFRED_OLLAMA_ENGINE": "absent"}  # if ALFRED does start here, it reaches no real model engine
        for number, (name, harm, words) in enumerate((("db.sqlite3", lambda path: path.write_bytes(b"synthetic garbage" * 500), "is damaged"), ("db.sqlite3", torn, "is damaged"),
                                  ("db.sqlite3", lambda path: path.write_bytes(b""), "missing or empty"), ("db.sqlite3", Path.unlink, "missing or empty"),
                                  ("config/native.env", Path.unlink, "own key is missing"), ("config/native.env", lambda path: path.write_bytes(bytes(80)), "own key is missing"))):
            backed_up = number % 2 == 1  # each kind of harm once with a backup on this PC and once without
            with self.subTest(name=name, words=words, backed_up=backed_up), TemporaryDirectory(prefix="alfred-damaged-synthetic-") as root:
                data = used_folder(root)
                path = data / name
                if backed_up:
                    for stamp in ("20260101T000000Z", "20260102T000000Z", "20260103T000000Z"):
                        (Path(root) / f"{data.name}-backups" / "nightly" / stamp).mkdir(parents=True)
                        if stamp != "20260103T000000Z":  # the newest one never finished its check
                            (Path(root) / f"{data.name}-backups" / "nightly" / stamp / "local-restore.json").write_text("{}")
                    (data / "artifacts" / "backup-key").mkdir()
                    (data / "artifacts" / "backup-key" / "backup.key").write_text("synthetic")
                harm(path)
                before = {file: file.read_bytes() for file in (data / "db.sqlite3", data / "config" / "native.env") if file.exists()}
                result = subprocess.run([sys.executable, alfred_native.__file__, "start", "--no-browser", "--port", "49125", "--data-dir", str(data)],
                                        capture_output=True, encoding="utf-8", env=environment, timeout=200)
                if result.returncode == 0:  # a failure of this test: do not leave that ALFRED running
                    subprocess.run([sys.executable, alfred_native.__file__, "stop", "--data-dir", str(data)], env=environment, timeout=200)
                self.assertEqual(result.returncode, 1, result.stdout)
                for text in (words, "changed and deleted nothing", str(path)):
                    self.assertIn(text, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual({file: file.read_bytes() for file in (data / "db.sqlite3", data / "config" / "native.env") if file.exists()}, before)
                if backed_up:
                    self.assertIn("20260102T000000Z' --key-file", result.stderr)
                    self.assertIn("O''Neil data-restored-20260102T000000Z'", result.stderr)
                    self.assertNotIn("20260103", result.stderr)
                else:
                    self.assertIn("Restore on a new PC after a loss", result.stderr)

    def test_the_restore_help_looks_where_backups_are_kept(self):
        from alfred_ai.services import auto_backup, backup_key
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"ALFRED_DATA_DIR": str(Path(directory) / "data")}):
            made = auto_backup.nightly_folder() / "20260102T000000Z"
            made.mkdir(parents=True)
            (made / "local-restore.json").write_text("{}")
            backup_key.key_path().parent.mkdir(parents=True)
            backup_key.key_path().write_text("synthetic")
            text = alfred_native.restore_help(Path(directory) / "data", Path(directory) / "data" / "db.sqlite3", "Synthetic problem.")
        self.assertIn(str(made), text)
        self.assertIn(str(backup_key.key_path().name), text)
        guide = (Path(__file__).resolve().parents[1] / "docs" / "BACKUP_AND_RESTORE.md").read_text(encoding="utf-8")
        self.assertIn("### Restore on a new PC after a loss", guide)

    def test_a_new_folder_and_a_busy_database_are_not_called_damaged(self):
        import sqlite3
        with TemporaryDirectory() as directory:
            data = Path(directory)
            alfred_native.check_database(data)  # a first start has no database yet
            (data / "db.sqlite3").touch()
            alfred_native.check_database(data)  # nor has one that was cut off before it made its tables
            opened = sqlite3.connect(data / "db.sqlite3")
            opened.executescript("CREATE TABLE ledger (amount TEXT); BEGIN EXCLUSIVE;")
            with patch.object(alfred_native.sqlite3, "connect", side_effect=lambda *a, connect=sqlite3.connect, **k: connect(*a, **{**k, "timeout": 0})):
                alfred_native.check_database(data)
            opened.close()

    def test_starting_while_the_last_one_still_stops_waits_and_starts(self):
        with TemporaryDirectory() as directory:
            data, started = Path(directory), []
            write_json(alfred_native.runtime_directory(data) / "runtime.json", {"status": "stopping"})
            def spawned(*_):
                started.append(1)
                return Mock(poll=Mock(return_value=0 if len(started) == 1 else None))  # the first meets the lock and leaves
            def asleep(_):
                write_json(alfred_native.runtime_directory(data) / "runtime.json", {"status": "stopped"})
            with patch.object(alfred_native, "spawn", side_effect=spawned), patch.object(alfred_native.time, "sleep", side_effect=asleep), \
                    patch.object(alfred_native, "running_state", side_effect=lambda _: {"port": 49124} if len(started) == 2 else None), \
                    patch.object(alfred_native.time, "monotonic", side_effect=range(0, 2000, 10)):
                self.assertEqual(alfred_native.start(data, 49124, False), 0)
            self.assertEqual(len(started), 2)


class NativeRuntimeBoundaryTests(SimpleTestCase):
    def test_listener_binds_this_computer_only(self):
        with patch('alfred_ai.services.native_web.socket.socket') as listener, patch('waitress.create_server'):
            create_native_server(lambda *_: [], 8123)
        listener.return_value.bind.assert_called_once_with(('127.0.0.1', 8123))

    def test_idle_browser_windows_do_not_keep_a_new_one_waiting(self):
        def hello(environ, start_response):
            start_response("200 OK", [("Content-Length", "2")])
            return [b"ok"]
        server = create_native_server(hello, 0)
        self.addCleanup(server.close)
        thread = threading.Thread(target=server.run, daemon=True); thread.start()
        def ask():
            line = socket.create_connection(("127.0.0.1", server.effective_port), timeout=5)
            self.addCleanup(line.close)
            line.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
            return line.recv(200)
        for _ in range(4 * 6 + 1):  # four windows, six kept-open connections each, then one more
            self.assertIn(b"200 OK", ask())

    def test_home_wifi_access_is_opt_in_and_answers_private_addresses_only(self):
        from alfred_ai.services.native_web import home_network_client, lan_addresses
        with override_settings(ALFRED_LAN_ACCESS=True), patch('alfred_ai.services.native_web.socket.socket') as listener, \
                patch('waitress.create_server') as create:
            create_native_server(lambda environ, start: [b'synthetic page'], 8123)
        listener.return_value.bind.assert_called_once_with(('0.0.0.0', 8123))
        guarded = create.call_args.args[0]
        for address, allowed in (('192.168.1.20', True), ('10.0.0.5', True), ('172.16.4.2', True), ('127.0.0.1', True),
                                 ('203.0.113.9', False), ('8.8.8.8', False), ('169.254.1.1', False), ('100.64.0.1', False),
                                 ('', False), ('not-an-address', False)):
            status = []
            body = guarded({'REMOTE_ADDR': address}, lambda code, headers: status.append(code))
            with self.subTest(address=address):
                self.assertEqual(body == [b'synthetic page'], allowed)
                self.assertEqual(status, [] if allowed else ['403 Forbidden'])
        self.assertFalse(home_network_client('0.0.0.0'))
        lookup = [(None, None, None, None, (a, 0)) for a in ('192.168.1.20', '127.0.0.1', '203.0.113.9', '169.254.3.3')]
        with patch('alfred_ai.services.native_web.socket.getaddrinfo', return_value=lookup):
            self.assertEqual(lan_addresses(), ['192.168.1.20'])
        with patch('alfred_ai.services.native_web.socket.getaddrinfo', side_effect=OSError('synthetic: no network')):
            self.assertEqual(lan_addresses(), [])

    def test_native_travel_fence_rejects_external_dns_connect_and_local_ollama(self):
        import subprocess
        import sys
        from scripts.verify_native_travel import isolated_environment, allowed_address
        self.assertTrue(allowed_address('127.0.0.1', 8046))
        self.assertTrue(allowed_address('::1', 8046))
        for host, port in (('example.invalid', 443), ('203.0.113.1', 443),
                           ('127.0.0.1', 11434), ('localhost', 11434), (None, None)):
            self.assertFalse(allowed_address(host, port))
        with TemporaryDirectory() as temporary, patch.dict(os.environ,
                {'OPENAI_API_KEY': 'synthetic-private-key', 'ALFRED_DATA_DIR': 'synthetic-operator-data'}):
            env = isolated_environment(Path(temporary))
            self.assertNotIn('OPENAI_API_KEY', env)
            self.assertNotIn('synthetic-operator-data', json.dumps(env))
            code = '''import socket
socket.getaddrinfo('0.0.0.0', 8080, type=socket.SOCK_STREAM)
for action in (lambda:socket.getaddrinfo('example.invalid',443),
               lambda:socket.gethostbyname('example.invalid'),
               lambda:socket.socket().bind(('0.0.0.0',0)),
               lambda:socket.create_connection(('203.0.113.1',443),timeout=.1),
               lambda:socket.create_connection(('127.0.0.1',11434),timeout=.1)):
    try: action()
    except PermissionError: continue
    raise AssertionError('Unfenced network boundary')
print('fence_pass')'''
            result = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), 'fence_pass')

    def test_dashboard_waits_for_one_explicit_quota_retry_within_existing_deadline(self):
        summary = {'current_month_net': 33000}
        success = Mock(status_code=200)
        success.json.return_value = {'summary': summary}
        session = Mock()
        session.get.side_effect = [Mock(status_code=429, headers={'Retry-After': '2'}), success]
        with patch('scripts.verify_native_runtime.time.sleep') as sleep, \
                patch('scripts.verify_native_runtime.time.monotonic', side_effect=[100, 101, 103]):
            self.assertEqual(runtime_dashboard(session, 'http://synthetic.invalid'), summary)
        sleep.assert_called_once_with(2)
        self.assertEqual([call.kwargs['timeout'] for call in session.get.call_args_list], [90, 87])
        success.raise_for_status.assert_called_once()

    def test_dashboard_rejects_unbounded_or_invalid_quota_waits(self):
        for header in ('', '0', '-1', '61', '1.5', 'nan', 'tomorrow', '9' * 100):
            with self.subTest(header=header), patch('scripts.verify_native_runtime.time.sleep') as sleep:
                session = Mock()
                session.get.return_value = Mock(status_code=429, headers={'Retry-After': header})
                with self.assertRaises(AssertionError):
                    runtime_dashboard(session, 'http://synthetic.invalid')
                sleep.assert_not_called()
                session.get.assert_called_once()

    def test_dashboard_keeps_http_and_response_contract_failures_visible(self):
        from requests.exceptions import HTTPError
        for code in (403, 500, 503):
            with self.subTest(code=code), patch('scripts.verify_native_runtime.time.sleep') as sleep:
                session = Mock()
                response = session.get.return_value = Mock(status_code=code)
                response.raise_for_status.side_effect = HTTPError('synthetic HTTP failure')
                with self.assertRaises(HTTPError):
                    runtime_dashboard(session, 'http://synthetic.invalid')
                sleep.assert_not_called()
                response.json.assert_not_called()
        session = Mock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = {'detail': 'unexpected response'}
        with self.assertRaises(AssertionError):
            runtime_dashboard(session, 'http://synthetic.invalid')

    def test_dashboard_does_not_hide_persistent_throttling_or_exhausted_deadline(self):
        from requests.exceptions import HTTPError
        session = Mock()
        limited = Mock(status_code=429, headers={'Retry-After': '1'})
        limited.raise_for_status.side_effect = HTTPError('synthetic repeated quota')
        session.get.return_value = limited
        with patch('scripts.verify_native_runtime.time.sleep'), self.assertRaises(HTTPError):
            runtime_dashboard(session, 'http://synthetic.invalid')
        self.assertEqual(session.get.call_count, 2)
        with patch('scripts.verify_native_runtime.time.monotonic', side_effect=[100, 190]), \
                patch('scripts.verify_native_runtime.time.sleep') as sleep, self.assertRaises(AssertionError):
            runtime_dashboard(session, 'http://synthetic.invalid')
        sleep.assert_not_called()
        session.reset_mock()
        with patch('scripts.verify_native_runtime.time.monotonic', side_effect=[100, 101, 191]), \
                patch('scripts.verify_native_runtime.time.sleep'), self.assertRaises(AssertionError):
            runtime_dashboard(session, 'http://synthetic.invalid')
        session.get.assert_called_once()

    def test_runtime_status_write_survives_a_brief_windows_reader_lock(self):
        with TemporaryDirectory(prefix='alfred-status-synthetic-') as directory:
            path=Path(directory)/'runtime.json'; path.write_text('{"status":"stopping"}',encoding='utf-8')
            reader=path.open('r',encoding='utf-8')
            release=threading.Timer(0.1,reader.close); release.start()
            try: write_json(path,{'status':'stopped'})
            finally: release.join(); reader.close()
            self.assertEqual(json.loads(path.read_text()),{'status':'stopped'})

    def test_persistent_status_permission_failure_is_bounded_and_preserves_previous_state(self):
        with TemporaryDirectory(prefix='alfred-status-synthetic-') as directory:
            path=Path(directory)/'runtime.json'; path.write_text('{"status":"stopping"}',encoding='utf-8')
            with patch('alfred_native.os.replace',side_effect=PermissionError('synthetic denied')) as replace,patch('alfred_native.time.sleep') as pause:
                with self.assertRaises(PermissionError): write_json(path,{'status':'stopped'})
            self.assertLessEqual(replace.call_count,10)
            self.assertLessEqual(sum(call.args[0] for call in pause.call_args_list),2)
            self.assertEqual(json.loads(path.read_text()),{'status':'stopping'})
            self.assertEqual(len(list(Path(directory).glob('*.tmp'))),1)

    def test_unexpected_status_write_failure_is_not_retried_or_hidden(self):
        with TemporaryDirectory(prefix='alfred-status-synthetic-') as directory:
            with patch('alfred_native.os.replace',side_effect=OSError('synthetic disk failure')),patch('alfred_native.time.sleep') as pause:
                with self.assertRaises(OSError): write_json(Path(directory)/'runtime.json',{'status':'stopped'})
                pause.assert_not_called()

    def test_listener_refuses_an_occupied_port(self):
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen(1)
            with self.assertRaises(OSError):
                create_native_server(lambda *_: [], occupied.getsockname()[1])

    def test_process_monitor_recognizes_its_own_process(self):
        self.assertTrue(parent_is_running(os.getpid()))
        self.assertFalse(parent_is_running(2147483647))

    def test_singleton_lock_releases_after_exit(self):
        with TemporaryDirectory() as directory:
            data = Path(directory)
            with InstanceLock(data):
                with self.assertRaises(OSError):
                    with InstanceLock(data):
                        self.fail("A second supervisor acquired the same data folder")
            with InstanceLock(data):
                pass

    def test_stop_waits_for_both_locks_after_stopped_status_is_published(self):
        for finishing_worker in (False, True):
            with self.subTest(worker=finishing_worker), TemporaryDirectory() as directory:
                data = Path(directory)
                supervisor = InstanceLock(data); supervisor.__enter__()
                worker = InstanceLock(data, "worker.lock") if finishing_worker else None
                if worker:
                    worker.__enter__()
                releases = []
                def finish(_):
                    releases.append(True)
                    if len(releases) == 1:
                        supervisor.__exit__()
                    elif worker:
                        worker.__exit__()
                states = [{"status": "running", "instance": "synthetic"}] + [{"status": "stopped"}] * 3
                try:
                    with patch("alfred_native.read_state", side_effect=states), \
                         patch("alfred_native.time.monotonic", side_effect=[0, 0, 1, 2, 121]), \
                         patch("alfred_native.time.sleep", side_effect=finish) as pause:
                        self.assertEqual(stop(data), 0)
                        self.assertEqual(pause.call_count, 2 if worker else 1)
                finally:
                    supervisor.__exit__()
                    if worker:
                        worker.__exit__()

    def test_stop_does_not_claim_success_when_stopped_state_still_has_a_writer(self):
        with TemporaryDirectory() as directory:
            data = Path(directory)
            with InstanceLock(data), \
                 patch("alfred_native.read_state", side_effect=[
                     {"status": "running", "instance": "synthetic"}, {"status": "stopped"}]), \
                 patch("alfred_native.time.monotonic", side_effect=[0, 0, 121]), \
                 patch("alfred_native.time.sleep"):
                self.assertEqual(stop(data), 1)

    def test_explicit_data_folder_wins_over_environment(self):
        with patch.dict(os.environ, {"ALFRED_DATA_DIR": "wrong-folder"}):
            self.assertEqual(data_directory("chosen-folder"), Path("chosen-folder").resolve())

    def test_packaged_ocr_uses_worker_entry_point(self):
        with patch("sys.frozen", True, create=True):
            result = ocr_command("document", "do not execute arbitrary source", "sample.pdf", 2)
        self.assertEqual(result[1:], ["--ocr-worker", "document", "sample.pdf", "2"])

    def test_email_tokens_survive_native_secret_rotation(self):
        with override_settings(SECRET_KEY="previous-key", SECRET_KEY_FALLBACKS=[]):
            token = _encrypt_token("synthetic-email-token")
        with override_settings(SECRET_KEY="new-native-key", SECRET_KEY_FALLBACKS=["previous-key"]):
            self.assertEqual(_decrypt_token(token), "synthetic-email-token")
            new_token = _encrypt_token("new-token")
        with override_settings(SECRET_KEY="new-native-key", SECRET_KEY_FALLBACKS=[]):
            self.assertEqual(_decrypt_token(new_token), "new-token")

    def test_a_worker_that_stops_at_once_is_started_again_and_a_dead_one_is_explained(self):
        """Audit 2026-12-22 (W10): ALFRED waited 90 seconds for a worker that had already stopped."""
        stopped, alive, answers = Mock(), Mock(), iter([None, None, {"probe_id": "one"}])
        stopped.poll.return_value, alive.poll.return_value = 0, None
        respawn = Mock(return_value=alive)
        result = alfred_native.first_answer(Mock(get=lambda: next(answers)), stopped, respawn, pause=0)
        self.assertEqual(result, ({"probe_id": "one"}, alive))
        respawn.assert_called_once_with()
        with self.assertRaisesRegex(alfred_native.StartRefused, "worker.log"):
            alfred_native.first_answer(Mock(get=lambda: None), alive, respawn, seconds=0)
        busy = Mock(get=Mock(side_effect=[sqlite3.OperationalError("database is locked"), {"probe_id": "two"}]))
        self.assertEqual(alfred_native.first_answer(busy, alive, respawn), ({"probe_id": "two"}, alive))
