"""Run from a trusted UniFi OS Server checkout on Debian with Python 3.

Use the entrypoint's migration code and its systemd worker with disposable paths.
No container, systemd daemon, actual package installations or root access needed.
"""
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import unittest


SOURCE = Path("uos-entrypoint.sh").read_text(encoding="utf-8")
MIGRATE = SOURCE.split("# Migration to Trixie", 1)[1].split("# Log v5 mounts", 1)[0]
UNIT = SOURCE.split("uos-reinstall-apps.service <<'EOF'\n", 1)[1].split("\nEOF", 1)[0]
# This unit uses line continuations and systemd's literal dollar escape.
COMMAND = UNIT.split("ExecStart=", 1)[1].split("\n\n[Install]", 1)[0]
SHELL, FLAGS, RETRY = shlex.split(COMMAND.replace("\\\n", " ").replace("$$", "$"))
assert SHELL == "/bin/bash" and FLAGS in ("-c", "-ec")

# Force an actual write error in a child process without filling a real volume.
LIMIT = "trap '' XFSZ; ulimit -f 0"
# Send only the second app name to the Linux test device that reports ENOSPC.
FULL = """
echo() {
    if [[ $* == two ]]; then builtin echo "$@" >/dev/full; else builtin echo "$@"; fi
}
"""
STUBS = """
chown() { :; }
dpkg-query() {
    if [[ "${!#}" == bundled ]]; then
        if [[ "$*" == *Status* ]]; then echo 'install ok installed'; else echo 1.0; fi
    else return 1; fi
}
uos() {
    [[ $1 == runnable && $2 == install ]] || exit 91
    echo "install $3"
    if [[ $DRAIN == yes ]]; then cat >/dev/null; fi
    [[ $3 != "$FAIL" ]]
}
"""


def sandbox(script):
    script = script.replace("/persistent", "./state").replace("/var/lib/", "./lib/")
    script = script.replace("/var/log/", "./log/").replace("/data/", "./data/")
    if re.search(r"""(?:^|[\s"'=<>])/[a-zA-Z0-9_.-]""", script.replace("/dev/null", ""), re.M):
        raise ValueError("Unrecognised absolute path in fixture")
    return script


class ReinstallTests(unittest.TestCase):
    def setUp(self):
        space = tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.root = Path(space.name)
        self.state = self.root / "state"
        self.cache = self.state / "dpkg/bullseye"
        self.actions = self.cache / "actions"
        self.actions.mkdir(parents=True)
        (self.state / ".config").mkdir()
        (self.state / ".config/version").write_text("UOSSERVER.0000000.5.1.42.0000000\n")
        self.marker = self.state / ".migrated60"
        self.queue = self.state / ".migrated60-apps"
        (self.actions / "one").write_text("unpack\n")
        (self.actions / "two").write_text("unpack\n")

    def invoke(self, worker=False, hook="", **extra):
        script = STUBS + hook + "\n" + sandbox(RETRY if worker else MIGRATE)
        return subprocess.run([SHELL, FLAGS if worker else "-c", script],
                              text=True, capture_output=True, cwd=self.root,
                              stdin=subprocess.DEVNULL, timeout=10,
                              env=dict(PATH=os.defpath, LC_ALL="C", APP_MODEL="UOSSERVER", **extra))

    def check_migration_error(self, hook):
        self.queue.write_text("previous\n")
        failed = self.invoke(hook=hook)
        if hook == FULL:
            self.assertIn("No space left on device", failed.stderr)
        self.assertNotEqual(failed.returncode, 0, failed.stderr)
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.queue.read_text(), "previous\n")
        self.assertEqual((self.actions / "two").read_text(), "unpack\n")
        self.assertNotIn("Migrated to Debian 13!", failed.stdout)
        self.assertEqual(list(self.state.glob(".migrated60-apps.*")), [])
        retry = self.invoke()
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(self.queue.read_text(), "one\ntwo\n")
        self.assertTrue(self.marker.is_file())
        self.assertFalse(self.cache.exists())

    def test_write_limit_during_migration(self):
        self.check_migration_error(LIMIT)

    def test_no_space_after_first_app(self):
        self.check_migration_error(FULL)

    def test_failed_action_read(self):
        self.check_migration_error('cat() { if [[ $1 == */two ]]; then return 1; fi; command cat "$@"; }')

    def test_failed_staging(self):
        self.check_migration_error("mktemp() { return 1; }")

    def test_failed_sync(self):
        self.check_migration_error("sync() { return 1; }")

    def test_failed_rename(self):
        self.check_migration_error("mv() { return 1; }")

    def test_only_missing_unpacked_apps(self):
        (self.actions / "bundled").write_text("unpack\n")
        (self.actions / "ignored").write_text("remove\n")
        self.assertEqual(self.invoke().returncode, 0)
        self.assertEqual(self.queue.read_text(), "one\ntwo\n")
        self.assertTrue(self.marker.exists())

    def test_empty_actions(self):
        for file in self.actions.iterdir():
            file.unlink()
        self.assertEqual(self.invoke().returncode, 0)
        self.assertFalse(self.queue.exists())
        self.assertTrue(self.marker.exists())

    def test_completed_migration_keeps_outstanding_work(self):
        self.marker.touch()
        self.queue.write_text("remaining\n")
        self.assertEqual(self.invoke().returncode, 0)
        self.assertEqual(self.queue.read_text(), "remaining\n")

    def check_worker_error(self, hook):
        self.queue.write_text("one\ntwo\n")
        result = self.invoke(worker=True, hook=hook, FAIL="two")
        if hook == FULL:
            self.assertIn("No space left on device", result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.queue.read_text(), "one\ntwo\n")
        self.assertEqual(self.invoke(worker=True, FAIL="two").returncode, 1)
        self.assertEqual(self.queue.read_text(), "two\n")
        retry = self.invoke(worker=True)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(retry.stdout, "install two\n")
        self.assertFalse(self.queue.exists())

    def test_worker_cannot_save_failures(self):
        self.check_worker_error(LIMIT)

    def test_worker_no_space_during_retry(self):
        self.check_worker_error(FULL)

    def test_worker_cannot_sync_failures(self):
        self.check_worker_error("sync() { return 1; }")

    def test_worker_cannot_publish_failures(self):
        self.check_worker_error("mv() { return 1; }")

    def test_worker_stdin_does_not_consume_next_app(self):
        self.queue.write_text("one\ntwo\n")
        result = self.invoke(worker=True, DRAIN="yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "install one\ninstall two\n")
        self.assertFalse(self.queue.exists())

    def test_worker_retains_only_failed_apps(self):
        self.queue.write_text("one\ntwo\n")
        result = self.invoke(worker=True, FAIL="one")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "install one\ninstall two\n")
        self.assertEqual(self.queue.read_text(), "one\n")
        self.assertEqual(self.invoke(worker=True).returncode, 0)
        self.assertFalse(self.queue.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
