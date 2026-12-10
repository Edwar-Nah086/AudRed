"""Networking and monitoring logic. No telemetry or remote management."""
from __future__ import annotations

import csv
import ipaddress
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from secrets import randbelow
from typing import Callable

PRIVATE_NETWORKS = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"))
MAX_CUSTOM_TARGETS = 24
MAX_EVENTS = 500
HISTORY_LENGTH = 90


@dataclass(frozen=True)
class NetworkInfo:
    interface: str = ""
    local_ip: str = ""
    prefix: int = 24
    gateway: str = ""
    dns: tuple[str, ...] = ()
    index: int = 0
    mac: str = ""


@dataclass(frozen=True)
class Target:
    key: str
    name: str
    address: str
    role: str = "Equipo"
    critical: bool = False


@dataclass(frozen=True)
class Probe:
    state: str
    latency: float | None = None
    detail: str = ""
    at: float = field(default_factory=time.time)


@dataclass(frozen=True)
class Event:
    at: float
    name: str
    address: str
    kind: str
    message: str
    critical: bool = False


@dataclass
class Track:
    history: deque[Probe] = field(default_factory=lambda: deque(maxlen=HISTORY_LENGTH))
    state: str = "waiting"
    failures: int = 0
    first_failure: float | None = None
    ever_up: bool = False

    def apply(self, target: Target, sample: Probe, threshold: int = 2) -> list[Event]:
        previous = self.state
        self.history.append(sample)
        events = []
        def emit(kind: str, message: str, critical=False):
            events.append(Event(sample.at, target.name, target.address, kind, message, critical))
        if sample.state == "ok":
            if self.first_failure is not None and self.ever_up:
                seconds = max(0, sample.at - self.first_failure)
                emit("Recuperado", f"Volvió a responder después de {seconds:.0f} s.", target.critical)
            elif previous == "down":
                emit("Recuperado", "El dispositivo volvió a responder.", target.critical)
            self.state = "up"
            self.ever_up = True
            self.failures = 0
            self.first_failure = None
        elif sample.state == "error":
            if previous != "error":
                emit("Error de prueba", sample.detail or "La prueba no pudo completarse.")
            self.state = "error"
            self.failures = 0
            self.first_failure = None
        else:
            if self.failures == 0:
                self.first_failure = sample.at
                if self.ever_up:
                    emit("Interrupción", "Primer intento sin respuesta ICMP.")
            self.failures += 1
            self.state = "down" if self.failures >= threshold else "suspect"
            if self.state == "down" and previous != "down":
                emit("Sin respuesta", f"{self.failures} intentos consecutivos sin respuesta. Puede bloquear ICMP.", target.critical)
        return events

    @property
    def loss_percent(self) -> float | None:
        counted = [sample for sample in self.history if sample.state != "error"]
        return (100 * sum(sample.state != "ok" for sample in counted) / len(counted)) if counted else None

    @property
    def average(self) -> float | None:
        values = [sample.latency for sample in self.history if sample.state == "ok" and sample.latency is not None]
        return sum(values) / len(values) if values else None


def normalize_target(value: str) -> str:
    raw = value.strip().rstrip(".")
    if not raw or len(raw) > 253:
        raise ValueError("Escribe una IPv4 o un nombre de equipo válido.")
    try:
        return str(ipaddress.IPv4Address(raw))
    except ValueError:
        pass
    # Numeric input that is not an IPv4 must be rejected rather than resolved.
    if re.fullmatch(r"[0-9.]+", raw):
        raise ValueError("La dirección IPv4 no es válida.")
    try:
        raw = raw.encode("idna").decode("ascii").lower()
    except UnicodeError as error:
        raise ValueError("El nombre de equipo no es válido.") from error
    if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in raw.split(".")):
        raise ValueError("Usa una IPv4 o un nombre sin espacios, barras ni opciones de comando.")
    return raw


def _ipv4(value) -> str:
    try:
        return str(ipaddress.IPv4Address(str(value)))
    except ValueError:
        return ""


def _windows_tool(name: str, subdir: str = "System32") -> str:
    path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / subdir / name
    return str(path) if path.is_file() else (shutil.which(name) or name)


def _process_options():
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def _run(args, timeout=8) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if os.name != "nt":
        env["LC_ALL"] = "C"
    return subprocess.run(args, capture_output=True, timeout=timeout, env=env, **_process_options())


def parse_ping(output: bytes | str, returncode: int = 0) -> Probe:
    text = output.decode("utf-8", errors="replace") if isinstance(output, bytes) else str(output)
    # Windows may return code 0 even for "Destination host unreachable". Only
    # a reply with TTL (or hlim) demonstrates a successful echo response.
    if re.search(r"\b(?:ttl|hlim)\s*=\s*\d+", text, re.I):
        match = re.search(r"\b(?:time|tiempo|temps|zeit|tempo)\s*([=<])\s*(\d+(?:[.,]\d+)?)\s*ms", text, re.I)
        if match is None:
            match = re.search(r"([=<])\s*(\d+(?:[.,]\d+)?)\s*ms", text, re.I)
        latency = None
        if match:
            number = float(match.group(2).replace(",", "."))
            latency = number / 2 if match.group(1) == "<" else number
        return Probe("ok", latency, "Respuesta ICMP.")
    low = text.lower()
    if any(word in low for word in ("could not find host", "no se pudo encontrar", "no pudo encontrar", "unknown host", "name or service not known", "temporary failure in name resolution", "general failure", "error general", "operation not permitted", "permission denied", "invalid argument")):
        return Probe("error", detail="No fue posible realizar la prueba ICMP; revisa nombre, permisos o conexión.")
    return Probe("timeout", detail="No se recibió una respuesta ICMP.")


def ping(address: str, timeout_ms: int = 900) -> Probe:
    try:
        target = normalize_target(address)
        timeout_ms = min(5000, max(200, int(timeout_ms)))
        if os.name == "nt":
            args = [_windows_tool("PING.EXE"), "-4", "-n", "1", "-w", str(timeout_ms), target]
        else:
            args = ["ping", "-4", "-c", "1", "-W", str(max(1, (timeout_ms + 999) // 1000)), target]
        result = _run(args, timeout=timeout_ms / 1000 + 3)
        return parse_ping(result.stdout + b"\n" + result.stderr, result.returncode)
    except subprocess.TimeoutExpired:
        return Probe("timeout", detail="Se agotó el tiempo de espera de la prueba.")
    except (OSError, ValueError) as error:
        return Probe("error", detail=f"No se pudo ejecutar ping: {error}")


WINDOWS_NETWORK = r"""
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$ErrorActionPreference = 'Stop'
$items = @()
foreach ($route in @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue)) {
  if ($route.NextHop -eq '0.0.0.0') { continue }
  $iface = Get-NetIPInterface -InterfaceIndex $route.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $iface -or $iface.ConnectionState -ne 'Connected') { continue }
  $addr = Get-NetIPAddress -InterfaceIndex $route.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.AddressState -eq 'Preferred' -and $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '127.0.0.1' } | Select-Object -First 1
  if (-not $addr) { continue }
  $servers = @((Get-DnsClientServerAddress -InterfaceIndex $route.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue).ServerAddresses)
  $adapter = Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.ifIndex -eq $route.InterfaceIndex } | Select-Object -First 1
  $items += [pscustomobject]@{interface=$route.InterfaceAlias;local_ip=$addr.IPAddress;prefix=$addr.PrefixLength;gateway=$route.NextHop;dns=$servers;index=$route.InterfaceIndex;mac=$adapter.MacAddress;score=([int]$route.RouteMetric+[int]$iface.InterfaceMetric)}
}
if ($items.Count -eq 0) {
  foreach ($iface in @(Get-NetIPInterface -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.ConnectionState -eq 'Connected' })) {
    $addr = Get-NetIPAddress -InterfaceIndex $iface.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.AddressState -eq 'Preferred' -and $_.IPAddress -ne '127.0.0.1' -and $_.IPAddress -notlike '127.*' } | Select-Object -First 1
    if (-not $addr) { continue }
    $adapter = Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.ifIndex -eq $iface.InterfaceIndex } | Select-Object -First 1
    if (-not $adapter) { continue }
    $servers = @((Get-DnsClientServerAddress -InterfaceIndex $iface.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue).ServerAddresses)
    $items += [pscustomobject]@{interface=$iface.InterfaceAlias;local_ip=$addr.IPAddress;prefix=$addr.PrefixLength;gateway='';dns=$servers;index=$iface.InterfaceIndex;mac=$adapter.MacAddress;score=[int]$iface.InterfaceMetric}
  }
}
$items | Sort-Object score | Select-Object -First 1 | ConvertTo-Json -Compress -Depth 3
"""


def _powershell(script: str, timeout=12):
    executable = _windows_tool("powershell.exe", r"System32\WindowsPowerShell\v1.0")
    result = _run([executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script], timeout)
    if result.returncode:
        raise RuntimeError("Windows no pudo consultar la configuración de red.")
    raw = result.stdout.decode("utf-8-sig", errors="replace").strip()
    return json.loads(raw) if raw else None


def info_from_dict(value: dict) -> NetworkInfo:
    dns_raw = value.get("dns") or []
    if isinstance(dns_raw, str):
        dns_raw = [dns_raw]
    try:
        prefix = int(value.get("prefix", 24))
        if not 0 <= prefix <= 32:
            prefix = 24
        index = max(0, int(value.get("index") or 0))
    except (ValueError, TypeError):
        prefix, index = 24, 0
    return NetworkInfo(str(value.get("interface") or ""), _ipv4(value.get("local_ip")), prefix,
                       _ipv4(value.get("gateway")), tuple(dict.fromkeys(ip for x in dns_raw if (ip := _ipv4(x)))), index,
                       str(value.get("mac") or "").replace("-", ":").upper())


def discover_network() -> NetworkInfo:
    try:
        if os.name == "nt":
            value = _powershell(WINDOWS_NETWORK)
            if isinstance(value, dict):
                return info_from_dict(value)
        else:
            routes = json.loads(_run(["ip", "-j", "-4", "route", "show", "default"]).stdout)
            if routes:
                route = sorted(routes, key=lambda r: r.get("metric", 0))[0]
                device = route.get("dev", "")
                data = json.loads(_run(["ip", "-j", "-4", "addr", "show", "dev", device]).stdout)
                attributes = data[0] if data else {}
                adr = next((a for a in attributes.get("addr_info", []) if a.get("family") == "inet"), {})
                dns = []
                try:
                    for line in Path("/etc/resolv.conf").read_text(encoding="utf-8").splitlines():
                        if line.startswith("nameserver "):
                            dns.append(line.split()[1])
                except OSError:
                    pass
                return info_from_dict(dict(interface=device, local_ip=adr.get("local"), prefix=adr.get("prefixlen", 24),
                                           gateway=route.get("gateway"), dns=dns, index=attributes.get("ifindex", 0), mac=attributes.get("address", "")))
    except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError, IndexError, TypeError):
        pass
    return NetworkInfo()


def local_scan_network(info: NetworkInfo) -> tuple[ipaddress.IPv4Network, bool]:
    address = ipaddress.IPv4Address(info.local_ip)
    network = ipaddress.IPv4Network(f"{address}/{info.prefix}", strict=False)
    # An active scan is limited to the connected private subnet; for large
    # networks, use just the /24 containing this computer (max 254 hosts).
    containing = next((n for n in PRIVATE_NETWORKS if address in n), None)
    if containing is None:
        raise ValueError("La exploración está limitada a redes IPv4 privadas o de enlace local.")
    bounded = network.prefixlen < 24
    selected = ipaddress.IPv4Network(f"{address}/24", strict=False) if bounded else network
    if not selected.subnet_of(containing):
        raise ValueError("La red detectada supera el rango local privado.")
    return selected, bounded


@dataclass(frozen=True)
class Device:
    address: str
    mac: str = ""
    status: str = ""
    latency: float | None = None
    note: str = ""


def neighbors(info: NetworkInfo, network: ipaddress.IPv4Network) -> dict[str, tuple[str, str]]:
    result = {}
    try:
        if os.name == "nt" and info.index > 0:
            script = ("[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); "
                      f"Get-NetNeighbor -AddressFamily IPv4 -InterfaceIndex {int(info.index)} -ErrorAction SilentlyContinue | "
                      "Select-Object IPAddress,LinkLayerAddress,State | ConvertTo-Json -Compress")
            raw = _powershell(script)
            values = raw if isinstance(raw, list) else ([raw] if isinstance(raw, dict) else [])
            for item in values:
                ip = _ipv4(item.get("IPAddress"))
                mac = str(item.get("LinkLayerAddress") or "").replace("-", ":").upper()
                state = str(item.get("State") or "")
                # PowerShell may serialize enum numeric values instead of names.
                if state in {"Unreachable", "Incomplete", "0", "1"}:
                    continue
                if ip and ipaddress.IPv4Address(ip) in network and re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", mac) and mac not in {"00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF"}:
                    result[ip] = (mac, state)
        elif os.name != "nt":
            for line in Path("/proc/net/arp").read_text(encoding="utf-8").splitlines()[1:]:
                columns = line.split()
                if len(columns) >= 6 and columns[2] == "0x2" and columns[5] == info.interface:
                    ip = _ipv4(columns[0])
                    if ip and ipaddress.IPv4Address(ip) in network:
                        result[ip] = (columns[3].upper(), "cache")
    except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError, TypeError):
        pass
    return result


def scan_local(info: NetworkInfo, cancel: threading.Event, progress: Callable[[int, int], None] = lambda a, b: None,
               probe: Callable[[str, int], Probe] = ping, neighbor_func=neighbors) -> tuple[list[Device], str]:
    network, bounded = local_scan_network(info)
    addresses = [str(ip) for ip in network.hosts() if str(ip) != info.local_ip]
    response = {}

    def work(address):
        return (address, Probe("error", detail="Cancelado") if cancel.is_set() else probe(address, 650))

    with ThreadPoolExecutor(max_workers=16) as pool:
        pending = [pool.submit(work, address) for address in addresses]
        for index, future in enumerate(as_completed(pending), 1):
            address, sample = future.result()
            if sample.state == "ok":
                response[address] = sample
            progress(index, len(addresses))
    if cancel.is_set():
        return [], "Exploración cancelada."
    cache = neighbor_func(info, network)
    devices = {}
    for address in set(response) | set(cache):
        mac, neighbor_state = cache.get(address, ("", ""))
        sample = response.get(address)
        status = "Responde ICMP" if sample else "Vecino en caché ARP"
        note = "Router" if address == info.gateway else ("Caché: no confirma que siga conectado." if not sample else "")
        devices[address] = Device(address, mac, status, sample.latency if sample else None, note)
    if info.local_ip:
        devices[info.local_ip] = Device(info.local_ip, info.mac, "Este equipo", None, info.interface)
    summary = f"Red {network} · {len(devices)} registro(s)"
    if bounded:
        summary += " · se limitó a la /24 de este equipo"
    return sorted(devices.values(), key=lambda d: int(ipaddress.IPv4Address(d.address))), summary


def dns_probe(server: str, timeout: float = 1.5) -> Probe:
    address = _ipv4(server)
    if not address:
        return Probe("error", detail="No hay servidor DNS IPv4 para comprobar.")
    query_id = randbelow(65536)
    question = b"\x07example\x03com\x00" + struct.pack("!HH", 1, 1)
    message = struct.pack("!6H", query_id, 0x0100, 1, 0, 0, 0) + question
    started = time.monotonic()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as conn:
            conn.settimeout(timeout)
            conn.connect((address, 53))
            conn.send(message)
            data = conn.recv(4096)
        if len(data) < 12 + len(question):
            return Probe("error", detail="Respuesta DNS incompleta.")
        returned, flags, questions, answers, _, _ = struct.unpack("!6H", data[:12])
        if returned != query_id or not (flags & 0x8000) or questions != 1 or data[12:12+len(question)].lower() != question.lower():
            return Probe("error", detail="Respuesta DNS no válida.")
        if flags & 0x0200:
            return Probe("error", detail="Respuesta DNS truncada; prueba UDP no concluyente.")
        code = flags & 15
        if code or answers == 0 or len(data) <= 12 + len(question):
            return Probe("error", detail=f"DNS respondió sin resolver example.com (RCODE {code}).")
        return Probe("ok", (time.monotonic() - started) * 1000, "Consulta DNS de example.com resuelta.")
    except socket.timeout:
        return Probe("timeout", detail="La consulta DNS UDP no recibió respuesta.")
    except OSError as error:
        return Probe("error", detail=f"Error de consulta DNS: {error}")


def base_targets(info: NetworkInfo) -> list[Target]:
    targets = []
    if info.gateway:
        targets.append(Target("router", "Router / Puerta de enlace", info.gateway, "Router", True))
    if info.dns:
        targets.append(Target("dns", "DNS configurado", info.dns[0], "DNS", False))
    targets.extend([Target("cf", "Cloudflare", "1.1.1.1", "Internet"), Target("google", "Google DNS", "8.8.8.8", "Internet")])
    return targets


def config_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".config"))
    return base / "Nah086" / "AudREd" / "settings.json"


def load_config(path: Path | None = None) -> tuple[list[Target], int, bool]:
    try:
        data = json.loads((path or config_path()).read_text(encoding="utf-8"))
        targets = []
        seen = set()
        for item in data.get("targets", [])[:MAX_CUSTOM_TARGETS]:
            try:
                addr = normalize_target(item["address"])
                name = str(item["name"]).strip()[:80] or addr
                key = str(item["key"])
                if not re.fullmatch(r"custom-[a-zA-Z0-9]{8,40}", key) or key in seen:
                    continue
                seen.add(key)
                targets.append(Target(key, name, addr, "Equipo", bool(item.get("critical", True))))
            except (KeyError, TypeError, ValueError):
                continue
        interval = int(data.get("interval", 5))
        return targets, max(2, min(60, interval)), bool(data.get("sound", True))
    except (OSError, ValueError, TypeError, AttributeError):
        return [], 5, True


def save_config(targets: list[Target], interval: int, sound: bool, path: Path | None = None) -> None:
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({"targets": [dict(key=t.key, name=t.name, address=t.address, critical=t.critical) for t in targets],
                                "interval": interval, "sound": sound}, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def csv_safe(value) -> str:
    text = str(value)
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def export_events(events: list[Event], path: Path) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file, delimiter=";")
        writer.writerow(["Fecha local", "Equipo", "Dirección", "Evento", "Detalle", "Crítico"])
        for event in events:
            writer.writerow([datetime.fromtimestamp(event.at).strftime("%Y-%m-%d %H:%M:%S"), csv_safe(event.name),
                             csv_safe(event.address), csv_safe(event.kind), csv_safe(event.message), "Sí" if event.critical else "No"])


def diagnosis(tracks: dict[str, Track], dns: Probe | None) -> str:
    router = tracks.get("router")
    external = [tracks[k] for k in ("cf", "google") if k in tracks and tracks[k].history]
    if router and router.state == "down":
        return "El router no responde a ICMP: revisa Wi-Fi, cable y puerta de enlace."
    if external and all(t.state == "down" for t in external):
        return "No responden los destinos externos. Verifica salida a Internet; ICMP puede estar bloqueado."
    if dns and dns.state != "ok" and any(t.state == "up" for t in external):
        return "Hay respuesta externa por IP, pero la consulta DNS falló. Revisa los DNS."
    if external and all(t.state == "up" for t in external) and dns and dns.state == "ok":
        return "Respuesta de destinos externos y resolución DNS confirmadas."
    if any(t.state == "suspect" for t in tracks.values()):
        return "Se detectó una interrupción de una muestra; esperando confirmación."
    return "Diagnóstico inicial o parcial; revisa los indicadores."
