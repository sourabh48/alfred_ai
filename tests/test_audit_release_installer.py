"""Audit 2026-12-30, REL-01, REL-02 and REL-07: how Setup decides whether ALFRED runs, and where an installed ALFRED finds its
phone-link helper. No installer runs here; scripts/verify_windows_installer.py proves the real one on a separate Windows account."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import types
import unittest
from unittest.mock import patch

from alfred_ai.services import alfred_link

ROOT = Path(__file__).resolve().parents[1]


class SetupTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_a_running_program_cannot_be_opened_for_writing_and_a_stopped_one_can(self):
        """The rule Setup relies on: it holds for any data folder, and for a program that cannot run."""
        with TemporaryDirectory(prefix="alfred-setup-") as folder:
            program = Path(folder) / "ALFRED.exe"
            shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32" / "ping.exe", program)
            running = subprocess.Popen([program, "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                with self.assertRaises(PermissionError):
                    program.open("r+b").close()
            finally:
                running.kill()
                running.wait()
            for _ in range(20):
                try:
                    program.open("r+b").close()
                    break
                except PermissionError:
                    time.sleep(0.1)
            else:
                self.fail("a stopped program still looks as if it runs")

    def test_setup_decides_from_what_runs_and_not_from_the_answer_of_stop(self):
        code = (ROOT / "packaging" / "ALFRED.iss").read_text(encoding="utf-8").split("[Code]", 1)[1]
        stop = code.split("function StopAlfred", 1)[1].split("\nend;", 1)[0]
        self.assertNotIn("ExitCode = 0", stop)
        self.assertEqual(re.findall(r"IsRunning\('(.+?)'\)", stop), ["ALFRED.exe", "ALFRED Launcher.exe", "_internal\\alfred-link.exe"])
        self.assertEqual(code.count("if not StopAlfred then"), 2)  # update and uninstall


class LinkHelperTests(unittest.TestCase):
    def test_an_installed_alfred_looks_for_the_helper_where_the_build_puts_it(self):
        lists = {}

        class Collected(Exception):
            pass

        def analysis(_scripts, **given):
            lists.update(given)
            raise Collected
        hooks = types.SimpleNamespace(collect_all=lambda _: ([], [], []), collect_data_files=lambda *_, **__: [],
                                      collect_submodules=lambda *_, **__: [], copy_metadata=lambda _: [])
        spec = ROOT / "packaging" / "ALFRED.spec"
        names = {"PyInstaller": types.ModuleType("PyInstaller"), "PyInstaller.utils": types.ModuleType("PyInstaller.utils"), "PyInstaller.utils.hooks": hooks}
        helper = Path("C:/synthetic/alfred-link.exe")
        with patch.dict(sys.modules, names), patch.dict(os.environ), patch.object(sys, "path", list(sys.path)), \
                patch("scripts.package_windows_release.source_identity"), patch("scripts.build_alfred_link.build", return_value=helper):
            os.environ.pop("ALFRED_BUNDLE_KEYS_FROM", None)
            os.environ.pop("ALFRED_LINK_COMMAND", None)
            with self.assertRaises(Collected):
                exec(compile(spec.read_text(encoding="utf-8"), str(spec), "exec"), {"SPECPATH": str(spec.parent), "Analysis": analysis})
            packed, = [Path(target) / Path(source).name for source, target in lists["binaries"] if Path(source).name == helper.name]
            internal = Path("C:/synthetic/Programs/ALFRED/_internal")  # PyInstaller puts every binary under this folder
            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "_MEIPASS", str(internal), create=True), \
                    patch.object(sys, "executable", str(internal.parent / "ALFRED.exe")):
                self.assertEqual(Path(alfred_link.command()[0]), internal / packed)
