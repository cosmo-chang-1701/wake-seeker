#!/usr/bin/env bash
# 對執行中的 Compose 堆疊檢查對外網路邊界；須在 repo 根目錄執行。
# 用法：check-network-boundary.sh <base-url>
set -euo pipefail

base="${1:?用法：check-network-boundary.sh <base-url>}"
base="${base%/}"

# 與任何允許名稱都不同的 Host
unknown_host="rebind.example"
csp="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

fail() {
  echo "網路邊界檢查失敗：$*" >&2
  exit 1
}

# request <檢查名稱> <預期狀態碼> <curl 參數...>；回應留在 $work 供後續比對
request() {
  label="$1"
  local expected="$2" status
  shift 2
  status="$(curl --silent --show-error --max-time 20 --output "$work/body" \
    --dump-header "$work/headers" --write-out '%{http_code}' "$@")" ||
    fail "${label}：curl 執行失敗"
  [ "$status" = "$expected" ] ||
    fail "${label}：預期 HTTP ${expected}，實際為 ${status}：$(head -c 300 "$work/body")"
  tr -d '\r' < "$work/headers" > "$work/header-lines"
}

expect_error_code() {
  grep -qi '^content-type: application/json' "$work/header-lines" ||
    fail "${label}：回應不是 JSON"
  grep -qF "\"code\":\"$1\"" "$work/body" ||
    fail "${label}：預期錯誤代碼 $1，實際為 $(head -c 300 "$work/body")"
}

expect_security_headers() {
  local header
  for header in \
    "Content-Security-Policy: $csp" \
    "X-Content-Type-Options: nosniff" \
    "X-Frame-Options: DENY" \
    "Referrer-Policy: strict-origin-when-cross-origin"; do
    grep -qixF "$header" "$work/header-lines" || fail "${label}：缺少標頭或內容不符：${header}"
  done
  if grep -qi '^server:.*[0-9]' "$work/header-lines"; then
    fail "${label}：Server 標頭透露了版本"
  fi
}

published="$(docker compose port web 8080)" || fail "無法查詢 web 發布的位址"
[[ "$published" == 127.0.0.1:* ]] || fail "web 應只發布在 127.0.0.1，實際為 ${published}"

# 檢查實際套用到容器的設定，而非只看 compose 檔
expect_container_limits() {
  local service="$1" container="$2" memory pids cap_drop cap_add privileged security_opt readonly_rootfs
  memory="$(docker inspect --format '{{.HostConfig.Memory}}' "$container")" &&
    pids="$(docker inspect --format '{{.HostConfig.PidsLimit}}' "$container")" &&
    cap_drop="$(docker inspect --format '{{json .HostConfig.CapDrop}}' "$container")" &&
    cap_add="$(docker inspect --format '{{json .HostConfig.CapAdd}}' "$container")" &&
    privileged="$(docker inspect --format '{{.HostConfig.Privileged}}' "$container")" &&
    security_opt="$(docker inspect --format '{{json .HostConfig.SecurityOpt}}' "$container")" &&
    readonly_rootfs="$(docker inspect --format '{{.HostConfig.ReadonlyRootfs}}' "$container")" ||
    fail "無法查詢 ${service} 的容器設定"
  # 未設限時為 0、-1 或 <nil>
  [[ "$memory" =~ ^[1-9][0-9]*$ ]] || fail "${service} 未設定記憶體上限：${memory}"
  [[ "$pids" =~ ^[1-9][0-9]*$ ]] || fail "${service} 未設定行程數上限：${pids}"
  grep -qF '"ALL"' <<< "$cap_drop" || fail "${service} 未移除全部 capability：${cap_drop}"
  # 加回的 capability 或特權模式會使 cap_drop 失去作用
  [[ "$cap_add" == null || "$cap_add" == "[]" ]] || fail "${service} 不應加回 capability：${cap_add}"
  [ "$privileged" = false ] || fail "${service} 不應以特權模式執行：${privileged}"
  grep -qF '"no-new-privileges:true"' <<< "$security_opt" ||
    fail "${service} 未啟用 no-new-privileges：${security_opt}"
  [ "$readonly_rootfs" = true ] || fail "${service} 未啟用 read_only：${readonly_rootfs}"
}

container_networks() {
  local container="$1"
  docker inspect --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}' "$container" |
    sed '/^$/d' | sort -u
}

wait_for_healthy() {
  local service="$1" container status="" attempt
  container="$(docker compose ps --quiet "$service")" || fail "無法查詢 ${service} 的容器"
  [ -n "$container" ] || fail "找不到執行中的 ${service} 容器"
  for attempt in $(seq 1 12); do
    status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container")" ||
      fail "無法查詢 ${service} 的健康狀態"
    # 只有 starting 值得再等；其餘狀態（含空值或日後新增的值）再等也不會自行變好，立即失敗才看得到原因
    case "$status" in
      healthy) return 0 ;;
      starting) ;;
      unhealthy) fail "${service} 健康狀態為 unhealthy" ;;
      none) fail "${service} 沒有定義 healthcheck，無法等待其成為 healthy" ;;
      *) fail "${service} 的健康狀態不是預期值：「${status}」" ;;
    esac
    sleep 5
  done
  fail "${service} 在期限內未成為 healthy（最後狀態：${status}）"
}

# 缺少 ndots 設定時，api 的名稱可能被 Docker 內建 DNS 轉送給外部 DNS
expect_web_dns_options() {
  local container="$1" host_config
  # 取整段 JSON 比對，不受 docker 版本間範本欄位名稱寫法（DNSOptions／DnsOptions）影響
  host_config="$(docker inspect --format '{{json .HostConfig}}' "$container")" ||
    fail "無法查詢 web 的容器設定"
  grep -qE '"DnsOptions":\[[^]]*"ndots:1"' <<< "$host_config" ||
    fail "web 的 DnsOptions 缺少 ndots:1"
}

# 逐一檢查每個容器的限制與實際發布的埠，避免之後新增的服務未受限或另外對外開放而未被發現
services="$(docker compose ps --all --services)" || fail "無法列出服務"
for service in db api web; do
  grep -qx "$service" <<< "$services" || fail "找不到 ${service} 服務的容器"
done
for service in $services; do
  containers="$(docker compose ps --all --quiet "$service")" || fail "無法查詢 ${service} 的容器"
  for container in $containers; do
    expect_container_limits "$service" "$container"
    [ "$service" != web ] || expect_web_dns_options "$container"
    if [ "$service" != web ]; then
      while IFS= read -r network; do
        [ -n "$network" ] || continue
        internal="$(docker network inspect --format '{{.Internal}}' "$network")" ||
          fail "無法查詢網路 ${network} 的設定"
        # api 允許連上顯式定義的 egress 網路（供前端切至真實 AIS 模式時連線外部 API）；
        # 其餘服務與網路仍必須維持 internal: true。
        if [ "$internal" != true ]; then
          if [ "$service" = api ] && [[ "$network" == *_egress ]]; then
            continue
          fi
          fail "${service} 不應連上非 internal 網路：${network}"
        fi
      done < <(container_networks "$container")
    fi
    ports="$(docker port "$container")" || fail "無法查詢 ${service} 發布的埠"
    [ -n "$ports" ] || continue
    [ "$service" = web ] || fail "${service} 不應發布任何埠：${ports}"
    if grep -qv -- ' -> 127\.0\.0\.1:' <<< "$ports"; then
      fail "${service} 有埠發布在 127.0.0.1 以外：${ports}"
    fi
  done
done

# 確認 web 與 db 沒有共用網路，且 web 只能解析 api 而無法解析 db
web_container="$(docker compose ps --quiet web)" || fail "無法查詢 web 容器"
db_container="$(docker compose ps --quiet db)" || fail "無法查詢 db 容器"
[ -n "$web_container" ] || fail "找不到執行中的 web 容器"
[ -n "$db_container" ] || fail "找不到執行中的 db 容器"
shared_networks="$(comm -12 <(container_networks "$web_container") <(container_networks "$db_container"))"
[ -z "$shared_networks" ] || fail "web 與 db 不應共用網路：${shared_networks}"

# /app 本身已歸 root 所有；改測一般可寫但未掛 tmpfs 的 /var/tmp，才能驗證唯讀根檔案系統
if docker compose exec -T api sh -c 'touch /var/tmp/.ro-probe 2>/dev/null'; then
  docker compose exec -T api rm -f /var/tmp/.ro-probe || true
  fail "api 仍可寫入非 tmpfs 路徑 /var/tmp"
fi

docker compose exec -T web getent hosts api >/dev/null 2>&1 ||
  fail "web 無法解析 api"
if docker compose exec -T web getent hosts db >/dev/null 2>&1; then
  fail "web 不應能解析 db"
fi

wait_for_healthy api
wait_for_healthy web

# 範本未代換完成時，nginx 的允許清單不會是設定的值
rendered="$(docker compose exec -T web cat /etc/nginx/conf.d/default.conf)" ||
  fail "讀不到由範本產生的 nginx 設定"
if grep -qF '${' <<< "$rendered"; then
  fail "nginx 設定仍含未代換的變數"
fi
# 上游須在處理請求時解析，api 容器重建後 web 才不必跟著重啟
grep -qE '^[[:space:]]*resolver 127\.0\.0\.11[ ;]' <<< "$rendered" ||
  fail "nginx 設定缺少 Docker 內建 DNS 的 resolver"
grep -qF 'set $api_upstream http://api:8000;' <<< "$rendered" ||
  fail "nginx 設定缺少上游變數"
[ "$(grep -cF 'proxy_pass $api_upstream;' <<< "$rendered")" -eq 4 ] ||
  fail "四個 API／WebSocket／健康檢查 location 都應以變數指定上游"
grep -qF 'map $http_upgrade $connection_upgrade' <<< "$rendered" ||
  fail "nginx 設定缺少 \$connection_upgrade 對照"
ws_block="$(awk '/^[[:space:]]*location = \/api\/ws\/events[[:space:]]*\{/{flag=1} flag{print} flag && /\}/{exit}' <<< "$rendered")"
[ -n "$ws_block" ] ||
  fail "nginx 設定缺少 location = /api/ws/events"
grep -qF 'proxy_http_version 1.1;' <<< "$ws_block" ||
  fail "WebSocket 代理缺少 proxy_http_version 1.1;"
grep -qF 'proxy_set_header Upgrade $http_upgrade;' <<< "$ws_block" ||
  fail "WebSocket 代理缺少 Upgrade 標頭設定"
grep -qF 'proxy_set_header Connection $connection_upgrade;' <<< "$ws_block" ||
  fail "WebSocket 代理缺少 Connection 標頭設定"
grep -qF 'proxy_set_header Host $http_host;' <<< "$ws_block" ||
  fail "WebSocket 代理缺少 Host 標頭設定"

request "健康檢查 /healthz" 200 "$base/healthz"
expect_security_headers
grep -qi '^content-type: application/json' "$work/header-lines" ||
  fail "健康檢查 /healthz：回應不是 JSON"
grep -qF '{"status":"ok"}' "$work/body" ||
  fail "健康檢查 /healthz：預期 {\"status\":\"ok\"}，實際為 $(head -c 300 "$work/body")"

for missing_path in /readyz /docs /assets/missing-check.js; do
  request "未開放路徑 ${missing_path}" 404 "$base$missing_path"
  expect_security_headers
  if grep -qF 'id="root"' "$work/body"; then
    fail "未開放路徑 ${missing_path}：不應回傳 SPA 首頁"
  fi
done

long_value="$(head -c 9000 /dev/zero | tr '\0' 'a')"
request "9000 字元 URI" 414 "$base/$long_value"
expect_error_code uri_too_long
expect_security_headers

request "9000 字元標頭" 400 --header "X-Oversized: $long_value" "$base/"
expect_error_code bad_request
expect_security_headers

for path in / /api/events; do
  request "允許的 Host ${path}" 200 "$base$path"
  expect_security_headers

  request "不認得的 Host ${path}" 400 --header "Host: $unknown_host" "$base$path"
  expect_error_code host_not_allowed
  expect_security_headers
done

# 繞過 nginx 直接呼叫 API，確認 API 本身也會拒絕
docker compose exec -T api python - "$unknown_host" <<'PY' || fail "API 未拒絕不認得的 Host"
import http.client
import json
import sys

for path in ("/healthz", "/api/events"):
    connection = http.client.HTTPConnection("127.0.0.1", 8000, timeout=10)
    connection.request("GET", path, headers={"Host": sys.argv[1]})
    response = connection.getresponse()
    body = response.read().decode("utf-8")
    connection.close()
    if response.status != 400 or json.loads(body)["error"]["code"] != "host_not_allowed":
        sys.exit(f"直接呼叫 API {path}：回應 {response.status} {body[:300]}")
PY

head -c 102400 /dev/zero | tr '\0' 'a' > "$work/oversized"
head -c 2097152 /dev/zero | tr '\0' 'a' > "$work/invalid-batch"

# Expect 讓 nginx 在內容送出前就能拒絕，避免傳輸中途被關閉而讀不到回應
request "一般路由的 100 KB 請求" 413 --header 'Expect: 100-continue' \
  --header 'Content-Type: application/json' --data-binary "@$work/oversized" \
  "$base/api/pipeline/run"
expect_error_code payload_too_large
expect_security_headers

# 內容刻意不合法：回應須來自 API（代表 nginx 放行了大型內容），且不會寫入任何資料
request "匯入路由的 2 MB 請求" 422 --header 'Expect: 100-continue' \
  --header 'Content-Type: application/x-ndjson' --data-binary "@$work/invalid-batch" \
  "$base/api/ingest/batch"
expect_error_code invalid_batch

# 不可執行的 entrypoint 腳本只會被略過而非報錯，故實際啟動一次確認檢查有執行。
# "~." 是比對任何名稱的正規表示式，檢查若未執行，nginx -t 會成功
if output="$(docker compose run --rm --no-deps -T -e EXTRA_ALLOWED_HOSTS='~.' web nginx -t 2>&1)"; then
  fail "web 接受了不合法的 EXTRA_ALLOWED_HOSTS"
fi
grep -qF EXTRA_ALLOWED_HOSTS <<< "$output" ||
  fail "web 因其他原因啟動失敗：$(tail -n 5 <<< "$output")"

echo "網路邊界檢查通過"
