#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""设计令牌基座（Design Tokens）—— 4/8 栅格 + 字阶 + 圆角 + 动效曲线的唯一真源。

设计纪律（对应《软件通用要求》）：
1. 栅格：一切间距必须是 4 或 8 的整数倍。凡业务代码里出现 7/9/11/13/14 这类值，
   一律通过 snap() 归一到栅格，禁止在业务层写死。
2. 字阶：只允许 TYPE_SCALE 里的档位（11/12/13/14/15/17/22/28/34）。
   34 是大标题（Large Title），17 以上强制 Bold/Heavy，形成强弱反差。
3. 圆角：只允许 12 / 16 / 24 三档（--radius-sm/md/lg）。
4. 行高：正文锁 1.45（要求 1.4–1.5）。
5. 触控：任何可点元素的实际热区 >= 44x44。
6. 曲线：禁用 linear / ease-in-out，统一 spring。
"""
from typing import Dict

# --------------------------------------------------------------------------- #
# 一、栅格（Space / Grid）
# --------------------------------------------------------------------------- #
GRID = 4

SPACE: Dict[str, int] = {
    "0": 0,
    "1": 4,      # 最小间隙（图标与文字）
    "2": 8,      # 紧凑间隙（同组元素）
    "3": 12,     # 常规内边距
    "4": 16,     # 移动端全局安全边距 / 卡片内边距下限
    "5": 20,     # 移动端安全边距备选
    "6": 24,     # Web 端卡片内边距
    "8": 32,     # 模块间呼吸留白下限
    "12": 48,    # 模块间呼吸留白上限
    "16": 64,    # 大区块分隔
}

PAGE_PADDING_MOBILE = SPACE["4"]     # 16px 全局安全边距
CARD_PADDING_WEB = SPACE["6"]        # 24px 卡片内边距
SECTION_GAP = SPACE["8"]             # 32px 模块间留白（严禁用分割线）

# --------------------------------------------------------------------------- #
# 二、字阶（Typography）
# --------------------------------------------------------------------------- #
TYPE_SCALE: Dict[str, int] = {
    "caption2": 11,      # 极小标注
    "caption1": 12,      # 标注 / 时间戳
    "footnote": 13,      # 正文（桌面端默认）
    "callout": 14,       # 强调正文
    "subheadline": 15,   # 小标题
    "headline": 17,      # 卡片标题（≥17 强制 semibold 起）
    "title3": 20,
    "title2": 22,
    "title1": 28,
    "largeTitle": 34,    # 页面大标题（强制 Bold/Heavy）
}

FONT_WEIGHT: Dict[str, int] = {
    "regular": 400,
    "medium": 500,
    "semibold": 600,
    "bold": 700,
    "heavy": 800,
}

LINE_HEIGHT_BODY = 1.45      # 正文行高（要求 1.4–1.5）
TRACKING_TIGHT = -0.022      # 大字号自动收紧字距（em）

# --------------------------------------------------------------------------- #
# 三、圆角（Radius）
# --------------------------------------------------------------------------- #
RADIUS: Dict[str, int] = {
    "sm": 12,
    "md": 16,
    "lg": 24,
    "pill": 999,             # 胶囊（由调用方按高度折算）
}

# --------------------------------------------------------------------------- #
# 四、动效（Motion）
# --------------------------------------------------------------------------- #
DURATION: Dict[str, int] = {
    "instant": 90,       # 悬停反馈
    "confirm": 150,      # 状态确认
    "enter": 240,        # 进场
    "morph": 360,        # 容器形变
    "fade": 180,         # 主题淡切
}

# 弹簧阻尼曲线（对应 CSS cubic-bezier(0.22, 1, 0.36, 1)）
# Qt 无 cubic-bezier 枚举，用 0.22/1/0.36/1 的等价 OutBack 轻微回弹近似，
# 需要真弹簧时用 SPRING_BEZIER 走自定义插值。
SPRING_BEZIER = (0.22, 1.0, 0.36, 1.0)
SPRING_OVERSHOOT = 1.02      # 轻微惯性回弹（OutBack 幅度）

# --------------------------------------------------------------------------- #
# 五、无障碍（A11y）
# --------------------------------------------------------------------------- #
TOUCH_MIN = 44               # 触控热区下限
CONTRAST_AA_NORMAL = 4.5     # 普通文本
CONTRAST_AA_LARGE = 3.0      # 大文本（>=18.66px bold 或 >=24px）

# --------------------------------------------------------------------------- #
# 六、工具函数
# --------------------------------------------------------------------------- #
def sp(key: str) -> int:
    """取标准间距；未知键按整数就近 snap 到栅格。"""
    if key in SPACE:
        return SPACE[key]
    try:
        return snap(int(key))
    except (TypeError, ValueError):
        return SPACE["2"]


def snap(value: float, grid: int = GRID) -> int:
    """把任意像素值吸附到最近的 4px 栅格点（最小非零值为 4）。"""
    try:
        v = int(round(float(value)))
    except (TypeError, ValueError):
        return grid
    if v == 0:
        return 0
    snapped = int(round(v / grid)) * grid
    if snapped == 0 and v != 0:
        snapped = grid
    return max(grid, snapped)


def radius(key: str = "md") -> int:
    """取圆角档位；传入数字时吸附到最近合法档位。"""
    if key in RADIUS:
        return RADIUS[key]
    try:
        v = int(key)
    except (TypeError, ValueError):
        return RADIUS["md"]
    return min(RADIUS.values(), key=lambda r: abs(r - v))


def font_size(key: str = "footnote") -> int:
    """取字阶档位；传入数字时吸附到最近合法档位（禁止半像素字号）。"""
    if key in TYPE_SCALE:
        return TYPE_SCALE[key]
    try:
        v = float(key)
    except (TypeError, ValueError):
        return TYPE_SCALE["footnote"]
    return min(TYPE_SCALE.values(), key=lambda s: abs(s - v))


def is_large_text(size: int, weight: int = 400) -> bool:
    """WCAG 大文本判定：>=24px，或 >=18.66px 且 bold。"""
    return size >= 24 or (size >= 19 and weight >= 700)


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """WCAG 2.1 对比度实算，用于自检与测试。"""
    def _lum(h: str) -> float:
        h = h.lstrip("#")
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        ch = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
        ch = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in ch]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]

    l1, l2 = _lum(fg_hex), _lum(bg_hex)
    if l1 < l2:
        l1, l2 = l2, l1
    return round((l1 + 0.05) / (l2 + 0.05), 2)


def passes_aa(fg_hex: str, bg_hex: str, size: int = 13, weight: int = 400) -> bool:
    """判定该配色对是否通过 WCAG 2.1 AA。"""
    need = CONTRAST_AA_LARGE if is_large_text(size, weight) else CONTRAST_AA_NORMAL
    return contrast_ratio(fg_hex, bg_hex) >= need