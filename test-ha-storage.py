"""Run from a trusted checkout with Python 3, Bash and GNU coreutils.

Exercise the entrypoint through the v5 Network data move. Use real temporary
files, simulate mount outcomes, and never mount anything or start systemd.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


VOLUMES = "data persistent var/log srv var/lib/unifi var/lib/mongodb etc/rabbitmq/ssl".split()
ENTRY = Path("uos-entrypoint.sh").read_text()
PREFIX, marker, _ = ENTRY.partition("# Migration to Trixie")
if not marker or "UniFi Network data moved!" not in PREFIX:
    raise ValueError("Review the entrypoint boundaries before running these tests")
# Redirect the trusted script's absolute paths into a new working directory.
PREFIX = PREFIX.replace('"/config$dir"', '"./config/${dir#./}"')
PREFIX = re.sub(r'(?<=[\s"=])/(config|data|etc|persistent|proc|srv|sys|tmp|usr|var)\b',
                r'./\1', PREFIX)
if re.search(r"""(?:^|[\s"'=<>])/[A-Za-z0-9_.-]""", PREFIX, re.M):
    raise ValueError("Unmapped path in fixture")

STUBS = r'''
dpkg() { echo amd64; }
sync() { :; }
curl() { exit 81; }
jq() { cat ./data/options.json; }
mountpoint() { [[ $2 == ./config && $MAPPED == yes ]]; }
mount() {
    [[ $1 == --bind ]] || return 0
    echo "$3" >> attempts
    [[ -d $2 && -d $3 ]] || return 32
    [[ $3 != "./$FAIL" ]] || return 32
    [[ $3 != "./$SKIP" ]] || return 0
    # Keep the target a real directory so find sees its contents. The
    # source path aliases the same directory until the fixture is discarded.
    mv "$3" "$3.before" && mv "$2" "$3" && ln -s "$PWD/$3" "$2"
}
'''


class StorageTests(unittest.TestCase):
    def prepare(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.config = self.root / "config"
        self.old = self.config / "var/lib/unifi/db/record"
        self.old.parent.mkdir(parents=True)
        self.old.write_bytes(b"synthetic network record")
        self.new = self.config / "data/unifi/data/db/record"
        (self.config / "data").mkdir()
        (self.config / "data/uos_uuid").write_text("original\n")
        (self.root / "usr/lib").mkdir(parents=True)
        (self.root / "data").mkdir()
        (self.root / "data/options.json").write_text("controller.example\n")

    def run_entry(self, **settings):
        env = dict(PATH=os.defpath, LC_ALL="C", APP_MODEL="UOSSERVER",
                   UOS_UUID="replacement", MAPPED="yes")
        env.update(settings)
        return subprocess.run(
            ["/bin/bash", "-c", STUBS + PREFIX + '\necho "next:$UOS_SYSTEM_IP"\n'],
            cwd=self.root, text=True, capture_output=True, timeout=10, env=env)

    def check_stopped(self, path, **settings):
        result = self.run_entry(**settings)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("/" + path, result.stderr)
        self.assertNotIn("Home Assistant setup applied!", result.stdout)
        self.assertNotIn("next:", result.stdout)
        self.assertEqual(self.old.read_bytes(), b"synthetic network record")
        self.assertFalse(self.new.exists())
        self.assertFalse((self.root / "data/unifi/data").exists())
        uuid = self.root / "data/uos_uuid"
        if uuid.exists():
            self.assertEqual(uuid.read_text(), "original\n")
        self.assertEqual((self.config / "data/uos_uuid").read_text(), "original\n")
        self.assertFalse((self.root / "persistent/.config").exists())

    def test_each_failed_bind(self):
        for path in VOLUMES:
            with self.subTest(path=path):
                self.prepare()
                self.check_stopped(path, FAIL=path)
                self.assertEqual((self.root / "attempts").read_text().splitlines()[-1], "./" + path)

    def test_missing_config_mount(self):
        self.prepare()
        self.check_stopped("config", MAPPED="no")
        self.assertFalse((self.root / "attempts").exists())

    def test_unwritable_config(self):
        self.prepare()
        self.config.chmod(0o555)
        self.addCleanup(self.config.chmod, 0o755)
        if os.access(self.config, os.W_OK):
            self.skipTest("Run as a regular user to test write permissions")
        self.check_stopped("config")
        self.assertFalse((self.root / "attempts").exists())

    def test_directory_setup_error(self):
        self.prepare()
        (self.config / "srv").write_text("file in place of directory")
        self.check_stopped("srv")
        self.assertNotIn("./srv", (self.root / "attempts").read_text().splitlines())

    def test_success_status_without_binding(self):
        self.prepare()
        self.check_stopped("data", SKIP="data")

    def test_retry_after_partial_setup(self):
        self.prepare()
        self.check_stopped("etc/rabbitmq/ssl", FAIL="etc/rabbitmq/ssl")
        # Model a fresh container with the same config contents.
        saved = self.config
        self.prepare()
        shutil.rmtree(self.config)
        shutil.copytree(saved, self.config)
        self.check_upgrade()

    def test_existing_v6_data(self):
        self.prepare()
        self.new.parent.mkdir(parents=True)
        self.new.write_bytes(b"current v6 data")
        result = self.run_entry()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("next:controller.example", result.stdout)
        self.assertEqual(self.new.read_bytes(), b"current v6 data")
        self.assertEqual(self.old.read_bytes(), b"synthetic network record")

    def test_normal_upgrade(self):
        self.prepare()
        self.check_upgrade()

    def check_upgrade(self):
        result = self.run_entry()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("next:controller.example", result.stdout)
        self.assertEqual(self.new.read_bytes(), b"synthetic network record")
        self.assertFalse(self.old.exists())
        self.assertEqual((self.root / "data/uos_uuid").read_text(), "original\n")
        for path in VOLUMES:
            self.assertTrue((self.root / path).samefile(self.config / path))

    def test_non_ha_startup(self):
        self.prepare()
        (self.root / "data/options.json").unlink()
        result = self.run_entry(MAPPED="no")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Home Assistant", result.stdout)
        self.assertFalse((self.root / "attempts").exists())
        self.assertEqual((self.root / "data/uos_uuid").read_text(), "replacement\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
