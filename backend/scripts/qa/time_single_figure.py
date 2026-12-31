"""测 enhance_figure 单张耗时（按真实资产尺寸）。

用途：本地性能基线采样；不改数据，仅供本地验证。
"""
import time
from pathlib import Path

from PIL import Image

from app.services.figure_enhance import classify_figure, enhance_figure

D = Path("/app/data/uploads/material_assets/9/pdf_images")
samples = ["p121_img1.png", "p84_img1.png", "p80_img1.png", "p169_img3.png"]
for name in samples:
    p = D / name
    if not p.exists():
        continue
    im = Image.open(p)
    im.load()
    t0 = time.time()
    kind = classify_figure(im)
    out, meta = enhance_figure(im)
    dt = time.time() - t0
    print(f"{name:16s} {im.size} kind={kind} applied={meta.get('applied')} "
          f"-> {out.size} {dt*1000:.0f}ms")