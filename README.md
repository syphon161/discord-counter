# Discord Counter

Liest die letzte Zahl im Zähl-Channel, zählt +1 und sendet sie ab - aber nur,
wenn die letzte Zahl nicht von dir selbst stammt.

## Die App (empfohlen)

`DiscordCounter.exe` doppelklicken - fertig, keine Installation nötig.

- **Kanal**: zeigt den aktuell offenen Discord-Channel. Mit "Diesen Channel
  nutzen" wird er gesperrt - gesendet wird dann nur noch, wenn genau dieser
  Channel offen ist.
- **Dein Name**: Anzeigename(n), mehrere mit Komma.
- **Verzögerung (ms)**: zufällige Wartezeit vor dem Senden.
- **Testmodus**: erkennt und zeigt alles an, sendet aber nichts.
- **Start/Stop** oder **F8**; **F9** beendet die App.
- Die `config.json` liegt neben der exe und wird automatisch gespeichert.

## Die Skript-Variante

- `counter.py` - das Tool
- `Counter Setup.bat` - Einrichtung (einmalig)
- `Counter Test.bat` - einmal lesen und anzeigen, was erkannt wird
- `Counter Start.bat` - starten

Voraussetzung: Python 3.10+ und
`pip install mss pyautogui winocr keyboard pillow pywinauto`

## Erkennung

`config.json` -> `"recognition"`:

- `"auto"` (Standard): UI Automation (UIA) wenn möglich, sonst OCR.
  - UIA liest die Nachrichten direkt aus dem Discord-Fenster (exakter Text,
    keine Erkennungsfehler, <1 ms pro Prüfung). Discord muss dafür offen sein;
    gelesen wird der gerade angezeigte Channel.
  - OCR ist der Fallback: Screenshot des markierten Bereichs + Windows-OCR.
- `"uia"` - nur UIA
- `"ocr"` - nur OCR

## Wichtige Einstellungen

- `my_names` - dein(e) Anzeigename(n)
- `delay_min` / `delay_max` - zufällige Wartezeit vor dem Senden
- `stable_reads` - wie oft dasselbe Ergebnis gelesen werden muss (Standard 2)
- `consensus_check` - zweiter OCR-Durchlauf als Gegenprobe
- `verify_input` - getippte Zahl im Eingabefeld prüfen, bevor Enter kommt
- `ocr_scale` - hochskalieren für bessere OCR (Standard 3)
- `require_sequence_check` - vorletzte Zahl muss letzte-1 sein
- `require_discord_focus` - nur senden, wenn Discord das aktive Fenster ist
- `poll_interval` - Abfrage-Intervall in Sekunden (Standard 0,01)
- `uia_resync` - alle N Sekunden vollständig neu lesen (Sicherheitsnetz)

## Sicherheitsregeln im Tool

- sendet nur, wenn dasselbe Ergebnis mehrfach gelesen wurde
- prüft kurz vor dem Senden erneut, ob sich etwas geändert hat
- sendet nichts bei Bot-Text, abgeschnittenen oder unlesbaren Nachrichten
- sendet nie dieselbe Zahl zweimal
- prüft das Eingabefeld, bevor Enter gedrückt wird

## Probleme

- Schlechte Erkennung? Setup wiederholen und den Bereich enger ziehen.
- Fenster verschoben oder Größe geändert? Setup wiederholen.
- OCR-Modus: `ocr_scale` auf 3-4 stellen, wenn Zahlen schlecht erkannt werden.
- Discord im Browser statt App: `require_discord_focus` auf false stellen,
  wenn der Fenstertitel kein "Discord" enthält.

## Rechtlicher Hinweis

- **Die Nutzung dieses Programms zusammen mit Discord ist ausdrücklich untersagt.**
- Es darf **ausschließlich zum Testen mit eigenen, Discord-ähnlichen Applikationen**
  (z. B. selbst gebauten Klonen oder Test-Umgebungen) verwendet werden.
- Die Nutzung erfolgt auf eigenes Risiko; es wird keine Gewährleistung übernommen.

