#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每小时抓取《复仇者联盟5》猫眼预售票房，写入 avengers-latest.json / avengers-history.json"""

import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone

BEIJING_TZ = timezone(timedelta(hours=8))
MOVIE_ID = "1474442"
MOVIE_NAME = "复仇者联盟5"
UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
LATEST = "avengers-latest.json"
HISTORY = "avengers-history.json"


def curl(url, referer=None):
    cmd = ["curl", "-s", "-L", "-m", "30", "-H", "User-Agent: " + UA]
    if referer:
        cmd += ["-H", "Referer: " + referer]
    cmd += ["-H", "Accept: application/json, text/plain, */*", url]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout


def parse_wan(desc):
    """'点映及预售总票房2.42亿' -> 24200.0（万）"""
    m = re.search(r"([\d.]+)\s*(亿|万)", desc or "")
    if not m:
        return 0.0
    v = float(m.group(1))
    return v * 10000 if m.group(2) == "亿" else v


def fetch_ssr():
    """猫眼票房明细页（服务端渲染）：总预售 + 映前天数"""
    html = curl("https://piaofang.maoyan.com/i/imovie/%s/premiere?barTheme=582828" % MOVIE_ID)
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


def fetch_daily():
    """getBoxShow 分日明细；服务器 IP 被 WAF 拦截时返回空列表"""
    body = curl(
        "https://piaofang.maoyan.com/i/api/movie/getBoxShow?movieId=%s&boxLevel=1" % MOVIE_ID,
        referer="https://piaofang.maoyan.com/movie/%s" % MOVIE_ID,
    )
    if not body.strip().startswith("{"):
        return [], "blocked"
    try:
        data = json.loads(body)
    except Exception:
        return [], "badjson"
    if isinstance(data.get("data"), dict):
        data = data["data"]

    rows = {}

    def add(rec):
        if not isinstance(rec, dict):
            return
        sd = rec.get("showDate")
        if not sd or sd in rows:
            return
        try:
            box = float(rec.get("boxDesc"))
        except (TypeError, ValueError):
            return
        m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", str(sd))
        date_key = "%d/%d" % (int(m.group(2)), int(m.group(3))) if m else str(sd)
        rows[sd] = {
            "date": date_key,
            "type": rec.get("releaseInfo", "") or "",
            "box_wan": box,
            "shows": rec.get("showCountDesc", "") or "",
            "views": rec.get("viewCountDesc", "") or "",
        }

    for day in data.get("boxDatas") or []:
        if isinstance(day, list):
            for rec in day:
                add(rec)
        else:
            add(day)

    daily = [rows[k] for k in sorted(rows)]
    return daily, "getBoxShow"


def main():
    now = datetime.now(BEIJING_TZ)
    ssr = fetch_ssr()
    if not ssr:
        print("ERROR: 猫眼票房明细页未解析到数据")
        raise SystemExit(1)

    daily, daily_src = fetch_daily()
    rd = ssr["release_days"]
    day_str = "映前%d天" % abs(rd) if rd < 0 else "上映第%d天" % rd

    record = {
        "fetch_time": now.strftime("%Y-%m-%d %H:%M:%S"),
        "timezone": "UTC+8",
        "movie": ssr["movie"],
        "release_days": rd,
        "day_str": day_str,
        "release_info": ssr["release_info"],
        "total_presale_wan": ssr["total_presale_wan"],
        "index_desc": ssr["index_desc"],
        "daily_source": daily_src,
        "source": "猫眼专业版",
        "daily": daily,
    }

    with open(LATEST, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)

    history = []
    if os.path.exists(HISTORY):
        with open(HISTORY, encoding="utf-8") as f:
            history = json.load(f)
    history.append(record)
    with open(HISTORY, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)

    print("[%s 北京时间] %s | %s | 分日:%s(%d条)" % (
        now.strftime("%Y-%m-%d %H:%M"), day_str, ssr["index_desc"], daily_src, len(daily)))


if __name__ == "__main__":
    main()
