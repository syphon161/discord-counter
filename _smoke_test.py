import sys
import time

sys.path.insert(0, "discord-counter")
from PIL import Image, ImageDraw, ImageFont

import counter

font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 22)
img = Image.new("RGB", (500, 160), "white")
d = ImageDraw.Draw(img)
d.text((10, 10), "Syphon  Heute um 22:15", fill="black", font=font)
d.text((10, 45), "104", fill="black", font=font)
d.text((10, 80), "Andi  Heute um 22:16", fill="black", font=font)
d.text((10, 115), "105", fill="black", font=font)

cfg = dict(counter.DEFAULT_CONFIG)
cfg["my_names"] = ["Syphon"]
cfg["ocr_scale"] = 2

t0 = time.perf_counter()
rows = counter.ocr_rows(img, cfg)
t1 = time.perf_counter()
rows2 = counter.ocr_rows(img, cfg)
t2 = time.perf_counter()

print("rows:", rows)
msgs = counter.parse_messages(rows, cfg)
print("msgs:", [(m.author, m.number, m.is_me) for m in msgs])
print(f"OCR 1 (Engine neu): {(t1 - t0) * 1000:.0f} ms")
print(f"OCR 2 (Engine wiederverwendet): {(t2 - t1) * 1000:.0f} ms")
