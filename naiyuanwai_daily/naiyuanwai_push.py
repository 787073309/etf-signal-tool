# -*- coding: utf-8 -*-
"""
naiyuanwai_push.py — 每日统一推送:
  1) 选项一: 抓奶员外公众号最新文章的"市场总体评分"原文段 (发现层:微博镜像>新浪转载>网易>搜狗)
  2) 选项二: 用9个宽基指数行情重建"类奶员外评分"(4-9分, 独立模型)
任一项成功即通过 Server酱 推送到微信; 同一内容按 sn/日期 去重不重复发。
仅标准库。仅供研究参考, 不构成投资建议。
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import naiyuanwai_daily as D
import naiyuanwai_score as S

STATE = os.path.join(BASE, "state_push.json")


def load_state():
    if os.path.exists(STATE):
        try:
            with open(STATE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"last_score_date": "", "last_article_date": ""}


def save_state(st):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)


def _send(cfg, head, full):
    key = cfg["channels"]["serverchan"]["key"]
    return D.send_serverchan(key, head, full)


def push_article(cfg, st):
    """选项一: 抓原文评分段。"""
    art = D.find_article(cfg)
    if not art:
        print("[选项一] 未发现奶员外新文章")
        return False
    if art.get("date") and art["date"] == st.get("last_article_date") and art.get("sn"):
        print("[选项一] 已在 %s 推送过, 跳过" % art["date"])
        return False
    md = (art.get("date") or "").replace("-", "")
    head = "奶员外原文·市场评分 %s" % art.get("date", "")
    full = "《%s》\n%s\n——\n全文: %s\n(奶员外公众号原文自动抓取,仅供研究参考,不构成投资建议)" % (
        art.get("title", ""), art.get("score", ""), art.get("url", ""))
    status, body = _send(cfg, head, full)
    print("[选项一] 推送 status=%s body=%s" % (status, body))
    if status == 200:
        st["last_article_date"] = art.get("date", "")
        save_state(st)
        return True
    return False


def push_score(cfg, st):
    """选项二: 重建评分。"""
    try:
        d = S.load_all()
        res = S.compute_score(d)
    except Exception as e:
        print("[选项二] 重建评分失败: %s" % e)
        return False
    if not res:
        print("[选项二] 无有效行情数据")
        return False
    dates0 = next(iter(d.values()))["dates"]
    date_label = dates0[-1]
    if date_label == st.get("last_score_date"):
        print("[选项二] 今日 %s 已推送过评分, 跳过" % date_label)
        return False
    zone = res["zone"]
    head = "奶员外式评分(重建) %s月%s日 %s" % (date_label[5:7], date_label[8:10], zone)
    full = ("市场总体评分：%.1f分，处于%s。\n评分区间4-9分。最低4分表明短期超跌,"
            "最高9分表明短期超涨;6分以下整体熊市,8分以上整体牛市。\n阶段最强指数：%s。"
            "表明市场风格方向。如果为“暂无”或者只有1个,短中线建议选择休息。\n\n"
            "[重建模型·9指数] 站上20日线 %d/9 | 站上60日线 %d/9 | 近20日涨幅前列: %s\n"
            "(独立重建,非奶员外原文;仅供研究参考,不构成投资建议)") % (
        res["score"], zone, "、".join(res["strongest"]) if res["strongest"] else "暂无",
        res["above20_cnt"], res["above60_cnt"],
        ", ".join("%s%+.1f%%" % (k, v) for k, v in list(res["ret20"].items())[:3]))
    status, body = _send(cfg, head, full)
    print("[选项二] 推送 status=%s body=%s" % (status, body))
    if status == 200:
        st["last_score_date"] = date_label
        save_state(st)
        return True
    return False


def main():
    cfg = D.load_config()
    st = load_state()
    print("[%s] 开始每日推送..." % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    r1 = push_article(cfg, st)
    r2 = push_score(cfg, st)
    print("完成: 选项一(原文)=%s, 选项二(重建)=%s" % ("命中" if r1 else "无/跳过",
                                                     "命中" if r2 else "无/跳过"))


if __name__ == "__main__":
    main()
