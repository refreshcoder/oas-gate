#!/usr/bin/env bash
# 推 OAS 日报到 Server 酱（默认报「昨天」，适合 00:00 定时跑）。
#
# 用法：
#   SC3_KEY=sctpXXXX ./scripts/daily-report.sh            # 推昨天
#   SC3_KEY=sctpXXXX ./scripts/daily-report.sh 2026-12-08 # 推指定日期
#   ./scripts/daily-report.sh --dry-run                   # 只打印，不推送
#
# 定时（宿主机 cron，每天 00:00:30 —— 留 30 秒让 00:00 前后的快照落库）：
#   30 0 * * * SC3_KEY=sctpXXXX /root/oas-gate/scripts/daily-report.sh >> /var/log/oas-report.log 2>&1
#
# Unraid「User Scripts」同样把上面这一行丢进去即可（脚本频率选 daily）。
set -euo pipefail

GATEWAY_URL="${GATEWAY_URL:-http://127.0.0.1:8765}"
SC3_KEY="${SC3_KEY:-}"
DATE="${DATE:-$(date -d 'yesterday' +%F)}"
DRY=0

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    -h|--help) sed -n '2,16p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "未知参数：$arg" >&2; exit 2 ;;
    *) DATE="$arg" ;;
  esac
done

# 日报是纯文本 markdown，取 format=text 省掉宿主解析 JSON 的依赖
TEXT="$(curl -fsS -m 30 --get \
  --data-urlencode "date=$DATE" \
  --data-urlencode "format=text" \
  "$GATEWAY_URL/api/report/daily")"

if [ -z "$TEXT" ]; then
  echo "✗ gateway 返回空（$GATEWAY_URL）" >&2
  exit 1
fi

if [ "$DRY" = "1" ] || [ -z "$SC3_KEY" ]; then
  printf '%s\n' "$TEXT"
  [ "$DRY" = "1" ] || echo "（未设置 SC3_KEY，只打印不推送）" >&2
  exit 0
fi

curl -fsS -m 30 -X POST "https://sctapi.ftqq.com/${SC3_KEY}.send" \
  --data-urlencode "title=OAS 日报 ${DATE}" \
  --data-urlencode "desp=${TEXT}" >/dev/null

echo "✓ 已推送 OAS 日报 ${DATE}"
