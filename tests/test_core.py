import ipaddress
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
import struct
from audred import core


class EngineTests(unittest.TestCase):
    def test_ping_windows_spanish(self):
        result = core.parse_ping("Respuesta desde 192.168.0.1: bytes=32 tiempo<1ms TTL=64")
        self.assertEqual(result.state, "ok")
        self.assertEqual(result.latency, .5)

    def test_ping_windows_english(self):
        self.assertEqual(core.parse_ping("Reply from 1.1.1.1: bytes=32 time=42ms TTL=57").latency, 42)

    def test_windows_host_unreachable_is_not_up(self):
        self.assertEqual(core.parse_ping("Reply from 192.168.1.10: Destination host unreachable.", 0).state, "timeout")
        self.assertEqual(core.parse_ping("Respuesta desde 192.168.1.10: Host de destino inaccesible.", 0).state, "timeout")

    def test_ping_linux(self):
        self.assertAlmostEqual(core.parse_ping("64 bytes from 10.0.0.1: icmp_seq=1 ttl=64 time=0.247 ms").latency, .247)
        self.assertEqual(core.parse_ping("ping: no se pudo encontrar el host").state, "error")

    def test_hostname_validation(self):
        for bad in ("", "-n", "999.1.1.1", "a/b", "127.0.0.1 -t", "hello;whoami", "https://example.com", "2001:db8::1"):
            with self.assertRaises(ValueError):
                core.normalize_target(bad)
        self.assertEqual(core.normalize_target("SERVER-01.local"), "server-01.local")
        self.assertEqual(core.normalize_target("192.168.0.1"), "192.168.0.1")

    def test_local_scope(self):
        self.assertEqual(str(core.local_scan_network(core.NetworkInfo(local_ip="192.168.0.42",prefix=25))[0]), "192.168.0.0/25")
        n,b = core.local_scan_network(core.NetworkInfo(local_ip="10.2.3.4",prefix=16))
        self.assertEqual(str(n), "10.2.3.0/24")
        self.assertTrue(b)
        self.assertEqual(len(list(n.hosts())),254)
        with self.assertRaises(ValueError):
            core.local_scan_network(core.NetworkInfo(local_ip="8.8.8.8",prefix=24))

    def test_scan_mocked_only_local(self):
        info = core.NetworkInfo("WiFi","192.168.0.1",29,"192.168.0.2",(),1)
        seen = []
        def fake(addr, timeout):
            seen.append(addr)
            return core.Probe("ok", 3.5) if addr=="192.168.0.2" else core.Probe("timeout")
        devices, note = core.scan_local(info,threading.Event(),probe=fake,
                neighbor_func=lambda info,net:{"192.168.0.3":("01:02:03:04:05:06","Stale")})
        self.assertEqual(len(seen),5)
        self.assertTrue(all(ipaddress.IPv4Address(x) in ipaddress.IPv4Network("192.168.0.0/29") for x in seen))
        self.assertEqual([d.status for d in devices],["Este equipo","Responde ICMP","Vecino en caché ARP"])
        self.assertIn("192.168.0.0/29",note)

    def test_scan_cancellation(self):
        event = threading.Event()
        event.set()
        def fail(*a):
            raise AssertionError("Cancelled scan must not perform ping")
        devices, message=core.scan_local(core.NetworkInfo(local_ip="192.168.0.1",prefix=29),event,probe=fail,neighbor_func=fail)
        self.assertEqual(devices,[])
        self.assertIn("cancelada",message)

    def test_brief_outage_and_recovery(self):
        t=core.Target("a","Servidor","192.168.0.200",critical=True)
        track=core.Track()
        self.assertEqual(track.apply(t,core.Probe("ok",10,at=100)),[])
        events=track.apply(t,core.Probe("timeout",at=105))
        self.assertEqual(events[0].kind,"Interrupción")
        self.assertEqual(track.state,"suspect")
        events=track.apply(t,core.Probe("ok",15,at=110))
        self.assertEqual(events[0].kind,"Recuperado")
        self.assertEqual(track.state,"up")

    def test_critical_alert_no_duplicates(self):
        t=core.Target("a","Servidor","localhost",critical=True)
        track=core.Track()
        track.apply(t,core.Probe("timeout",at=100))
        events=track.apply(t,core.Probe("timeout",at=105))
        self.assertEqual(events[0].kind,"Sin respuesta")
        self.assertTrue(events[0].critical)
        self.assertEqual(track.state,"down")
        self.assertEqual(track.apply(t,core.Probe("timeout",at=110)),[])
        self.assertEqual(track.apply(t,core.Probe("ok",4,at=115))[0].kind,"Recuperado")
        self.assertEqual(track.loss_percent,75)

    def test_error_not_device_down(self):
        t=core.Target("a","x","localhost",critical=True)
        track=core.Track()
        track.apply(t,core.Probe("error",detail="ping not installed"))
        track.apply(t,core.Probe("error"))
        self.assertEqual(track.state,"error")
        self.assertIsNone(track.loss_percent)

    def test_config_and_csv(self):
        with tempfile.TemporaryDirectory() as f:
            path=Path(f)/"settings.json"
            t=core.Target("custom-abcd5678","Impresora","192.168.1.20",critical=True)
            core.save_config([t],10,False,path)
            self.assertEqual(core.load_config(path),([t],10,False))
            csv=Path(f)/"events.csv"
            core.export_events([core.Event(100,"=2+2","192.168.1.20","Sin respuesta","detalle",True)],csv)
            self.assertIn("'=2+2",csv.read_text(encoding="utf-8-sig"))

    def test_dns_with_fake_socket(self):
        class Socket:
            def __enter__(self): return self
            def __exit__(self,*a): pass
            def settimeout(self,*a): pass
            def connect(self,*a): pass
            def send(self,message): self.message=message
            def recv(self,*a):
                id=struct.unpack("!H",self.message[:2])[0]
                return struct.pack("!6H",id,0x8180,1,1,0,0) + self.message[12:] + bytes.fromhex("c00c000100010000003c00045db8d822")
        with patch("audred.core.socket.socket",return_value=Socket()):
            self.assertEqual(core.dns_probe("192.168.0.1").state,"ok")
        self.assertEqual(core.dns_probe("not-ip").state,"error")

    def test_diagnosis(self):
        t=core.Target("cf","Cloudflare","1.1.1.1")
        track=core.Track()
        track.apply(t,core.Probe("ok",5))
        self.assertIn("DNS falló",core.diagnosis({"cf":track},core.Probe("timeout")))


if __name__=="__main__":
    unittest.main()
