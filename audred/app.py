"""Desktop interface for AudREd. All collected data stays on the local PC."""
from __future__ import annotations

import queue
import sys
import threading
import time
import tkinter as tk
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __author__, __version__, core

# Refined split-tone interface: quiet light workspace, ink sidebar.
BG, SIDE, PANEL, CARD = "#f3f5f9", "#172033", "#ffffff", "#edf0f6"
TEXT, MUTED, LINE = "#172335", "#57677e", "#dce3ee"
ACCENT, SOFT, RED, AMBER, BLUE = "#4057d9", "#edf0ff", "#b52e47", "#925600", "#5368e6"
GREEN, GREEN_SOFT, AMBER_SOFT, RED_SOFT = "#08744e", "#ecf8f3", "#fff5e6", "#ffedf0"
SIDE_TEXT, SIDE_MUTED, SIDE_CARD, SIDE_ACTIVE, SIDE_ACCENT = "#f5f7ff", "#aab7ce", "#233048", "#303d60", "#aebcff"
ROW_BG = {"waiting": PANEL, "up": PANEL, "suspect": AMBER_SOFT, "down": RED_SOFT, "error": AMBER_SOFT}
FONT = "Segoe UI"
STATUS = {"waiting": "Esperando", "up": "En línea", "suspect": "Intermitencia", "down": "Sin respuesta", "error": "Error de prueba"}
STATUS_COLOR = {"waiting": MUTED, "up": GREEN, "suspect": AMBER, "down": RED, "error": AMBER}


def latency(value):
    return "—" if value is None else ("<1 ms" if value < 1 else f"{value:.1f} ms")


def clock(timestamp):
    return datetime.fromtimestamp(timestamp).strftime("%H:%M:%S")


class App(tk.Tk):
    def __init__(self, test_mode=False):
        super().__init__()
        self.title("AudREd — Network Pulse · Nah086")
        self.geometry("1210x770")
        self.minsize(980, 660)
        self.configure(bg=BG)
        try:
            base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
            self.iconbitmap(str(base / "assets" / "audred.ico"))
        except (tk.TclError, OSError):
            pass
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.test_mode = test_mode
        custom, interval, sound = ([], 5, False) if test_mode else core.load_config()
        self.custom = custom
        self.interval = tk.StringVar(value=str(interval))
        self.sound = tk.BooleanVar(value=sound)
        self.info = core.NetworkInfo()
        self.targets = core.base_targets(self.info) + self.custom
        self.tracks = {t.key: core.Track() for t in self.targets}
        self.events = deque(maxlen=core.MAX_EVENTS)
        self.devices = []
        self.selected_target = self.targets[0].key if self.targets else ""
        self.messages = queue.Queue()
        self.running = False
        self.polling = False
        self.detecting = False
        self.auto_started = False
        self.scan_running = False
        self.closed = False
        self.next_poll = None
        self.scan_cancel = threading.Event()
        self.current_tab = "monitor"
        self.last_dns = None
        self.setup_style()
        self.build()
        self.refresh_targets()
        self.show_tab("monitor")
        self.after(80, self.drain)
        if not test_mode:
            self.after(200, self.detect_network)

    def setup_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=(FONT, 10), background=BG, foreground=TEXT)
        style.configure("Treeview", fieldbackground=PANEL, background=PANEL, foreground=TEXT, borderwidth=0, rowheight=34, relief="flat")
        style.configure("Treeview.Heading", background=CARD, foreground=MUTED, borderwidth=0, font=(FONT, 9, "bold"), padding=(9, 8))
        style.map("Treeview", background=[("selected", "#dee5ff")], foreground=[("selected", "#243b93")])
        style.configure("TCombobox", fieldbackground=PANEL, background=CARD, foreground=TEXT, padding=6, arrowcolor=ACCENT, bordercolor=LINE, lightcolor=LINE, darkcolor=LINE)
        style.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", TEXT)])
        style.configure("Vertical.TScrollbar", background="#c8d2e3", troughcolor=PANEL, bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL, borderwidth=0, arrowsize=12)
        style.configure("Pulse.Horizontal.TProgressbar", troughcolor=CARD, background=ACCENT, borderwidth=0, thickness=7)
        self.option_add("*TCombobox*Listbox.background", PANEL)
        self.option_add("*TCombobox*Listbox.foreground", TEXT)

    def label(self, parent, text, size=10, bold=False, color=TEXT, **kwargs):
        return tk.Label(parent, text=text, font=(FONT, size, "bold" if bold else "normal"), fg=color,
                        bg=parent.cget("bg"), anchor="w", **kwargs)

    def button(self, parent, text, action, primary=False):
        return tk.Button(parent, text=text, command=action, bg=ACCENT if primary else CARD,
                         fg="#ffffff" if primary else TEXT, activebackground="#3044b2" if primary else "#dfe5ef",
                         activeforeground="#ffffff" if primary else TEXT, disabledforeground="#8d97aa",
                         bd=0, highlightthickness=0, relief="flat", font=(FONT, 10, "bold"), padx=14, pady=9, cursor="hand2")

    def panel(self, parent, **kwargs):
        return tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=LINE, **kwargs)

    def tree(self, parent, columns, height=6):
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="both", expand=True)
        tree = ttk.Treeview(row, columns=[item[0] for item in columns], show="headings", height=height, selectmode="browse")
        for key, name, width, stretch in columns:
            tree.heading(key, text=name)
            tree.column(key, width=width, minwidth=55, stretch=stretch, anchor="w")
        scrollbar = ttk.Scrollbar(row, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        for state, color in STATUS_COLOR.items():
            tree.tag_configure(state, foreground=color, background=ROW_BG[state])
        return tree

    def build(self):
        sidebar = tk.Frame(self, bg=SIDE, width=228)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        brand = tk.Frame(sidebar, bg=SIDE)
        brand.pack(fill="x", padx=20, pady=(25, 28))
        logo = tk.Canvas(brand, width=54, height=54, bg=SIDE, highlightthickness=0)
        logo.create_rectangle(13, 2, 41, 52, fill=ACCENT, outline="")
        logo.create_rectangle(2, 13, 52, 41, fill=ACCENT, outline="")
        for x, y in ((2, 2), (29, 2), (2, 29), (29, 29)):
            logo.create_oval(x, y, x+23, y+23, fill=ACCENT, outline="")
        logo.create_line(10, 29, 18, 29, 23, 15, 30, 39, 36, 23, 41, 29, 45, 29, fill="#ffffff", width=3, capstyle="round", joinstyle="round")
        logo.pack(anchor="w", pady=(0, 9))
        self.label(brand, "AudREd", 25, True, SIDE_TEXT).pack(anchor="w")
        self.label(brand, "NETWORK PULSE  /  DESK", 8, True, SIDE_MUTED).pack(anchor="w", pady=(3, 0))
        tk.Frame(sidebar, bg="#33415a", height=1).pack(fill="x", padx=20, pady=(0, 16))
        self.label(sidebar, "ESPACIO DE TRABAJO", 8, True, SIDE_MUTED).pack(anchor="w", padx=20, pady=(0, 8))
        self.nav = {}
        for key, name in [("monitor", "01   Monitor en vivo"), ("devices", "02   Dispositivos LAN"), ("alerts", "03   Alertas y eventos")]:
            b = tk.Button(sidebar, text=name, anchor="w", command=lambda key=key: self.show_tab(key),
                          fg=SIDE_MUTED, bg=SIDE, activebackground=SIDE_ACTIVE, activeforeground=SIDE_TEXT, relief="flat",
                          bd=0, highlightthickness=0, padx=14, pady=13, font=(FONT, 10, "bold"), cursor="hand2")
            b.pack(fill="x", padx=12, pady=3)
            self.nav[key] = b
        tk.Frame(sidebar, bg=SIDE).pack(fill="both", expand=True)
        security = tk.Frame(sidebar, bg=SIDE_CARD, padx=13, pady=12)
        security.pack(fill="x", padx=16, pady=15)
        self.label(security, "●  PRIVACIDAD LOCAL", 9, True, "#9ce1c3").pack(anchor="w")
        self.label(security, "Sin cuentas ni telemetría.\nTus registros se quedan en tu PC.", 8, color=SIDE_MUTED,
                   justify="left", wraplength=175).pack(anchor="w", pady=(5, 0))
        self.label(sidebar, "DESARROLLADO POR", 8, True, SIDE_MUTED).pack(anchor="w", padx=20)
        self.label(sidebar, __author__, 18, True, SIDE_TEXT).pack(anchor="w", padx=20)
        self.label(sidebar, f"Versión {__version__}", 9, color=SIDE_MUTED).pack(anchor="w", padx=20, pady=(0, 22))

        main = tk.Frame(self, bg=BG, padx=23, pady=16)
        main.pack(side="left", fill="both", expand=True)
        header = tk.Frame(main, bg=BG)
        header.pack(fill="x")
        left = tk.Frame(header, bg=BG)
        left.pack(side="left", fill="x", expand=True)
        self.label(left, "AUDRED  /  DIAGNÓSTICO DE RED", 9, True, ACCENT).pack(anchor="w")
        self.heading = self.label(left, "Monitor en vivo", 25, True)
        self.heading.pack(anchor="w", pady=(2, 0))
        self.detect_btn = self.button(header, "Detectar red", self.detect_network)
        self.detect_btn.pack(side="right", padx=(8, 0))
        self.monitor_btn = self.button(header, "▶ Iniciar", self.toggle_run, True)
        self.monitor_btn.pack(side="right")

        # Separate connection information from the workspace title, so it has
        # the full width available even with smaller displays.
        connection = self.panel(main, padx=12, pady=7)
        connection.pack(fill="x", pady=(10, 0))
        self.label(connection, "RED ACTUAL", 8, True, ACCENT).pack(side="left", padx=(0, 12))
        self.network_text = self.label(connection, "Buscando configuración de red…", 9, color=MUTED, wraplength=720, justify="left")
        self.network_text.pack(side="left", fill="x", expand=True)
        connection.bind("<Configure>", lambda event: self.network_text.config(wraplength=max(220, event.width-115)))

        metric_row = tk.Frame(main, bg=BG)
        metric_row.pack(fill="x", pady=(12, 11))
        self.metrics = {}
        for i, (key, title, mark) in enumerate([("router", "ROUTER", "01"), ("internet", "INTERNET (PING)", "02"), ("dns", "DNS REAL", "03"), ("critical", "CRÍTICOS SIN RESP.", "04")]):
            metric_row.grid_columnconfigure(i, weight=1, uniform="metric")
            box = self.panel(metric_row, padx=11, pady=10)
            box.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 7, 0))
            card_head = tk.Frame(box, bg=PANEL)
            card_head.pack(fill="x")
            self.label(card_head, title, 8, True, MUTED).pack(side="left")
            badge = tk.Label(card_head, text=mark, font=(FONT, 8, "bold"), fg=ACCENT, bg=SOFT, padx=4, pady=2)
            badge.pack(side="right")
            value = self.label(box, "—", 19, True, TEXT)
            value.pack(anchor="w", pady=(5, 0))
            small = self.label(box, "Esperando", 8, color=MUTED)
            small.pack(anchor="w", pady=(2, 0))
            self.metrics[key] = (value, small)

        self.surface = tk.Frame(main, bg=BG)
        self.surface.pack(fill="both", expand=True)
        self.views = {}
        for key in ("monitor", "devices", "alerts"):
            self.views[key] = tk.Frame(self.surface, bg=BG)
        self.build_monitor(self.views["monitor"])
        self.build_devices(self.views["devices"])
        self.build_alerts(self.views["alerts"])
        self.footer = self.label(main, "Listo. El descubrimiento LAN se realiza bajo pedido.", 9, color=MUTED, wraplength=850)
        self.footer.pack(fill="x", pady=(9, 0))
        self.footer.configure(bg=BG)

    def build_monitor(self, parent):
        top = self.panel(parent, padx=12, pady=10)
        top.pack(fill="both", expand=True, pady=(0, 10))
        toolbar = tk.Frame(top, bg=PANEL)
        toolbar.pack(fill="x", pady=(0, 8))
        self.label(toolbar, "Equipos monitorizados", 12, True).pack(side="left")
        self.button(toolbar, "+ Equipo", self.add_target, True).pack(side="right", padx=(5, 0))
        self.button(toolbar, "Quitar", self.remove_target).pack(side="right", padx=(5, 0))
        self.label(toolbar, "Intervalo (s)", 9, color=MUTED).pack(side="right", padx=(5, 5))
        combo = ttk.Combobox(toolbar, state="readonly", textvariable=self.interval, values=["2","3","5","10","15","30","60"], width=4)
        combo.pack(side="right")
        combo.bind("<<ComboboxSelected>>", lambda _: self.save_settings())
        self.target_tree = self.tree(top, [("name","Equipo",220,True),("address","Dirección",125,True),("role","Tipo",70,False),
                                           ("status","Estado",115,False),("ping","Ping",76,False),("loss","Sin resp.",78,False)], height=5)
        self.target_tree.bind("<<TreeviewSelect>>", self.select_target)
        self.label(top, "Selecciona un equipo para ver su tendencia. Una muestra fallida no prueba que un servicio esté fuera de línea.",
                   9, color=MUTED, wraplength=825).pack(anchor="w", pady=(7, 0))
        chartbox = self.panel(parent, padx=12, pady=9)
        chartbox.pack(fill="x")
        row = tk.Frame(chartbox, bg=PANEL)
        row.pack(fill="x")
        self.chart_title = self.label(row, "Latencia por muestra", 11, True)
        self.chart_title.pack(side="left")
        self.chart_summary = self.label(row, "—", 9, color=MUTED)
        self.chart_summary.pack(side="right")
        self.chart = tk.Canvas(chartbox, bg=PANEL, height=153, highlightthickness=0)
        self.chart.pack(fill="x", expand=True, pady=(5, 1))
        self.chart.bind("<Configure>", lambda _: self.draw_chart())

    def build_devices(self, parent):
        card = self.panel(parent, padx=14, pady=13)
        card.pack(fill="both", expand=True)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x")
        self.label(row, "Inventario de la subred", 12, True).pack(side="left")
        self.scan_btn = self.button(row, "Explorar LAN", self.start_scan, True)
        self.scan_btn.pack(side="right")
        self.scan_stop = self.button(row, "Cancelar", self.cancel_scan)
        self.scan_stop.pack(side="right", padx=7)
        self.scan_stop.config(state="disabled")
        self.scan_text = self.label(card, "Detecta primero la red. La exploración es manual y utiliza ICMP y caché ARP.", 9, color=MUTED, wraplength=810)
        self.scan_text.pack(fill="x", pady=(10, 8))
        self.scan_progress = ttk.Progressbar(card, style="Pulse.Horizontal.TProgressbar", mode="determinate", maximum=100)
        self.scan_progress.pack(fill="x", pady=(0, 10))
        self.device_tree = self.tree(card, [("ip","IPv4",138,False),("mac","MAC",155,False),("status","Estado",180,True),
                                           ("ping","Ping",80,False),("note","Nota",190,True)], height=9)
        actions = tk.Frame(card, bg=PANEL)
        actions.pack(fill="x", pady=(10, 0))
        self.button(actions, "Monitorizar seleccionado", self.monitor_device, True).pack(side="left")
        self.label(card, "Un registro de caché ARP no confirma que un equipo siga conectado. Algunos dispositivos no responden a ping.",
                   9, color=MUTED, wraplength=810, justify="left").pack(anchor="w", pady=(8, 0))

    def build_alerts(self, parent):
        card = self.panel(parent, padx=14, pady=13)
        card.pack(fill="both", expand=True)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", pady=(0, 10))
        self.label(row, "Registro de conectividad", 12, True).pack(side="left")
        self.button(row, "Exportar CSV", self.export_log, True).pack(side="right")
        sound = tk.Checkbutton(row, text="Aviso sonoro", variable=self.sound, command=self.save_settings, bg=PANEL, fg=TEXT,
                               activebackground=PANEL, activeforeground=ACCENT, selectcolor=SOFT, font=(FONT, 10))
        sound.pack(side="right", padx=12)
        self.event_tree = self.tree(card, [("time","Hora",80,False),("name","Equipo",155,True),("kind","Evento",120,False),
                                           ("message","Detalle",320,True)], height=10)
        self.label(card, "La primera pérdida queda registrada. Dos intentos sin respuesta generan alerta; el aviso sonoro solo se activa en críticos.",
                   9, color=MUTED, wraplength=810, justify="left").pack(anchor="w", pady=(10, 0))

    def show_tab(self, key):
        self.current_tab = key
        for name, view in self.views.items():
            if name == key:
                view.pack(fill="both", expand=True)
            else:
                view.pack_forget()
        for name, button in self.nav.items():
            button.config(bg=SIDE_ACTIVE if name == key else SIDE, fg=SIDE_TEXT if name == key else SIDE_MUTED)
        self.heading.config(text={"monitor":"Monitor en vivo", "devices":"Dispositivos LAN", "alerts":"Alertas y eventos"}[key])
        if key == "monitor":
            self.after_idle(self.draw_chart)

    def save_settings(self):
        if self.test_mode:
            return
        try:
            core.save_config(self.custom, int(self.interval.get()), self.sound.get())
        except (OSError, ValueError) as error:
            self.footer.config(text=f"No se pudo guardar la configuración: {error}")

    def detect_network(self):
        if self.detecting or self.closed:
            return
        if self.scan_running:
            self.scan_cancel.set()
        self.detecting = True
        self.detect_btn.config(state="disabled")
        self.network_text.config(text="Detectando interfaz, IPv4, puerta de enlace y DNS…")
        def worker():
            self.messages.put(("network", core.discover_network()))
        threading.Thread(target=worker, daemon=True).start()

    def set_network(self, info):
        self.info = info
        self.detecting = False
        self.detect_btn.config(state="normal")
        if info.local_ip:
            self.network_text.config(text=f"{info.interface}  ·  {info.local_ip}/{info.prefix}  ·  Router {info.gateway or '—'}  ·  DNS {', '.join(info.dns) or '—'}")
            try:
                network, bounded = core.local_scan_network(info)
                self.scan_text.config(text=f"Subred disponible: {network}" + (" · limitada a /24" if bounded else "") + ". Pulsa Explorar LAN.")
            except ValueError as error:
                self.scan_text.config(text=str(error))
        else:
            self.network_text.config(text="No se detectó ruta IPv4 predeterminada. Aún puedes monitorizar direcciones manualmente.")
            self.scan_text.config(text="No hay una subred privada detectable. Conecta una interfaz con IPv4 y vuelve a detectar.")
        self.last_dns = None
        self.rebuild_targets()
        if not self.auto_started and not self.test_mode:
            self.auto_started = True
            self.running = True
            self.monitor_btn.config(text="Ⅱ Pausar")
            self.schedule_poll(0)
        self.refresh_metrics()

    def rebuild_targets(self):
        old = {t.key: t for t in self.targets}
        self.targets = core.base_targets(self.info) + self.custom
        self.tracks = {t.key: self.tracks[t.key] if t.key in self.tracks and old[t.key].address == t.address else core.Track() for t in self.targets}
        if self.selected_target not in self.tracks:
            self.selected_target = self.targets[0].key if self.targets else ""
        self.refresh_targets()

    def toggle_run(self):
        if self.running:
            self.running = False
            self.monitor_btn.config(text="▶ Iniciar")
            if self.next_poll is not None:
                self.after_cancel(self.next_poll)
                self.next_poll = None
            self.footer.config(text="Monitor pausado. La ronda en curso puede finalizar.")
        else:
            self.running = True
            self.monitor_btn.config(text="Ⅱ Pausar")
            self.schedule_poll(0)

    def schedule_poll(self, delay=None):
        if self.closed or not self.running or self.polling:
            return
        if self.next_poll is not None:
            self.after_cancel(self.next_poll)
        self.next_poll = self.after(int(self.interval.get()) * 1000 if delay is None else delay, self.poll)

    def poll(self):
        self.next_poll = None
        if not self.running or self.polling:
            return
        self.polling = True
        targets = list(self.targets)
        server = self.info.dns[0] if self.info.dns else "1.1.1.1"
        self.footer.config(text="Midiendo latencia y consulta DNS…")
        def worker():
            try:
                with ThreadPoolExecutor(max_workers=8) as pool:
                    futures = [(t, pool.submit(core.ping, t.address, 900)) for t in targets]
                    dns = pool.submit(core.dns_probe, server)
                    output = [(target, future.result()) for target, future in futures]
                    self.messages.put(("poll", (output, server, dns.result())))
            except Exception as error:
                self.messages.put(("poll_error", str(error)))
        threading.Thread(target=worker, daemon=True).start()

    def receive_poll(self, data):
        self.polling = False
        output, server, dns = data
        current = {t.key:t for t in self.targets}
        for target, sample in output:
            if target.key not in current or current[target.key].address != target.address:
                continue
            for event in self.tracks[target.key].apply(current[target.key], sample):
                self.record_event(event)
        expected_server = self.info.dns[0] if self.info.dns else "1.1.1.1"
        if server == expected_server:
            old = self.last_dns[1] if self.last_dns and self.last_dns[0] == server else None
            if old and old.state == "ok" and dns.state != "ok":
                self.record_event(core.Event(dns.at, "Consulta DNS", server, "DNS sin resolver", dns.detail))
            elif old and old.state != "ok" and dns.state == "ok":
                self.record_event(core.Event(dns.at, "Consulta DNS", server, "Recuperado", dns.detail))
            self.last_dns = (server, dns)
        self.refresh_targets()
        self.refresh_metrics()
        diagnosis = core.diagnosis(self.tracks, self.last_dns[1] if self.last_dns else None)
        self.footer.config(text=f"{clock(time.time())} · {diagnosis}" + (" · Pausado" if not self.running else ""))
        self.schedule_poll()

    def record_event(self, event):
        self.events.append(event)
        if self.event_tree:
            self.refresh_events()
        if event.critical and event.kind == "Sin respuesta" and self.sound.get():
            self.bell()

    def refresh_targets(self):
        children = self.target_tree.get_children()
        if children:
            self.target_tree.delete(*children)
        for target in self.targets:
            track = self.tracks[target.key]
            sample = track.history[-1] if track.history else None
            loss = track.loss_percent
            self.target_tree.insert("", "end", iid=target.key, values=(("★ " if target.critical else "") + target.name,
                                    target.address, target.role, STATUS[track.state], latency(sample.latency if sample else None),
                                    "—" if loss is None else f"{loss:.0f}%"), tags=(track.state,))
        if self.selected_target and self.target_tree.exists(self.selected_target):
            self.target_tree.selection_set(self.selected_target)
        self.draw_chart()

    def select_target(self, _event=None):
        selection = self.target_tree.selection()
        if selection:
            self.selected_target = selection[0]
            self.draw_chart()

    def metric(self, key, value, caption, color=TEXT):
        self.metrics[key][0].config(text=value, fg=color)
        self.metrics[key][1].config(text=caption)

    def refresh_metrics(self):
        router = self.tracks.get("router")
        if router is not None and router.history:
            sample = router.history[-1]
            self.metric("router", latency(sample.latency) if sample.state == "ok" else ("Sin ICMP" if router.state == "down" else "Revisar"), self.info.gateway, STATUS_COLOR[router.state])
        else:
            self.metric("router", "—", "Sin medición", MUTED)
        net = [self.tracks[k] for k in ("cf","google") if k in self.tracks and self.tracks[k].history]
        if not net:
            self.metric("internet", "—", "Sin medición", MUTED)
        else:
            up = sum(t.state == "up" for t in net)
            self.metric("internet", "Responde" if up == len(net) else "Parcial" if up else "Sin ICMP", f"{up}/{len(net)} destinos responden", GREEN if up == len(net) else AMBER)
        if self.last_dns:
            server, sample = self.last_dns
            self.metric("dns", latency(sample.latency) if sample.state == "ok" else "Sin resolver", server + ("" if self.info.dns else " · alternativo"), GREEN if sample.state == "ok" else AMBER)
        else:
            self.metric("dns", "—", "Consulta example.com", MUTED)
        down = sum(t.critical and self.tracks[t.key].state == "down" for t in self.targets)
        critical = sum(t.critical for t in self.targets)
        self.metric("critical", str(down), f"{critical} equipo(s) críticos", RED if down else GREEN)

    def draw_chart(self):
        canvas = self.chart
        canvas.delete("all")
        width, height = max(canvas.winfo_width(), 300), max(canvas.winfo_height(), 140)
        left, top, right, bottom = 47, 10, width-12, height-26
        track = self.tracks.get(self.selected_target)
        target = next((t for t in self.targets if t.key == self.selected_target), None)
        self.chart_title.config(text=("Latencia · " + target.name) if target else "Latencia por muestra")
        if track is None or not track.history:
            self.chart_summary.config(text="Aún sin muestras")
            canvas.create_text(width/2,height/2,text="Esperando mediciones…", fill=MUTED, font=(FONT,11))
            return
        items = list(track.history)[-60:]
        values = [x.latency for x in items if x.state == "ok" and x.latency is not None]
        max_y = max(10.0, max(values, default=10.0) * 1.15)
        for fraction in (0,.25,.5,.75,1):
            y = bottom-(bottom-top)*fraction
            canvas.create_line(left,y,right,y,fill=LINE,dash=(3, 4))
            canvas.create_text(left-5,y,text=f"{max_y*fraction:.0f}",fill=MUTED,anchor="e",font=(FONT,8))
        prev = None
        for index, sample in enumerate(items):
            x = left + (right-left) * (index / max(len(items)-1,1))
            if sample.state == "ok" and sample.latency is not None:
                y = bottom-(bottom-top)*sample.latency/max_y
                if prev:
                    canvas.create_line(prev[0],prev[1],x,y,fill=BLUE,width=2.5,capstyle="round")
                canvas.create_oval(x-2.5,y-2.5,x+2.5,y+2.5,fill=BLUE,outline="")
                prev = (x,y)
            else:
                canvas.create_line(x,bottom-8,x,bottom,fill=RED if sample.state=="timeout" else AMBER,width=2)
                prev = None
        canvas.create_text(left,height-11,text=clock(items[0].at),fill=MUTED,anchor="w",font=(FONT,8))
        canvas.create_text(right,height-11,text=clock(items[-1].at),fill=MUTED,anchor="e",font=(FONT,8))
        loss = track.loss_percent
        self.chart_summary.config(text=f"Media {latency(track.average)}  ·  " + ("—" if loss is None else f"{loss:.0f}% sin resp.") + f"  ·  {len(items)} muestras")

    def add_target(self, address=""):
        if len(self.custom) >= core.MAX_CUSTOM_TARGETS:
            messagebox.showwarning("Límite de monitorización", f"Puedes añadir hasta {core.MAX_CUSTOM_TARGETS} equipos personalizados.")
            return
        dlg = tk.Toplevel(self)
        dlg.title("Nuevo equipo")
        dlg.configure(bg=PANEL)
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.grab_set()
        box = tk.Frame(dlg,bg=PANEL,padx=24,pady=20)
        box.pack(fill="both",expand=True)
        self.label(box,"Monitorizar un equipo",17,True).pack(anchor="w")
        self.label(box,"Nombre (ej. Servidor contable)",9,color=MUTED).pack(anchor="w",pady=(13,4))
        name = tk.StringVar(value="")
        addr = tk.StringVar(value=address)
        critical = tk.BooleanVar(value=True)
        def entry(var):
            return tk.Entry(box,textvariable=var,width=36,font=(FONT,11),bg=CARD,fg=TEXT,insertbackground=TEXT,bd=0,
                            highlightbackground=LINE,highlightcolor=ACCENT,highlightthickness=1)
        name_entry = entry(name)
        name_entry.pack(fill="x",ipady=7)
        self.label(box,"IPv4 o nombre del equipo",9,color=MUTED).pack(anchor="w",pady=(12,4))
        entry(addr).pack(fill="x",ipady=7)
        tk.Checkbutton(box,text="Equipo crítico (aviso ante dos fallos consecutivos)",variable=critical,bg=PANEL,fg=TEXT,
                       selectcolor=SOFT,activebackground=PANEL,activeforeground=ACCENT,font=(FONT,9)).pack(anchor="w",pady=12)
        error = self.label(box,"",9,color=RED,wraplength=320,justify="left")
        error.pack(fill="x")
        def save():
            try:
                normalized=core.normalize_target(addr.get())
                if not name.get().strip():
                    raise ValueError("Escribe un nombre para identificar el equipo.")
                if any(t.address == normalized for t in self.custom):
                    raise ValueError("Ya existe un equipo personalizado con esa dirección.")
                target=core.Target("custom-"+uuid.uuid4().hex[:12],name.get().strip()[:80],normalized,"Equipo",critical.get())
                self.custom.append(target)
                self.save_settings()
                self.selected_target=target.key
                self.rebuild_targets()
                self.refresh_metrics()
                dlg.destroy()
                self.show_tab("monitor")
            except ValueError as issue:
                error.config(text=str(issue))
        buttons=tk.Frame(box,bg=PANEL)
        buttons.pack(fill="x",pady=(10,0))
        self.button(buttons,"Guardar equipo",save,True).pack(side="right")
        self.button(buttons,"Cancelar",dlg.destroy).pack(side="right",padx=7)
        name_entry.focus_set()
        dlg.bind("<Escape>",lambda _:dlg.destroy())

    def remove_target(self):
        selected=self.target_tree.selection()
        if not selected:
            return
        key=selected[0]
        if not key.startswith("custom-"):
            messagebox.showinfo("Monitor", "Los objetivos de diagnóstico automáticos se conservan. Solo puedes quitar equipos personalizados.")
            return
        self.custom=[t for t in self.custom if t.key != key]
        self.save_settings()
        self.rebuild_targets()
        self.refresh_metrics()

    def start_scan(self):
        if self.scan_running or self.detecting:
            return
        try:
            network, bounded=core.local_scan_network(self.info)
        except ValueError as error:
            messagebox.showwarning("Subred no disponible",str(error))
            return
        self.scan_cancel.clear()
        self.scan_running=True
        self.scan_btn.config(state="disabled")
        self.scan_stop.config(state="normal")
        self.scan_progress["value"]=0
        self.scan_text.config(text=f"Explorando {network}…")
        info=self.info
        def progress(done,total):
            self.messages.put(("scan_progress",(done,total)))
        def worker():
            try:
                self.messages.put(("scan_done",core.scan_local(info,self.scan_cancel,progress)))
            except Exception as error:
                self.messages.put(("scan_error",str(error)))
        threading.Thread(target=worker,daemon=True).start()

    def cancel_scan(self):
        self.scan_cancel.set()
        self.scan_stop.config(state="disabled")
        self.scan_text.config(text="Cancelando exploración…")

    def complete_scan(self, result):
        self.scan_running=False
        self.scan_btn.config(state="normal")
        self.scan_stop.config(state="disabled")
        self.devices, summary=result
        self.scan_text.config(text=summary)
        self.scan_progress["value"]=0 if self.scan_cancel.is_set() else 100
        children=self.device_tree.get_children()
        if children:
            self.device_tree.delete(*children)
        for device in self.devices:
            self.device_tree.insert("", "end", iid=device.address, values=(device.address,device.mac or "—",device.status,latency(device.latency),device.note),
                                    tags=("up" if device.status in {"Responde ICMP","Este equipo"} else "suspect",))

    def monitor_device(self):
        selected=self.device_tree.selection()
        if selected:
            self.add_target(selected[0])
        else:
            messagebox.showinfo("Inventario","Selecciona una dirección en la tabla.")

    def refresh_events(self):
        children=self.event_tree.get_children()
        if children:
            self.event_tree.delete(*children)
        for event in reversed(self.events):
            style="down" if event.kind=="Sin respuesta" else "up" if event.kind=="Recuperado" else "suspect"
            self.event_tree.insert("","end",values=(clock(event.at),("★ " if event.critical else "")+event.name,event.kind,event.message),tags=(style,))

    def export_log(self):
        if not self.events:
            messagebox.showinfo("Registro","Aún no hay eventos para exportar.")
            return
        filename=filedialog.asksaveasfilename(defaultextension=".csv",filetypes=[("CSV de eventos","*.csv")],initialfile="AudREd-eventos.csv")
        if filename:
            try:
                core.export_events(list(self.events),Path(filename))
                self.footer.config(text="Registro CSV guardado localmente.")
            except OSError as error:
                messagebox.showerror("Error de exportación",str(error))

    def drain(self):
        if self.closed:
            return
        try:
            while True:
                kind,data=self.messages.get_nowait()
                if kind=="network":
                    self.set_network(data)
                elif kind=="poll":
                    self.receive_poll(data)
                elif kind=="poll_error":
                    self.polling=False
                    self.footer.config(text=f"Error de monitorización: {data}")
                    self.schedule_poll()
                elif kind=="scan_progress":
                    done,total=data
                    self.scan_progress["value"]=100*done/max(total,1)
                    self.scan_text.config(text=f"Exploración: {done}/{total} direcciones comprobadas.")
                elif kind=="scan_done":
                    self.complete_scan(data)
                elif kind=="scan_error":
                    self.scan_running=False
                    self.scan_btn.config(state="normal")
                    self.scan_stop.config(state="disabled")
                    self.scan_text.config(text=f"No se completó la exploración: {data}")
        except queue.Empty:
            pass
        self.after(80,self.drain)

    def close(self):
        self.closed=True
        self.running=False
        self.scan_cancel.set()
        if self.next_poll is not None:
            self.after_cancel(self.next_poll)
        self.destroy()


def launch():
    App().mainloop()
