"""Discord Counter - moderne Oberfläche (läuft auch als .exe)."""

import json
import queue
import re
import sys
import threading
import time
import tkinter as tk
import ctypes
from pathlib import Path

import customtkinter as ctk

import counter as core

BG = "#0f1013"
CARD = "#1a1b21"
CARD2 = "#24262e"
ACCENT = "#5865f2"
GREEN = "#23a55a"
GREEN_HOVER = "#1c8a4a"
RED = "#f23f43"
RED_HOVER = "#c93535"
AMBER = "#f0b232"
TEXT = "#eceef2"
MUTED = "#8f939c"
DIM = "#c9ccd3"
FONT = "Segoe UI"
VERSION = "v1.0"  # bei Änderungen hochzählen


def _short_channel(name: str) -> str:
    """'Nachrichten in #zählen' -> '#zählen' (Emoji bleiben erhalten)."""
    return name.split(" in ", 1)[-1].strip() or name


def _asset(name: str):
    """Datei neben dem Skript oder (in der exe) im entpackten Datenordner finden."""
    roots = [core.BASE, Path(__file__).resolve().parent]
    if getattr(sys, "_MEIPASS", None):
        roots.insert(0, Path(sys._MEIPASS))
    for root in roots:
        p = root / name
        if p.exists():
            return p
    return None


class GradientBar(tk.Canvas):
    """Schmaler Farbverlauf (Blurple -> Violett) als Kopfakzent."""

    def __init__(self, master, height=3):
        super().__init__(master, height=height, highlightthickness=0, bd=0, bg=BG)
        self._h = height
        self.bind("<Configure>", self._draw)

    def _draw(self, _event=None):
        self.delete("all")
        w = self.winfo_width()
        for x in range(0, w, 2):
            t = x / max(1, w - 1)
            r = int(88 + (124 - 88) * t)
            g = int(101 + (77 - 101) * t)
            b = int(242 + (255 - 242) * t)
            self.create_rectangle(x, 0, x + 2, self._h, outline="",
                                  fill=f"#{r:02x}{g:02x}{b:02x}")


def selftest() -> None:
    """Kurzer Funktionstest ohne Oberfläche; schreibt das Ergebnis in selftest.log."""
    lines = []
    try:
        cfg = dict(core.DEFAULT_CONFIG)
        if core.CONFIG_PATH.exists():
            cfg.update(json.loads(core.CONFIG_PATH.read_text(encoding="utf-8")))
        lines.append("BASE: " + str(core.BASE))
        lines.append("Kanal: " + repr(core.current_channel()))
        lines.append("UIA: " + repr([(m.author, m.number) for m in core.uia_messages(cfg, 3)]))
        lines.append("Eingabefeld: " + repr(core.uia_input_text()))
        lines.append("ERGEBNIS: OK")
    except Exception:
        import traceback
        lines.append("ERGEBNIS: FEHLER")
        lines.append(traceback.format_exc())
    (core.BASE / "selftest.log").write_text("\n".join(lines), encoding="utf-8")


class App(ctk.CTk):
    def __init__(self):
        super().__init__(fg_color=BG)
        self.title("Discord Counter")
        self.overrideredirect(True)  # randloses Overlay
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.88)

        self.engine = None
        self.thread = None
        self.overlay = None
        self.settings = None
        self.tour = None
        self.setup_open = False
        self.log_q = queue.Queue()
        self.cmd_q = queue.Queue()
        self.log_lines = []
        self.channel_now = None
        self._phase = ""
        self._phase_at = 0.0
        self.cfg = self._load_cfg()
        self.locked_channel = self.cfg.get("channel") or ""

        self._build()
        # exakt auf den Inhalt schrumpfen - gespeichert wird nur die POSITION wiederhergestellt
        self.update_idletasks()
        height = max(190, self.winfo_reqheight())
        m = re.search(r"([+-]\d+)([+-]\d+)$", self.cfg.get("window_geometry") or "")
        self.geometry(f"332x{height}" + (f"{m.group(1)}{m.group(2)}" if m else ""))

        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(50, self._pump)
        self.after(400, self._refresh_channel)  # erst zeigen, dann Discord abfragen
        self.after(200, self._register_hotkeys)  # keyboard kostet ~90 ms Importzeit
        self.after(3000, self._auto_refresh)
        self.after(250, self._place_overlay)
        if not self.cfg.get("tour_done"):
            self.after(600, self._start_tour)

    def _register_hotkeys(self) -> None:
        try:
            kb = core._kb()
            kb.add_hotkey("f8", lambda: self.cmd_q.put("f8"))
            kb.add_hotkey("f9", lambda: self.cmd_q.put("f9"))
        except Exception:
            pass

    # ------------------------------------------------------------------ aufbau

    def _load_cfg(self) -> dict:
        cfg = dict(core.DEFAULT_CONFIG)
        if core.CONFIG_PATH.exists():
            try:
                cfg.update(json.loads(core.CONFIG_PATH.read_text(encoding="utf-8")))
            except Exception:
                pass
        return cfg

    def _build(self) -> None:
        wrap = ctk.CTkFrame(self, fg_color=CARD, corner_radius=16,
                           border_width=1, border_color="#26282f")
        wrap.pack(fill="both", expand=True, padx=2, pady=2)

        head = ctk.CTkFrame(wrap, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(10, 0))
        logo_img = None
        icon_path = _asset("icon.png")
        if icon_path is not None:
            try:
                from PIL import Image
                logo_img = ctk.CTkImage(light_image=Image.open(icon_path), size=(26, 26))
            except Exception:
                logo_img = None
        logo = ctk.CTkLabel(head, text="" if logo_img else "+1", image=logo_img,
                           width=26, height=26, corner_radius=8,
                           fg_color="transparent" if logo_img else ACCENT,
                           text_color="white", font=(FONT, 11, "bold"))
        logo.pack(side="left")
        title = ctk.CTkLabel(head, text="Counter", font=(FONT, 13, "bold"), text_color=TEXT)
        title.pack(side="left", padx=(8, 0))
        self.close_btn = ctk.CTkButton(head, text="✕", width=24, height=24,
                                      fg_color="transparent", hover_color="#2e3038",
                                      text_color=MUTED, font=(FONT, 11), command=self._close)
        self.close_btn.pack(side="right")
        gear_img = None
        gear_path = _asset("gear.png")
        if gear_path is not None:
            try:
                from PIL import Image
                gear_img = ctk.CTkImage(light_image=Image.open(gear_path), size=(15, 15))
            except Exception:
                gear_img = None
        self.gear_btn = ctk.CTkButton(head, text="" if gear_img else "⚙", image=gear_img,
                                     width=24, height=24, fg_color="transparent",
                                     hover_color="#2e3038", text_color=MUTED,
                                     font=(FONT, 13), command=self._open_settings)
        self.gear_btn.pack(side="right", padx=(0, 2))
        for wgt in (head, logo, title):  # Fenster am Kopfbereich verschieben
            wgt.bind("<ButtonPress-1>", self._drag_start)
            wgt.bind("<B1-Motion>", self._drag_move)

        stat = ctk.CTkFrame(wrap, fg_color="transparent")
        stat.pack(fill="x", padx=14, pady=(6, 0))
        self.state_lbl = ctk.CTkLabel(stat, text="● BEREIT", font=(FONT, 11, "bold"),
                                     text_color=MUTED)
        self.state_lbl.pack(side="left")
        self.scan_lbl = ctk.CTkLabel(stat, text="–", font=(FONT, 11), text_color=MUTED)
        self.scan_lbl.pack(side="right")

        self.number_lbl = ctk.CTkLabel(wrap, text="–", font=(FONT, 46, "bold"),
                                      text_color=TEXT)
        self.number_lbl.pack()
        self.next_lbl = ctk.CTkLabel(wrap, text=" ", font=(FONT, 11), text_color=MUTED)
        self.next_lbl.pack()
        self.phase_lbl = ctk.CTkLabel(wrap, text=" ", font=(FONT, 12, "bold"),
                                     text_color=MUTED)
        self.phase_lbl.pack()
        self.channel_lbl = ctk.CTkLabel(wrap, text="…", font=(FONT, 11), text_color=MUTED)
        self.channel_lbl.pack(pady=(2, 0))

        self.start_btn = ctk.CTkButton(wrap, text="▶  Start  (F8)", height=36,
                                      corner_radius=10, fg_color=GREEN,
                                      hover_color=GREEN_HOVER, font=(FONT, 13, "bold"),
                                      command=self._f8)
        self.start_btn.pack(fill="x", padx=12, pady=(8, 4))

        self.status_line = ctk.CTkLabel(wrap, text="", font=(FONT, 11), text_color=MUTED,
                                       anchor="w", justify="left", wraplength=296)
        self.status_line.pack(fill="x", padx=14, pady=(0, 10))
        self._polish(self)

    # ------------------------------------------------------------------ fenster

    def _drag_start(self, e) -> None:
        self._drag_off = (e.x_root - self.winfo_x(), e.y_root - self.winfo_y())

    def _drag_move(self, e) -> None:
        if not getattr(self, "_drag_off", None):
            return
        ox, oy = self._drag_off
        self.geometry(f"+{e.x_root - ox}+{e.y_root - oy}")

    @staticmethod
    def _discord_window():
        """(hwnd, Titel, (x, y, w, h)) des Discord-Fensters oder None."""
        return core.find_window("discord")

    def _place_overlay(self) -> None:
        """Oben mittig über dem Discord-Fenster schweben."""
        w = self._discord_window()
        if w is None:
            return  # gespeicherte Position bleibt
        try:
            _hwnd, _title, (x, y, width, _height) = w
            my_w = self.winfo_width() if self.winfo_width() > 1 else 332
            self.geometry(f"+{max(0, x + (width - my_w) // 2)}+{max(0, y + 6)}")
        except Exception:
            pass

    def _focus_discord(self) -> None:
        """Fokus zurück zu Discord, damit das Tool senden darf (ohne das Fenster zu verändern)."""
        w = self._discord_window()
        if w is None:
            return
        try:
            hwnd = w[0]
            if ctypes.windll.user32.IsIconic(hwnd):
                ctypes.windll.user32.ShowWindow(hwnd, 9)  # nur minimierte Fenster wiederherstellen
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    # ------------------------------------------------------------------ status

    def _set_state(self, text: str, kind: str) -> None:
        if getattr(self, "_state", None) == (text, kind):
            return
        self._state = (text, kind)
        fg = {"run": GREEN, "pause": AMBER}.get(kind, MUTED)
        self.state_lbl.configure(text=f"● {text}", text_color=fg)

    def _refresh_channel(self) -> None:
        if self.engine and self.engine.running:
            # UIA-Objekte gehören während des Laufs dem Worker-Thread -> nur letzten Stand zeigen
            s = self.settings
            if s is not None and s.winfo_exists() and self.channel_now:
                self.settings_channel.configure(text=_short_channel(self.channel_now),
                                                text_color=MUTED)
            return
        name = core.current_channel()
        self.channel_now = name
        if name:
            text = _short_channel(name)
            if self.locked_channel and self.locked_channel == name:
                text += "  ·  gesperrt"
            self.channel_lbl.configure(text=text, text_color=MUTED)
        elif core.find_window("discord"):
            self.channel_lbl.configure(text="Kein Chat offen - Zähl-Channel öffnen",
                                       text_color=AMBER)
        else:
            self.channel_lbl.configure(text="Discord nicht gefunden", text_color=RED)
        s = self.settings
        if s is not None and s.winfo_exists():
            if name:
                self.settings_channel.configure(text=_short_channel(name), text_color=TEXT)
            elif core.find_window("discord"):
                self.settings_channel.configure(text="Kein Chat offen", text_color=AMBER)
            else:
                self.settings_channel.configure(text="Discord nicht gefunden", text_color=RED)

    def _auto_refresh(self) -> None:
        """Kanal-Anzeige regelmäßig aktualisieren (z.B. nach Channel-Wechsel in Discord)."""
        if not (self.engine and self.engine.running):
            self._refresh_channel()
        self.after(2000, self._auto_refresh)

    # ------------------------------------------------------------------ einstellungen

    def _current_cfg(self) -> dict:
        cfg = dict(self.cfg)
        s = self.settings
        if s is not None and s.winfo_exists():
            names = [n.strip() for n in self.name_entry.get().split(",") if n.strip()]
            if names:
                cfg["my_names"] = names
            try:
                dmin = max(0.0, float(self.delay_min.get()) / 1000)
                dmax = max(dmin, float(self.delay_max.get()) / 1000)
                cfg["delay_min"], cfg["delay_max"] = dmin, dmax
            except ValueError:
                pass
            cfg["dry_run"] = bool(self.test_switch.get())
            cfg["channel"] = self.locked_channel
            cfg["recognition"] = self.recognition_menu.get()
            try:
                cfg["ocr_scale"] = max(1, min(6, int(self.ocr_scale_entry.get())))
            except ValueError:
                pass
        return cfg

    def _section(self, parent, title: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=14,
                           border_width=1, border_color="#26282f")
        card.pack(fill="x", padx=18, pady=(10, 0))
        ctk.CTkLabel(card, text=title, font=(FONT, 9, "bold"),
                     text_color=MUTED).pack(anchor="w", padx=14, pady=(10, 0))
        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="x", padx=14, pady=(6, 12))
        return body

    RECOGNITION_HINTS = {
        "auto": ("UIA, wenn möglich – sonst OCR. UIA liest Discord direkt: exakt, "
                 "~0,3 ms pro Prüfung. OCR (Screenshot + Windows-OCR) nur als Fallback: "
                 "30–150 ms je Änderung."),
        "uia": ("Liest die Nachrichten direkt aus dem Discord-Fenster (UI Automation): "
                "exakt, ~0,3 ms pro Prüfung, kein Screenshot, keine Lesefehler."),
        "ocr": ("Fotografiert den markierten Bereich und liest ihn mit Windows-OCR: "
                "~5 ms Screenshot + 30–150 ms OCR je Änderung – langsamer und "
                "fehleranfälliger, aber unabhängig von der Discord-Oberfläche."),
    }

    def _update_recognition_hint(self, mode: str) -> None:
        hint = self.RECOGNITION_HINTS.get(mode, "")
        if self.engine and self.engine.running:
            hint += f"  Letzte Messung: {self.engine.last_scan_ms:.1f} ms"
        self.recognition_hint.configure(text=hint)

    def _polish(self, root) -> None:
        """Hand-Cursor über allen Buttons."""
        for w in root.winfo_children():
            if isinstance(w, ctk.CTkButton):
                try:
                    w.configure(cursor="hand2")
                except Exception:
                    pass
            self._polish(w)

    def _place_settings(self, s, side="right") -> None:
        """Fenster seitlich neben das Overlay setzen – monitor-unabhängig über die Discord-Grenzen."""
        try:
            s.update_idletasks()
            mx, my, mw = self.winfo_x(), self.winfo_y(), self.winfo_width()
            sw = s.winfo_width() if s.winfo_width() > 1 else 440
            w = self._discord_window()
            if w is not None:
                _hwnd, _title, (dx, _dy, dw, _dh) = w
                left_bound, right_bound = dx, dx + dw
            else:
                left_bound, right_bound = -10000, self.winfo_screenwidth()
            if side == "left":
                x = mx - sw - 12
                if x < left_bound:
                    x = mx + mw + 12
            else:
                x = mx + mw + 12
                if x + sw > right_bound:
                    x = mx - sw - 12
            x = min(max(x, left_bound), max(left_bound, right_bound - sw))
            s.geometry(f"+{x}+{my}")
        except Exception:
            pass

    def _ensure_settings(self) -> None:
        """Einstellungen für die Tour öffnen und neben Tour/Overlay anordnen."""
        if self.settings is None or not self.settings.winfo_exists():
            self._open_settings()
        self.after(120, self._arrange_tour_windows)

    def _arrange_tour_windows(self) -> None:
        if self.settings is not None and self.settings.winfo_exists():
            self._place_settings(self.settings, "right")
        if self.tour is not None and self.tour.winfo_exists():
            self._place_settings(self.tour, "left")

    def _start_tour(self) -> None:
        if self.tour is not None and self.tour.winfo_exists():
            self.tour.focus_force()
            return
        self.tour = SetupTour(self, self._tour_done)
        self.after(80, lambda: self._place_settings(self.tour, "left") if self.tour else None)

    def _tour_done(self) -> None:
        self.cfg["tour_done"] = True
        try:
            core.save_config(self.cfg)
        except Exception:
            pass
        self.tour = None

    def _open_settings(self) -> None:
        if self.settings is not None and self.settings.winfo_exists():
            self._close_settings()  # erneuter Klick aufs Zahnrad schließt wieder
            return
        s = ctk.CTkToplevel(self)
        s.title("Einstellungen")
        s.geometry("440x760")
        s.configure(fg_color=BG)
        s.attributes("-topmost", True)
        s.protocol("WM_DELETE_WINDOW", self._close_settings)
        icon = _asset("icon.ico")
        if icon is not None:
            try:
                s.iconbitmap(str(icon))
            except Exception:
                pass
        self.settings = s
        s.after(60, lambda: self._place_settings(s))

        head = ctk.CTkFrame(s, fg_color="transparent")
        head.pack(fill="x", padx=18, pady=(14, 0))
        ctk.CTkLabel(head, text="Einstellungen", font=(FONT, 18, "bold"),
                     text_color=TEXT).pack(side="left")
        ctk.CTkLabel(head, text="bleibt gespeichert", font=(FONT, 10),
                     text_color=MUTED).pack(side="right", pady=(6, 0))

        # Profil & Tempo
        grid = self._section(s, "PROFIL & TEMPO")
        grid.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(grid, text="Dein Name", font=(FONT, 12), text_color=MUTED).grid(
            row=0, column=0, sticky="w", padx=(0, 14), pady=(0, 8))
        self.name_entry = ctk.CTkEntry(grid, height=32, fg_color=CARD2, border_width=0,
                                      font=(FONT, 13), corner_radius=8)
        self.name_entry.grid(row=0, column=1, sticky="ew", pady=(0, 8))
        self.name_entry.insert(0, ", ".join(self.cfg.get("my_names") or []))

        ctk.CTkLabel(grid, text="Verzögerung (ms)", font=(FONT, 12),
                     text_color=MUTED).grid(row=1, column=0, columnspan=2, sticky="w")
        delay = ctk.CTkFrame(grid, fg_color="transparent")
        delay.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.delay_min = ctk.CTkEntry(delay, width=90, height=32, fg_color=CARD2,
                                     border_width=0, font=(FONT, 13), corner_radius=8,
                                     justify="center")
        self.delay_min.pack(side="left")
        self.delay_min.insert(0, str(int(round(self.cfg.get("delay_min", 0.0) * 1000))))
        ctk.CTkLabel(delay, text="–", font=(FONT, 14), text_color=MUTED).pack(
            side="left", padx=8)
        self.delay_max = ctk.CTkEntry(delay, width=90, height=32, fg_color=CARD2,
                                     border_width=0, font=(FONT, 13), corner_radius=8,
                                     justify="center")
        self.delay_max.pack(side="left")
        self.delay_max.insert(0, str(int(round(self.cfg.get("delay_max", 0.0) * 1000))))

        self.test_switch = ctk.CTkSwitch(grid, text="Testmodus (nichts senden)",
                                        font=(FONT, 13), text_color=TEXT,
                                        progress_color=ACCENT)
        self.test_switch.grid(row=3, column=0, columnspan=2, sticky="w", pady=(10, 0))
        if self.cfg.get("dry_run"):
            self.test_switch.select()

        # Erkennung
        rec = self._section(s, "ERKENNUNG")
        rec.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(rec, text="Modus", font=(FONT, 12), text_color=MUTED).grid(
            row=0, column=0, sticky="w", padx=(0, 14), pady=(0, 8))
        self.recognition_menu = ctk.CTkOptionMenu(
            rec, values=["auto", "uia", "ocr"], height=32, fg_color=CARD2,
            button_color="#2e3038", button_hover_color="#3a3d48", dropdown_fg_color=CARD2,
            font=(FONT, 13), corner_radius=8, command=self._update_recognition_hint)
        self.recognition_menu.grid(row=0, column=1, sticky="ew", pady=(0, 8))
        self.recognition_menu.set(self.cfg.get("recognition", "auto"))
        self.recognition_hint = ctk.CTkLabel(rec, text="", font=(FONT, 11),
                                            text_color=MUTED, anchor="w", justify="left",
                                            wraplength=370)
        self.recognition_hint.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        self._update_recognition_hint(self.recognition_menu.get())
        ctk.CTkLabel(rec, text="OCR-Skalierung", font=(FONT, 12), text_color=MUTED).grid(
            row=2, column=0, sticky="w", padx=(0, 14))
        self.ocr_scale_entry = ctk.CTkEntry(rec, width=90, height=32, fg_color=CARD2,
                                           border_width=0, font=(FONT, 13),
                                           corner_radius=8, justify="center")
        self.ocr_scale_entry.grid(row=2, column=1, sticky="w")
        self.ocr_scale_entry.insert(0, str(self.cfg.get("ocr_scale", 3)))

        # Kanal & Bereiche
        chan = self._section(s, "KANAL & BEREICHE")
        self.settings_channel = ctk.CTkLabel(chan, text="…", font=(FONT, 14),
                                            text_color=TEXT, anchor="w")
        self.settings_channel.pack(fill="x")
        crow = ctk.CTkFrame(chan, fg_color="transparent")
        crow.pack(fill="x", pady=(8, 0))
        ctk.CTkButton(crow, text="↻", width=36, height=30, fg_color=CARD2,
                      hover_color="#2e3038", text_color=TEXT, font=(FONT, 14),
                      corner_radius=8, command=self._refresh_channel).pack(side="left")
        ctk.CTkButton(crow, text="Diesen Channel nutzen", height=30, width=165,
                      fg_color=CARD2, hover_color="#2e3038", text_color=TEXT,
                      font=(FONT, 12), corner_radius=8,
                      command=self._lock_channel).pack(side="left", padx=(8, 0))
        ctk.CTkButton(crow, text="Bereiche einrichten", height=30, width=150,
                      fg_color=CARD2, hover_color="#2e3038", text_color=TEXT,
                      font=(FONT, 12), corner_radius=8,
                      command=self._open_setup).pack(side="left", padx=(8, 0))

        # Aktivität
        foot = ctk.CTkFrame(s, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=18, pady=(8, 14))
        ctk.CTkButton(foot, text="Fertig", height=36, corner_radius=10, fg_color=GREEN,
                      hover_color=GREEN_HOVER, font=(FONT, 13, "bold"),
                      command=self._close_settings).pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(foot, text=VERSION, font=(FONT, 10),
                     text_color=MUTED).pack(side="right", padx=(10, 0))
        ctk.CTkLabel(s, text="AKTIVITÄT", font=(FONT, 9, "bold"),
                     text_color=MUTED).pack(anchor="w", padx=22, pady=(12, 2))
        self.settings_log = ctk.CTkTextbox(s, fg_color=CARD, corner_radius=12,
                                          border_width=1, border_color="#26282f",
                                          font=("Consolas", 11), text_color=DIM,
                                          height=150)
        self.settings_log.pack(fill="both", expand=True, padx=18, pady=(0, 8))
        self.settings_log.configure(state="disabled")
        try:
            tb = self.settings_log._textbox
            tb.tag_config("ok", foreground=GREEN)
            tb.tag_config("warn", foreground=AMBER)
            tb.tag_config("accent", foreground="#8b95ff")
            tb.tag_config("dim", foreground=DIM)
        except Exception:
            pass
        for line in self.log_lines[-80:]:
            self._settings_log_line(line)

        self._polish(s)
        self._refresh_channel()

    def _close_settings(self) -> None:
        self.cfg = self._current_cfg()
        try:
            core.save_config(self.cfg)
        except Exception:
            pass
        if self.settings is not None:
            self.settings.destroy()
            self.settings = None

    def _lock_channel(self) -> None:
        if self.engine and self.engine.running:
            self._push_log("Bitte zuerst stoppen, dann Channel sperren.")
            return
        self._refresh_channel()  # frisch lesen - der Chat kann gewechselt haben
        if not self.channel_now:
            if core.find_window("discord"):
                self._push_log("Kein Chat offen - öffne den Zähl-Channel in Discord.")
            else:
                self._push_log("Discord nicht gefunden - bitte Discord öffnen.")
            return
        self.locked_channel = self.channel_now
        self._push_log(f"Channel gesperrt: {_short_channel(self.channel_now)}")
        self._refresh_channel()

    def _open_setup(self) -> None:
        if self.engine and self.engine.running:
            self._push_log("Bitte zuerst stoppen, bevor du Bereiche einrichtest.")
            return
        if self.setup_open:
            return
        self.setup_open = True
        self.overlay = RegionOverlay(self, self._load_cfg(), self._apply_regions,
                                     on_done=self._setup_done)

    def _setup_done(self) -> None:
        self.setup_open = False
        self.overlay = None

    def _apply_regions(self, regions: dict) -> None:
        cfg = self._load_cfg()
        cfg["region"] = regions["messages"]
        cfg["input_region"] = regions["input"]
        x, y, w, h = regions["input"]
        cfg["input_click"] = [x + w // 2, y + h // 2]
        try:
            core.save_config(cfg)
        except Exception as e:
            self._push_log(f"Bereiche konnten nicht gespeichert werden: {e}")
            return
        self.cfg.update(cfg)
        m, i = regions["messages"], regions["input"]
        self._push_log(f"Bereiche gespeichert: Nachrichten {m[2]}×{m[3]}, "
                       f"Eingabe {i[2]}×{i[3]}")

    # ------------------------------------------------------------------ steuerung

    def _f8(self) -> None:
        if self.setup_open:
            return
        if self.engine and self.engine.running:
            self.engine.stop()
            self._push_log("Stoppt …")
        elif self.thread and self.thread.is_alive():
            self._push_log("Warte, bis der letzte Lauf beendet ist …")
        else:
            self._start()

    def _start(self) -> None:
        cfg = self._current_cfg()
        if not cfg.get("my_names") or cfg["my_names"] == ["DeinName"]:
            self._push_log("Bitte zuerst deinen Namen in den Einstellungen eintragen.")
            self._open_settings()
            return
        cfg["channel"] = self.locked_channel
        self.cfg = cfg
        try:
            core.save_config(cfg)
        except Exception as e:
            self._push_log(f"Config konnte nicht gespeichert werden: {e}")
        core.reset_cache()  # COM-Elemente gehören dann dem Worker-Thread
        self.engine = core.CounterEngine(cfg, log=self.log_q.put,
                                        dry_run=bool(cfg.get("dry_run")))
        self.thread = threading.Thread(target=self._run_engine, daemon=True)
        self.thread.start()
        self.start_btn.configure(text="⏹  Stop  (F8)", fg_color=RED, hover_color=RED_HOVER)
        self._set_state("LÄUFT", "run")
        self._push_log("Gestartet.")
        self._focus_discord()

    def _run_engine(self) -> None:
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            comtypes = None
        try:
            self.engine.run()
        finally:
            if comtypes is not None:
                comtypes.CoUninitialize()
            self.log_q.put("__ended__")

    def _set_idle(self) -> None:
        self.engine = None
        self.thread = None
        self.start_btn.configure(text="▶  Start  (F8)", fg_color=GREEN,
                                 hover_color=GREEN_HOVER)
        self._set_state("BEREIT", "idle")
        self.number_lbl.configure(text="–")
        self.next_lbl.configure(text=" ")
        self.phase_lbl.configure(text=" ")
        self.scan_lbl.configure(text="–")
        self._shown = None
        self._phase = ""
        core.reset_cache()

    # ------------------------------------------------------------------ pump

    def _pump(self) -> None:
        while True:
            try:
                msg = self.log_q.get_nowait()
            except queue.Empty:
                break
            if msg == "__ended__":
                self._set_idle()
            else:
                self._push_log(msg)
        while True:
            try:
                cmd = self.cmd_q.get_nowait()
            except queue.Empty:
                break
            if cmd == "f8":
                self._f8()
            elif cmd == "f9":
                self._close()
                return
        if self.engine and self.engine.running:
            num = self.engine.last_number
            nxt = self.engine.next_number
            phase = self.engine.phase
            if phase:
                self._phase, self._phase_at = phase, time.time()
            # Phase kurz nachleuchten lassen, damit "warte"/"unsicher"/"sendet" sichtbar bleibt
            shown_phase = self._phase if time.time() - self._phase_at < 1.5 else ""
            scan = round(self.engine.last_scan_ms, 1)
            shown = (num, nxt, scan, shown_phase, self.engine.paused)
            if shown != getattr(self, "_shown", None):
                self._shown = shown
                self.number_lbl.configure(text=str(num) if num is not None else "–")
                self.next_lbl.configure(text=f"nächste: {nxt}" if nxt is not None else " ")
                colors = {"warte": AMBER, "unsicher": "#e0565b", "sendet": GREEN}
                self.phase_lbl.configure(text=shown_phase.upper() if shown_phase else " ",
                                        text_color=colors.get(shown_phase, MUTED))
                self.scan_lbl.configure(text=f"{scan:.1f} ms")
                self._set_state("PAUSIERT" if self.engine.paused else "LÄUFT",
                                "pause" if self.engine.paused else "run")
        self.after(10, self._pump)

    def _push_log(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')}  {msg}"
        self.log_lines.append(line)
        self.log_lines = self.log_lines[-300:]
        if "✅" in msg:
            color = GREEN
        elif "Fehler" in msg:
            color = RED
        elif any(w in msg for w in ("warte", "Unsicher", "unsicher", "nicht")):
            color = AMBER
        else:
            color = MUTED
        self.status_line.configure(text=msg[:160], text_color=color)
        s = self.settings
        if s is not None and s.winfo_exists():
            self._settings_log_line(line)

    def _settings_log_line(self, line: str) -> None:
        if "✅" in line:
            tag = "ok"
        elif any(w in line for w in ("Unsicher", "Fehler", "fehlgeschlagen", "Anderer", "nicht")):
            tag = "warn"
        elif any(w in line for w in ("⏸", "▶", "[Test]")):
            tag = "accent"
        else:
            tag = "dim"
        try:
            tb = self.settings_log._textbox
            tb.configure(state="normal")
            tb.insert("end", line + "\n", tag)
            if int(tb.index("end-1c").split(".")[0]) > 500:
                tb.delete("1.0", "100.0")
            tb.see("end")
            tb.configure(state="disabled")
        except Exception:
            pass

    def _close(self) -> None:
        try:
            cfg = self._current_cfg()
            m = re.search(r"([+-]\d+)([+-]\d+)$", self.geometry())
            if m:
                cfg["window_geometry"] = f"{m.group(1)}{m.group(2)}"
            core.save_config(cfg)
        except Exception:
            pass
        try:
            core._kb().unhook_all()
        except Exception:
            pass
        if self.engine:
            self.engine.stop()
        self.destroy()


class RegionOverlay(tk.Toplevel):
    """Farbige, verschiebbare Felder über Discord: legt Nachrichten- und Eingabebereich fest."""

    FIELDS = {
        "messages": ("Nachrichtenbereich", "#23a55a"),
        "input": ("Eingabefeld", "#5865f2"),
    }

    def __init__(self, master, cfg: dict, on_apply, on_done=None):
        super().__init__(master)
        self.cfg = cfg
        self.on_apply = on_apply
        self.on_done = on_done
        self.drag = None
        self._btn_colors = {}
        self.status_text = ("Felder verschieben, an den Rändern ziehen = Größe ändern. "
                            "Dann Testen und Übernehmen.")

        win = master._discord_window() if hasattr(master, "_discord_window") else None
        if win is not None:
            _, _, (x, y, w, h) = win
        else:
            x, y = 0, 0
            w, h = self.winfo_screenwidth(), self.winfo_screenheight()

        self.origin = (x, y)
        self.w, self.h = w, h

        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.4)  # halbtransparent, aber komplett bedienbar
        self.geometry(f"{w}x{h}+{x}+{y}")

        self.canvas = tk.Canvas(self, bg="#0b0c10", highlightthickness=0, cursor="arrow")
        self.canvas.pack(fill="both", expand=True)

        msg = cfg.get("region") or [0, 0, 600, 400]
        if msg == [0, 0, 600, 400]:  # Standardwert = noch nie eingerichtet
            msg = [x + int(w * 0.18), y + int(h * 0.10), int(w * 0.60), int(h * 0.60)]
        inp = cfg.get("input_region") or [x + int(w * 0.18), y + h - 130, int(w * 0.50), 56]
        self.rects = {
            "messages": self._clamp_rect([msg[0] - x, msg[1] - y,
                                          msg[0] - x + msg[2], msg[1] - y + msg[3]]),
            "input": self._clamp_rect([inp[0] - x, inp[1] - y,
                                       inp[0] - x + inp[2], inp[1] - y + inp[3]]),
        }

        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Motion>", self._hover)
        self.bind("<Escape>", lambda e: self._cancel())
        self.bind("<Return>", lambda e: self._apply())
        self.focus_force()
        self._redraw()

    # ------------------------------------------------------------------ zeichnen

    def _clamp_rect(self, rect) -> list[int]:
        x1, y1, x2, y2 = [int(v) for v in rect]
        x1 = max(0, min(x1, self.w - 40))
        y1 = max(0, min(y1, self.h - 20))
        x2 = max(x1 + 40, min(x2, self.w))
        y2 = max(y1 + 20, min(y2, self.h))
        return [x1, y1, x2, y2]

    def _redraw(self) -> None:
        c = self.canvas
        c.delete("all")
        for name, (label, color) in self.FIELDS.items():
            x1, y1, x2, y2 = self.rects[name]
            c.create_rectangle(x1, y1, x2, y2, outline=color, width=2)
            for hx, hy in ((x1, y1), (x2, y1), (x1, y2), (x2, y2),
                           ((x1 + x2) / 2, y1), ((x1 + x2) / 2, y2),
                           (x1, (y1 + y2) / 2), (x2, (y1 + y2) / 2)):
                c.create_rectangle(hx - 5, hy - 5, hx + 5, hy + 5, fill=color, outline="")
            self._chip(x1, max(10, y1 - 30), f"{label}  ·  {x2 - x1}×{y2 - y1}", color)

        # Statusleiste
        self._round_rect(self.w / 2 - 350, self.h - 118, self.w / 2 + 350, self.h - 84,
                         r=12, fill="#14151a", outline="#2a2c34")
        c.create_text(self.w / 2, self.h - 101, text=self.status_text, fill=TEXT,
                      font=(FONT, 10), anchor="center", width=680)

        bx = self.w / 2 - 255
        for label, color, hover, tag in (("Testen", ACCENT, "#4752c4", "btn_test"),
                                         ("Abbrechen", "#2b2d36", "#3a3d48", "btn_cancel"),
                                         ("Übernehmen", GREEN, GREEN_HOVER, "btn_apply")):
            self._draw_button(bx, self.h - 70, 160, 38, label, color, hover, tag)
            bx += 175

    def _round_rect(self, x1, y1, x2, y2, r=10, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r,
               x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2, x1, y2,
               x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1]
        return self.canvas.create_polygon(pts, smooth=True, **kw)

    def _chip(self, x, y, text, color) -> None:
        c = self.canvas
        t = c.create_text(x + 10, y + 12, text=text, fill="white", anchor="w",
                          font=(FONT, 10, "bold"))
        bx1, by1, bx2, by2 = c.bbox(t)
        self._round_rect(bx1 - 7, by1 - 3, bx2 + 7, by2 + 3, r=9, fill=color, outline="")
        c.tag_raise(t)

    def _draw_button(self, x, y, width, height, label, color, hover, tag) -> None:
        self._btn_colors[tag] = color
        self._round_rect(x, y, x + width, y + height, r=10, fill=color, outline="",
                         tags=(tag, "button"))
        self.canvas.create_text(x + width / 2, y + height / 2, text=label, fill="white",
                                font=(FONT, 12, "bold"), tags=(tag, "button"))
        self.canvas.tag_bind(tag, "<ButtonPress-1>", lambda e, t=tag: self._button_click(t))
        self.canvas.tag_bind(tag, "<Enter>", lambda e, t=tag: self._hover_button(t, hover))
        self.canvas.tag_bind(tag, "<Leave>", lambda e, t=tag: self._hover_button(t, None))

    def _hover_button(self, tag, color) -> None:
        color = color or self._btn_colors.get(tag, "#2b2d36")
        for item in self.canvas.find_withtag(tag):
            if self.canvas.type(item) == "polygon":
                self.canvas.itemconfigure(item, fill=color)

    # ------------------------------------------------------------------ maus

    def _field_at(self, x, y, margin=14):
        """Nächstgelegenes Feld - Kanten in Reichweite haben Vorrang vor 'irgendwie innen'."""
        rects = sorted(self.rects.items(),
                       key=lambda kv: (kv[1][2] - kv[1][0]) * (kv[1][3] - kv[1][1]))
        best, best_dist = None, margin + 1
        for name, (x1, y1, x2, y2) in rects:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return name
            dist = max(max(x1 - x, 0, x - x2), max(y1 - y, 0, y - y2))
            if dist < best_dist:
                best, best_dist = name, dist
        return best if best_dist <= margin else None

    def _mode_at(self, name, x, y) -> str:
        x1, y1, x2, y2 = self.rects[name]
        m = 14
        mode = ""
        if abs(x - x1) <= m:
            mode += "w"
        elif abs(x - x2) <= m:
            mode += "e"
        if abs(y - y1) <= m:
            mode += "n"
        elif abs(y - y2) <= m:
            mode += "s"
        return mode or "move"

    def _press(self, e) -> None:
        name = self._field_at(e.x, e.y)
        if name is None:
            self.drag = None
            return
        self.drag = {"name": name, "mode": self._mode_at(name, e.x, e.y),
                     "x": e.x, "y": e.y, "rect": list(self.rects[name])}

    def _motion(self, e) -> None:
        d = self.drag
        if not d:
            return
        dx, dy = e.x - d["x"], e.y - d["y"]
        x1, y1, x2, y2 = d["rect"]
        mode = d["mode"]
        if mode == "move":
            x1 += dx
            x2 += dx
            y1 += dy
            y2 += dy
        else:
            if "w" in mode:
                x1 = min(x1 + dx, x2 - 40)
            if "e" in mode:
                x2 = max(x2 + dx, x1 + 40)
            if "n" in mode:
                y1 = min(y1 + dy, y2 - 20)
            if "s" in mode:
                y2 = max(y2 + dy, y1 + 20)
        self.rects[d["name"]] = self._clamp_rect([x1, y1, x2, y2])
        self._redraw()

    def _release(self, _e) -> None:
        self.drag = None

    def _hover(self, e) -> None:
        cur = self.canvas.find_withtag("current")
        if cur and "button" in self.canvas.gettags(cur[0]):
            self.canvas.configure(cursor="hand2")
            return
        cursor = "arrow"
        name = self._field_at(e.x, e.y)
        if name is not None:
            mode = self._mode_at(name, e.x, e.y)
            cursor = {"move": "fleur",
                      "n": "sb_v_double_arrow", "s": "sb_v_double_arrow",
                      "w": "sb_h_double_arrow", "e": "sb_h_double_arrow",
                      "nw": "size_nw_se", "se": "size_nw_se",
                      "ne": "size_ne_sw", "sw": "size_ne_sw"}.get(mode, "arrow")
        self.canvas.configure(cursor=cursor)

    # ------------------------------------------------------------------ aktionen

    def _screen_region(self, name) -> list[int]:
        ox, oy = self.origin
        x1, y1, x2, y2 = self.rects[name]
        return [int(ox + x1), int(oy + y1), int(x2 - x1), int(y2 - y1)]

    def _test(self) -> None:
        self.status_text = "Lese Bereich …"
        self._redraw()
        self.withdraw()  # Overlay darf den Screenshot nicht verfälschen
        self.after(120, self._test_capture)

    def _test_capture(self) -> None:
        region = self._screen_region("messages")
        try:
            rows = core.ocr_rows(core.capture(region), self.cfg)
            msgs = core.parse_messages(rows, self.cfg)
            if msgs:
                last = msgs[-1]
                num = "???" if last.number is None else last.number
                self.status_text = f"Erkannt: {last.author or '?'} -> {num}"
            else:
                self.status_text = "Nichts erkannt - Bereich über die Nachrichten ziehen."
        except Exception as e:
            self.status_text = f"Fehler beim Lesen: {e}"
        self.deiconify()
        self.attributes("-topmost", True)
        self.focus_force()
        self._redraw()

    def _button_click(self, tag) -> None:
        if tag == "btn_test":
            self._test()
        elif tag == "btn_cancel":
            self._cancel()
        else:
            self._apply()

    def _apply(self) -> None:
        regions = {name: self._screen_region(name) for name in self.rects}
        self.destroy()
        self.on_apply(regions)

    def _cancel(self) -> None:
        self.destroy()

    def destroy(self) -> None:
        try:
            if self.on_done is not None:
                self.on_done()
        finally:
            super().destroy()


def _avatar_path():
    """App-Icon für die Tour."""
    return _asset("icon.png")


TOUR_STEPS = [
    ("Willkommen!",
     "Kurze Tour durch den Counter – dauert keine Minute. Klick einfach immer auf Weiter.",
     None),
    ("Dein Name",
     "Die Einstellungen sind gerade offen: Unter „Dein Name“ trägst du deinen "
     "Discord-Namen ein. So erkennt die App deine eigenen Nachrichten und sendet nie doppelt.",
     "settings"),
    ("Zähl-Channel",
     "Öffne in Discord den Zähl-Channel. Die App erkennt ihn automatisch – mit "
     "„Diesen Channel nutzen“ sperrst du ihn zur Sicherheit.",
     "settings"),
    ("Bereiche",
     "Nur nötig, wenn die Erkennung mal nicht klappt: „Bereiche einrichten“ öffnet ein "
     "Overlay über Discord, in dem du Nachrichtenbereich und Eingabefeld verschiebst.",
     "settings"),
    ("Tempo",
     "Verzögerung 0 ms = sofort senden. Mit dem Testmodus siehst du alles, ohne dass "
     "etwas gesendet wird.",
     "settings"),
    ("Fertig!",
     "Ich schließe die Einstellungen wieder. Drücke dann Start (F8) und lass Discord "
     "im Vordergrund – F9 beendet die App. Viel Spaß beim Zählen!",
     "close"),
]


class SetupTour(ctk.CTkToplevel):
    """Kurze Einführungs-Tour beim ersten Start (max. 6 Klicks)."""

    def __init__(self, master, on_done):
        super().__init__(master)
        self.on_done = on_done
        self.step = 0
        self.title("Willkommen")
        self.geometry("380x500")
        self.configure(fg_color=BG)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self._finish)

        self.avatar_img = None
        avatar = _avatar_path()
        if avatar is not None:
            try:
                from PIL import Image
                self.avatar_img = ctk.CTkImage(light_image=Image.open(avatar), size=(96, 96))
            except Exception:
                self.avatar_img = None
        ctk.CTkLabel(self, image=self.avatar_img, text="",
                     font=(FONT, 30)).pack(pady=(24, 10))

        self.title_lbl = ctk.CTkLabel(self, text="", font=(FONT, 21, "bold"),
                                     text_color=TEXT, anchor="w")
        self.title_lbl.pack(fill="x", padx=26)
        self.text_lbl = ctk.CTkLabel(self, text="", font=(FONT, 12), text_color=DIM,
                                    wraplength=320, justify="left", anchor="nw")
        self.text_lbl.pack(fill="x", padx=26, pady=(10, 0))

        ctk.CTkFrame(self, fg_color="transparent").pack(expand=True, fill="both")
        ctk.CTkButton(self, text="Überspringen", height=18, fg_color="transparent",
                      hover_color=CARD2, text_color=MUTED, font=(FONT, 10),
                      command=self._finish).pack(side="bottom", pady=(0, 12))
        self.next_btn = ctk.CTkButton(self, text="Weiter", height=38, corner_radius=10,
                                     fg_color=ACCENT, hover_color="#4752c4",
                                     font=(FONT, 13, "bold"), command=self._next)
        self.next_btn.pack(side="bottom", fill="x", padx=26, pady=(10, 4))
        self.dots = ctk.CTkLabel(self, text="", font=(FONT, 13), text_color=ACCENT)
        self.dots.pack(side="bottom")
        self._show()

    def _show(self) -> None:
        title, text, action = TOUR_STEPS[self.step]
        self.title_lbl.configure(text=title)
        self.text_lbl.configure(text=text)
        self.dots.configure(text="  ".join("●" if i == self.step else "○"
                                          for i in range(len(TOUR_STEPS))))
        self.next_btn.configure(
            text="Los geht's" if self.step == len(TOUR_STEPS) - 1 else "Weiter")
        # passende Seite automatisch öffnen/schließen
        if action == "settings" and hasattr(self.master, "_ensure_settings"):
            self.master._ensure_settings()
        elif action == "close" and getattr(self.master, "settings", None) is not None:
            self.master._close_settings()

    def _next(self) -> None:
        if self.step >= len(TOUR_STEPS) - 1:
            self._finish()
            return
        self.step += 1
        self._show()

    def _finish(self) -> None:
        self.on_done()
        self.destroy()


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    ctk.set_appearance_mode("dark")
    app = App()
    try:
        import pyi_splash  # wird von PyInstaller in die exe injiziert
        pyi_splash.close()
    except Exception:
        pass
    app.mainloop()


if __name__ == "__main__":
    main()
