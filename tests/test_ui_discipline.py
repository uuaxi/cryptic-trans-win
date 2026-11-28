#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V1.2.4 界面纪律与可访问性回归测试

把「字体排版 / 圆角 / 对比度 / 触控热区」这些容易在迭代中悄悄走样的东西
固化成可执行断言，而不是靠肉眼抽查：

1. 字号只能落在设计令牌的字阶上（11/12/13/14/15/17/20/22/28/34）
2. 圆角只允许 0/8/12/16/24（0 用于直角容器）
3. 小字号文本配色必须通过 WCAG 2.1 AA（4.5:1）
4. 主窗关键控件尺寸关系正确（输入框与发送按钮同高、顶栏按钮同尺寸）
5. 图标必须走矢量/图片渲染，禁止把 "glyph:xxx" 这类内部标识符当文字显示
"""
from __future__ import annotations

import os
import re
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CRYPTIC_DISABLE_DISK_CACHE", "1")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ALLOWED_FONT_SIZES = {11, 12, 13, 14, 15, 17, 20, 22, 28, 34}
ALLOWED_RADII = {0, 4, 8, 12, 16, 24}   # 4 = 8px 滚动条手柄的半宽（几何推导值）


def _ui_sources():
    return [p for p in (ROOT / "ui").rglob("*.py") if "__pycache__" not in p.parts]


class TestTypographyScale(unittest.TestCase):
    def test_font_sizes_follow_type_scale(self):
        bad = []
        for path in _ui_sources():
            for match in re.finditer(r"font-size:\s*([\d.]+)px", path.read_text(encoding="utf-8")):
                value = float(match.group(1))
                if value not in ALLOWED_FONT_SIZES:
                    bad.append(f"{path.name}: {value}px")
        self.assertEqual(bad, [], f"存在非字阶字号（禁止半像素/跳档）：{bad[:10]}")

    def test_corner_radii_use_token_scale(self):
        bad = []
        for path in _ui_sources():
            for match in re.finditer(r"border-radius:\s*(\d+)px", path.read_text(encoding="utf-8")):
                value = int(match.group(1))
                if value not in ALLOWED_RADII:
                    bad.append(f"{path.name}: {value}px")
        self.assertEqual(bad, [], f"存在非令牌圆角：{bad[:10]}")


class TestContrast(unittest.TestCase):
    """主题令牌必须满足 WCAG 2.1 AA（小字号 4.5:1）"""

    CRITICAL_PAIRS = [
        ("text_primary", "bg_base"),
        ("text_primary", "bg_surface_1"),
        ("text_placeholder", "bg_surface_1"),
        ("meta", "bg_surface_1"),
        ("src", "card_bg"),
        ("tgt", "card_bg"),
        ("btn_text", "btn_bg"),
        ("accent_primary", "bg_base"),
        ("semantic_success", "bg_base"),
        ("semantic_danger", "bg_base"),
        ("semantic_warning", "bg_base"),
        ("err_text", "err_bg"),
        ("status_text", "bg_base"),
    ]

    def test_theme_token_contrast_passes_aa(self):
        from ui.theme import THEMES
        from ui.tokens import contrast_ratio

        failures = []
        for name, theme in THEMES.items():
            for fg_key, bg_key in self.CRITICAL_PAIRS:
                fg, bg = theme.get(fg_key), theme.get(bg_key)
                if not fg or not bg or not fg.startswith("#") or not bg.startswith("#"):
                    continue
                ratio = contrast_ratio(fg, bg)
                if ratio < 4.5:
                    failures.append(f"{name}.{fg_key} on {bg_key} = {ratio}")
        self.assertEqual(failures, [], f"对比度未达 AA：{failures}")


class TestWidgetGeometry(unittest.TestCase):
    """真实实例化主窗，量关键控件尺寸关系"""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)
        import tempfile
        import ui.main_window as MW
        cls._orig_confirm = MW.confirm
        MW.confirm = lambda **kw: True
        cls.win = MW.CrypticMainWindow(
            data_dir=tempfile.mkdtemp(prefix="cryptic-ui-"),
            install_global_hooks=False,
            use_system_clipboard=False,
        )
        cls.win.resize(1180, 780)
        cls.win.show()
        cls.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        import ui.main_window as MW
        MW.confirm = cls._orig_confirm
        cls.win.close()

    def test_composer_alignment(self):
        edit = self.win.txt_input
        btn = self.win.btn_send
        self.assertEqual(edit.height(), btn.height(),
                         f"输入框 {edit.height()}px 与发送按钮 {btn.height()}px 高度不一致")
        self.assertEqual(edit.geometry().y(), btn.geometry().y(), "输入框与发送按钮未水平对齐")

    def test_topbar_icon_buttons_uniform(self):
        icons = [b for b in self.win.topbar.findChildren(type(self.win.btn_pin))
                 if b.property("iconButton")]
        self.assertTrue(icons, "顶栏未找到图标按钮")
        sizes = {(b.width(), b.height()) for b in icons}
        self.assertEqual(len(sizes), 1, f"顶栏图标按钮尺寸不统一：{sizes}")

    def test_invite_badge_matches_icon_height(self):
        badge = self.win.btn_invite_badge
        icons = [b for b in self.win.topbar.findChildren(type(self.win.btn_pin))
                 if b.property("iconButton") and b.isVisible()]
        if not icons:
            self.skipTest("顶栏图标按钮不可见")
        self.assertEqual(badge.height(), icons[0].height(),
                         f"邀请徽章 {badge.height()}px 与图标按钮 {icons[0].height()}px 不同高")

    def test_sidebar_icons_are_rendered_not_raw_ids(self):
        for chip in self.win.quick_chips:
            text = chip.icon_lbl.text()
            self.assertNotIn("glyph:", text, "侧栏把内部图标标识符当文字显示了")
            self.assertNotIn("flag:", text, "侧栏把内部图标标识符当文字显示了")
            has_pixmap = chip.icon_lbl.pixmap() is not None and not chip.icon_lbl.pixmap().isNull()
            has_short_text = len(text.strip()) <= 2
            self.assertTrue(has_pixmap or has_short_text,
                            f"侧栏项「{chip._name}」图标未渲染（text={text!r}）")

    def test_chip_refresh_keeps_icons(self):
        self.win._refresh_chip_icons()
        for chip in self.win.quick_chips:
            self.assertNotIn("glyph:", chip.icon_lbl.text())

    def test_untranslated_card_not_repeated(self):
        """离线兜底（译文==原文）时卡片不应把同一句话排三遍"""
        from ui.wall_widgets import WallBubbleCard
        card = WallBubbleCard(
            {"id": 1, "source_text": "同一句话", "translated_text": "同一句话",
             "back_translation": "同一句话", "created_at": 0,
             "engine_name": "Local-Offline-Identity"},
            persona_label="日常口语", T=self.win.T,
        )
        texts = [w.text() for w in card._text_widgets]
        self.assertEqual(len(texts), 1, f"未翻译卡片仍在重复渲染：{texts}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
