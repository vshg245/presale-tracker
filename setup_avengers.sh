#!/usr/bin/env bash
# 一键部署《复仇者联盟5》整点预售抓取
# 用法：bash setup_avengers.sh
set -uo pipefail
cd "$(dirname "$0")" || exit 1
HERE="$(pwd)"
PY="$(command -v python3 || true)"

say() { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }
ok()  { printf '  [OK] %s\n' "$*"; }
bad() { printf '  [!!] %s\n' "$*"; }

if [ -z "$PY" ]; then
  bad "未找到 python3，请先安装"
  exit 1
fi
ok "python3 → $PY ($($PY -V 2>&1))"

# ---------- 1. Playwright + Chromium（分日明细需要） ----------
say "1/4 准备无头浏览器（分日明细依赖它绕过猫眼签名校验）"
if $PY -c "import playwright" 2>/dev/null; then
  ok "playwright 已安装"
else
  echo "  安装 playwright ..."
  $PY -m pip install -q playwright && ok "playwright 安装完成" || bad "playwright 安装失败"
fi

if $PY - <<'PYEOF' 2>/dev/null
from playwright.sync_api import sync_playwright
p = sync_playwright().start()
b = p.chromium.launch(args=["--no-sandbox"])
b.close()
p.stop()
PYEOF
then
  ok "chromium 可正常启动"
else
  echo "  安装 chromium 及系统依赖 ..."
  $PY -m playwright install chromium >/dev/null 2>&1
  $PY -m playwright install-deps chromium >/dev/null 2>&1 \
    || sudo $PY -m playwright install-deps chromium >/dev/null 2>&1 \
    || echo "  （系统依赖可能需要 root 手动安装：$PY -m playwright install-deps chromium）"
  if $PY - <<'PYEOF' 2>/dev/null
from playwright.sync_api import sync_playwright
p = sync_playwright().start()
b = p.chromium.launch(args=["--no-sandbox"])
b.close()
p.stop()
PYEOF
  then
    ok "chromium 可正常启动"
  else
    bad "chromium 仍无法启动 —— 分日明细会为空，但总预售仍可抓取"
  fi
fi

# ---------- 2. 令牌 ----------
say "2/4 检查 GitHub 令牌"
if [ -s .gh_token ]; then
  code=$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: token $(cat .gh_token)" https://api.github.com/user)
  if [ "$code" = "200" ]; then
    ok "令牌有效（.gh_token）"
  else
    bad "令牌无效（HTTP $code），请重新生成并覆盖 .gh_token"
    exit 1
  fi
else
  bad "缺少 .gh_token"
  cat <<'EOF'
  请生成 PAT（只需本仓库 Contents: Read and write）：
    https://github.com/settings/personal-access-tokens/new
    Repository access → Only select repositories → vshg245/presale-tracker
    Permissions → Repository permissions → Contents: Read and write
  然后执行：
    echo 'github_pat_xxx' > .gh_token && chmod 600 .gh_token
    bash setup_avengers.sh
EOF
  exit 1
fi
chmod 600 .gh_token 2>/dev/null

# ---------- 3. 立即跑一次 ----------
say "3/4 立即抓取一次并推送"
$PY fetch_avengers.py --push
RC=$?
if [ $RC -eq 0 ]; then ok "抓取 + 推送成功"; else bad "抓取失败（退出码 $RC），见上方输出"; fi

# ---------- 4. 安装每小时定时任务 ----------
say "4/4 安装 crontab（每小时第 5 分钟）"
CRON_LINE="5 * * * * cd $HERE && $PY fetch_avengers.py --push >> $HERE/fetch.log 2>&1"
if command -v crontab >/dev/null 2>&1; then
  ( crontab -l 2>/dev/null | grep -v 'fetch_avengers.py' ; echo "$CRON_LINE" ) | crontab -
  ok "已写入 crontab："
  crontab -l | grep fetch_avengers.py | sed 's/^/    /'
else
  bad "未找到 crontab，请自行配置（可用 systemd timer / 任务计划）："
  echo "    $CRON_LINE"
fi

say "完成"
echo "  日志：$HERE/fetch.log"
echo "  手动跑：$PY fetch_avengers.py --push"
echo "  查看数据：https://github.com/vshg245/presale-tracker/blob/main/avengers-latest.json"
