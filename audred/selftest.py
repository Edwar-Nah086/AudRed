"""Smoke test for the Windows executable. No network inventory is scanned."""
import os
import tkinter as tk
from . import __author__, __version__, core
from .app import App


def run():
    parsed = core.parse_ping("Respuesta desde 127.0.0.1: bytes=32 tiempo<1ms TTL=128")
    if parsed.state != "ok" or parsed.latency != .5:
        raise RuntimeError("Parser de ping incorrecto")
    if os.name == "nt":
        loopback = core.ping("127.0.0.1")
        if loopback.state != "ok":
            raise RuntimeError("Ping de loopback falló: " + loopback.detail)
        detected = core.discover_network()
        if not detected.local_ip:
            raise RuntimeError("No se pudo detectar la interfaz IPv4 de Windows")
        root = App(test_mode=True)
        try:
            root.withdraw()
            root.update_idletasks()
            def labels(parent):
                for widget in parent.winfo_children():
                    if isinstance(widget, tk.Label):
                        yield widget.cget("text")
                    yield from labels(widget)
            if __author__ not in list(labels(root)):
                raise RuntimeError("No aparece la firma de autor")
            root.set_network(core.NetworkInfo("Prueba", "192.168.0.10", 24, "192.168.0.1", ("192.168.0.1",), 1))
            root.receive_poll(([(root.targets[0],core.Probe("ok",1.0))],"192.168.0.1",core.Probe("ok",15.0)))
            root.show_tab("devices")
            root.show_tab("alerts")
            root.show_tab("monitor")
            root.update_idletasks()
            if root.metrics["router"][0].cget("text") != "1.0 ms":
                raise RuntimeError("Indicador del router incorrecto")
        finally:
            root.close()
        return "PASS: ejecutable Windows, ping loopback, detección IPv4, interfaz, indicadores y firma Nah086"
    return f"PASS: parser de ping y carga de módulos · AudREd {__version__}"
