FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

# unprivileged 版本以非 root 使用者執行，故監聽 8080 而非 80
FROM nginxinc/nginx-unprivileged:stable-alpine
# entrypoint 依檔名順序執行：在代換範本（20-）之前擋下會改變 nginx 設定語意的字元。
# 不可執行的檔案會被略過而非報錯，故須指定權限
COPY --chmod=755 <<'EOF' /docker-entrypoint.d/19-check-allowed-hosts.sh
#!/bin/sh
set -eu
export LC_ALL=C
case "${EXTRA_ALLOWED_HOSTS:-}" in
    *[!][A-Za-z0-9.:" "-]*)
        echo "EXTRA_ALLOWED_HOSTS 只能包含英數字、. : [ ] - 與空格" >&2
        exit 1
        ;;
    # nginx 把句點開頭的 server_name 視為整個網域的萬用字元
    .* | *" ."*)
        echo "EXTRA_ALLOWED_HOSTS 的名稱不可以句點開頭" >&2
        exit 1
        ;;
esac
EOF
# 移除基底映像的預設站台：範本若未成功代換，寧可沒有任何站台，也不以不檢查 Host 的設定服務
RUN rm /etc/nginx/conf.d/default.conf
# 作為範本安裝，啟動時由基底映像代入環境變數後產生 conf.d/default.conf
COPY nginx.conf /etc/nginx/templates/default.conf.template
# 只代換這一個變數，避免 nginx 自身的 $uri、$http_host 等被清空
ENV EXTRA_ALLOWED_HOSTS=""
ENV NGINX_ENVSUBST_FILTER=^EXTRA_ALLOWED_HOSTS$
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
