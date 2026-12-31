# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline behavioral tests. Add --upstream to verify the actual pinned package."""
import importlib.util
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
spec = importlib.util.spec_from_file_location("kvm_fex", ASSETS / "kvm_fex.py")
fex = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
spec.loader.exec_module(fex)
LIVE = "--upstream" in sys.argv


class FEX(unittest.TestCase):
    def test_package(self):
        self.assertEqual(fex.package("hello"), "hello:amd64")
        self.assertEqual(fex.package("libstdc++6:amd64"), "libstdc++6:amd64")
        for bad in ("", "-o", "../hello.deb", "hello:all", "hello:arm64", "hello-", "hello+",
                    "hello=1", "foo?bar", "foo bar", "foo\n", "foo/stable", "hello;id", "a"*129):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fex.package(bad)

    def test_native_protection(self):
        fex.validate_plan("Inst libc6:amd64 (2.41 Debian:13 [amd64])")
        for bad in ("Remv sudo [1]", "Purg coreutils [1]", "Inst libfoo [1] (2 Debian:13 [arm64])",
                    "Inst libfoo [1] (2 Debian:13 [all])"):
            with self.subTest(bad=bad), patch.object(fex.sp, "check_output", return_value=bad), \
                    patch.object(fex.sp, "run") as run:
                with self.assertRaises(ValueError):
                    fex.install(["hello:amd64"])
                run.assert_not_called()

    def test_exact_match(self):
        for record in ("Package: hello\nArchitecture: arm64", "Package: hello\nArchitecture: all",
                       "Package: he1lo\nArchitecture: amd64"):
            with patch.object(fex.sp, "check_output", return_value=record), self.assertRaises(ValueError):
                fex.check_candidate("he.lo:amd64" if "he1lo" in record else "hello:amd64")
        with patch.object(fex.sp, "check_output", return_value="Package: hello\nArchitecture: amd64"):
            fex.check_candidate("hello:amd64")

    def test_verify_installed_architecture(self):
        for result, expected in (("installed arm64 hello", False), ("installed amd64 hello", True),
                                 ("config-files amd64 hello", False), ("installed amd64 HELLO", False)):
            with self.subTest(result=result), patch.object(fex.sp, "run", return_value=
                    subprocess.CompletedProcess([], 0, stdout=result)):
                self.assertEqual(fex.installed("hello:amd64"), expected)

    def test_fetch_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            for data in (b"", bytes(fex.SIZE), bytes(fex.SIZE + 1)):
                stream = BytesIO(data)
                stream.geturl = lambda: fex.URLS[0]
                dest = Path(tmp) / "runtime"
                with patch.object(fex.urllib.request, "urlopen", return_value=stream), \
                        patch.object(fex, "RUNTIME", dest), patch.object(fex.sp, "run") as extract:
                    with self.assertRaises(ValueError):
                        fex.provision()
                    extract.assert_not_called()
                    self.assertFalse(dest.exists())

    def test_rule(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(fex, "HANDLER", Path(tmp) / "FEX-x86_64"):
            self.assertFalse(fex.active())
            rule = fex.rule().strip()
            self.assertTrue(rule.endswith(":POF"))
            self.assertIn("FEX-x86_64:M:0:", rule)
            fields = ("enabled\ninterpreter " + str(fex.RUNTIME) + "/FEX\nflags: POF\noffset 0\n"
                      "magic 7f454c4602010100000000000000000002003e00\n"
                      "mask fffffffffffefe00000000fffffffffffeffffff\n")
            fex.HANDLER.write_text(fields)
            self.assertTrue(fex.active())
            fex.HANDLER.write_text(fields.replace("POF", "POCF"))
            self.assertFalse(fex.active())

    def test_run_without_privileges(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(fex, "runtime_ready"), \
                patch.object(fex.os, "execv") as execv, patch.dict(fex.os.environ):
            program = Path(tmp) / "hello"
            program.write_bytes(fex.MAGIC)
            program.chmod(0o755)
            args = [str(program), "filename with spaces", "$(date)"]
            with patch.object(fex.os, "geteuid", return_value=0), self.assertRaises(ValueError):
                fex.run(args)
            with patch.object(fex.os, "geteuid", return_value=11001):
                program.write_bytes(fex.MAGIC[:-2] + b"\xb7\x00")  # EM_AARCH64
                with self.assertRaises(ValueError):
                    fex.run(args)
                execv.assert_not_called()
                program.write_bytes(fex.MAGIC[:16] + b"\x03" + fex.MAGIC[17:])  # PIE
                fex.run(args)
                execv.assert_called_once_with(str(program), args)

    @unittest.skipUnless(LIVE, "requires network and dpkg-deb")
    def test_upstream_runtime(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(fex, "RUNTIME", Path(tmp) / fex.BUILD):
            fex.provision()
            self.assertTrue(fex.verified(fex.RUNTIME))
            self.assertIn("MIT", (fex.RUNTIME / "copyright").read_text())
            with patch.object(fex, "fetch") as fetch:
                fex.provision()
                fetch.assert_not_called()
            (fex.RUNTIME / "FEX").write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                fex.provision()


if __name__ == "__main__":
    subprocess.run(["sh", "-n", ASSETS / "kvm_fex.sh"], check=True)
    unittest.main(argv=[sys.argv[0]])
