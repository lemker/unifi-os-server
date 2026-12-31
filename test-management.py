"""Run with python3 test-management.py on Linux with Perl and Node 24."""
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IP = "192.0.2.10"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("UOS_")}
ENDPOINT = dict(UOS_MANAGEMENT_IP=IP, UOS_MANAGEMENT_PORT="10443")


def tlv(tag, value):
    return struct.pack("!BH", tag, len(value)) + value


def packet(header, ip="198.51.100.1", port=443, model=b"UOSSERVER", fields=True):
    pair = b"ABCDEF" + socket.inet_aton(ip)
    data = tlv(12, model) + tlv(6, b"test")
    if fields:
        data += tlv(2, pair) + tlv(47, pair)
    data += tlv(15, struct.pack("!HH", 1, port))
    return header + struct.pack("!H", len(data)) + data


class Discovery(unittest.TestCase):
    def udp(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(1)
        return sock

    def start(self, cidrs="127.0.0.1/32", args=False, **settings):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.window = Path(temp.name) / "window"
        self.client, self.core, listener = self.udp(), self.udp(), self.udp()
        self.client.settimeout(0.2)
        self.dest = listener.getsockname()
        listener.close()
        # Isolate the marker, bind addresses and ports from real discovery.
        target = "127.0.0.1:" + str(self.core.getsockname()[1])
        src = (ROOT / "uos-discovery-forwarder.pl").read_text()
        src = src.replace("/run/uos-discovery-window", str(self.window))
        src = src.replace("0.0.0.0", "127.0.0.1")
        cmd = ["perl", str(Path(temp.name) / "forwarder.pl")]
        if args:
            cmd += [str(self.dest[1]), target]
        else:
            src = src.replace("// 10002", "// " + str(self.dest[1]))
            src = src.replace("127.255.255.255:10001", target)
        Path(cmd[1]).write_text(src)
        env = dict(ENV, **ENDPOINT, UOS_DISCOVERY_CIDRS=cidrs)
        proc = subprocess.Popen(cmd, env={**env, **settings}, stdout=subprocess.PIPE)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait, timeout=3)
        self.addCleanup(proc.terminate)
        self.assertIn(b"Forwarding discovery", proc.stdout.readline())

    def forward(self, query, client=None):
        (client or self.client).sendto(query, self.dest)
        data, peer = self.core.recvfrom(4096)
        self.assertEqual(data, query)
        return peer

    def quiet(self, query=b"\x01\0\0\0"):
        self.core.sendto(packet(b"\x01\0"), self.forward(query))
        with self.assertRaises(socket.timeout):
            self.client.recv(4096)

    def test_window(self):
        self.start()
        self.quiet()
        self.window.touch()
        for query, header in [(b"\x01\0\0\0", b"\x01\0"), (b"\x02\x08\0\0", b"\x02\x09")]:
            peer = self.forward(query)
            self.core.sendto(packet(header), peer)
            self.assertEqual(self.client.recvfrom(4096), (packet(header, IP, 10443), self.dest))
        os.utime(self.window, (time.time() - 301,) * 2)
        self.quiet()

    def test_device_announcements_stay_one_way(self):
        self.start()
        fields = tlv(1, b"\x02\0\0\0\0\x01") + tlv(11, b"lab") + tlv(20, b"test-switch")
        announcement = b"\x01\0" + struct.pack("!H", len(fields)) + fields
        # quiet() checks byte-for-byte delivery and absence of a return packet.
        self.quiet(announcement)
        self.window.touch()
        self.quiet(announcement)
        self.window.unlink()
        self.quiet(announcement)

    def test_overlapping_queries_keep_their_own_replies(self):
        self.start()
        self.window.touch()
        second = self.udp()
        first_peer = self.forward(b"\x01\0\0\0")
        second_peer = self.forward(b"\x02\x08\0\0", second)
        self.assertNotEqual(first_peer, second_peer)
        # Return the second reply first, with a duplicate of each reply.
        for peer, header in [(second_peer, b"\x02\x09"), (first_peer, b"\x01\0")]:
            for _ in range(2):
                self.core.sendto(packet(header), peer)
        for client, header in [(self.client, b"\x01\0"), (second, b"\x02\x09")]:
            self.assertEqual(client.recvfrom(4096), (packet(header, IP, 10443), self.dest))
            client.settimeout(0.2)
            with self.assertRaises(socket.timeout):
                client.recv(4096)

    def test_reject_invalid_replies(self):
        self.start()
        self.window.touch()
        h = b"\x01\0"
        peer = self.forward(h + b"\0\0")
        self.udp().sendto(packet(h), peer)
        for bad in [packet(h)[:-1], packet(b"\x02\x09"), packet(h, fields=False),
                    packet(h, model=b"other"), packet(h, port=8443), h + b"\0\3\x02\0\xff"]:
            self.core.sendto(bad, peer)
        with self.assertRaises(socket.timeout):
            self.client.recv(4096)
        self.window.unlink()
        self.core.sendto(packet(h), peer)
        with self.assertRaises(socket.timeout):
            self.client.recv(4096)

    def test_default(self):
        self.start(cidrs="", UOS_MANAGEMENT_IP="")
        self.window.touch()
        self.quiet()

    def test_positional(self):
        self.start(args=True)
        self.window.touch()
        self.quiet()

    def test_other_network(self):
        self.start(cidrs="192.0.2.0/24")
        self.window.touch()
        self.quiet()

    def test_invalid_list(self):
        self.start(cidrs="127.0.0.1/32,invalid")
        self.window.touch()
        self.quiet()


class Report(unittest.TestCase):
    fixture = "// stock Core, no dependency on report syntax"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.stock = self.base / "service.js"
        self.stock.write_text(self.fixture)
        self.unit = self.base / "vendor/unifi-core.service"
        self.unit.parent.mkdir()
        self.command = "/usr/bin/node24 --expose-gc $UNIFI_CORE_HEAP_OPTS"
        self.unit.write_text(f"[Service]\nType=notify\nExecStart={self.command} {self.stock}\n")
        self.helper = self.base / "report.sh"
        self.dropin = self.base / "unifi-core.service.d/99-uos-lan-report.conf"
        node = shutil.which("node24") or shutil.which("node")
        src = (ROOT / "uos-lan-report.sh").read_text()
        # Only stub the network readiness check. The HTTP tests below
        # exercise the real adapter on ephemeral loopback ports.
        adapter = self.base / "endpoint.cjs"
        adapter.write_text((ROOT / "uos-endpoint.cjs").read_text().replace("await ready(ip);", ""))
        src = src.replace("/usr/local/sbin/uos-endpoint.cjs", str(adapter))
        for path in ["/usr/share/unifi-core/app", "/usr/lib/systemd/system",
                     "/etc/systemd/system", "/run/systemd/system", "/run"]:
            src = src.replace(path, str(self.unit.parent if path.startswith("/usr/lib/") else self.base))
        self.helper.write_text(src.replace("/usr/bin/node24", node))
        self.unit.write_text(self.unit.read_text().replace("/usr/bin/node24", node))

    def invoke(self, *args, **settings):
        return subprocess.run(["sh", self.helper, *args], capture_output=True, text=True,
                              env={**ENV, **ENDPOINT, "NODE_CONFIG": self.config, **settings})

    config = '{"discovery":{"discoveryClientUrl":"http://host.docker.internal:11002"},"keep":true}'

    def launch(self, **settings):
        result = self.invoke("--launch", "printenv", "NODE_CONFIG", **settings)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_override_and_failed_start(self):
        self.assertEqual(self.invoke("--configure").returncode, 0)
        self.assertIn("User=uos-endpoint", (self.base / "uos-endpoint.service").read_text())
        self.assertIn("--expose-gc $UNIFI_CORE_HEAP_OPTS " + str(self.stock), self.dropin.read_text())
        config = json.loads(self.launch())
        self.assertEqual(config["ports"]["https"], 10443)
        self.assertEqual(config["discovery"]["discoveryClientUrl"], "http://127.0.0.1:11012")
        self.assertTrue(config["keep"])
        self.assertEqual(self.stock.read_text(), self.fixture)
        (self.base / "uos-lan-report/pending").unlink()
        self.assertEqual(json.loads(self.launch()), config)
        self.assertEqual(self.launch(), self.config)

    def test_custom_unit(self):
        self.unit.write_text("[Service]\nType=simple\nExecStart=/custom\n")
        self.assertNotEqual(self.invoke("--configure").returncode, 0)
        self.assertFalse(self.dropin.exists())

    def test_existing_launch_override_is_respected(self):
        custom = self.dropin.with_name("50-local.conf")
        custom.parent.mkdir()
        contents = "[Service]\nExecStart=\nExecStart=/opt/local/start-core\n"
        custom.write_text(contents)
        self.assertNotEqual(self.invoke("--configure").returncode, 0)
        self.assertFalse(self.dropin.exists())
        self.assertEqual(custom.read_text(), contents)

    def test_changed_layout_and_reconfiguration(self):
        self.stock.write_text("// different Core implementation")
        self.assertEqual(json.loads(self.launch())["ports"]["https"], 10443)
        (self.base / "uos-lan-report/pending").unlink()
        self.assertEqual(json.loads(self.launch(UOS_MANAGEMENT_PORT="11443"))["ports"]["https"], 11443)
        self.assertEqual(self.stock.read_text(), "// different Core implementation")
        self.assertFalse(list(self.base.glob("*.generated.js")))

    def test_stock_fallback(self):
        for settings in [{"NODE_CONFIG": "broken"}, {"NODE_CONFIG": "{}"},
                         {"UOS_MANAGEMENT_IP": "invalid"}, {"UOS_MANAGEMENT_PORT": "65536"}]:
            self.assertEqual(self.launch(**settings), settings.get("NODE_CONFIG", self.config))
            self.assertEqual(self.stock.read_text(), self.fixture)
            (self.base / "uos-lan-report/stock").unlink()


if __name__ == "__main__":
    unittest.main()
