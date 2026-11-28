#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成打包所需的 assets 图标（深蓝底 + 玫红 C 环 + 沙漏意象）。
原源码包未附带 assets/，此脚本补齐最小可用品牌图标集，后续可直接用设计稿同名覆盖。
"""
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BASE = Path(__file__).resolve().parent
OUT = BASE / "assets"
OUT.mkdir(exist_ok=True)

SS = 4  # 超采样倍数


def rounded_bg(size: int, radius_ratio: float = 0.22) -> Image.Image:
    s = size * SS
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 深蓝 -> 更深蓝的竖直渐变
    top = (18, 28, 62)
    bot = (9, 14, 34)
    for y in range(s):
        t = y / max(1, s - 1)
        c = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)) + (255,)
        d.line([(0, y), (s, y)], fill=c)
    # 圆角遮罩
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * radius_ratio), fill=255)
    img.putalpha(mask)
    return img


def draw_mark(size: int) -> Image.Image:
    s = size * SS
    img = rounded_bg(size)
    d = ImageDraw.Draw(img)

    # 玫红渐变的 C 形环（用大量短圆弧拼出渐变）
    cx, cy = s / 2, s / 2
    r_out = s * 0.335
    width = s * 0.135
    steps = 220
    start_deg, end_deg = -52, 232  # 开口朝右
    c_start = (255, 61, 129)   # 玫红
    c_end = (255, 138, 186)    # 浅玫
    for i in range(steps):
        a0 = start_deg + (end_deg - start_deg) * i / steps
        a1 = a0 + (end_deg - start_deg) / steps + 0.9
        t = i / (steps - 1)
        col = tuple(int(c_start[k] + (c_end[k] - c_start[k]) * t) for k in range(3)) + (255,)
        box = [cx - r_out, cy - r_out, cx + r_out, cy + r_out]
        d.arc(box, start=a0, end=a1, fill=col, width=int(width))

    # 中心沙漏意象：两枚三角 + 细腰
    hh = s * 0.30
    hw = s * 0.155
    top_y = cy - hh / 2
    bot_y = cy + hh / 2
    accent = (120, 200, 255, 235)
    d.polygon([(cx - hw, top_y), (cx + hw, top_y), (cx, cy)], fill=accent)
    d.polygon([(cx - hw, bot_y), (cx + hw, bot_y), (cx, cy)], fill=(255, 255, 255, 235))
    d.ellipse([cx - s * 0.012, cy - s * 0.012, cx + s * 0.012, cy + s * 0.012], fill=(255, 255, 255, 255))

    return img.resize((size, size), Image.LANCZOS)


def draw_avatar(size: int) -> Image.Image:
    """圆形裁切头像，带细白环（悬浮球 / 空态用）。"""
    s = size * SS
    base = rounded_bg(size, radius_ratio=0.5)
    d = ImageDraw.Draw(base)
    d.ellipse([0, 0, s - 1, s - 1], outline=(255, 255, 255, 70), width=int(s * 0.012))
    return base.resize((size, size), Image.LANCZOS)


def main() -> None:
    for px in (256, 128, 64, 48, 32, 16):
        draw_mark(px).save(OUT / f"appicon_{px}.png")
        draw_avatar(px).save(OUT / f"avatar_{px}.png")

    # .ico 多尺寸
    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    draw_mark(256).save(OUT / "cryptic.ico", format="ICO", sizes=ico_sizes)

    print("[OK] assets 已生成：", sorted(p.name for p in OUT.iterdir()))


if __name__ == "__main__":
    main()
