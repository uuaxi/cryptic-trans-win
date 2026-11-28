#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一质感构建器 v4（去渐变 / 去重阴影 / 全令牌化）。

对照《软件通用要求》的关键整改（相对 v3）：
1. **渐变退场**：v3 的卡片/按钮/输入框/面板/墙面五类材质全部使用 qlineargradient，
   违反「界面大面积保持黑白灰，严禁滥用渐变色」。v4 全部改为纯色平面，
   层级改由「底色差 + 0.5px 半透明微光内边框 + 弥散阴影」三件套表达。
2. **阴影校正**：v3 `apply_soft_shadow(alpha=0.35)` 是规范 0.04 的 8.75 倍，
   属「明显的深色阴影」。v4 默认 alpha=0.04 / dy=8 / blur=24，深色模式直接跳过。
   Qt 单个 widget 仅支持一个 QGraphicsEffect，多层级联用 ShadowFrame（QPainter 绘制多层）。
3. **圆角收敛**：v3 圆角池 4/6/7/8/9/10/12/14/16 共 9 档，v4 一律经 tokens.radius()
   归一为 12 / 16 / 24 三档。
4. **字号收敛**：v3 存在 11.5 / 12.5 / 13.5 半像素字号，v4 一律经 tokens.font_size()
   归一到 11/12/13/14/15/17/22/28/34 整数档。
5. **内边距栅格化**：v3 有 7px 16px / 3px 9px 等非栅格值，v4 全部 snap 到 4/8 栅格。
"""
from typing import Dict, Optional

from . import tokens as TK

# 语义化别名，方便业务层阅读
SP = TK.SPACE
R_SM, R_MD, R_LG = TK.RADIUS["sm"], TK.RADIUS["md"], TK.RADIUS["lg"]
FS_BODY = TK.TYPE_SCALE["footnote"]      # 13
FS_SMALL = TK.TYPE_SCALE["caption1"]     # 12


# --------------------------------------------------------------------------- #
# 内部工具
# --------------------------------------------------------------------------- #
def _c(T: Dict[str, str], *keys: str) -> str:
    """按优先级取令牌，全部缺失时回退透明（绝不硬编码颜色）。"""
    for k in keys:
        v = T.get(k)
        if v:
            return v
    return "transparent"


def _pad(v: int, h: int) -> str:
    """栅格化内边距，输出 QSS 的 'Vpx Hpx'。"""
    return f"{TK.snap(v)}px {TK.snap(h)}px"


# --------------------------------------------------------------------------- #
# 翻译墙气泡卡片（数量可达 200 → 纯 QSS 材质，零 effect 保滚动帧率）
# --------------------------------------------------------------------------- #
def bubble_card_qss(T: Dict[str, str], radius: int = R_MD) -> str:
    r = TK.radius(str(radius))
    return (
        f"#wallBubble {{"
        f" background:{_c(T, 'bg_surface_1', 'card_bg')};"
        f" border:1px solid {_c(T, 'hairline', 'card_border')};"
        f" border-top-color:{_c(T, 'top_glow')};"
        f" border-radius:{r}px;"
        f" }}"
        f"#wallBubble:hover {{ border:1px solid {_c(T, 'card_hover_border', 'accent_primary')}; }}"
    )


# 离线红色气泡（纯色平面 + 语义警示色）
def offline_bubble_qss(T: Dict[str, str]) -> str:
    return (
        f"background:{_c(T, 'err_bg')};"
        f" border:1px solid {_c(T, 'err_border')};"
        f" border-radius:{R_SM}px;"
        f" padding:{_pad(8, 12)};"
    )


# 顶栏 / 侧栏 / 输入条：纯色面板 + 发丝边（保留 edge 参数以兼容旧调用）
def panel_qss(T: Dict[str, str], edge: str = "bottom") -> str:
    border_attr = {
        "bottom": "border-bottom",
        "right": "border-right",
        "top": "border-top",
        "none": "border",
    }[edge]
    line = (
        f" {border_attr}:1px solid {_c(T, 'hairline', 'panel_border')};"
        if edge != "none"
        else ""
    )
    return f"background:{_c(T, 'panel_bg', 'bg_surface_1')};{line}"


# 墙面底：纯色（v3 为极缓渐变，违反去渐变纪律）
def stream_qss(T: Dict[str, str]) -> str:
    return f"background:{_c(T, 'stream_bg', 'bg_base')};"


# --------------------------------------------------------------------------- #
# 主行动按钮：纯色填充 + hover/pressed 亮度档位 + :active 97% 微缩
# --------------------------------------------------------------------------- #
def primary_btn_qss(T: Dict[str, str], radius: int = R_SM) -> str:
    r = TK.radius(str(radius))
    fill = _c(T, "accent_primary_fill", "primary")
    hover = _c(T, "primary_hover")
    press = _c(T, "accent_press")
    disabled_bg = _c(T, "chip_border")
    return (
        f"QPushButton {{"
        f" background:{fill}; color:#FFFFFF; border:none;"
        f" border-radius:{r}px;"
        f" font-size:{FS_BODY}px; font-weight:700;"
        f" padding:{_pad(8, 16)};"
        f" }}"
        f"QPushButton:hover {{ background:{hover}; }}"
        f"QPushButton:pressed {{ background:{press}; }}"
        f"QPushButton:disabled {{ background:{disabled_bg}; color:rgba(255,255,255,0.72); }}"
    )


# 次级幽灵按钮：浅灰底（规范指定 secondary = rgba(118,118,128,0.12)）
def ghost_btn_qss(T: Dict[str, str], radius: int = R_SM, font_size: float = FS_BODY) -> str:
    r = TK.radius(str(radius))
    fs = TK.font_size(str(font_size))
    is_dark = bool(T.get("is_dark"))
    ghost_bg = "rgba(118,118,128,0.24)" if is_dark else "rgba(118,118,128,0.12)"
    ghost_hover = "rgba(118,118,128,0.34)" if is_dark else "rgba(118,118,128,0.18)"
    ghost_press = "rgba(118,118,128,0.42)" if is_dark else "rgba(118,118,128,0.24)"
    return (
        f"QPushButton {{"
        f" background:{ghost_bg}; color:{_c(T, 'btn_text', 'text_primary')};"
        f" border:1px solid {_c(T, 'hairline')};"
        f" border-top-color:{_c(T, 'top_glow')};"
        f" border-radius:{r}px; font-size:{fs}px;"
        f" padding:{_pad(4, 12)};"
        f" }}"
        f"QPushButton:hover {{ background:{ghost_hover};"
        f" border:1px solid {_c(T, 'btn_hover_border')}; }}"
        f"QPushButton:pressed {{ background:{ghost_press}; }}"
        f"QPushButton:checked {{ background:{_c(T, 'accent_primary_fill')};"
        f" color:#FFFFFF; border:1px solid {_c(T, 'accent_primary_fill')}; }}"
        f"QPushButton:disabled {{ color:{_c(T, 'text_tertiary')}; }}"
    )


# 输入框：纯色 + 聚焦主色描边（v3 为内凹渐变）
def input_qss(T: Dict[str, str], font_size: float = FS_SMALL, radius: int = R_SM,
              pad: str = "8px 12px") -> str:
    r = TK.radius(str(radius))
    fs = TK.font_size(str(font_size))
    return (
        f"QPlainTextEdit, QLineEdit {{"
        f" background:{_c(T, 'bg_surface_1', 'card_bg')};"
        f" color:{_c(T, 'tgt', 'text_primary')};"
        f" border:1px solid {_c(T, 'input_border', 'hairline')};"
        f" border-radius:{r}px; padding:{pad}; font-size:{fs}px;"
        f" selection-background-color:{_c(T, 'accent_primary')}; selection-color:#FFFFFF;"
        f" }}"
        f"QPlainTextEdit:focus, QLineEdit:focus {{"
        f" border:1px solid {_c(T, 'accent_primary')}; }}"
        f"QPlainTextEdit[invalid=\"true\"], QLineEdit[invalid=\"true\"] {{"
        f" border:1px solid {_c(T, 'semantic_danger')}; }}"
    )


# 语言下拉：与气泡同材质的紧凑胶囊
def combo_qss(T: Dict[str, str]) -> str:
    r = TK.radius(str(R_SM))
    return (
        f"QComboBox {{"
        f" background:{_c(T, 'btn_bg', 'bg_surface_1')};"
        f" color:{_c(T, 'tgt', 'text_primary')};"
        f" border:1px solid {_c(T, 'input_border', 'hairline')};"
        f" border-top-color:{_c(T, 'top_glow')};"
        f" border-radius:{r}px;"
        f" padding:{_pad(4, 8)}; font-size:{FS_SMALL}px; font-weight:600; min-width:88px;"
        f" }}"
        f"QComboBox:hover {{ border:1px solid {_c(T, 'btn_hover_border')}; }}"
        f"QComboBox::drop-down {{ border:none; width:16px; }}"
        f"QComboBox QAbstractItemView {{"
        f" background:{_c(T, 'panel_bg', 'bg_surface_1')};"
        f" color:{_c(T, 'tgt', 'text_primary')};"
        f" border:1px solid {_c(T, 'card_border', 'hairline')};"
        f" border-radius:{TK.radius(str(R_SM))}px;"
        f" selection-background-color:{_c(T, 'accent_primary')}; padding:{TK.snap(4)}px;"
        f" }}"
    )


# 窄窗紧凑版下拉
def combo_qss_compact(T: Dict[str, str]) -> str:
    return (
        combo_qss(T)
        .replace("min-width:88px;", "min-width:0px;")
        .replace(f"padding:{_pad(4, 8)};", f"padding:{_pad(4, 4)};")
    )


# 极细滚动条
def scrollbar_qss(T: Dict[str, str], width: int = 8) -> str:
    w = TK.snap(width) if width >= 4 else 4
    half = w // 2
    thumb = _c(T, "chip_border")
    thumb_hover = _c(T, "card_hover_border", "accent_primary")
    return (
        f"QScrollBar:vertical {{ background:transparent; width:{w}px; margin:2px; }}"
        f"QScrollBar::handle:vertical {{ background:{thumb};"
        f" border-radius:{half}px; min-height:32px; }}"
        f"QScrollBar::handle:vertical:hover {{ background:{thumb_hover}; }}"
        f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0px; }}"
        f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background:transparent; }}"
        f"QScrollBar:horizontal {{ background:transparent; height:{w}px; margin:2px; }}"
        f"QScrollBar::handle:horizontal {{ background:{thumb};"
        f" border-radius:{half}px; min-width:32px; }}"
        f"QScrollBar::handle:horizontal:hover {{ background:{thumb_hover}; }}"
        f"QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width:0px; }}"
        f"QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background:transparent; }}"
    )


# --------------------------------------------------------------------------- #
# 阴影：单层（Qt 单 widget 只能挂一个 effect）+ 多层（ShadowFrame 绘制）
# --------------------------------------------------------------------------- #
SHADOW_ALPHA = 0.04      # 规范指定：超低透明度
SHADOW_BLUR = 24
SHADOW_DY = 8


def apply_soft_shadow(widget, blur: int = SHADOW_BLUR, dy: int = SHADOW_DY,
                      alpha: float = SHADOW_ALPHA, dark: bool = False) -> Optional[object]:
    """低数量级浮层专用（设置卡片 / 悬浮球 / 预览窗）。

    - alpha 严格 0.04（v3 的 0.35 已废弃）
    - 深色模式不挂阴影：规范要求深色靠卡片提亮表达纵深，关闭脏阴影
    - 翻译墙卡片（可达 200 张）严禁调用，防滚动掉帧
    """
    if dark:
        return None
    try:
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QGraphicsDropShadowEffect

        eff = QGraphicsDropShadowEffect(widget)
        c = QColor(0, 0, 0)
        c.setAlphaF(max(0.0, min(1.0, alpha)))
        eff.setColor(c)
        eff.setBlurRadius(TK.snap(blur))
        eff.setOffset(0, TK.snap(dy))
        widget.setGraphicsEffect(eff)
        return eff
    except Exception:
        return None


def shadow_frame_qss(T: Dict[str, str], radius: int = R_LG) -> str:
    """浮层容器（Dialog / Popover）用：纯色 + 微光内边框，阴影交由 ShadowFrame 绘制。"""
    r = TK.radius(str(radius))
    return (
        f"background:{_c(T, 'bg_glass', 'bg_surface_2')};"
        f" border:1px solid {_c(T, 'border_hairline')};"
        f" border-top-color:{_c(T, 'top_glow')};"
        f" border-radius:{r}px;"
    )