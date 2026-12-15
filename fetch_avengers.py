#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取《复仇者联盟5》猫眼预售（总预售 + 分日明细），写入 avengers-latest.json / avengers-history.json

分日数据来自猫眼票房明细页内部调用的 getBoxShow 接口。该接口有 yoda/csec 风控签名，
裸 curl 会 403，所以用无头浏览器打开页面、让页面自己发请求，再拦截响应。

用法：
  python3 fetch_avengers.py          仅写本地文件
  python3 fetch_avengers.py --push   抓取后提交到 GitHub（依赖 GH_TOKEN）
"""

import base64
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

BEIJING_TZ = timezone(timedelta(hours=8))
MOVIE_ID = "1474442"
MOVIE_NAME = "复仇者联盟5"
UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
BOX_PAGE = "https://piaofang.maoyan.com/i/imovie/%s/box?barTheme=582828" % MOVIE_ID
PREMIERE_PAGE = "https://piaofang.maoyan.com/i/imovie/%s/premiere?barTheme=582828" % MOVIE_ID
LATEST = "avengers-latest.json"
HISTORY = "avengers-history.json"
REPO = "vshg245/presale-tracker"
BRANCH = "main"


def curl(url):
    cmd = ["curl", "-s", "-L", "-m", "30", "-H", "User-Agent: " + UA, url]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout


def parse_wan(desc):
    """'点映及预售总票房2.42亿' -> 24200.0（万）"""
    m = re.search(r"([\d.]+)\s*(亿|万)", desc or "")
    if not m:
        return 0.0
    v = float(m.group(1))
    return v * 10000 if m.group(2) == "亿" else v


def norm_date(sd):
    """showDate 可能是 20261216 / '20261216' / '2026-12-16'，统一成 (2026, 12, 16)"""
    s = str(sd).strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    m = re.match(r"^(\d{4})(\d{2})(\d{2})$", s)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    return None


def fetch_ssr():
    """猫眼票房明细页（服务端渲染）：总预售 + 映前天数（getBoxShow 失败时的兜底）"""
    html = curl(PREMIERE_PAGE)
    m = re.search(r"var props = ({.*?});\s*var App", html, re.S)
    if not m:
        return None
    info = json.loads(m.group(1))["data"]["movieInfo"]
    desc = info.get("indexDesc", "")
    return {
        "movie": info.get("name") or MOVIE_NAME,
        "index_desc": desc,
        "release_days": info.get("releaseDays", 0),
        "release_info": info.get("releaseInfo", ""),
        "total_presale_wan": parse_wan(desc),
    }


def fetch_boxshow():
    """无头浏览器打开票房明细页，拦截 getBoxShow（带 yoda 签名，可绕过 WAF 403）"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None, "playwright 未安装"

    holder = {}

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox"])
            ctx = browser.new_context(
                user_agent=UA, viewport={"width": 390, "height": 844},
                is_mobile=True, has_touch=True, locale="zh-CN", timezone_id="Asia/Shanghai",
            )
            page = ctx.new_page()

            def on_response(resp):
                if "/i/api/movie/getBoxShow" in resp.url and "data" not in holder:
                    try:
                        holder["data"] = resp.json()
                    except Exception as e:  # noqa: BLE001
                        holder["err"] = "JSON 解析失败: %s" % e

            page.on("response", on_response)
            # networkidle 在该页不稳（有埋点长连接），改用 domcontentloaded + 轮询等接口返回
            page.goto(BOX_PAGE, wait_until="domcontentloaded", timeout=60000)
            for _ in range(40):
                if "data" in holder or "err" in holder:
                    break
                page.wait_for_timeout(1500)
            browser.close()
    except Exception as e:  # noqa: BLE001
        return None, "浏览器异常: %s" % e

    payload = holder.get("data")
    if not payload:
        return None, holder.get("err") or "未拦截到 getBoxShow 响应"
    data = payload.get("data", payload)

    # 分日明细：boxDatas[0] 为日票房，showDate 是 20261216 这种整数
    daily = []
    rows = (data.get("boxDatas") or [[]])[0] or []
    for rec in rows:
        if not isinstance(rec, dict):
            continue
        d = norm_date(rec.get("showDate"))
        if not d:
            continue
        try:
            box = float(rec.get("boxDesc"))
        except (TypeError, ValueError):
            continue
        daily.append({
            "date": "%d/%d" % (d[1], d[2]),
            "type": rec.get("releaseInfo") or "",
            "box_wan": box,
            "shows": rec.get("showCountDesc") or "",
            "views": rec.get("viewCountDesc") or "",
        })

    # 累计综合票房(含预售)，单位万
    total = None
    for block in data.get("boxInfoDataRes") or []:
        for item in (block or {}).get("boxSummaryList") or []:
            if item.get("title") == "累计综合票房(含预售)":
                try:
                    total = float(item.get("valueDesc"))
                except (TypeError, ValueError):
                    pass
    return {"daily": daily, "total_presale_wan": total}, None


# ===== GitHub API =====
def read_token():
    """令牌来源优先级：环境变量 → 脚本同目录 .gh_token → 用户主目录 ~/.gh_token"""
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        v = os.environ.get(key)
        if v and v.strip():
            return v.strip()
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, ".gh_token"), os.path.expanduser("~/.gh_token")):
        try:
            with open(path, encoding="utf-8") as f:
                v = f.read().strip()
            if v:
                return v
        except OSError:
            continue
    raise RuntimeError(
        "未找到令牌：请设置环境变量 GH_TOKEN，或把 PAT 写入 %s" % os.path.join(here, ".gh_token")
    )


def gh_api(method, path, payload=None):
    import urllib.request
    token = read_token()
    url = "https://api.github.com/repos/%s/%s" % (REPO, path)
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "token " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "trae-scheduler")
    with urllib.request.urlopen(req, timeout=40) as r:
        body = r.read().decode()
    return json.loads(body) if body.strip() else {}


def remote_history():
    """走 GitHub API 读（raw.githubusercontent 有 CDN 缓存，会读到旧数据导致丢记录）"""
    try:
        obj = gh_api("GET", "contents/%s?ref=%s" % (HISTORY, BRANCH))
        data = json.loads(base64.b64decode(obj["content"]).decode("utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def dedupe(history):
    seen, out = set(), []
    for r in history:
        ft = r.get("fetch_time")
        if not ft or ft in seen:
            continue
        seen.add(ft)
        out.append(r)
    return out


def gh_put(path, text, message):
    content = base64.b64encode(text.encode("utf-8")).decode()
    sha = None
    try:
        sha = gh_api("GET", "contents/%s?ref=%s" % (path, BRANCH)).get("sha")
    except Exception:
        pass
    payload = {"message": message, "content": content, "branch": BRANCH}
    if sha:
        payload["sha"] = sha
    gh_api("PUT", "contents/" + path, payload)


def _local_history():
    if os.path.exists(HISTORY):
        try:
            with open(HISTORY, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, list) else []
        except Exception:
            return []
    return []


def main():
    push = "--push" in sys.argv
    now = datetime.now(BEIJING_TZ)

    box, box_err = fetch_boxshow()
    ssr = fetch_ssr()

    if not box and not ssr:
        print("ERROR: getBoxShow 与票房明细页均未取到数据 | %s" % box_err)
        raise SystemExit(1)

    daily = (box or {}).get("daily") or []
    total = (box or {}).get("total_presale_wan")
    if total is None:
        total = (ssr or {}).get("total_presale_wan", 0.0)
    if not total:
        print("ERROR: 总预售为 0/未解析到，跳过推送 | browser=%s ssr=%s" % (box_err, bool(ssr)))
        raise SystemExit(1)

    # 分日抓取偶尔失败（浏览器冷启动/接口慢）：沿用上一条非空分日，避免 App 里各日明细突然空白
    history = remote_history() if push else _local_history()
    daily_stale = False
    if not daily:
        for r in reversed(history):
            if r.get("daily"):
                daily = r["daily"]
                daily_stale = True
                break

    rd = (ssr or {}).get("release_days")
    if rd is None and daily:
        today = now.date()
        for r in daily:
            if r.get("type") == "上映首日":
                mm, dd = r["date"].split("/")
                rd = (datetime(now.year, int(mm), int(dd)).date() - today).days
                rd = -rd  # 映前为负，与猫眼口径一致
                break
    rd = rd or 0
    day_str = "映前%d天" % abs(rd) if rd < 0 else ("上映第%d天" % rd if rd > 0 else "上映首日")

    record = {
        "fetch_time": now.strftime("%Y-%m-%d %H:%M:%S"),
        "timezone": "UTC+8",
        "movie": (ssr or {}).get("movie") or MOVIE_NAME,
        "release_days": rd,
        "day_str": day_str,
        "release_info": (ssr or {}).get("release_info", ""),
        "total_presale_wan": total,
        "index_desc": "点映及预售总票房%.2f亿" % (total / 10000.0),
        "daily_source": ("carried" if daily_stale else "getBoxShow") if daily else "none",
        "daily_stale": daily_stale,
        "source": "猫眼专业版",
        "daily": daily,
    }
    latest_text = json.dumps(record, ensure_ascii=False, indent=2)

    # history 已在上面读过（可复用，避免重复请求 GitHub API）
    if not history:
        history = _local_history()
    history = dedupe([r for r in history if r.get("fetch_time") != record["fetch_time"]])
    history.append(record)
    history.sort(key=lambda r: r.get("fetch_time", ""))
    history_text = json.dumps(history, ensure_ascii=False, indent=2)

    with open(LATEST, "w", encoding="utf-8") as f:
        f.write(latest_text)
    with open(HISTORY, "w", encoding="utf-8") as f:
        f.write(history_text)

    if push:
        msg = "更新复联5预售数据 " + now.strftime("%Y-%m-%d %H:%M")
        gh_put(LATEST, latest_text, msg)
        gh_put(HISTORY, history_text, msg)

    print("[%s 北京时间] %s | 总预售 %.2f万 | 分日 %d 条 | 历史 %d 条%s" % (
        now.strftime("%Y-%m-%d %H:%M"), day_str, total, len(daily), len(history),
        " | 已推送" if push else ""))
    if daily:
        upcoming = [d for d in daily if d["box_wan"] > 0][:3]
        for d in upcoming:
            print("   ", d["date"], d["type"], "%.2f万" % d["box_wan"], d["shows"], d["views"])


if __name__ == "__main__":
    main()
