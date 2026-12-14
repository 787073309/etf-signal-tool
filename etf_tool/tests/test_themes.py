# -*- coding: utf-8 -*-
"""界面主题系统离线单测。

三套主题：classic（经典浅色，默认）/ aurora（极光深色）/ matrix（终端矩阵）。
要求：token 完整、语义正确（涨红跌绿）、切换不崩溃、未知 key 安全回退。
"""
from __future__ import annotations

import tkinter as tk
import unittest

from etf_tool import themes


class ThemeTokenTest(unittest.TestCase):
    def test_three_themes_registered(self):
        self.assertEqual(len(themes.THEMES), 5)
        self.assertEqual(themes.THEME_ORDER,
                         ("classic", "sandstone", "aurora", "midnight", "matrix"))

    def test_all_fields_present(self):
        """每个主题的所有颜色 token 都必须非空，否则界面会缺色。"""
        required = [
            "bg", "surface", "surface_alt", "border", "text", "text_muted",
            "accent", "accent_hover", "heading_bg", "heading_fg",
            "up", "down", "flat", "buy", "sell", "insufficient",
            "bg_buy", "bg_sell", "bg_gray",
            "disclaimer_fg", "disclaimer_bg", "log_bg", "log_fg",
            "detail_bg", "select_bg", "select_fg",
        ]
        for key, th in themes.THEMES.items():
            for f in required:
                val = getattr(th, f)
                self.assertTrue(val, "%s.%s 为空" % (key, f))
                self.assertTrue(str(val).startswith("#"), "%s.%s 不是颜色值" % (key, f))

    def test_ashare_semantics_same(self):
        """三套主题都必须：涨=红、跌=绿（A 股习惯），不能因换肤改变语义。"""
        for key, th in themes.THEMES.items():
            r_up, g_up, _ = self._rgb(th.up)
            r_dn, g_dn, _ = self._rgb(th.down)
            self.assertGreater(r_up, g_up, "%s: 涨色应偏红" % key)
            self.assertGreater(g_dn, r_dn, "%s: 跌色应偏绿" % key)

    def test_light_and_dark_partition(self):
        """浅色 2 套（classic/sandstone），深色 3 套（aurora/midnight/matrix）。"""
        light = [k for k, t in themes.THEMES.items() if not t.is_dark]
        dark = [k for k, t in themes.THEMES.items() if t.is_dark]
        self.assertEqual(sorted(light), ["classic", "sandstone"])
        self.assertEqual(sorted(dark), ["aurora", "matrix", "midnight"])

    def test_dark_themes_have_dark_row_bg(self):
        """深色主题的行底色必须足够暗，否则整片色块盖过文字。"""
        for key in ("aurora", "matrix", "midnight"):
            th = themes.THEMES[key]
            for f in ("bg_buy", "bg_sell", "bg_gray"):
                r, g, b = self._rgb(getattr(th, f))
                self.assertLess(max(r, g, b), 60,
                                "%s.%s 太亮（max=%d），深色主题下会盖过文字" % (key, f, max(r, g, b)))

    def test_get_theme_unknown_falls_back(self):
        """未知 key 回退默认，不抛异常（换肤不应导致崩溃）。"""
        self.assertEqual(themes.get_theme("nope").key, "classic")
        self.assertEqual(themes.get_theme("").key, "classic")

    def test_labels_unique(self):
        labels = [themes.THEMES[k].label for k in themes.THEME_ORDER]
        self.assertEqual(len(labels), len(set(labels)))

    @staticmethod
    def _rgb(color: str):
        c = color.lstrip("#")
        return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


class ThemeSwitchTest(unittest.TestCase):
    """真实 Tk 下切换主题，验证不崩溃且样式生效。"""

    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.root.destroy()
        except tk.TclError:
            pass

    def test_setup_style_each_theme(self):
        from etf_tool.gui import setup_style
        for key in themes.THEME_ORDER:
            th = themes.THEMES[key]
            style = setup_style(self.root, th)
            self.assertEqual(self.root.cget("background"), th.bg)
            self.assertEqual(style.lookup("Horizontal.TProgressbar", "background"),
                             th.accent)

    def test_set_active_theme_syncs_constants(self):
        from etf_tool import gui
        for key in themes.THEME_ORDER:
            th = gui.set_active_theme(key)
            self.assertEqual(th.key, key)
            self.assertEqual(gui.COLOR_UP, th.up)
            self.assertEqual(gui.COLOR_DOWN, th.down)
            self.assertEqual(gui.BG_BUY, th.bg_buy)
        gui.set_active_theme("classic")   # 复位


if __name__ == "__main__":
    unittest.main()
