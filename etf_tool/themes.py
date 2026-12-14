# -*- coding: utf-8 -*-
"""界面主题系统：三套可选风格。

设计原则
--------
1. **三套主题共用一套语义 token**（bg / surface / text / accent / up / down …），
   换肤只换 token，不改任何业务代码。
2. **A 股配色语义不变**：涨=红、跌=绿。三套主题都遵守，避免误读。
3. **不引入第三方依赖**：纯 ttk.Style + tk 颜色，符合 CLAUDE.md 第 2 节。
4. **主题可运行时切换**：apply_theme() 修改 ttk.Style 并重建着色 tag，
   不销毁窗口、不重跑数据。

三套主题
--------
classic  经典浅色 —— 当前界面，保持原样（默认）
aurora   极光深色 —— 深空蓝紫渐变感，量子科技风
matrix   终端矩阵 —— 纯黑 + 荧光绿，终端/仪表盘风格
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class Theme:
    """一套完整主题。所有颜色必须是 tk 可识别的字符串。"""

    key: str
    label: str                 # 菜单显示名
    desc: str                  # 一句话描述

    # ---- 基础面 ----
    bg: str                    # 窗口底色
    surface: str               # 卡片/表格底色
    surface_alt: str           # 斑马纹 / 交替行
    border: str                # 分隔线
    text: str                  # 主文字
    text_muted: str            # 次要文字

    # ---- 强调色 ----
    accent: str                # 主强调色（按钮/选中）
    accent_hover: str
    heading_bg: str            # 表头底色
    heading_fg: str            # 表头文字

    # ---- 语义色（A 股：涨红跌绿）----
    up: str                    # 涨
    down: str                  # 跌
    flat: str
    buy: str                   # 买点
    sell: str                  # 卖点
    insufficient: str          # 数据不足

    # ---- 行底色 ----
    bg_buy: str
    bg_sell: str
    bg_gray: str

    # ---- 其它 ----
    disclaimer_fg: str
    disclaimer_bg: str
    log_bg: str
    log_fg: str
    detail_bg: str
    select_bg: str
    select_fg: str

    #: 是否为深色主题（决定行底色亮度上限、以及是否需提亮涨跌色）
    dark: bool = False

    @property
    def is_dark(self) -> bool:
        return self.dark


# ============================================================ 1. 经典浅色（当前）
CLASSIC = Theme(
    key="classic", label="经典浅色", desc="当前界面，浅灰白 + 红涨绿跌，长期看不累",
    dark=False,
    bg="#f0f0f0", surface="#ffffff", surface_alt="#fafafa",
    border="#c8c8c8", text="#222222", text_muted="#555555",
    accent="#2f6fab", accent_hover="#3d85c8",
    heading_bg="#e8e8e8", heading_fg="#222222",
    up="#c62828", down="#1b7f3b", flat="#424242",
    buy="#1b5e20", sell="#b71c1c", insufficient="#8d8d8d",
    bg_buy="#e8f5e9", bg_sell="#ffebee", bg_gray="#f2f2f2",
    disclaimer_fg="#8a5a00", disclaimer_bg="#fff8e1",
    log_bg="#ffffff", log_fg="#333333", detail_bg="#fffdf5",
    select_bg="#cfe3f6", select_fg="#10243a",
)

# ============================================================ 2. 极光深色
AURORA = Theme(
    key="aurora", label="极光深色", desc="深空蓝紫底 + 青色高光，量子科技感",
    dark=True,
    bg="#0d1117",              # 深空底
    surface="#161b22",         # 卡片
    surface_alt="#1c2430",     # 交替行
    border="#2d3748",
    text="#e6edf3",            # 高对比冷白
    text_muted="#8b98a5",
    accent="#58a6ff",          # 极光青蓝
    accent_hover="#79b8ff",
    heading_bg="#1f2937",      # 表头略亮
    heading_fg="#a5d6ff",
    # 深色底上「涨红跌绿」需要提亮，否则看不清
    up="#ff6b6b",              # 亮珊瑚红
    down="#3fb950",            # 亮翡翠绿
    flat="#9aa4b0",
    buy="#3fb950",
    sell="#ff6b6b",
    insufficient="#6e7681",
    # 深色主题下行底色必须极暗，否则整片绿/红会盖过文字、失去科技感
    bg_buy="#0f1d16",          # 极暗青绿
    bg_sell="#1d1417",         # 极暗酒红
    bg_gray="#151a21",
    disclaimer_fg="#f0b72f",
    disclaimer_bg="#2a2113",
    log_bg="#0b0f14", log_fg="#9fb3c8",
    detail_bg="#0f141b",
    select_bg="#1f6feb", select_fg="#ffffff",
)

# ============================================================ 3. 终端矩阵
MATRIX = Theme(
    key="matrix", label="终端矩阵", desc="纯黑底 + 荧光绿，Bloomberg 终端 / 仪表盘风格",
    dark=True,
    bg="#000000",
    surface="#0a0f0a",
    surface_alt="#0f150f",
    border="#1f3a1f",
    text="#c8f5c8",            # 淡荧光
    text_muted="#5f8f5f",
    accent="#00ff41",          # 经典矩阵绿
    accent_hover="#4dff7a",
    heading_bg="#0d1f0d",
    heading_fg="#00ff41",
    up="#ff3b3b",              # 终端里红依然醒目
    down="#00ff41",            # 绿=跌（A股语义）
    flat="#6f9f6f",
    buy="#00ff41",
    sell="#ff3b3b",
    insufficient="#3f5f3f",
    bg_buy="#03120a",
    bg_sell="#140606",
    bg_gray="#0a0f0a",
    disclaimer_fg="#ffb000",
    disclaimer_bg="#1a1200",
    log_bg="#000000", log_fg="#00cc33",
    detail_bg="#020602",
    select_bg="#00aa2b", select_fg="#000000",
)



# ============================================================ 4. 暖砂纸质（浅色）
# 设计语言：编辑排版 / 高级纸质。灵感来自 Monocle、Kinfolk 等杂志与
# TeX 排版的克制配色 —— 米白纸底、墨黑字、陶土红点缀。
# 刻意避开「蓝=科技」的惯性，用暖灰与赭石营造「研究手稿」的沉静感。
SANDSTONE = Theme(
    key="sandstone", label="暖砂纸质",
    desc="米白纸底 + 墨黑字 + 陶土红，杂志排版质感，长时间看不刺眼",
    dark=False,
    bg="#f5f1e8",              # 米白纸（略带暖黄）
    surface="#fdfbf6",         # 卡片：更接近纯白，形成微妙层次
    surface_alt="#f7f3ea",     # 斑马纹
    border="#ddd5c7",          # 暖灰分隔线
    text="#1f1b16",            # 墨黑（不是纯黑，带暖调）
    text_muted="#7a7061",      # 暖灰次要文字
    accent="#a0522d",          # 赭石/陶土红 —— 主强调
    accent_hover="#bf6a42",
    heading_bg="#ece5d8",      # 表头：略深米色
    heading_fg="#5c4a32",      # 表头文字：深棕
    # 涨跌保持 A 股语义，但用低饱和的「印刷色」而非荧光
    up="#b03a2e",              # 砖红（印刷感）
    down="#3d6b47",            # 松绿
    flat="#5c564a",
    buy="#3d6b47",
    sell="#b03a2e",
    insufficient="#a8a094",
    bg_buy="#eaf0e8",          # 极浅苔绿
    bg_sell="#f7e9e6",         # 极浅砖红
    bg_gray="#efece5",
    disclaimer_fg="#8a6d3b",
    disclaimer_bg="#f5edd9",
    log_bg="#fdfbf6", log_fg="#4a4238",
    detail_bg="#fdfbf6",
    select_bg="#d9c9b0", select_fg="#2b241c",
)

# ============================================================ 5. 午夜靛青（深色）
# 设计语言：高级暗色 / 克制奢华。灵感来自 Arc Browser、Linear、Vercel
# 的深色主题 —— 不是纯黑，而是带蓝紫的「午夜靛」，配琥珀金点缀。
# 与 aurora（青蓝科技）的区别：靛紫更内敛，琥珀金提供温度对比。
MIDNIGHT = Theme(
    key="midnight", label="午夜靛青",
    desc="午夜靛紫 + 琥珀金，Linear/Vercel 式高级暗色",
    dark=True,
    bg="#14131c",              # 午夜靛（带紫调的深色）
    surface="#1c1b26",         # 卡片
    surface_alt="#22212e",     # 斑马纹
    border="#2e2c3d",          # 靛灰分隔线
    text="#e8e6f0",            # 冷白
    text_muted="#9591a8",      # 靛灰次要
    accent="#f0b429",          # 琥珀金 —— 主强调（温暖对比）
    accent_hover="#f7c948",
    heading_bg="#252333",      # 表头
    heading_fg="#d4b365",      # 表头文字：柔和金
    # 深底上提亮，但用「宝石色」而非荧光
    up="#f87171",              # 珊瑚红
    down="#4ade80",            # 薄荷绿
    flat="#8b87a0",
    buy="#4ade80",
    sell="#f87171",
    insufficient="#635f78",
    bg_buy="#12211a",          # 极暗薄荷
    bg_sell="#241417",         # 极暗珊瑚
    bg_gray="#1a1924",
    disclaimer_fg="#e0b760",
    disclaimer_bg="#241f12",
    log_bg="#100f17", log_fg="#9b97b0",
    detail_bg="#16151e",
    select_bg="#3d3552", select_fg="#f5f2ff",
)

THEMES: Dict[str, Theme] = {
    t.key: t for t in (CLASSIC, AURORA, MATRIX, SANDSTONE, MIDNIGHT)
}
THEME_ORDER: Tuple[str, ...] = ("classic", "sandstone", "aurora", "midnight", "matrix")
DEFAULT_THEME = "classic"


def get_theme(key: str) -> Theme:
    """按 key 取主题；未知 key 回退默认，不抛异常（避免换肤导致崩溃）。"""
    return THEMES.get(key, THEMES[DEFAULT_THEME])
