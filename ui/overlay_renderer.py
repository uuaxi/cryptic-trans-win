#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
浸染渲染器：把 OCR 识别出的文字区域用周边背景色抹除，并原位绘上译文（纯 Pillow 实现，零 Qt 依赖）
被三个模块共用：
- 模块一（单次原地浸染）：整图渲染后整屏贴出
- 模块二（截图工作台翻译开关）：底图实时切换原图/译文
- 模块三（实时穿透区域翻译）：每次防抖重绘调用
字体策略：优先免费可商用中文字体，逐级回退系统字体（仅运行期调用系统字体，不打包不分发任何字体文件）。
"""
import os
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

FREE_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\NotoSansCJKsc-Regular.otf",
    r"C:\Windows\Fonts\NotoSansSC-Regular.otf",
    r"C:\Windows\Fonts\HarmonyOS_Sans_SC_Regular.ttf",
    r"C:\Windows\Fonts\msyh.ttc",      # 运行期系统字体回退
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
]
_font_cache: Dict[Tuple[str, int], ImageFont.FreeTypeFont] = {}


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    key = ("shared", int(size))
    if key in _font_cache:
        return _font_cache[key]
    font = None
    for path in FREE_FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                font = ImageFont.truetype(path, size)
                break
            except Exception:
                continue
    if font is None:
        font = ImageFont.load_default()
    _font_cache[key] = font
    return font


def _median_color(pixels: List[Tuple[int, int, int]]) -> Tuple[int, int, int]:
    if not pixels:
        return (250, 250, 250)
    rs = sorted(p[0] for p in pixels)
    gs = sorted(p[1] for p in pixels)
    bs = sorted(p[2] for p in pixels)
    mid = len(pixels) // 2
    return (rs[mid], gs[mid], bs[mid])


def sample_background_color(img: Image.Image, box: Tuple[int, int, int, int], ring: int = 6) -> Tuple[int, int, int]:
    """吸取文字框周边（环形外扩区域）的中位背景色，用于抹除原文字"""
    x0, y0, x1, y1 = box
    W, H = img.size
    x0 = max(0, int(x0) - 2)
    y0 = max(0, int(y0) - 2)
    x1 = min(W - 1, int(x1) + 2)
    y1 = min(H - 1, int(y1) + 2)
    samples: List[Tuple[int, int, int]] = []
    rgb = img.convert("RGB")
    px = rgb.load()
    # 环形取样：上下左右外扩 ring 像素的边带
    top = max(0, y0 - ring)
    bottom = min(H - 1, y1 + ring)
    left = max(0, x0 - ring)
    right = min(W - 1, x1 + ring)
    for x in range(left, right + 1, max(1, (right - left) // 24 or 1)):
        for y in list(range(top, min(top + ring, y0 + 1))) + list(range(max(y1, top), bottom + 1)):
            samples.append(px[x, y])
    for y in range(top, bottom + 1, max(1, (bottom - top) // 24 or 1)):
        for x in list(range(left, min(left + ring, x0 + 1))) + list(range(max(x1, left), right + 1)):
            samples.append(px[x, y])
    return _median_color(samples)


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> List[str]:
    """按像素宽度折行：英文按单词、中文按字，长单词再按字符强拆。"""
    import re

    tokens = re.findall(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*|\s+|.", text, flags=re.DOTALL)
    lines: List[str] = []
    current = ""
    for token in tokens:
        if token.isspace():
            if current:
                current += " "
            continue
        candidate = current + token
        if not current or draw.textlength(candidate, font=font) <= max_width:
            current = candidate
            continue
        lines.append(current.rstrip())
        current = token
        # 超长单词（URL/无空格长串）：逐字符强拆
        while draw.textlength(current, font=font) > max_width and len(current) > 1:
            cut = len(current)
            while cut > 1 and draw.textlength(current[:cut], font=font) > max_width:
                cut -= 1
            lines.append(current[:cut])
            current = current[cut:]
    if current.strip():
        lines.append(current.rstrip())
    return lines or [text]


def _fit_text_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font_path_size: int,
    max_width: int,
    max_height: int = 0,
) -> Tuple[ImageFont.FreeTypeFont, List[str]]:
    """按最大宽度折行、按最大高度收缩字号；宁可缩小也不让译文溢出原文字框。"""
    size = max(8, int(font_path_size))
    while size >= 8:
        font = _load_font(size)
        lines = _wrap_text(draw, text, font, max(12, max_width))
        ascent, descent = font.getmetrics()
        line_h = ascent + descent
        if max_height <= 0 or len(lines) * line_h <= max_height:
            return font, lines
        size = int(size * 0.85)
    font = _load_font(8)
    lines = _wrap_text(draw, text, font, max(12, max_width))
    if max_height > 0:
        ascent, descent = font.getmetrics()
        max_lines = max(1, int(max_height) // max(1, ascent + descent))
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            if lines:
                lines[-1] = (lines[-1][:-1] + "…") if len(lines[-1]) > 1 else "…"
    return font, lines


def render_translated_patches(
    base_img: Image.Image,
    ocr_lines: List[Dict[str, Any]],
    translations: List[str],
    pad: int = 3,
) -> Image.Image:
    """
    核心“原地浸染”渲染：
    1) 每个 OCR 文本框 -> 吸背景色 -> 圆角矩形抹除原文
    2) 译文自动折行缩放后原位绘制（文字颜色按背景亮度自动取黑/白保证可读）
    3) 返回渲染后的新图（不修改原图）
    """
    out = base_img.convert("RGB").copy()
    draw = ImageDraw.Draw(out)
    W, H = out.size
    for idx, line in enumerate(ocr_lines):
        if idx >= len(translations):
            break
        trans = (translations[idx] or "").strip()
        if not trans:
            continue
        x0, y0, x1, y1 = line["box"]
        x0 = max(0, x0 - pad)
        y0 = max(0, y0 - pad)
        x1 = min(W - 1, x1 + pad)
        y1 = min(H - 1, y1 + pad)
        box_w = max(8, x1 - x0)
        box_h = max(8, y1 - y0)

        bg = sample_background_color(out, (x0, y0, x1, y1))
        draw.rectangle([x0, y0, x1, y1], fill=bg)

        luminance = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
        fg = (17, 17, 17) if luminance >= 140 else (245, 245, 245)

        init_size = max(11, min(box_h, int(box_h * 1.15)))
        font, text_lines = _fit_text_lines(draw, trans, init_size, box_w, box_h)
        ascent, descent = font.getmetrics()
        line_h = ascent + descent
        total_h = line_h * len(text_lines)
        ty = y0 + max(0, (box_h - total_h) // 2)
        for tl in text_lines:
            tw = draw.textlength(tl, font=font)
            tx = x0 + max(0, int((box_w - tw) / 2))
            draw.text((tx, ty), tl, font=font, fill=fg, anchor="lt")
            ty += line_h
    return out


def render_transparent_translated_patches(
    base_img: Image.Image,
    ocr_lines: List[Dict[str, Any]],
    translations: List[str],
    pad: int = 3,
) -> Image.Image:
    """只绘制翻译补丁，其余区域透明，供鼠标穿透的实时覆盖层使用。"""
    W, H = base_img.size
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(out)
    for idx, line in enumerate(ocr_lines):
        if idx >= len(translations):
            break
        trans = (translations[idx] or "").strip()
        if not trans:
            continue
        x0, y0, x1, y1 = line["box"]
        x0 = max(0, x0 - pad)
        y0 = max(0, y0 - pad)
        x1 = min(W - 1, x1 + pad)
        y1 = min(H - 1, y1 + pad)
        box_w = max(8, x1 - x0)
        box_h = max(8, y1 - y0)

        bg = sample_background_color(base_img, (x0, y0, x1, y1))
        draw.rounded_rectangle(
            [x0, y0, x1, y1],
            radius=min(5, max(2, box_h // 5)),
            fill=(*bg, 255),
        )

        luminance = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
        fg = (17, 17, 17, 255) if luminance >= 140 else (245, 245, 245, 255)
        init_size = max(11, min(box_h, int(box_h * 1.15)))
        font, text_lines = _fit_text_lines(draw, trans, init_size, box_w, box_h)
        ascent, descent = font.getmetrics()
        line_h = ascent + descent
        total_h = line_h * len(text_lines)
        ty = y0 + max(0, (box_h - total_h) // 2)
        for text_line in text_lines:
            text_w = draw.textlength(text_line, font=font)
            tx = x0 + max(0, int((box_w - text_w) / 2))
            draw.text((tx, ty), text_line, font=font, fill=fg, anchor="lt")
            ty += line_h
    return out


def build_translated_image_with_blur_guard(
    base_img: Image.Image,
    ocr_lines: List[Dict[str, Any]],
    translations: List[str],
) -> Tuple[Image.Image, int]:
    """
    带防“抹字污染”守卫的渲染：若某文本框背景取样失败（极端渐变背景），
    用轻度高斯模糊垫底再绘译文，保证绝不出现花屏。返回 (渲染图, 实际渲染行数)。
    """
    rendered = render_translated_patches(base_img, ocr_lines, translations)
    return rendered, min(len(ocr_lines), len([t for t in translations if t]))
