# -*- coding: utf-8 -*-
"""
naiyuanwai_daily.py — 每天抓取微信公众号"趋势交易的奶爸"(作者笔名:奶员外)最新文章，
提取"市场总体评分"段落并通过微信推送/短信发送。

用法:
  python naiyuanwai_daily.py              # 按 config 窗口循环轮询(用于计划任务)
  python naiyuanwai_daily.py --once       # 只跑一轮
  python naiyuanwai_daily.py --dry-run    # 只跑一轮,不发送,打印结果
  python naiyuanwai_daily.py --test-extract <url>   # 对指定文章链接做提取测试
  python naiyuanwai_daily.py --setup-biz  # 通过搜狗解析公众号 biz id 写入 config

仅使用 Python 标准库。所有网络请求带超时与重试,任何失败都会记录原因而非伪造结果。
"""
import base64
import datetime
import hashlib
import hmac
import html as htmlmod
import json
import os
import random
import re
import sys
import time
import urllib.parse
import urllib.request
import uuid

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE, "config.json")
STATE_PATH = os.path.join(BASE, "state.json")
LOG_PATH = os.path.join(BASE, "naiyuanwai.log")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1")

ACCOUNT_NAMES = ["趋势交易的奶爸", "奶员外"]  # 公众号名 / 笔名
SCORE_RE = re.compile(
    r"市场总体评分[：:]\s*\d+(?:\.\d+)?\s*分[\s\S]{0,800}?短中线建议选择休息")


def log(msg):
    line = "[%s] %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"last_sn": "", "last_date": "", "history": []}


def save_state(st):
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url, referer=None, cookie=None, timeout=25, retries=2, data=None,
          method=None, headers=None, follow_redirect=True):
    """返回 (status, body_str, final_url) 或 (None, err_str, None)。"""
    last_err = ""
    for attempt in range(retries + 1):
        try:
            hdrs = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"}
            if referer:
                hdrs["Referer"] = referer
            if cookie:
                hdrs["Cookie"] = cookie
            if headers:
                hdrs.update(headers)
            req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
            if follow_redirect:
                resp = urllib.request.urlopen(req, timeout=timeout)
            else:
                opener = urllib.request.build_opener(NoRedirect)
                resp = opener.open(req, timeout=timeout)
            body = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            return resp.status, body.decode(charset, errors="replace"), resp.geturl()
        except urllib.error.HTTPError as e:
            try:
                body = e.read().decode("utf-8", errors="replace")
            except Exception:
                body = ""
            if 300 <= e.code < 400:
                return e.code, body, e.headers.get("Location", "")
            last_err = "HTTP %s" % e.code
            if e.code in (403, 404, 429):
                return None, last_err, None
        except Exception as e:
            last_err = str(e)[:120]
        time.sleep(1.5 * (attempt + 1))
    return None, last_err, None


def strip_tags(s):
    s = re.sub(r"<[^>]+>", "", s)
    s = htmlmod.unescape(s)
    s = s.replace("\u00a0", " ").replace("\xa0", " ")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def extract_score(html_text):
    """提取市场总体评分整段。找不到返回 None。"""
    # 先把 HTML 剥成纯文本,避免"市场总体评分：</strong>8.5分"这类标签夹断
    plain = strip_tags(html_text)
    m = re.search(r"市场总体评分[：:]\s*\d+(?:\.\d+)?\s*分[\s\S]{0,600}?短中线建议选择休息", plain)
    if not m:
        # 兜底:取评分开头到"阶段最强指数"说明前的一段
        m2 = re.search(r"市场总体评分[：:]\s*\d+(?:\.\d+)?\s*分[\s\S]{0,200}?[。.]", plain)
        if not m2:
            return None
        seg = m2.group(0)
    else:
        seg = m.group(0)
    seg = re.sub(r"\s+", " ", seg).strip()
    return seg


def extract_title(html_text, url=""):
    m = re.search(r"<title>([^<]+)</title>", html_text, re.I)
    if m:
        t = strip_tags(m.group(1))
        t = re.split(r"[|_\-]", t)[0].strip()
        t = re.sub(r"手机(?:网易|新浪)网?$", "", t).strip()
        if t:
            return t[:60]
    m2 = re.search(r'property="og:title" content="([^"]+)"', html_text)
    if m2:
        return strip_tags(m2.group(1))[:60]
    return url.split("/")[-1][:60]


def extract_date(html_text):
    patterns = [
        r"data-publishtime=\"([0-9-]+) ?[0-9:]+\"",
        r"(\d{4}-\d{1,2}-\d{1,2}) ?\d{2}:\d{2}",
        r"(\d{4}年\d{1,2}月\d{1,2}日)",
        r"来源[：:]\s*奶员外\s*[\s\u3000]*今天[（(](\d{1,2})月(\d{1,2})日[)）]",
    ]
    for p in patterns:
        m = re.search(p, html_text)
        if m:
            if len(m.groups()) >= 2 and m.group(2):
                year = datetime.datetime.now().year
                return "%04d-%02d-%02d" % (year, int(m.group(1)), int(m.group(2)))
            s = m.group(1).replace("年", "-").replace("月", "-").replace("日", "")
            parts = [int(x) for x in s.split("-")]
            if len(parts) == 2:
                year = datetime.datetime.now().year
                return "%04d-%02d-%02d" % (year, parts[0], parts[1])
            return "%04d-%02d-%02d" % tuple(parts)
    return datetime.date.today().isoformat()


# ---------------------------------------------------------------- 发现层 1:公众号主页
def profile_ext_articles(biz):
    """mp.weixin.qq.com 公众号主页(公开页),返回 [(title, article_url, sn)] 最新在前。"""
    url = ("https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz=%s&scene=124#wechat_redirect"
           % urllib.parse.quote(biz, safe=""))
    st, body, _ = fetch(url, referer="https://mp.weixin.qq.com/", timeout=30)
    if not st:
        return []
    items = []
    for m in re.finditer(r'href="(/s\?__biz=[^"#]+)', body):
        link = "https://mp.weixin.qq.com" + htmlmod.unescape(m.group(1))
        sn = ""
        mm = re.search(r"[?&]sn=([^&]+)", link)
        if mm:
            sn = mm.group(1)
        # 取链接附近文本作为标题
        tail = body[m.end():m.end() + 1500]
        tm = re.search(r">([^<>]{4,60})</(?:a|span|h4)>", tail)
        title = strip_tags(tm.group(1)) if tm else ""
        if not title:
            title = link.split("/")[-1][:50]
        items.append((title, link, sn))
    # 去重按 sn
    seen = set()
    out = []
    for it in items:
        if it[2] and it[2] in seen:
            continue
        seen.add(it[2])
        out.append(it)
    return out


# ---------------------------------------------------------------- 发现层 2:新浪转载
def sina_roll_find():
    """新浪财经滚动接口中查找 来源:奶员外 的最新转载。返回 (title, wapurl, ctime) 或 None。"""
    lids = [2516, 2517, 2509, 2518, 2515, 2510]
    best = None
    for lid in lids:
        for page in (1, 2, 3):
            url = ("https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=%d&k=&num=50&page=%d"
                   % (lid, page))
            st, body, _ = fetch(url, referer="https://finance.sina.com.cn/", timeout=20)
            if not st:
                break
            try:
                items = json.loads(body).get("result", {}).get("data", []) or []
            except Exception:
                break
            for it in items:
                intro = (it.get("intro") or "").strip()
                if intro.startswith("来源") and "奶员外" in intro[:24]:
                    cand = (it.get("title") or "", it.get("wapurl") or it.get("url") or "",
                            int(it.get("ctime") or 0))
                    if best is None or cand[2] > best[2]:
                        best = cand
        if best:
            break
    return best


# ---------------------------------------------------------------- 发现层 3:网易转载
NETEASE_MEDIA = "T1722484035489"  # 新浪财经 网易号(早上转载奶员外文章)


def scan_163():
    """扫描网易号主页当天早上条目,找 来源:奶员外 的转载。返回 (title, url) 或 None。"""
    url = "https://www.163.com/dy/media/%s.html" % NETEASE_MEDIA
    st, body, _ = fetch(url, referer="https://www.163.com/", timeout=25)
    if not st:
        return None
    # 条目: <li class="js-item item"> ... <a class="title" href="https://www.163.com/dy/article/([A-Z0-9]+).html...">标题</a> ... <span class="time">时间</span>
    entries = re.findall(
        r'href="https?://(?:www|m)\.163\.com/dy/article/([A-Z0-9]+)\.html[^"]*"[^>]*class="title"[^>]*>([^<]+)</a>'
        r'[\s\S]{0,400}?<span class="time">([^<]+)</span>', body)
    if not entries:
        entries = re.findall(
            r'dy/article/([A-Z0-9]+)\.html[^"]*"[^>]*>([^<]{4,60})</a>[\s\S]{0,300}?<span class="time">([^<]+)</span>',
            body)
    checked = 0
    for aid, title, tstr in entries:
        # 只在早上窗口内找(转载一般 9:20 左右),最多查 40 条
        if " 0" in (" " + tstr) or " 1" in (" " + tstr):
            hh = int(re.search(r"(\d{2}):", tstr).group(1))
            if hh < 8:
                continue
        if checked >= 40:
            break
        checked += 1
        art = "https://m.163.com/dy/article/%s.html" % aid
        st2, body2, _ = fetch(art, referer=url, timeout=20)
        if not st2:
            continue
        if "奶员外" in body2 and "市场总体评分" in body2:
            return title, art
    return None


# ---------------------------------------------------------------- 发现层 0:微博镜像(每日更新,最即时)
WEIBO_MEDIA_UID = "3208538825"  # 奶员外新浪微博账号,镜像页每日同步其动态


def resolve_tcn(short):
    """t.cn 短链 → 真实 URL(不跟随反爬的重定向,只取第一跳 Location)。"""
    st, _, loc = fetch(short, referer="https://www.sina.cn/media/%s" % WEIBO_MEDIA_UID,
                       timeout=20, follow_redirect=False)
    if st and 300 <= st < 400 and loc:
        return loc
    return None


def weibo_find():
    """新浪微博镜像页:抓他最近动态。
    若正文含评分段直接返回;若含 t.cn 短链则解析到公众号文章后再抓全文。
    返回 dict(title,url,sn,date,score,source) 或 None。"""
    url = "https://www.sina.cn/media/%s" % WEIBO_MEDIA_UID
    st, body, _ = fetch(url, referer="https://www.sina.cn/", timeout=25)
    if not st or not body:
        return None
    links = re.findall(r'class="post-link" href="(/news/detail/\d+\.html)"', body)
    times = re.findall(r'<div class="time">(\d{4}-\d{2}-\d{2} \d{2}:\d{2})<span class="src">',
                       body)
    texts = re.findall(r'<div class="post-text">([\s\S]*?)</div>', body)
    n = min(len(links), len(times), len(texts))
    if not n:
        return None
    for i in range(n):
        txt = strip_tags(texts[i])
        if not txt:
            continue
        date = times[i].split(" ")[0]
        # 情况A:正文直接含评分段
        score = extract_score(txt)
        if score:
            sn = re.sub(r"\D", "", links[i])
            return {"title": txt[:40], "url": "https://www.sina.cn" + links[i],
                    "sn": "wb" + sn[-12:], "date": date, "score": score,
                    "source": "新浪微博镜像"}
        # 情况B:含 t.cn 短链 → 解析到公众号文章
        shorts = re.findall(r'https?://t\.cn/[A-Za-z0-9]+', txt)
        for sh in shorts:
            real = resolve_tcn(sh)
            if not real or "mp.weixin.qq.com" not in real:
                continue
            st2, body2, _ = fetch(real, referer=url, timeout=30)
            if st2 and body2:
                s2 = extract_score(body2)
                if s2:
                    sn2 = re.search(r"[?&]sn=([^&]+)", real)
                    return {"title": extract_title(body2, real), "url": real,
                            "sn": sn2.group(1) if sn2 else ("tcn" + sh[-8:]),
                            "date": date, "score": s2, "source": "新浪微博镜像→公众号"}
    return None


# ---------------------------------------------------------------- 发现层 4:搜狗微信
def sogou_search():
    """搜狗微信文章搜索。返回按时间倒序的候选 [(date, account, title, href)]。"""
    out = []
    for q in ["奶员外 市场总体评分", "趋势交易的奶爸 市场总体评分", "奶员外 阶段最强指数"]:
        url = ("https://weixin.sogou.com/weixin?type=2&query=%s&ie=utf8&s_from=input&_sug_=n&_sug_type_="
               % urllib.parse.quote(q))
        st, body, _ = fetch(url, referer="https://weixin.sogou.com/", timeout=25)
        if not st:
            continue
        for b in body.split('<li id="sogou_vr_')[1:]:
            ts = re.search(r"timeConvert\('(\d+)'\)", b)
            date = (datetime.datetime.utcfromtimestamp(int(ts.group(1))).strftime("%Y-%m-%d")
                    if ts else "")
            acc = re.search(r'class="all-time-y2"[^>]*>([^<]*)<', b)
            t = re.search(r'uigs="article_title_\d+"[^>]*>([\s\S]*?)</a>', b)
            h = re.search(r'href="(/link\?url=[^"]+)', b)
            name = acc.group(1).strip() if acc else ""
            if name not in ACCOUNT_NAMES:
                continue
            out.append((date, name, strip_tags(t.group(1)) if t else "",
                        h.group(1).replace("&amp;", "&") if h else ""))
    out.sort(key=lambda x: x[0], reverse=True)
    return out


def resolve_sogou_link(href):
    """搜狗 /link 跳转 → mp.weixin.qq.com 真实链接。失败返回 None。"""
    link = "https://weixin.sogou.com" + href
    cookie = ""
    st, body, loc = fetch(link, referer="https://weixin.sogou.com/", timeout=25,
                          follow_redirect=False)
    if st is None:
        return None
    if 300 <= st < 400 and loc:
        if "mp.weixin.qq.com" in loc:
            return loc
        # 跨域重定向(如 antispider)则不再跟
        return None
    m = re.search(r"approve\?uuid=' \+ '([^']+)' \+ '&token=' \+ '([^']+)'", body or "")
    if m:
        approve = ("https://weixin.sogou.com/approve?uuid=%s&token=%s"
                   % (m.group(1), m.group(2)))
        fetch(approve, referer=link, timeout=20)
        st2, _, loc2 = fetch(link, referer="https://weixin.sogou.com/", timeout=25,
                             follow_redirect=False)
        if 300 <= st2 < 400 and loc2 and "mp.weixin.qq.com" in loc2:
            return loc2
    return None


# ---------------------------------------------------------------- 发送通道
def post_json(url, payload, timeout=20):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    st, body, _ = fetch(url, data=data, headers=headers, timeout=timeout)
    return st, (body or "")[:300]


def send_serverchan(key, title, content):
    st, body = post_json("https://sctapi.ftqq.com/%s.send" % key,
                         {"title": title, "desp": content})
    return st, body


def send_pushplus(token, title, content):
    st, body = post_json("https://www.pushplus.plus/send",
                         {"token": token, "title": title, "content": content,
                          "template": "txt"})
    return st, body


def send_wecom(webhook, content):
    st, body = post_json(webhook, {"msgtype": "text", "text": {"content": content}})
    return st, body


def _aliyun_sign(secret, string_to_sign):
    h = hmac.new((secret + "&").encode("utf-8"), string_to_sign.encode("utf-8"),
                 hashlib.sha1)
    return base64.b64encode(h.digest()).decode("utf-8")


def send_aliyun_sms(ak, sk, sign_name, tpl_code, phone, text):
    params = {
        "AccessKeyId": ak, "Action": "SendSms", "Format": "JSON",
        "PhoneNumbers": phone, "RegionId": "cn-hangzhou",
        "SignatureMethod": "HMAC-SHA1", "SignatureNonce": str(uuid.uuid4()),
        "SignatureVersion": "1.0", "SignName": sign_name,
        "TemplateCode": tpl_code,
        "TemplateParam": json.dumps({"content": text}, ensure_ascii=False),
        "Timestamp": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "Version": "2017-05-25",
    }
    q = urllib.parse.urlencode(sorted(params.items()))
    string_to_sign = "GET&%2F&" + urllib.parse.quote(q, safe="")
    sig = _aliyun_sign(sk, string_to_sign)
    url = "https://dysmsapi.aliyuncs.com/?" + q + "&Signature=" + urllib.parse.quote(sig, safe="")
    st, body, _ = fetch(url, timeout=20)
    return st, (body or "")[:300]


def _tc3_sign(secret_id, secret_key, service, host, action, payload_json, timestamp):
    date = datetime.datetime.utcfromtimestamp(timestamp).strftime("%Y-%m-%d")
    hashed_payload = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
    canonical_headers = "content-type:application/json; charset=utf-8\nhost:%s\n" % host
    signed_headers = "content-type;host"
    canonical_request = "POST\n/\n\n%s\n%s\n%s" % (canonical_headers, signed_headers,
                                                     hashed_payload)
    scope = "%s/%s/tc3_request" % (date, service)
    string_to_sign = "TC3-HMAC-SHA256\n%d\n%s\n%s" % (timestamp, scope,
                                                       hashlib.sha256(
                                                           canonical_request.encode("utf-8")).hexdigest())
    def hm(k, msg):
        return hmac.new(k, msg.encode("utf-8"), hashlib.sha256).digest()
    secret_date = hm(("TC3" + secret_key).encode("utf-8"), date)
    secret_service = hm(secret_date, service)
    secret_signing = hm(secret_service, "tc3_request")
    signature = hmac.new(secret_signing, string_to_sign.encode("utf-8"),
                         hashlib.sha256).hexdigest()
    authorization = ("TC3-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s"
                     % (secret_id, scope, signed_headers, signature))
    return authorization, date, timestamp


def send_tencent_sms(secret_id, secret_key, sdk_app_id, sign_name, tpl_id, phone, text):
    host = "sms.tencentcloudapi.com"
    payload = {
        "PhoneNumberSet": [phone], "SmsSdkAppId": sdk_app_id,
        "SignName": sign_name, "TemplateId": tpl_id,
        "TemplateParamSet": [text[:120]],
    }
    payload_json = json.dumps(payload, ensure_ascii=False)
    ts = int(time.time())
    auth, date, ts = _tc3_sign(secret_id, secret_key, "sms", host, "SendSms",
                               payload_json, ts)
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Host": host, "X-TC-Action": "SendSms", "X-TC-Version": "2021-01-11",
        "X-TC-Timestamp": str(ts), "X-TC-Region": "ap-guangzhou",
        "Authorization": auth,
    }
    st, body, _ = fetch("https://" + host + "/", data=payload_json.encode("utf-8"),
                        headers=headers, timeout=20)
    return st, (body or "")[:300]


# ---------------------------------------------------------------- 主流程
def find_article(cfg):
    """按层查找最新文章。返回 dict(title,url,sn,date,score,source) 或 None。"""
    # 层0:新浪微博镜像页(每日即时更新)
    art = weibo_find()
    if art:
        return art
    # 层1:公众号主页(当天最新)
    biz = (cfg.get("biz") or "").strip()
    if biz:
        arts = profile_ext_articles(biz)
        if arts:
            title, link, sn = arts[0]
            st, body, _ = fetch(link, referer="https://mp.weixin.qq.com/", timeout=30)
            if st and body:
                score = extract_score(body)
                if score:
                    return {"title": title or extract_title(body, link),
                            "url": link, "sn": sn, "date": extract_date(body),
                            "score": score, "source": "公众号主页(mp.weixin.qq.com)"}
    # 层2:新浪滚动转载
    r = sina_roll_find()
    if r:
        title, wurl, ctime = r
        st, body, _ = fetch(wurl, referer="https://finance.sina.com.cn/", timeout=25)
        if st and body and "奶员外" in body:
            score = extract_score(body)
            if score:
                return {"title": title or extract_title(body, wurl), "url": wurl,
                        "sn": re.sub(r"\D", "", wurl)[-16:], "date": extract_date(body),
                        "score": score, "source": "新浪财经转载"}
    # 层3:网易转载
    r = scan_163()
    if r:
        title, url = r
        st, body, _ = fetch(url, referer="https://www.163.com/", timeout=25)
        if st and body:
            score = extract_score(body)
            if score:
                return {"title": title or extract_title(body, url), "url": url,
                        "sn": url.split("/")[-1].split(".")[0],
                        "date": extract_date(body), "score": score,
                        "source": "网易转载"}
    # 层4:搜狗微信(可能有数日延迟,作为兜底)
    for date, acc, title, href in sogou_search():
        real = resolve_sogou_link(href)
        if not real:
            continue
        st, body, _ = fetch(real, referer="https://weixin.sogou.com/", timeout=30)
        if st and body:
            score = extract_score(body)
            if score:
                sn = re.search(r"[?&]sn=([^&]+)", real)
                return {"title": title or extract_title(body, real), "url": real,
                        "sn": sn.group(1) if sn else date,
                        "date": date or extract_date(body), "score": score,
                        "source": "搜狗微信索引"}
    return None


def send_article(cfg, art):
    title = art["title"] or ""
    date = art.get("date") or datetime.date.today().isoformat()
    md = re.search(r"(\d+)-(\d+)-(\d+)", date)
    date_short = "%s月%s日" % (md.group(2), md.group(3)) if md else date
    head = "奶员外·市场评分 %s" % date_short
    full = ("%s《%s》\n%s\n——\n全文: %s\n(自动抓取,仅供研究参考,不构成投资建议)"
            % (head, title, art["score"], art["url"]))
    sms_text = "奶员外%s《%s》: %s" % (date_short, title[:14], art["score"][:150])
    ch = cfg.get("channels", {})
    sent_ok = []
    if ch.get("serverchan", {}).get("enabled"):
        key = ch["serverchan"].get("key", "")
        st, body = send_serverchan(key, head, full)
        sent_ok.append(("Server酱微信推送", st is not None))
        log("Server酱 -> %s %s" % (st, body))
    if ch.get("pushplus", {}).get("enabled"):
        token = ch["pushplus"].get("token", "")
        st, body = send_pushplus(token, head, full)
        sent_ok.append(("PushPlus微信推送", st is not None))
        log("PushPlus -> %s %s" % (st, body))
    if ch.get("wecom", {}).get("enabled"):
        hook = ch["wecom"].get("webhook", "")
        st, body = send_wecom(hook, full)
        sent_ok.append(("企业微信机器人", st is not None))
        log("企业微信 -> %s %s" % (st, body))
    if ch.get("aliyun_sms", {}).get("enabled"):
        c = ch["aliyun_sms"]
        st, body = send_aliyun_sms(c.get("access_key_id", ""),
                                   c.get("access_key_secret", ""),
                                   c.get("sign_name", ""), c.get("template_code", ""),
                                   c.get("phone", ""), sms_text)
        sent_ok.append(("阿里云短信", st is not None))
        log("阿里云短信 -> %s %s" % (st, body))
    if ch.get("tencent_sms", {}).get("enabled"):
        c = ch["tencent_sms"]
        st, body = send_tencent_sms(c.get("secret_id", ""), c.get("secret_key", ""),
                                    c.get("sdk_app_id", ""), c.get("sign_name", ""),
                                    c.get("template_id", ""), c.get("phone", ""), sms_text)
        sent_ok.append(("腾讯云短信", st is not None))
        log("腾讯云短信 -> %s %s" % (st, body))
    return sent_ok


def run_once(cfg, dry_run=False):
    st = load_state()
    art = find_article(cfg)
    if not art:
        log("本轮未发现奶员外新文章")
        return False
    if art["sn"] and art["sn"] == st.get("last_sn"):
        log("已是最新一篇(%s),不重复发送" % art["sn"][:20])
        return False
    log("发现文章: [%s] %s (%s)" % (art["date"], art["title"], art["source"]))
    log("评分段: %s" % art["score"][:100])
    if dry_run:
        print("\n--- DRY RUN, 不发送 ---")
        print(art["score"])
        return False
    sent = send_article(cfg, art)
    if not sent:
        log("警告: 未配置任何发送通道,只记录不发送")
    st["last_sn"] = art["sn"] or ""
    st["last_date"] = art["date"]
    st.setdefault("history", []).append(
        {"date": art["date"], "title": art["title"], "sn": art["sn"], "url": art["url"]})
    st["history"] = st["history"][-50:]
    save_state(st)
    return True


def setup_biz(cfg):
    log("setup-biz: 通过搜狗解析公众号 biz id ...")
    for date, acc, title, href in sogou_search():
        real = resolve_sogou_link(href)
        if real:
            m = re.search(r"[?&]__biz=([^&]+)", real)
            if m:
                cfg["biz"] = m.group(1)
                save_config(cfg)
                log("已写入 biz=%s (来自《%s》%s)" % (m.group(1), title, real[:80]))
                return True
    log("setup-biz 失败: 未能解析 biz(可能遇到搜狗反爬)")
    return False


def test_extract(url):
    st, body, _ = fetch(url, timeout=30)
    if not st:
        print("fetch failed")
        return
    print("title:", extract_title(body, url))
    print("date:", extract_date(body))
    score = extract_score(body)
    print("score:", score)


def main():
    args = sys.argv[1:]
    cfg = load_config()
    if "--test-extract" in args:
        i = args.index("--test-extract")
        if i + 1 < len(args):
            test_extract(args[i + 1])
        return
    if "--setup-biz" in args:
        setup_biz(cfg)
        return
    dry = "--dry-run" in args
    once = "--once" in args
    if once or dry:
        run_once(cfg, dry_run=dry)
        return
    sched = cfg.get("schedule", {})
    start = sched.get("start", "09:00")
    end = sched.get("end", "23:00")
    interval = int(sched.get("interval_min", 30)) * 60
    log("进入轮询模式 %s-%s, 每 %d 分钟一轮(窗口结束自动退出)" % (start, end, interval // 60))
    while True:
        now = datetime.datetime.now()
        hm = now.strftime("%H:%M")
        # 窗口结束自动退出,便于计划任务每日启动、结束即消失,不遗留常驻进程
        if end < start:  # 跨天窗口
            if not (hm >= start or hm < end):
                log("已过窗口,退出")
                return
        else:
            if hm < start or hm > end:
                log("已过窗口,退出")
                return
        run_once(cfg)
        time.sleep(interval)


if __name__ == "__main__":
    main()
