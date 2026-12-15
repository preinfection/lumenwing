import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))
import arm64_native_tools as native
from arm64_native_tools import explicit_modules


class NativeSwiftRouting(unittest.TestCase):
    def keep_apple(self, arg):
        kernel = SimpleNamespace(host_path=lambda path: path)
        return explicit_modules(kernel, ["swift-frontend", "-frontend", arg])

    def test_explicit_assignment_and_relative_path(self):
        self.assertTrue(self.keep_apple("-explicit-swift-module-map-file=/var/tmp/modules.json"))
        self.assertTrue(self.keep_apple("@relative.rsp"))
        self.assertFalse(self.keep_apple("-emit-object"))

    def test_ambiguous_response_contents(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "args.rsp"
            for data in (b"@nested", b"\xff", b"'" , b" "*1048577,
                         b"\xef\xbb\xbf-disable-implicit-swift-modules"):
                path.write_bytes(data)
                self.assertTrue(self.keep_apple("@" + str(path)))
            path.write_text('-c "two words.swift"')
            self.assertFalse(self.keep_apple("@" + str(path)))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX required")
    def test_fifo_is_never_read(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "args.pipe"
            os.mkfifo(path)
            self.assertTrue(self.keep_apple("@" + str(path)))


class IndexJobs(unittest.TestCase):
    """The editor's index jobs go to Apple's compiler at once; every other job is routed as before."""
    TOOL = "/X.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin/swift-frontend"
    # The option names are the ones the native compiler rejected in the live run on 2026-12-13.
    INDEX = ["swiftc", "-Xfrontend", "-serialize-debugging-options", "-working-directory", "/var/root/dev/Hello",
             "-index-file", "-index-file-path", "/var/root/dev/Hello/Checks.swift", "-index-store-path", "/i", "Checks.swift"]

    def route(self, argv, returncode=0, stderr=b""):
        """(what run() returned or the exit code it reported, native command lines, log rows)"""
        started = []; ended = []

        class Reported(Exception): pass

        def popen(command, **options):
            started.append(command)
            return SimpleNamespace(communicate=lambda: (b"", stderr), returncode=returncode)

        def report_and_exit(code, result=None):
            ended.append(code); raise Reported

        kernel = SimpleNamespace(host_path=lambda path: path, files={}, working_directory="/")
        process = SimpleNamespace(kernel=kernel, report_and_exit=report_and_exit)
        request = SimpleNamespace(host_path=self.TOOL, argv=list(argv), env={})
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "log"
            with mock.patch.dict(os.environ, LUMENWING_NATIVE_TOOLS="1", LUMENWING_TOOL_CACHE="", LUMENWING_NATIVE_TOOLS_LOG=str(log),
                                 LUMENWING_NATIVE_TOOLS_FALLBACK="1"), \
                    mock.patch.object(native, "native_for", lambda path: "/native/swift-frontend"), \
                    mock.patch.object(native.subprocess, "Popen", popen):
                try: ended.append(native.run(process, request))
                except Reported: pass
            rows = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(request.argv, list(argv))  # what Apple's compiler is then given
        return ended[0], started, rows

    def test_index_job_starts_no_native_compiler(self):
        for argv in (self.INDEX, ["swiftc", "-index-file", "a.swift"], ["swiftc", "-index-file-path", "a.swift", "a.swift"]):
            ended, started, rows = self.route(argv)
            self.assertEqual((ended, started), (False, []))
            self.assertEqual([(row["skipped"], row["argv"]) for row in rows], [("index job", argv[1:])])

    def test_compiles_that_write_index_data_stay_native(self):
        for argv in (["swift-frontend", "-frontend", "-c", "a.swift", "-index-store-path", "/i", "-index-system-modules"],
                     ["swift-frontend", "-frontend", "-emit-module", "a.swift"],
                     ["swift-frontend", "-frontend", "-c", "/src/-index-file/a.swift"]):
            ended, started, rows = self.route(argv)
            self.assertEqual((ended, len(started)), (0, 1))
            self.assertEqual(started[0][1:len(argv)], argv[1:])
            self.assertNotIn("skipped", rows[0])

    def test_explicit_modules_keep_their_reason(self):
        ended, started, rows = self.route(["swift-frontend", "-emit-pcm", "-index-file"])
        self.assertEqual((ended, started, rows[0]["skipped"]), (False, [], "explicit modules"))

    def test_other_unknown_arguments_still_fall_back(self):
        ended, started, rows = self.route(["swift-frontend", "-frontend", "-new-option"], 1, b"error: unknown argument: '-new-option'")
        self.assertEqual((ended, len(started), rows[0]["fallback"]), (False, 1, True))


if __name__ == "__main__":
    unittest.main()
