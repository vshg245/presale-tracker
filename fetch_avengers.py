#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取《复仇者联盟5》猫眼预售票房，写入 avengers-latest.json / avengers-history.json

用法：
  python3 fetch_avengers.py          仅写本地文件（GitHub Actions 用）
  python3 fetch_avengers.py --push   抓取后直接提交到 GitHub（TRAE 定时任务用，依赖 GH_TOKEN）
"""

import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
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
REPO = "vshg245/presale-tracker"
BRANCH = "main"
RAW_BASE = "https://raw.githubusercontent.com/%s/%s/" % (REPO, BRANCH)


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


# ===== GitHub API（TRAE 定时任务用，绕开失效的 git remote PAT）=====
def gh_api(method, path, payload=None):
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("缺少 GH_TOKEN 环境变量，无法提交到 GitHub")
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
    # 优先用 GitHub API 读（raw.githubusercontent.com 有 CDN 缓存，会读到旧数据导致丢记录）
    try:
        res = gh_api("GET", "contents/%s?ref=%s" % (HISTORY, BRANCH))
        if res.get("content"):
            data = json.loads(base64.b64decode(res["content"]).decode("utf-8"))
            if isinstance(data, list):
                return data
    except Exception:
        pass
    try:
        body = curl(RAW_BASE + HISTORY + "?t=%d" % int(time.time()))
        return json.loads(body) if body.strip().startswith("[") else []
    except Exception:
        return []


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


def main():
    push = "--push" in sys.argv
    now = datetime.now(BEIJING_TZ)
    ssr = fetch_ssr()
    if not ssr:
        print("ERROR: 猫眼票房明细页未解析到数据")
        raise SystemExit(1)
    if not ssr["total_presale_wan"]:
        print("ERROR: 未解析到有效预售票房（indexDesc=%r），不推送空数据" % ssr["index_desc"])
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
    latest_text = json.dumps(record, ensure_ascii=False, indent=2)

    # 合并历史：优先取远端（避免本机副本过期），按 fetch_time 去重
    if push:
        history = remote_history()
        if not history and os.path.exists(HISTORY):
            with open(HISTORY, encoding="utf-8") as f:
                history = json.load(f)
    else:
        history = []
        if os.path.exists(HISTORY):
            with open(HISTORY, encoding="utf-8") as f:
                history = json.load(f)
    history = [r for r in history if r.get("fetch_time") != record["fetch_time"]]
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

    print("[%s 北京时间] %s | %s | 分日:%s(%d条) | 历史%d条%s" % (
        now.strftime("%Y-%m-%d %H:%M"), day_str, ssr["index_desc"],
        daily_src, len(daily), len(history), " | 已推送 GitHub" if push else ""))


if __name__ == "__main__":
    main()
