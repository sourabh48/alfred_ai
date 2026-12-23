"""Real Authenticode, signtool and Inno Setup checks with a throwaway certificate; tests/test_windows_signing_rules.py has the rest."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scripts import windows_signing as signing
from tests.test_windows_signing_rules import tiny_pe


@unittest.skipUnless(os.name == "nt" and os.environ.get("ALFRED_SIGNING_E2E") == "1",
                     "Set ALFRED_SIGNING_E2E=1 to use real Authenticode and Inno Setup with a throwaway certificate")
class RealAuthenticodeTests(unittest.TestCase):
    """Real PowerShell signatures made with an untrusted certificate, deleted afterwards. Nothing signed here is executed."""
    iscc = Path(os.environ.get("ALFRED_ISCC", "F:/ALFRED-tools/InnoSetup/ISCC.exe"))
    subject = "CN=ALFRED SYNTHETIC TEST NOT TRUSTED"

    @staticmethod
    def powershell(script):
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, text=True, errors="replace", timeout=120)
        if result.returncode:
            raise AssertionError(result.stderr[-1000:])
        return result.stdout.strip()

    @classmethod
    def setUpClass(cls):
        cls.thumbprint = cls.powershell(
            f"(New-SelfSignedCertificate -Subject '{cls.subject}' -Type CodeSigningCert -CertStoreLocation Cert:\\CurrentUser\\My "
            "-KeyAlgorithm RSA -KeyLength 3072 -HashAlgorithm SHA256 -NotAfter (Get-Date).AddDays(1)).Thumbprint")

    @classmethod
    def tearDownClass(cls):
        cls.powershell(f"Remove-Item Cert:\\CurrentUser\\My\\{cls.thumbprint} -DeleteKey")

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.identity = {"publisher_subject": self.subject, "certificate_sha1": self.thumbprint}

    def sign(self, path):
        status = self.powershell(f"(Set-AuthenticodeSignature -LiteralPath '{path}' -HashAlgorithm SHA256 "
                                 f"-Certificate (Get-Item Cert:\\CurrentUser\\My\\{self.thumbprint})).Status")
        self.assertNotEqual(status, "NotSigned")

    def test_real_statuses_reject_unsigned_untrusted_and_tampered_files(self):
        path = self.work / "app.exe"
        path.write_bytes(tiny_pe())
        record = signing.inspect_signatures([path])[str(path)]
        self.assertEqual(record["status"], "NotSigned")
        self.assertIsNone(record["thumbprint"])
        self.sign(path)
        record = signing.inspect_signatures([path])[str(path)]
        self.assertEqual(record["thumbprint"], self.thumbprint)
        self.assertEqual(record["subject"], self.subject)
        self.assertIn(signing.CODE_SIGNING_EKU, record["ekus"])
        problems = signing.signature_problems(record, self.identity)
        self.assertTrue(any("signature status" in problem for problem in problems), "a self-signed chain must not pass")
        self.assertIn("signature has no timestamp", problems)
        data = bytearray(path.read_bytes())
        data[0x300] ^= 0xFF
        path.write_bytes(data)
        self.assertEqual(signing.inspect_signatures([path])[str(path)]["status"], "HashMismatch")

    def test_real_certificate_preflight_refuses_a_self_signed_certificate(self):
        record = signing.inspect_certificate(self.identity)
        self.assertTrue(record["has_private_key"])
        problems = signing.certificate_problems(record, self.identity)
        self.assertIn("certificate is self-signed", problems)
        self.assertTrue(any("chain failed" in problem for problem in problems))

    @unittest.skipUnless(os.environ.get("ALFRED_SIGNTOOL"), "Set ALFRED_SIGNTOOL to use real signtool.exe")
    def test_real_signtool_results(self):
        tool = os.environ["ALFRED_SIGNTOOL"]
        config = {**self.identity, "provider": "certificate_store", "signtool": tool,
                  "timestamp_url": "http://127.0.0.1:9/rfc3161"}
        self.assertTrue(signing.normalized_subject(signing.inspect_signatures([tool])[tool]["subject"]).endswith(signing.MICROSOFT_PUBLISHER))
        problems, timestamp = signing.signtool_verification(tool, tool)
        self.assertEqual(problems, [], "a trusted, timestamped Microsoft file must parse cleanly")
        self.assertTrue(timestamp)
        path = self.work / "app.exe"
        path.write_bytes(tiny_pe())
        self.assertIn("signtool found no timestamp", signing.signtool_verification(tool, path)[0])
        with mock.patch.object(signing.time, "sleep"), self.assertRaisesRegex(signing.SigningError, "timestamp server"):
            signing.sign_file(config, path)
        self.assertEqual(signing.inspect_signatures([path])[str(path)]["status"], "NotSigned", "a failed timestamp leaves no signature")
        with self.assertRaisesRegex(signing.SigningError, "No certificates"):
            signing.sign_file({**config, "certificate_sha1": "0" * 40}, path, attempts=1)
        if url := os.environ.get("ALFRED_TEST_TIMESTAMP_URL"):  # Online: sends only a synthetic file's hash.
            signing.sign_file({**config, "timestamp_url": url}, path)
            record = signing.inspect_signatures([path])[str(path)]
            self.assertTrue(record["timestamp_subject"])
            self.assertEqual(signing.signature_problems(record, self.identity), ["signature status is UnknownError"],
                             "only the untrusted test root may fail")
            self.assertEqual(signing.signtool_verification(tool, path)[0], ["signtool verify exit code 1"])
            data = bytearray(path.read_bytes())
            data[0x300] ^= 0xFF
            path.write_bytes(data)
            self.assertEqual(signing.inspect_signatures([path])[str(path)]["status"], "HashMismatch")

    @unittest.skipUnless(iscc.is_file(), "Inno Setup compiler is not available")
    def test_real_inno_script_signs_uninstaller_and_setup_and_signcheck_blocks_unsigned(self):
        callback = self.work / "callback.py"
        calls = self.work / "calls.jsonl"
        callback.write_text(
            "import json, subprocess, sys\n"
            f"script = \"Set-AuthenticodeSignature -LiteralPath '\" + sys.argv[1] + \"' -HashAlgorithm SHA256 -Certificate (Get-Item Cert:\\\\CurrentUser\\\\My\\\\{self.thumbprint}) | Out-Null\"\n"
            "result = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script])\n"
            f"open(r'{calls}', 'a').write(json.dumps(sys.argv[1]) + '\\n')\n"
            "sys.exit(result.returncode)\n", encoding="utf-8")
        bundle, out = self.work / "bundle", self.work / "out"
        (bundle / "_internal").mkdir(parents=True)
        (bundle / "_internal/data.txt").write_text("synthetic", encoding="ascii")
        for name in signing.OWNED:
            (bundle / name).write_bytes(tiny_pe())
        tool = f"/Salfredsign=$q{sys.executable}$q -I $q{callback}$q $f"

        def compile_release():
            return subprocess.run([str(self.iscc), "/Q", f"/DBundleDir={bundle}", f"/DReleaseDir={out}", "/DAlfredReleaseSigned=1", tool,
                                   str(signing.ROOT / "packaging/ALFRED.iss")], capture_output=True, text=True, errors="replace", timeout=300)

        refused = compile_release()
        self.assertNotEqual(refused.returncode, 0, "signcheck must refuse unsigned ALFRED executables")
        self.assertIn("ALFRED.exe", refused.stdout + refused.stderr)
        self.assertIn("sign", (refused.stdout + refused.stderr).lower())
        self.assertFalse((out / signing.SETUP).exists())
        calls.unlink(missing_ok=True)
        for name in signing.OWNED:
            self.sign(bundle / name)
        result = compile_release()
        self.assertEqual(result.returncode, 0, result.stdout[-800:] + result.stderr[-800:])
        names = [Path(json.loads(line)).name for line in calls.read_text(encoding="utf-8").splitlines()]
        self.assertIn("uninst.e32.tmp", names)
        self.assertEqual(names[-1], signing.SETUP)
        setup = signing.inspect_signatures([out / signing.SETUP])[str(out / signing.SETUP)]
        self.assertEqual(setup["thumbprint"], self.thumbprint)
        self.assertEqual(setup["type"], "Authenticode")

    def test_real_smart_app_control_script_refuses_this_development_pc(self):
        kit = self.work / "kit"
        kit.mkdir()
        script = signing.ROOT / "scripts/verify_smart_app_control.ps1"
        (kit / script.name).write_bytes(script.read_bytes())
        guid = self.powershell("(Get-ItemProperty -LiteralPath 'HKLM:\\SOFTWARE\\Microsoft\\Cryptography' -Name MachineGuid).MachineGuid")
        import hashlib
        (kit / "acceptance-manifest.json").write_text(json.dumps(
            {"development_machine_fingerprint": hashlib.sha256(guid.encode()).hexdigest()}), encoding="utf-8")
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                 f"& '{kit / script.name}' -Phase Uninstall -EvidenceDirectory '{self.work / 'evidence'}'"],
                                capture_output=True, text=True, errors="replace", timeout=120)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("separate clean PC", (result.stdout + result.stderr).replace("\n", " "))
        self.assertFalse((self.work / "evidence").exists())


if __name__ == "__main__":
    unittest.main()
