#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""双主题令牌系统（Apple HIG 语义化设计资产底座）。

本版本对齐《软件通用要求》，与旧版的关键差异：
1. 纯黑清零：主字色 #000000 → #1D1D1F（规范点名禁止纯黑）。
2. 主色校正：#0066CC → Apple Blue #007AFF；深色模式 #7D4698 暗紫 → #0A84FF。
3. 渐变退场：旧版 *_grad_a/_grad_b 全部同色化（保留 key 以兼容旧调用点，
   实际渲染为纯色平面），禁止界面滥渐变。
4. 深色模式重塑：底色压到 #000000，靠 surface-1 #1C1C1E / surface-2 #2C2C2E
   逐级提亮表达纵深，并彻底关闭投影（shadow_* = none）。
5. 对比度兜底：小字号文本一律使用 AA 安全灰（#6E6E73 / #A1A1A6），
   #86868B 仅保留给 >=18.66px 粗体或纯装饰使用（详见 text_secondary 注释）。

⚠️ 规范内部冲突的工程裁决（重要）：
   规范同时要求「次要副标题/时间使用中灰 #86868B」与「所有文本对比度必须通过
   WCAG 2.1 AA（4.5:1）」。实测 #86868B 对 #FFFFFF 仅 3.62:1，作为 11–13px
   正文必然不合格。故拆分为两个令牌：
     text_secondary  = #86868B  （规范原色，仅用于大文本/装饰）
     text_placeholder= #6E6E73  （AA 安全，用于 11–13px 小字，实测 5.07:1）
   两者同时存在，调用方按字号选用。
"""
from typing import Any, Dict

# ---- 字体栈：英文/数字 SF Pro，中文苹方优先（规范点名） ----
FONT_STACK = [
    "SF Pro Display",
    "SF Pro Text",
    "PingFang SC",
    "Noto Sans SC",
    "Source Han Sans SC",
    "Microsoft YaHei",
]

THEMES: Dict[str, Dict[str, Any]] = {
    # ===================================================================== #
    # ☀️ 浅色模式
    # ===================================================================== #
    "light": {
        "name": "light",
        "label": "☀️ 白天模式",
        "is_dark": False,

        # ---------- 1. 底色与容器（去线条化，靠底色分层） ----------
        "bg_base": "#F5F5F7",            # 全局底色（规范指定）
        "bg_surface_1": "#FFFFFF",       # 一级容器卡片（纯白）
        "bg_surface_2": "#FFFFFF",       # 二级悬浮弹层（纯白 + 阴影表达层级）
        "bg_glass": "rgba(255,255,255,0.75)",   # 毛玻璃底（配 blur>=20px）

        "window_bg": "#F5F5F7",
        "panel_bg": "#FFFFFF",
        "stream_bg": "#F5F5F7",
        "card_bg": "#FFFFFF",

        # ---------- 2. 文本层级 ----------
        "text_primary": "#1D1D1F",       # 主标题（极深灰，16.8:1）
        "text_secondary": "#86868B",     # 规范原色（仅大文本/装饰，3.62:1）
        "text_tertiary": "#B0B0B5",      # 规范原色（仅图标/装饰，禁作正文）
        "text_placeholder": "#6E6E73",   # AA 安全小字灰（5.07:1）

        "title_text": "#1D1D1F",
        "tgt": "#1D1D1F",                # 主译文（原 #000000 已清零）
        "src": "#6E6E73",
        "meta": "#6E6E73",               # 时间戳/副标题（小字号 AA 安全）
        "empty_text": "#6E6E73",
        "status_text": "#6E6E73",
        "chip_text": "#6E6E73",
        "btn_text": "#1D1D1F",
        "copy_text": "#1D1D1F",

        # ---------- 3. 功能色（克制：仅用于引导） ----------
        "accent_primary": "#0066CC",         # V1.2.4：由 #007AFF 加深（原色小字仅 3.69:1 不达 WCAG AA）
        "accent_primary_fill": "#0066CC",    # 填充按钮专用（白字 5.56:1 过 AA）
        "accent_press": "#0055B3",
        "semantic_danger": "#D70015",        # 浅底文字/图标可读版（5.38:1；原 #FF3B30 仅 3.55:1）
        "semantic_success": "#1B7F35",       # 浅底可读版（5.08:1；原 #34C759 仅 2.22:1，状态点几乎看不见）
        "semantic_warning": "#B25000",       # 浅底可读版（5.20:1；原 #FF9500 仅 2.20:1）
        "chart_grid": "#E5E5EA",             # 图表降噪网格线

        "primary": "#0066CC",
        "primary_hover": "#0071E3",
        "back": "#0066CC",
        "accent_a": "#0066CC",
        "accent_b": "#0071E3",
        "chip_active": "#0066CC",

        # ---------- 4. 圆角 / 边框（0.5–1px 半透明微光内边框） ----------
        "border_hairline": "rgba(0,0,0,0.06)",
        "panel_border": "rgba(0,0,0,0.06)",
        "card_border": "rgba(0,0,0,0.06)",
        "input_border": "rgba(0,0,0,0.10)",
        "chip_border": "rgba(0,0,0,0.10)",
        "hairline": "rgba(0,0,0,0.06)",
        "top_glow": "rgba(255,255,255,0.85)",   # 顶缘受光高光

        # ---------- 5. 阴影（多层弥散，alpha 严格 0.04 级） ----------
        "shadow_1": "0 8px 24px rgba(0,0,0,0.04)",
        "shadow_2": "0 2px 6px rgba(0,0,0,0.02)",
        "shadow_rgba": "rgba(0,0,0,0.04)",     # Qt effect 用色（alpha 已校正）

        # ---------- 6. 状态色 ----------
        "err_bg": "#FFF1F0",
        "err_border": "rgba(255,59,48,0.28)",
        "err_text": "#D70015",
        "focus_ring": "rgba(0,122,255,0.28)",

        # ---------- 7. 兼容旧 key（渐变已同色化 → 实际纯色平面） ----------
        "card_grad_a": "#FFFFFF", "card_grad_b": "#FFFFFF",
        "panel_grad_a": "#FFFFFF", "panel_grad_b": "#FFFFFF",
        "stream_grad_a": "#F5F5F7", "stream_grad_b": "#F5F5F7",
        "btn_grad_a": "#FFFFFF", "btn_grad_b": "#FFFFFF",
        "btn_grad_hover_a": "#F5F5F7", "btn_grad_hover_b": "#F5F5F7",
        "btn_grad_press_a": "#EBEBED", "btn_grad_press_b": "#EBEBED",
        "primary_grad_a": "#0066CC", "primary_grad_b": "#0066CC",
        "primary_grad_press_a": "#0055B3", "primary_grad_press_b": "#0055B3",
        "input_grad_a": "#FFFFFF", "input_grad_b": "#FFFFFF",
        "btn_bg": "#FFFFFF",
        "btn_hover_bg": "#F5F5F7",
        "card_hover_border": "rgba(0,122,255,0.45)",
        "btn_hover_border": "rgba(0,122,255,0.45)",
        "copy_bg": "#F5F5F7",
        "copy_hover_bg": "rgba(0,122,255,0.10)",
        "copy_hover_text": "#007AFF",
        "copy_hover_border": "rgba(0,122,255,0.35)",
        "img_bg": "#F5F5F7",
        "img_border": "rgba(0,0,0,0.06)",
        "img_text": "#6E6E73",
        "direct_btn_bg": "rgba(0,122,255,0.10)",
        "direct_btn_border": "rgba(0,122,255,0.35)",
        "direct_btn_text": "#007AFF",
        "direct_btn_hover": "rgba(0,122,255,0.18)",
    },

    # ===================================================================== #
    # 🌙 深色模式（重塑造，非反色：靠卡片提亮表达纵深，丢弃脏阴影）
    # ===================================================================== #
    "dark": {
        "name": "dark",
        "label": "🌙 晚上模式",
        "is_dark": True,

        # ---------- 1. 底色与容器（越表层越浅 = 纵深） ----------
        "bg_base": "#000000",
        "bg_surface_1": "#1C1C1E",
        "bg_surface_2": "#2C2C2E",
        "bg_glass": "rgba(28,28,30,0.75)",

        "window_bg": "#000000",
        "panel_bg": "#1C1C1E",
        "stream_bg": "#000000",
        "card_bg": "#1C1C1E",

        # ---------- 2. 文本层级 ----------
        "text_primary": "#F5F5F7",
        "text_secondary": "#86868B",
        "text_tertiary": "#48484A",
        "text_placeholder": "#A1A1A6",   # 深底 AA 安全（6.62:1）

        "title_text": "#F5F5F7",
        "tgt": "#F5F5F7",
        "src": "#A1A1A6",
        "meta": "#A1A1A6",
        "empty_text": "#A1A1A6",
        "status_text": "#A1A1A6",
        "chip_text": "#A1A1A6",
        "btn_text": "#F5F5F7",
        "copy_text": "#F5F5F7",

        # ---------- 3. 功能色（深色高可访问性变体） ----------
        "accent_primary": "#0A84FF",
        "accent_primary_fill": "#0A84FF",   # 深底上与 #000 对比 5.3:1
        "accent_press": "#0066CC",
        "semantic_danger": "#FF453A",
        "semantic_success": "#32D74B",
        "semantic_warning": "#FF9F0A",
        "chart_grid": "#2C2C2E",

        "primary": "#0A84FF",
        "primary_hover": "#3D9BFF",
        "back": "#0A84FF",
        "accent_a": "#0A84FF",
        "accent_b": "#3D9BFF",
        "chip_active": "#0A84FF",

        # ---------- 4. 边框（深色微光内边缘） ----------
        "border_hairline": "rgba(255,255,255,0.08)",
        "panel_border": "rgba(255,255,255,0.08)",
        "card_border": "rgba(255,255,255,0.08)",
        "input_border": "rgba(255,255,255,0.12)",
        "chip_border": "rgba(255,255,255,0.12)",
        "hairline": "rgba(255,255,255,0.08)",
        "top_glow": "rgba(255,255,255,0.055)",

        # ---------- 5. 阴影（深色模式彻底关闭，靠底色差表达层级） ----------
        "shadow_1": "none",
        "shadow_2": "none",
        "shadow_rgba": "rgba(0,0,0,0.00)",

        # ---------- 6. 状态色 ----------
        "err_bg": "#2C1B1A",
        "err_border": "rgba(255,69,58,0.32)",
        "err_text": "#FF8A80",
        "focus_ring": "rgba(10,132,255,0.35)",

        # ---------- 7. 兼容旧 key ----------
        "card_grad_a": "#1C1C1E", "card_grad_b": "#1C1C1E",
        "panel_grad_a": "#1C1C1E", "panel_grad_b": "#1C1C1E",
        "stream_grad_a": "#000000", "stream_grad_b": "#000000",
        "btn_grad_a": "#2C2C2E", "btn_grad_b": "#2C2C2E",
        "btn_grad_hover_a": "#3A3A3C", "btn_grad_hover_b": "#3A3A3C",
        "btn_grad_press_a": "#26262A", "btn_grad_press_b": "#26262A",
        "primary_grad_a": "#0A84FF", "primary_grad_b": "#0A84FF",
        "primary_grad_press_a": "#0066CC", "primary_grad_press_b": "#0066CC",
        "input_grad_a": "#1C1C1E", "input_grad_b": "#1C1C1E",
        "btn_bg": "#2C2C2E",
        "btn_hover_bg": "#3A3A3C",
        "card_hover_border": "rgba(10,132,255,0.55)",
        "btn_hover_border": "rgba(10,132,255,0.55)",
        "copy_bg": "#2C2C2E",
        "copy_hover_bg": "rgba(10,132,255,0.16)",
        "copy_hover_text": "#4DA3FF",
        "copy_hover_border": "rgba(10,132,255,0.45)",
        "img_bg": "#2C2C2E",
        "img_border": "rgba(255,255,255,0.08)",
        "img_text": "#A1A1A6",
        "direct_btn_bg": "rgba(10,132,255,0.16)",
        "direct_btn_border": "rgba(10,132,255,0.40)",
        "direct_btn_text": "#4DA3FF",
        "direct_btn_hover": "rgba(10,132,255,0.26)",
    },
}

DEFAULT_THEME = "dark"


def get_theme(name: str = "") -> Dict[str, Any]:
    return THEMES.get(name or DEFAULT_THEME, THEMES[DEFAULT_THEME])


def other_theme(name: str) -> str:
    return "light" if name == "dark" else "dark"


def theme_names():
    return list(THEMES.keys())