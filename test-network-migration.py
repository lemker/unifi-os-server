"""Exercise the two relevant entrypoint blocks on Linux with disposable files.

Run from a trusted project checkout with python3 test-network-migration.py.
Only the Network data move and system_ip setup run. No Docker or root needed.
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


def entrypoint_blocks():
    src = Path("uos-entrypoint.sh").read_text(encoding="utf-8")

    def section(start, end):
        pos = src.index(start)
        return src[pos:src.index(end, pos)]

    code = section("# Move UniFi Network data", "# Migration to Trixie")
    # Stop at the outer fi. Further setup hooks are unrelated to migration.
    start = src.index("# Set UOS_SYSTEM_IP")
    end = "\nfi\n"
    code += src[start:src.index(end, start) + len(end)]
    # Redirect the two trees, skip ownership changes, and avoid a system-wide sync.
    code = code.replace("/var/lib/unifi", "./old").replace("/data/unifi", "./new")
    code = code.replace("install -d -o unifi -g unifi", "mkdir -p")
    code = code.replace("chown unifi:unifi", ":")
    if re.search(r"""(?:^|[\s"'=])/[A-Za-z0-9_.-]""", code, re.MULTILINE):
        raise ValueError("Unexpected absolute path in entrypoint fixture")
    return "sync() { return 0; }\n", code


class NetworkMigration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.old = self.root / "old/db/example"
        self.new = self.root / "new/data/db/example"
        self.props = self.root / "new/data/system.properties"
        self.temp = self.root / "new/data.migrating"
        self.old.parent.mkdir(parents=True)
        self.old.write_bytes(b"legacy database")

    def boot(self, hook="", model="UOSSERVER", ip=True):
        env = dict(PATH=os.defpath, APP_MODEL=model)
        if ip:
            env["UOS_SYSTEM_IP"] = "192.0.2.20"
        stub, code = entrypoint_blocks()
        return subprocess.run(["bash", "-c", stub + hook + "\n" + code],
                              cwd=self.root, env=env, text=True, capture_output=True)

    def assert_moved(self):
        self.assertEqual(self.new.read_bytes(), b"legacy database")
        self.assertFalse(self.old.exists())
        self.assertFalse(self.temp.exists())
        self.assertEqual(self.props.read_text(), "system_ip=192.0.2.20\n")

    def check_retry(self, hook):
        failed = self.boot(hook)
        self.assertTrue(self.old.is_file(), "Original database was removed on failure")
        self.assertEqual(self.old.read_bytes(), b"legacy database")
        self.assertFalse(self.props.parent.exists(), "Destination would block retry")
        self.assertNotEqual(failed.returncode, 0)
        self.assertNotIn("data moved!", failed.stdout)
        retry = self.boot()
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assert_moved()

    def test_partial_copy(self):
        self.check_retry("cp() { mkdir -p ./new/data.migrating; "
                         "touch ./new/data.migrating/partial; return 1; }")
        self.assertFalse((self.new.parent.parent / "partial").exists())

    def test_sync_failure(self):
        self.check_retry("sync() { return 1; }")

    def test_rename_failure(self):
        self.check_retry("mv() { return 1; }")

    def test_staging_cleanup_failure(self):
        self.temp.mkdir(parents=True)
        (self.temp / "stale").touch()
        self.check_retry("rm() { return 1; }")
        self.assertFalse((self.new.parent.parent / "stale").exists())

    def test_parent_creation_failure(self):
        self.check_retry("mkdir() { return 1; }")

    def test_move_and_repeat(self):
        for _ in range(2):
            result = self.boot()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_moved()

    def test_existing_v6_database(self):
        self.new.parent.mkdir(parents=True)
        self.new.write_bytes(b"existing database")
        self.assertEqual(self.boot().returncode, 0)
        self.assertEqual(self.new.read_bytes(), b"existing database")
        self.assertEqual(self.old.read_bytes(), b"legacy database")

    def test_destination_appears_during_move(self):
        result = self.boot('mv() { mkdir -p ./new/data; touch ./new/data/other; '
                           'command mv "$@"; }')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.old.read_bytes(), b"legacy database")
        self.assertTrue((self.props.parent / "other").exists())
        self.assertFalse((self.props.parent / "data.migrating").exists())

    def test_protect_untouched(self):
        self.assertEqual(self.boot(model="PROTECT_SERVER", ip=False).returncode, 0)
        self.assertTrue(self.old.exists())
        self.assertFalse(self.new.exists())

    def test_clean_install(self):
        self.old.unlink()
        self.old.parent.rmdir()
        self.assertEqual(self.boot().returncode, 0)
        self.assertEqual(self.props.read_text(), "system_ip=192.0.2.20\n")
        self.assertFalse(self.new.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
