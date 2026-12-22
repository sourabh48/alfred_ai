"""Tray actions must follow the selected runtime and preserve graceful shutdown."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from alfred_tray import NativeTray, open_app_window, start_tray


class NativeTrayTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.stop = Mock()
        self.record = Mock()
        self.tray = NativeTray(self.root, "test-instance", 8013, self.root, self.stop, self.record)

    def test_open_uses_actual_selected_port(self):
        with patch("alfred_tray.threading.Thread") as thread:
            self.tray.open_workspace()
            self.assertEqual(thread.call_args.kwargs["args"], ("http://127.0.0.1:8013/",))
            thread.return_value.start.assert_called_once()

    def test_workspace_opens_in_an_edge_app_window_and_falls_back_to_the_browser(self):
        """Owner 2026-12-17: its own window without tabs or address bar; the default browser when Edge is missing or fails."""
        edge = self.root / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        edge.parent.mkdir(parents=True)
        edge.write_bytes(b"")
        with patch("alfred_tray.os.name", "nt"), patch.dict("alfred_tray.os.environ", {"ProgramFiles(x86)": str(self.root)}, clear=True), \
                patch("alfred_tray._focus_open_window", return_value=False), \
                patch("alfred_tray.subprocess.Popen") as popen, patch("alfred_tray.webbrowser.open") as browser:
            self.assertTrue(open_app_window("http://127.0.0.1:8013/"))
            popen.assert_called_once_with([str(edge), "--app=http://127.0.0.1:8013/"], close_fds=True)
            browser.assert_not_called()
            popen.side_effect = OSError("blocked")
            with self.assertLogs(level="ERROR"):
                self.assertFalse(open_app_window("http://127.0.0.1:8013/"))
            browser.assert_called_once_with("http://127.0.0.1:8013/")
        with patch("alfred_tray.os.name", "nt"), patch.dict("alfred_tray.os.environ", {}, clear=True), \
                patch("alfred_tray._focus_open_window", return_value=False), \
                patch("alfred_tray.subprocess.Popen") as popen, patch("alfred_tray.webbrowser.open") as browser:
            self.assertFalse(open_app_window("http://127.0.0.1:8013/"))
            popen.assert_not_called()
            browser.assert_called_once()

    def test_an_installed_app_is_opened_instead_of_a_plain_window(self):
        """The id is Edge's own for http://localhost:8000/; another port is another app, so it stays a plain window."""
        edge = self.root / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        edge.parent.mkdir(parents=True)
        edge.write_bytes(b"")
        app = "fkjkjjjmlkjnchecijdkfolgdhilkejl"
        (self.root / "Microsoft" / "Edge" / "User Data" / "Profile 1" / "Web Applications" / f"_crx_{app}").mkdir(parents=True)
        with patch("alfred_tray.os.name", "nt"), patch.dict("alfred_tray.os.environ", {"LOCALAPPDATA": str(self.root)}, clear=True), \
                patch("alfred_tray._focus_open_window", return_value=False), patch("alfred_tray.subprocess.Popen") as popen:
            self.assertTrue(open_app_window("http://127.0.0.1:8000/"))
            self.assertTrue(open_app_window("http://127.0.0.1:8013/"))
        self.assertEqual([call.args[0][1:] for call in popen.call_args_list],
                         [["--profile-directory=Profile 1", f"--app-id={app}"], ["--app=http://127.0.0.1:8013/"]])

    def test_opening_again_brings_the_open_window_forward_instead_of_a_second_copy(self):
        """Owner 2026-12-22: two ALFRED windows opened side by side; an open one is reused."""
        with patch("alfred_tray._focus_open_window", return_value=True), \
                patch("alfred_tray.subprocess.Popen") as popen, patch("alfred_tray.webbrowser.open") as browser:
            self.assertTrue(open_app_window("http://127.0.0.1:8013/"))
        popen.assert_not_called()
        browser.assert_not_called()

    def test_stop_requests_graceful_shutdown_once_and_keeps_icon_until_complete(self):
        self.tray.icon = Mock(visible=True)
        self.tray.request_stop()
        self.tray.request_stop()
        self.stop.assert_called_once()
        self.tray.icon.stop.assert_not_called()
        self.assertTrue(self.tray.stopping)
        self.assertEqual(self.record.call_args.args[0]["status"], "stopping")
        with patch("alfred_tray.threading.Thread") as thread:
            self.tray.open_workspace()
            thread.assert_not_called()

    def test_guide_opens_bundled_local_html(self):
        guide = self.root / "guide" / "index.html"
        guide.parent.mkdir()
        guide.write_text("installation instructions")
        with patch("alfred_tray.webbrowser.open") as browser:
            self.tray.open_guide()
        browser.assert_called_once_with(guide.resolve().as_uri())

    def test_data_folder_action_preserves_spaces(self):
        with patch("alfred_tray.os.startfile", create=True) as open_folder:
            self.tray.open_data()
        open_folder.assert_called_once_with(str(self.root))

    def test_shutdown_ui_failure_does_not_prevent_application_shutdown(self):
        self.tray.icon = Mock(visible=True)
        self.tray.icon.update_menu.side_effect = OSError("shell unavailable")
        self.tray.icon.stop.side_effect = OSError("shell unavailable")
        self.tray.ready.set()
        with self.assertLogs(level="ERROR"):
            self.tray.request_stop()
            self.tray.close()
        self.stop.assert_called_once()
        self.assertEqual(self.record.call_args.args[0]["status"], "stopped")

    def test_no_tray_mode_does_not_launch_a_desktop_thread(self):
        with patch.dict("alfred_tray.os.environ", {"ALFRED_NO_TRAY": "1"}), \
             patch("alfred_tray.NativeTray") as tray_class:
            self.assertIsNone(start_tray(self.root, {}, self.root, self.stop, self.record))
        tray_class.assert_not_called()

    def test_close_during_startup_never_leaves_an_icon(self):
        icon = Mock()
        self.tray.closing.set()
        self.tray._setup(icon)
        icon.stop.assert_called_once()
        self.record.assert_not_called()
        self.assertTrue(self.tray.ready.is_set())
