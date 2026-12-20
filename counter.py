"""
Discord Counting Helper
-----------------------
Liest per Bildschirm-OCR die letzte Zahl im Zähl-Channel, zählt +1 und schickt
sie ab - aber nur, wenn die letzte Zahl NICHT von dir selbst stammt.

Start:
    python counter.py --setup   # einmalig: Name + Bildschirmbereiche festlegen
    python counter.py --test    # einmal lesen und anzeigen, was erkannt wird
    python counter.py           # Tool starten

Hotkeys (global): F8 = Pause/Weiter, F9 = Beenden
"""

import asyncio
import ctypes
import difflib
import json
import random
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

# DPI-Awareness setzen, BEVOR mss/pyautogui laden -> alle Koordinaten in echten Pixeln
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

from PIL import Image, ImageOps

keyboard = None  # wird erst bei Bedarf geladen
mss = None

# Windows-OCR läuft über WinRT - die Module werden erst beim ersten OCR-Aufruf geladen
# (UIA-Modus braucht sie nie).

pyautogui = None  # wird erst bei Bedarf geladen


def _pag():
    """pyautogui erst bei Bedarf laden - der Import zieht pygetwindow/doctest mit (~150 ms)."""
    global pyautogui
    if pyautogui is None:
        import pyautogui as p
        p.PAUSE = 0.0  # keine künstlichen Pausen zwischen Aktionen
        p.FAILSAFE = True  # Maus in die obere linke Bildschirmecke = Notstopp
        pyautogui = p
    return pyautogui

if getattr(sys, "frozen", False):  # als .exe gepackt: config.json neben die exe legen
    BASE = Path(sys.executable).resolve().parent
else:
    BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.json"

DEFAULT_CONFIG = {
    "my_names": ["DeinName"],        # Anzeigename(n) wie im Channel sichtbar
    "region": [0, 0, 600, 400],      # x, y, breite, höhe des Lesebereichs
    "input_click": [0, 0],           # Punkt im Discord-Eingabefeld
    "input_region": [],             # Bereich des Eingabefelds (für die Eingabe-Prüfung)
    "ocr_language": "de",
    "recognition": "auto",           # "auto" = UIA (exakt) wenn möglich, sonst OCR; "uia" / "ocr"
    "ocr_scale": 3,                  # Hochskalieren verbessert die Erkennung
    "poll_interval": 0.001,          # Sekunden zwischen zwei Abfragen (UIA-Schnellpfad)
    "stable_reads": 2,               # so oft muss dasselbe Ergebnis gelesen werden
    "uia_resync": 5.0,               # alle N Sekunden vollständig neu lesen (Sicherheitsnetz)
    "delay_min": 0.0,                # zufällige Wartezeit vor dem Senden
    "delay_max": 0.0,
    "require_sequence_check": True,  # vorletzte Zahl muss letzte-1 sein (sonst nicht senden)
    "require_discord_focus": True,   # nur tippen, wenn Discord das aktive Fenster ist
    "consensus_check": True,        # zweiter OCR-Durchlauf muss dasselbe lesen
    "verify_input": True,           # getippte Zahl im Eingabefeld prüfen, bevor Enter kommt
    "window_title_contains": "Discord",
    "channel": "",                  # optional: Name der Nachrichtenliste, in der gesendet werden darf
    "hotkey_pause": "f8",
    "hotkey_quit": "f9",
}

TIME_RE = re.compile(r"\b\d{1,2}[:.]\d{2}\b")
DATE_WORDS = {"heute", "gestern", "um", "today", "yesterday", "at", "am", "pm", "—", "-", "–"}
EDITED_RE = re.compile(r"\((bearbeitet|edited)\)", re.IGNORECASE)
# typische OCR-Verwechsler in reinen Zahlenzeilen
DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "D": "0", "l": "1", "I": "1", "|": "1", "i": "1", "S": "5", "B": "8"})


# --------------------------------------------------------------------------- config

def load_config() -> dict:
    if not CONFIG_PATH.exists():
        print("Keine config.json gefunden - starte zuerst:  python counter.py --setup")
        sys.exit(1)
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


# --------------------------------------------------------------------------- OCR

@dataclass
class Message:
    author: str
    number: int | None  # None = Nachricht ohne (lesbare) Zahl
    is_me: bool


_sct = None          # eine mss-Instanz für alle Screenshots
_engine = None       # eine OcrEngine für alle Aufrufe
_engine_lang = None
_loop = None         # ein Event-Loop statt asyncio.run() pro Aufruf
_frame_cache = None  # letzter Frame + Ergebnisse gegen unnötige OCR
_last_source = "ocr"  # woher kam die letzte Lesung: "uia" oder "ocr"


def _kb():
    """keyboard erst bei Bedarf laden - der Import kostet ~90 ms Startzeit."""
    global keyboard
    if keyboard is None:
        import keyboard as k
        keyboard = k
    return keyboard


def _new_sct():
    """Neue mss-Instanz (unterstützt alte und neue mss-Versionen)."""
    global mss
    if mss is None:
        import mss as m
        mss = m
    factory = getattr(mss, "MSS", None) or mss.mss
    return factory()


async def _await(op):
    return await op


def _run_sync(op):
    """WinRT-Async-Operation synchron ausführen, ohne pro Aufruf einen Loop zu erzeugen."""
    global _loop
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
    return _loop.run_until_complete(_await(op))


def get_engine(lang: str):
    global _engine, _engine_lang
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine
    if _engine is None or _engine_lang != lang:
        engine = OcrEngine.try_create_from_language(Language(lang))
        if engine is None:  # Sprache nicht installiert -> Systemsprache nehmen
            engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise RuntimeError(f"Keine OCR-Sprache verfügbar (gewünscht: {lang!r})")
        _engine, _engine_lang = engine, lang
    return _engine


def ocr_words(img: Image.Image, lang: str) -> list[tuple[float, float, float, str]]:
    """OCR ausführen und Wörter als (Mitte-Y, X, Höhe, Text) zurückgeben."""
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    writer = DataWriter()
    writer.write_bytes(img.tobytes())
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.RGBA8, img.width, img.height)
    result = _run_sync(get_engine(lang).recognize_async(bitmap))

    words = []
    for line in (result.lines or []):
        for w in line.words:
            r = w.bounding_rect
            words.append((r.y + r.height / 2, r.x, r.height, w.text))
    return words


def _clamp_region(region) -> list[int]:
    """Bereich auf den sichtbaren Bildschirm begrenzen (verhindert Abstürze nach Auflösungswechsel)."""
    global _sct
    if _sct is None:
        _sct = _new_sct()
    mon = _sct.monitors[0]
    x, y, w, h = region
    x = max(mon["left"], min(int(x), mon["left"] + mon["width"] - 1))
    y = max(mon["top"], min(int(y), mon["top"] + mon["height"] - 1))
    w = max(1, min(int(w), mon["left"] + mon["width"] - x))
    h = max(1, min(int(h), mon["top"] + mon["height"] - y))
    return [x, y, w, h]


def capture(region) -> Image.Image:
    global _sct
    x, y, w, h = _clamp_region(region)
    box = {"left": x, "top": y, "width": w, "height": h}
    for attempt in (1, 2):
        try:
            if _sct is None:
                _sct = _new_sct()
            shot = _sct.grab(box)
            break
        except Exception:
            try:
                _sct.close()
            except Exception:
                pass
            _sct = None  # z.B. nach Sperrbildschirm/Displaywechsel: neu aufbauen
            if attempt == 2:
                raise
    # BGRA direkt als RGB interpretieren - spart die Umwandlung über shot.rgb
    return Image.frombuffer("RGB", shot.size, shot.bgra, "raw", "BGRX", 0, 1)


def ocr_rows(img: Image.Image, cfg: dict, variant: int = 0) -> list[str]:
    """OCR ausführen und Wörter zu visuellen Zeilen (oben -> unten) gruppieren.

    variant 0 = Standard (Graustufen + Autokontrast), variant 1 = harter Schwarz-Weiß-
    Durchlauf als unabhängige Gegenprobe.
    """
    img = ImageOps.autocontrast(img.convert("L"))
    s = cfg["ocr_scale"]
    if s != 1:
        img = img.resize((img.width * s, img.height * s), Image.Resampling.BICUBIC)
    if variant:
        img = ImageOps.invert(img.point(lambda p: 255 if p > 140 else 0))
    words = ocr_words(img, cfg["ocr_language"])
    words.sort()

    rows: list[list] = []
    for cy, x, h, text in words:
        if rows and abs(rows[-1][0] - cy) < max(h, rows[-1][1]) * 0.5:
            row = rows[-1]
            row[2].append((x, text))
            row[0] = (row[0] + cy) / 2
        else:
            rows.append([cy, h, [(x, text)]])
    return [" ".join(t for _, t in sorted(r[2])) for r in rows]


def as_number(row: str):
    t = EDITED_RE.sub("", row).strip().strip(" .,;:!?|[]()")
    t = t.replace(" ", "")
    if not t or len(t) > 12:
        return None
    if not any(ch.isdigit() for ch in t):
        return None  # reiner Text (z.B. Name "BOB") ist keine Zahl
    t = t.translate(DIGIT_FIX)
    return int(t) if t.isdigit() else None


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9äöüß]", "", s.lower())


def is_me(author: str, cfg: dict) -> bool:
    a = norm(author)
    for name in cfg["my_names"]:
        n = norm(name)
        if not n:
            continue
        if n in a:
            return True
        if difflib.SequenceMatcher(None, n, a[: len(n) + 2]).ratio() >= 0.8:
            return True
    return False


def parse_header(row: str):
    """Gibt (author, number_or_None) zurück, falls die Zeile ein Nachrichtenkopf ist."""
    if not TIME_RE.search(row):
        return None
    tokens = row.split()
    # Compact-Mode: "22:15 Name 105"
    if tokens and TIME_RE.fullmatch(tokens[0].strip("[]")):
        rest = tokens[1:]
        num = as_number(rest[-1]) if len(rest) >= 2 else None
        author = " ".join(rest[:-1] if num is not None else rest)
        return author, num
    # Cozy-Mode: "Name Heute um 22:15" / "Name 19.12.26, 22:15"
    name_tokens = []
    for tok in tokens:
        low = tok.lower().strip(",")
        if low in DATE_WORDS or TIME_RE.search(tok) or re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{2,4},?", tok):
            break
        name_tokens.append(tok)
    return " ".join(name_tokens), None


def parse_messages(rows: list[str], cfg: dict) -> list[Message]:
    """Pro Kopfzeile zählt nur die ERSTE Zahl darunter (Reaktionen wie '✔ 1' werden ignoriert).

    Nachrichten ohne Zahl (Bot-Text, abgeschnittene Nachricht, Name ohne Inhalt) werden als
    Message mit number=None eingetragen -> das Tool sendet dann bewusst NICHTS.
    """
    msgs: list[Message] = []
    author = None  # None = kein offener Kopf

    def unclear(who: str):
        msgs.append(Message(who, None, is_me(who, cfg)))

    for i, row in enumerate(rows):
        header = parse_header(row)
        if header is None and as_number(row) is None:
            # Fallback: Name ohne erkannte Uhrzeit, direkt gefolgt von einer Zahl
            if i + 1 < len(rows) and as_number(rows[i + 1]) is not None:
                header = (row, None)
        if header is not None:
            if author is not None:
                unclear(author)  # vorheriger Kopf hatte keine Zahl
            author, num = header
            if num is not None:
                msgs.append(Message(author, num, is_me(author, cfg)))
                author = None
            elif TIME_RE.fullmatch(row.split()[0].strip("[]")):
                unclear(author)  # Compact-Mode-Zeile mit Text statt Zahl
                author = None
            continue
        num = as_number(row)
        if num is not None:
            if author is not None:
                msgs.append(Message(author, num, is_me(author, cfg)))
                author = None
        elif author is not None:
            unclear(author)  # Kopf + Text (z.B. Bot-Nachricht)
            author = None
        elif len(re.findall(r"[A-Za-zÄÖÜäöüß]", row)) >= 3:
            unclear(row)  # unbekannter Text, z.B. Name ohne Uhrzeit
    if author is not None:
        unclear(author)  # Kopf ganz unten, Zahl (noch) nicht sichtbar
    return msgs


def confident_last(msgs: list[Message], alt: list[Message] | None) -> Message | None:
    """Letzte Nachricht - nur wenn beide OCR-Durchläufe Zahl und 'von mir' gleich sehen."""
    if not msgs:
        return None
    last = msgs[-1]
    if alt is None:
        return last
    if not alt:
        return None
    other = alt[-1]
    if last.number != other.number or last.is_me != other.is_me:
        return None
    return last


# --------------------------------------------------------------------------- UIA
# Discord (Electron) stellt die Nachrichten als echte UI-Automation-Elemente bereit.
# Das ist exakte Texterkennung ohne OCR - 0 Fehlerquote bei der Erkennung selbst.

_uia_win = None
_uia_list = None
_uia_edit = None
_uia_fast = None      # {"last": letztes ListItem, "name": Listenname, "msgs": [...], "time": t}
_uia_retry_after = 0.0


def _uia_reset() -> None:
    global _uia_win, _uia_list, _uia_edit, _uia_fast
    _uia_win = None
    _uia_list = None
    _uia_edit = None
    _uia_fast = None


def _uia_window():
    """Discord-Fenster finden (einmal suchen, dann wiederverwenden)."""
    global _uia_win
    if _uia_win is not None:
        return _uia_win
    from pywinauto import Desktop  # nur laden, wenn UIA wirklich benutzt wird
    for w in Desktop(backend="uia").windows():
        title = (w.window_text() or "").lower().strip()
        # Discord-Fenstertitel enden auf "Discord" (Browser-Tabs mit "Discord" nicht)
        if title.endswith("discord"):
            _uia_win = w
            return w
    return None


def _uia_message_list(win):
    """Nachrichtenliste (Eltern-Element der chat-messages-Einträge) finden und merken."""
    global _uia_list
    if _uia_list is not None:
        try:
            _uia_list.children(control_type="ListItem")
            return _uia_list
        except Exception:
            _uia_list = None
    for el in win.descendants(control_type="ListItem"):
        if (el.element_info.automation_id or "").startswith("chat-messages-"):
            _uia_list = el.parent()
            return _uia_list
    return None


def _uia_walker():
    from pywinauto.uia_defines import IUIA
    return IUIA().iuia.ControlViewWalker


def _uia_list_name() -> str:
    try:
        return _uia_list.element_info.element.CurrentName or ""
    except Exception:
        return ""


def _parse_item(item, last_author: str, cfg: dict):
    """Eine Nachricht (ListItem) zerlegen -> (Message, author)."""
    author = ""
    parts = []
    # Eine Nachricht: Group -> Text (Kopf) / Text (Inhalt) / Group (Aktionen)
    for group in item.children(control_type="Group"):
        for child in group.children(control_type="Text"):
            auto = child.element_info.automation_id or ""
            text = child.window_text() or ""
            if not text or auto.startswith("message-timestamp-"):
                continue
            if TIME_RE.search(text):
                for btn in child.descendants(control_type="Button"):
                    author = btn.window_text() or ""
                    break
            else:
                parts.append(text)
    if not author:
        author = last_author  # Discord gruppiert Folge-Nachrichten ohne Kopfzeile
    content = " ".join(parts)
    number = as_number(content) if content else None
    return Message(author, number, is_me(author, cfg)), author


def _uia_extend(cfg: dict):
    """Schnellpfad (<1 ms): ab der gecachten letzten Nachricht nur Neues lesen.

    None = Cache ungültig -> vollständig neu lesen.
    """
    f = _uia_fast
    if f is None or time.time() - f["time"] > cfg.get("uia_resync", 5.0):
        return None
    try:
        walker = _uia_walker()
        now = time.time()
        if now - f.get("name_time", 0.0) > 1.0:  # Channel-Check nur 1x/s
            if _uia_list is None or _uia_list_name() != f["name"]:
                return None  # anderer Channel / Fenster neu aufgebaut
            f["name_time"] = now
        cur = f["last"]
        nxt = walker.GetNextSiblingElement(cur)
        if not nxt:  # UIA liefert hier einen Null-Pointer statt None
            return f["msgs"]  # nichts Neues
        new_raw = []
        while nxt:
            new_raw.append(nxt)
            cur = nxt
            nxt = walker.GetNextSiblingElement(cur)
    except Exception:
        return None

    from pywinauto.controls.uiawrapper import UIAWrapper
    from pywinauto.uia_element_info import UIAElementInfo
    msgs = list(f["msgs"])
    last_author = msgs[-1].author if msgs else ""
    last_chat = f["last"]
    for raw in new_raw:
        try:
            item = UIAWrapper(UIAElementInfo(raw))
            if not (item.element_info.automation_id or "").startswith("chat-messages-"):
                continue
            msg, last_author = _parse_item(item, last_author, cfg)
            msgs.append(msg)
            last_chat = raw
        except Exception:
            return None
    f["last"] = last_chat
    f["msgs"] = msgs[-6:]
    f["time"] = time.time()
    return f["msgs"]


def _uia_messages(cfg: dict, count: int) -> list[Message]:
    global _uia_fast
    win = _uia_window()
    if win is None:
        raise RuntimeError("Discord-Fenster nicht gefunden")
    lst = _uia_message_list(win)
    if lst is None:
        raise RuntimeError("Nachrichtenliste nicht gefunden (Zähl-Channel offen?)")
    items = [it for it in lst.children(control_type="ListItem")
             if (it.element_info.automation_id or "").startswith("chat-messages-")]
    msgs = []
    last_author = ""
    for item in items[-count:]:
        msg, last_author = _parse_item(item, last_author, cfg)
        msgs.append(msg)
    if items:
        _uia_fast = {"last": items[-1].element_info.element,
                     "name": _uia_list_name(),
                     "msgs": msgs[-6:],
                     "time": time.time()}
    return msgs


def uia_messages(cfg: dict, count: int = 4) -> list[Message]:
    """Letzte Nachrichten exakt aus dem Discord-Fenster lesen (ohne OCR)."""
    for attempt in (1, 2):
        try:
            return _uia_messages(cfg, count)
        except Exception:
            _uia_reset()  # evtl. veraltetes Fenster/Liste -> einmal neu suchen
            if attempt == 2:
                raise
    return []


def _uia_edit_element():
    """Das Nachrichten-Eingabefeld finden (einmal suchen, dann wiederverwenden)."""
    global _uia_edit
    if _uia_edit is not None:
        return _uia_edit
    win = _uia_window()
    if win is None:
        return None
    edits = win.descendants(control_type="Edit")
    if len(edits) != 1:
        return None
    _uia_edit = edits[0]
    return _uia_edit


def uia_input_text() -> str | None:
    """Text im Nachrichten-Eingabefeld exakt lesen (None = nicht möglich)."""
    global _uia_edit
    for attempt in (1, 2):
        try:
            el = _uia_edit_element()
            if el is None:
                return None
            try:
                return el.iface_value.CurrentValue or ""
            except Exception:
                return el.window_text() or ""
        except Exception:
            _uia_edit = None  # veraltetes Element -> einmal neu suchen
            if attempt == 2:
                return None
    return None


def current_channel() -> str | None:
    """Name des aktuell offenen Channels (z.B. 'Nachrichten in #zählen') oder None."""
    for attempt in (1, 2):
        try:
            win = _uia_window()
            if win is None:
                return None
            lst = _uia_message_list(win)
            if lst is None:
                return None
            return _uia_list_name() or None
        except Exception:
            _uia_reset()  # evtl. veraltete COM-Elemente -> neu suchen
            if attempt == 2:
                return None
    return None


def reset_cache() -> None:
    """Alle Caches leeren (z.B. vor einem Thread-Wechsel)."""
    global _frame_cache, _uia_retry_after
    _uia_reset()
    _frame_cache = None
    _uia_retry_after = 0.0


def read_state(cfg: dict, robust: bool = False):
    """Nachrichten lesen - bevorzugt exakt über UIA, sonst per OCR.

    Der UIA-Schnellpfad prüft in <1 ms, ob sich etwas geändert hat; OCR läuft nur
    bei geändertem Bildschirm. robust=True liefert zusätzlich das Ergebnis des
    zweiten (Schwarz-Weiß-)OCR-Durchlaufs.
    """
    global _frame_cache, _uia_retry_after, _last_source
    mode = cfg.get("recognition", "auto")
    if mode in ("auto", "uia") and time.time() >= _uia_retry_after:
        try:
            msgs = _uia_extend(cfg)
            if msgs is None:
                msgs = uia_messages(cfg)
            if msgs or mode == "uia":
                _last_source = "uia"
                return [], msgs, None
        except Exception:
            _uia_retry_after = time.time() + 5  # UIA gestört? kurz auf OCR ausweichen
            if mode == "uia":
                raise
    _last_source = "ocr"
    img = capture(cfg["region"])
    key = img.tobytes()
    c = _frame_cache
    if c is None or c["key"] != key:
        rows = ocr_rows(img, cfg)
        c = {"key": key, "img": img, "rows": rows,
             "msgs": parse_messages(rows, cfg), "alt": None}
        _frame_cache = c
    if robust and c["alt"] is None:
        c["alt"] = parse_messages(ocr_rows(c["img"], cfg, variant=1), cfg)
    return c["rows"], c["msgs"], (c["alt"] if robust else None)


# --------------------------------------------------------------------------- eingabefeld

def input_region(cfg: dict) -> list[int]:
    region = cfg.get("input_region") or []
    if region:
        return _clamp_region(region)
    x, y = cfg["input_click"]
    return _clamp_region([x - 400, y - 22, 800, 44])


def input_click(cfg: dict) -> tuple[int, int]:
    point = cfg.get("input_click") or []
    if point:
        return point[0], point[1]
    x, y, w, h = input_region(cfg)
    return x + w // 2, y + h // 2


def read_input_text(cfg: dict) -> str:
    rows = ocr_rows(capture(input_region(cfg)), cfg)
    return " ".join(rows)


def typed_matches(target: int, text: str):
    """True/False = klar geprüft, None = Feld war nicht lesbar (keine Entscheidung möglich)."""
    t = text.replace("\ufeff", "").replace("\u200b", "")
    t = re.sub(r"\b\d{1,4}/\d{4}\b", " ", t)  # Discord-Zeichenzähler wie "3/2000"
    t = t.strip()
    if not re.search(r"[A-Za-z0-9]", t):
        return None
    return as_number(t) == target


def verify_typed(n: int, cfg: dict):
    """Eingabefeld prüfen: exakt über UIA, sonst per OCR des konfigurierten Bereichs.

    Gibt (Ergebnis, gelesener Text) zurück; Ergebnis None = nicht prüfbar.
    """
    text = None
    if cfg.get("recognition", "auto") != "ocr":
        text = uia_input_text()
    if text is None and (cfg.get("input_region") or cfg.get("input_click") != [0, 0]):
        text = read_input_text(cfg)
    if text is None:
        return None, ""
    return typed_matches(n, text), text


# --------------------------------------------------------------------------- senden

def _window_title(hwnd) -> str:
    n = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    ctypes.windll.user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def find_window(suffix: str = "discord"):
    """Sichtbares Fenster, dessen Titel auf suffix endet -> (hwnd, Titel, (x, y, w, h)).

    Ersetzt pygetwindow - dessen Import kostet über doctest/pdb ~150 ms Startzeit.
    """
    user32 = ctypes.windll.user32
    from ctypes import wintypes
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        try:
            if user32.IsWindowVisible(hwnd):
                title = _window_title(hwnd)
                if title.lower().strip().endswith(suffix):
                    rect = wintypes.RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(rect))
                    found.append((hwnd, title, (rect.left, rect.top,
                                               rect.right - rect.left,
                                               rect.bottom - rect.top)))
                    return False
        except Exception:
            pass
        return True

    user32.EnumWindows(callback, 0)
    return found[0] if found else None


def discord_focused(cfg: dict) -> bool:
    if not cfg["require_discord_focus"]:
        return True
    try:
        title = _window_title(ctypes.windll.user32.GetForegroundWindow()).lower()
    except Exception:
        return False
    return cfg["window_title_contains"].lower() in title


def _uia_edit_focused() -> bool:
    """Hat das Nachrichten-Eingabefeld gerade den Tastatur-Fokus?"""
    try:
        el = _uia_edit_element()
        if el is None:
            return False
        from pywinauto.uia_defines import IUIA
        uia = IUIA().iuia
        focused = uia.GetFocusedElement()
        return bool(focused and uia.CompareElements(focused, el.element_info.element))
    except Exception:
        return False


def send_number(n: int, cfg: dict, log=None) -> bool:
    """Zahl ins Eingabefeld tippen, prüfen und absenden. False = nicht gesendet."""
    pag = _pag()
    old = pag.position()
    try:
        if not _uia_edit_focused():  # Klick nur, wenn das Feld nicht schon fokussiert ist
            pag.click(*input_click(cfg))
            time.sleep(0.001)
        pag.typewrite(str(n))
        if cfg.get("verify_input", True):
            ok, text = None, ""
            for _ in range(10):  # Discord rendert evtl. noch -> kurz erneut prüfen
                ok, text = verify_typed(n, cfg)
                if ok is True:
                    break
                time.sleep(0.01)
            if ok is False:
                if log:
                    log(f"Eingabefeld enthält {text!r} statt {n} - nicht gesendet.")
                pag.hotkey("ctrl", "a")
                pag.press("backspace")
                return False
        pag.press("enter")
        return True
    finally:
        try:
            pag.moveTo(*old)
        except Exception:
            pass  # Maus steht in der Notstopp-Ecke -> nicht zurücksetzen


# --------------------------------------------------------------------------- modi

def setup() -> None:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))

    print("=== Einrichtung ===")
    cur = ", ".join(cfg["my_names"])
    names = input(f"Dein Anzeigename im Channel (mehrere mit Komma) [{cur}]: ").strip()
    if names:
        cfg["my_names"] = [n.strip() for n in names.split(",") if n.strip()]

    def grab_point(msg):
        print(msg + "  -> dann F8 drücken")
        _kb().wait("f8")
        p = _pag().position()
        print(f"   gespeichert: {p.x}, {p.y}")
        time.sleep(0.3)
        return p.x, p.y

    print("\nÖffne Discord im Zähl-Channel. Der Bereich sollte die letzten 3-6 Nachrichten")
    print("inkl. Namen umfassen (Avatare dürfen weg, die Zahlen nicht).")
    x1, y1 = grab_point("1) Maus auf die OBERE LINKE Ecke des Lesebereichs")
    x2, y2 = grab_point("2) Maus auf die UNTERE RECHTE Ecke des Lesebereichs")
    cfg["region"] = [min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)]

    print("\nJetzt das Nachrichten-Eingabefeld (nur das Textfeld, ohne Buttons und ohne")
    print("den Zeichenzähler rechts unten).")
    x1, y1 = grab_point("3) Maus auf die OBERE LINKE Ecke des Eingabefelds")
    x2, y2 = grab_point("4) Maus auf die UNTERE RECHTE Ecke des Eingabefelds")
    cfg["input_region"] = [min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)]
    cfg["input_click"] = [cfg["input_region"][0] + cfg["input_region"][2] // 2,
                          cfg["input_region"][1] + cfg["input_region"][3] // 2]

    save_config(cfg)
    print(f"\nGespeichert in {CONFIG_PATH}. Teste jetzt mit:  python counter.py --test")


def test() -> None:
    cfg = load_config()
    try:
        msgs_uia = uia_messages(cfg, count=6)
        print("--- UIA-Direktlesung (exakt, ohne OCR) ---")
        for m in msgs_uia:
            num = "  ???" if m.number is None else m.number
            print(f"   {num:>6}  von {m.author!r}{'  (DU)' if m.is_me else ''}")
        print()
    except Exception as e:
        print(f"UIA nicht verfügbar: {e}\n")
    t0 = time.perf_counter()
    img = capture(cfg["region"])
    img.save(BASE / "debug.png")
    rows = ocr_rows(img, cfg)
    t1 = time.perf_counter()
    rows_alt = ocr_rows(img, cfg, variant=1)
    t2 = time.perf_counter()
    print(f"Bereich {cfg['region']} - OCR: {(t1 - t0) * 1000:.0f} ms, "
          f"Gegenprobe: {(t2 - t1) * 1000:.0f} ms")
    print("--- Durchlauf 1 (Standard) ---")
    for r in rows:
        print("  ", r)
    print("--- Durchlauf 2 (Schwarz-Weiß, Gegenprobe) ---")
    for r in rows_alt:
        print("  ", r)
    print("--- erkannte Nachrichten ---")
    msgs = parse_messages(rows, cfg)
    alt = parse_messages(rows_alt, cfg)
    for m in msgs:
        num = "  ???" if m.number is None else m.number
        print(f"   {num:>6}  von {m.author!r}{'  (DU)' if m.is_me else ''}")
    last = confident_last(msgs, alt)
    if last is None:
        print("\n=> würde NICHTS senden (OCR-Durchläufe uneinig oder nichts erkannt)")
    elif last.number is None:
        print("\n=> würde NICHTS senden (letzte Nachricht ist keine lesbare Zahl)")
    elif last.is_me:
        print("\n=> würde NICHTS senden (letzte ist von dir)")
    else:
        print(f"\n=> würde {last.number + 1} senden")
    print(f"\nScreenshot gespeichert: {BASE / 'debug.png'}")


class CounterEngine:
    """Zähl-Logik als eigenständiger Lauf - nutzbar für CLI und GUI."""

    def __init__(self, cfg: dict, log=print, dry_run: bool = False):
        self.cfg = cfg
        self.log_cb = log
        self.dry_run = dry_run
        self.running = True
        self.paused = False
        self.last_number = None
        self.next_number = None
        self.phase = ""  # "warte" / "unsicher" / "sendet" - fürs Overlay
        self.last_scan_ms = 0.0
        self._last_log = None

    def toggle(self) -> None:
        self.paused = not self.paused
        self.log("⏸  Pausiert" if self.paused else "▶  Läuft weiter")

    def stop(self) -> None:
        self.running = False
        self.paused = False

    def log(self, msg: str) -> None:
        if msg != self._last_log:
            self.log_cb(msg)
            self._last_log = msg

    def run(self) -> None:
        cfg = self.cfg
        prev_seen = None      # (author, number) -> Stabilitätsprüfung
        stable_count = 0      # wie oft dasselbe Ergebnis in Folge gelesen wurde
        last_sent = None
        wait_until = 0.0
        block_until = 0.0
        try:
            while self.running:
                # UIA-Schnellpfad kostet <1 ms -> kurzes Intervall; OCR braucht ~5 ms pro Screenshot
                time.sleep(cfg["poll_interval"] if _uia_fast is not None
                           else max(cfg["poll_interval"], 0.15))
                if self.paused or time.time() < block_until:
                    continue

                t0 = time.perf_counter()
                try:
                    _, msgs, _ = read_state(cfg)
                except Exception as e:  # OCR/Screenshot-Fehler nicht crashen lassen
                    self.log(f"Fehler beim Lesen: {e}")
                    continue
                self.last_scan_ms = (time.perf_counter() - t0) * 1000
                if not msgs:
                    self.log("Keine Zahl erkannt - Bereich prüfen")
                    continue
                last = msgs[-1]
                self.last_number = last.number
                self.next_number = (last.number + 1) if (last.number is not None
                                                         and not last.is_me) else None
                self.phase = ""

                seen = (last.author, last.number)
                if seen == prev_seen:
                    stable_count += 1
                else:
                    prev_seen, stable_count = seen, 1
                if stable_count < (1 if _last_source == "uia" else cfg["stable_reads"]):
                    continue  # UIA liest exakt -> eine Lesung reicht; OCR braucht Bestätigung

                # Zweite OCR-Meinung erst einholen, wenn es ernst wird
                try:
                    _, msgs, alt = read_state(cfg, robust=True)
                except Exception:
                    continue
                last = confident_last(msgs, alt)
                if last is None:
                    self.log("OCR unsicher (zwei Durchläufe uneinig) - sende nichts.")
                    self.phase = "unsicher"
                    prev_seen = None
                    stable_count = 0
                    continue

                if last.number is None:
                    self.log(f"Letzte Nachricht ({last.author!r}) ist keine lesbare Zahl - sende nichts.")
                    self.phase = "unsicher"
                    continue
                if last.is_me:
                    self.log(f"Letzte Zahl {last.number} ist von dir - warte.")
                    self.phase = "warte"
                    continue
                target = last.number + 1
                if last_sent is not None and time.time() < wait_until and target <= last_sent:
                    self.phase = "warte"
                    continue  # eigene Nachricht noch nicht sichtbar
                if target == last_sent:
                    self.log(f"{target} wurde schon gesendet - warte.")
                    self.phase = "warte"
                    continue
                if cfg["require_sequence_check"] and len(msgs) >= 2 and msgs[-2].number is not None \
                        and msgs[-2].number != last.number - 1:
                    self.log(f"Unsicher: {msgs[-2].number} -> {last.number} passt nicht. Sende nichts.")
                    self.phase = "unsicher"
                    continue
                if cfg.get("channel") and current_channel() != cfg["channel"]:
                    self.log("Anderer Channel offen - sende nichts.")
                    self.phase = "warte"
                    continue
                if not discord_focused(cfg):
                    self.log("Discord ist nicht im Vordergrund - sende nichts.")
                    self.phase = "warte"
                    continue

                time.sleep(random.uniform(cfg["delay_min"], cfg["delay_max"]))
                if self.paused or not self.running:
                    continue
                # Direkt vor dem Senden nochmal prüfen, ob sich etwas geändert hat
                try:
                    _, check, check_alt = read_state(cfg, robust=True)
                except Exception:
                    continue
                check_last = confident_last(check, check_alt)
                if check_last is None or (check_last.author, check_last.number) != seen \
                        or not discord_focused(cfg):
                    self.log("Kurz vor dem Senden hat sich etwas geändert - abgebrochen.")
                    prev_seen = None
                    stable_count = 0
                    continue

                self.phase = "sendet"
                if self.dry_run:
                    self.log(f"[Test] würde {target} senden (auf {last.number} von {last.author})")
                    last_sent = target
                    wait_until = time.time() + 3
                elif send_number(target, cfg, log=self.log):
                    last_sent = target
                    wait_until = time.time() + 6
                    self.log(f"✅ {target} gesendet (auf {last.number} von {last.author})")
                else:
                    block_until = time.time() + 2
                prev_seen = None
                stable_count = 0
        except KeyboardInterrupt:
            self.log("Abgebrochen.")
        except Exception as e:
            if type(e).__name__ == "FailSafeException":
                self.log("Notstopp (Maus in der oberen linken Ecke) - beendet.")
            else:
                raise


def run() -> None:
    cfg = load_config()
    engine = CounterEngine(cfg, log=lambda m: print(time.strftime("%H:%M:%S"), m))
    kb = _kb()
    kb.add_hotkey(cfg["hotkey_pause"], engine.toggle)
    kb.add_hotkey(cfg["hotkey_quit"], engine.stop)
    print(f"Läuft. {cfg['hotkey_pause'].upper()} = Pause, {cfg['hotkey_quit'].upper()} = Beenden. "
          f"Ich bin: {', '.join(cfg['my_names'])}")
    engine.run()
    kb.unhook_all()
    print("Beendet.")


if __name__ == "__main__":
    _pag()  # pyautogui laden (setzt Notstopp)
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "--setup":
        setup()
    elif arg == "--test":
        test()
    else:
        run()
