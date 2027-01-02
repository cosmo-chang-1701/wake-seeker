#!/usr/bin/env bash
# 檢查映像、action 與工具版本的固定是否完整且彼此一致；須在 repo 根目錄執行，不需網路。
# 只以文字比對、不解析 YAML；uses、image、container 與版本鍵認不得的寫法視為失敗，但並非涵蓋所有繞過方式。
# 限制：
# - uses:、image:、container:、*-version: 與 pip install 不可出現在其他文字（如 run 內容）中，否則可能誤判。
# - YAML 摺疊純量（>）分行寫的指令不會接合，寫在別行的套件可能漏檢。
# - run 內容的 docker run、docker pull 所用映像不檢查。
# 用法：check-pinned-versions.sh
set -euo pipefail

compose=docker-compose.yml
ci=.github/workflows/ci.yml
api_dockerfile=apps/api/Dockerfile
failed=0

# 不在第一個錯誤就結束，一次列出所有要修的地方
fail() {
  echo "版本固定檢查失敗：$*" >&2
  failed=1
}

for file in "$compose" "$ci" "$api_dockerfile"; do
  [[ -f "$file" ]] || { echo "版本固定檢查失敗：找不到 $file，請在 repo 根目錄執行" >&2; exit 1; }
done

# 掃描整個 repo，新增在其他目錄的 Dockerfile 或 Compose 檔不會被漏掉
# find_files <find 條件...>
find_files() {
  find . \( -name .git -o -name .venv -o -name node_modules \) -prune -o \
    -type f \( "$@" \) -print | sed 's|^\./||' | sort
}
mapfile -t dockerfiles < <(find_files -name 'Dockerfile*' \
  -o -name '*.Dockerfile' -o -name Containerfile | grep -v '\.dockerignore$')
mapfile -t composes < <(find_files -name 'docker-compose*.yml' -o -name 'docker-compose*.yaml' \
  -o -name 'compose*.yml' -o -name 'compose*.yaml')
mapfile -t workflows < <(find_files -path './.github/*.yml' -o -path './.github/*.yaml' \
  -o -name action.yml -o -name action.yaml | grep -v '^\.github/dependabot\.yml$')

pinned='@sha256:[0-9a-f]{64}$'
declare -A uv_versions=() uv_files=() postgres=()
declare -A ci_runtime=() docker_runtime=()

# 去掉首尾空白與成對引號，結果放在 value
unquote() {
  value="${1#"${1%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  if [[ "$value" =~ ^\"([^\"]*)\"$ || "$value" =~ ^\'([^\']*)\'$ ]]; then
    value="${BASH_REMATCH[1]}"
  fi
}

# 去掉 YAML 註解但保留引號內的 #，結果放在 code
strip_comment() {
  local text="$1" quote="" char previous=" " index
  code="$text"
  [[ "$text" == *'#'* ]] || return 0
  for ((index = 0; index < ${#text}; index++)); do
    char="${text:index:1}"
    if [[ -n "$quote" ]]; then
      [[ "$char" != "$quote" ]] || quote=""
    elif [[ "$char" == '"' || "$char" == "'" ]]; then
      quote="$char"
    elif [[ "$char" == '#' && "$previous" == [[:space:]] ]]; then
      code="${text:0:index}"
      return 0
    fi
    previous="$char"
  done
}

# check_uv <檔案> <指令文字>；安裝 uv 的寫法只接受 pip 類工具搭配 uv==X.Y.Z
check_uv() {
  local file="$1" text segment word state packages
  if [[ "$2" =~ astral-sh/(setup-)?uv|astral\.sh/uv ]]; then
    fail "$file 以無法檢查版本的方式安裝 uv：$2"
    return 0
  fi
  # 引號、逗號與中括號改為空白，exec 形式的 ["pip","install",…] 才能一併比對
  text="$(tr "\"',[]()" '       ' <<< "$2" | sed 's/&&/\n/g; s/[;|]/\n/g')"
  while IFS= read -r segment; do
    state="" packages=0
    read -r -a words_uv <<< "$segment"
    for word in ${words_uv[@]+"${words_uv[@]}"}; do
      case "$state" in
        "")
          if [[ "${word##*/}" =~ ^(pip[0-9.]*|pipx)$ ]]; then state=pip
          elif [[ "$word" =~ ^(apk|apt|apt-get|brew)$ ]]; then state=system
          fi
          ;;
        pip | system) [[ "$word" != @(install|add) ]] || state="$state-install" ;;
        *-install)
          [[ "$word" != -* ]] || continue
          packages=$((packages + 1))
          [[ "$word" =~ ^uv($|[^A-Za-z0-9_.-]) ]] || continue
          if [[ "$state" == pip-install && "$word" =~ ^uv==([0-9]+\.[0-9]+\.[0-9]+)$ ]]; then
            uv_versions["${BASH_REMATCH[1]}"]=1
            uv_files["$file"]=1
          else
            fail "$file 安裝 uv 須寫成 pip 的 uv==X.Y.Z：$2"
          fi
          ;;
      esac
    done
    # 套件名稱寫在別行時無從檢查版本
    [[ "$state" != pip-install || "$packages" -gt 0 ]] ||
      fail "$file 的 pip install 同一行沒有套件名稱：$2"
  done <<< "$text"
}

# check_yaml <檔案>
check_yaml() {
  local file="$1" line code value rest key index next comment
  local before="(^|[[:space:]{,[\"'])"
  local -a lines
  mapfile -t lines < "$file"
  for ((index = 0; index < ${#lines[@]}; index++)); do
    line="${lines[index]%$'\r'}"
    strip_comment "$line"
    comment="${line:${#code}}"
    code="${code%"${code##*[![:space:]]}"}"
    [[ -n "$code" ]] || continue
    # YAML 內不接合續行，換行後的套件版本無從檢查
    [[ ! "$code" =~ pip.*[[:space:]]install.*\\$ ]] || fail "$file 的 pip install 不可用 \\ 換行：$line"
    check_uv "$file" "$code"

    if [[ "$code" =~ ${before}uses[\"\']?[[:space:]]*: ]]; then
      if [[ "$code" =~ ^[[:space:]]*(-[[:space:]]+)?uses:[[:space:]]+(.+)$ ]]; then
        unquote "${BASH_REMATCH[2]}"
        # 本地 action 的豁免只認以 ./ 開頭的值
        if [[ ! "$value" =~ ^\./[^[:space:]]*$ ]]; then
          [[ "$value" =~ ^[^[:space:]@\"\']+@[0-9a-f]{40}$ && "$comment" =~ ^[[:space:]]*#[[:space:]]*v[0-9] ]] ||
            fail "$file 的 action 須固定 40 碼 SHA 並加版本註解：$line"
        fi
      else
        fail "$file 有無法解析的 uses 寫法，請改為單獨一行的 uses: 值：$line"
      fi
    fi

    if [[ "$code" =~ ${before}image[\"\']?[[:space:]]*: ]]; then
      if [[ "$code" =~ ^[[:space:]]*(-[[:space:]]+)?image:[[:space:]]+(.+)$ ]]; then
        unquote "${BASH_REMATCH[2]}"
        [[ "$value" =~ $pinned ]] || fail "$file 的映像未固定 @sha256：$value"
        [[ ! "$value" =~ (^|/)postgres[:@] ]] || postgres["$file"]+="$value "
      else
        fail "$file 有空白或無法解析的 image 寫法：$line"
      fi
    fi

    if [[ "$code" =~ ${before}container[\"\']?[[:space:]]*: ]]; then
      if [[ "$code" =~ ^[[:space:]]*container:[[:space:]]+(.+)$ ]]; then
        unquote "${BASH_REMATCH[1]}"
        [[ "$value" =~ $pinned ]] || fail "$file 的 container 映像未固定 @sha256：$value"
      else
        # 空值只允許接著展開成對應表，其中的 image: 由上面的規則檢查
        next=$((index + 1))
        while [[ $next -lt ${#lines[@]} && "${lines[next]}" =~ ^[[:space:]]*(#.*)?$ ]]; do
          next=$((next + 1))
        done
        [[ "$code" =~ ^[[:space:]]*container:$ && "${lines[next]:-}" =~ ^[[:space:]]+[A-Za-z_-]+:([[:space:]]|$) ]] ||
          fail "$file 有無法解析的 container 寫法：$line"
      fi
    fi

    rest="$code"
    while [[ "$rest" =~ ${before}(node|python)-version(-file)?[\"\']?[[:space:]]*:(.*)$ ]]; do
      key="${BASH_REMATCH[2]}${BASH_REMATCH[3]}"
      rest="${BASH_REMATCH[4]}"
      value="$rest"
      [[ "$code" != *'{'* ]] || value="${value%%[,\}]*}"
      unquote "$value"
      if [[ "$key" == node && "$value" =~ ^([0-9]+)(\.([0-9]+|x)){0,2}$ ]]; then
        ci_runtime[node]+="${BASH_REMATCH[1]}"$'\n'
      elif [[ "$key" == python && "$value" =~ ^([0-9]+\.[0-9]+)(\.([0-9]+|x))?$ ]]; then
        ci_runtime[python]+="${BASH_REMATCH[1]}"$'\n'
      else
        fail "$file 的 $key 版本無法解析，請寫明版本號：$line"
      fi
    done
  done
}

# check_image <檔案> <引用> <已宣告的建置階段>
check_image() {
  [[ "$3" == *" ${2,,} "* || "$2" =~ $pinned ]] || fail "$1 引用的外部映像未固定 @sha256：$2"
}

# check_instruction <檔案> <接合後的指令>；沿用呼叫端的 stages
check_instruction() {
  local file="$1" index=1 image last tag word ref
  local -a words
  read -r -a words <<< "$2"
  [[ ${#words[@]} -gt 0 ]] || return 0
  check_uv "$file" "$2"
  case "${words[0]^^}" in
    FROM)
      while [[ "${words[index]:-}" == --* ]]; do index=$((index + 1)); done
      image="${words[index]:-}"
      check_image "$file" "$image" "$stages"
      last="${image%%@*}"
      last="${last##*/}"
      tag=""
      [[ "$last" != *:* ]] || tag="${last#*:}"
      case "${last%%:*}" in
        node)
          if [[ "$tag" =~ ^([0-9]+)(\.[0-9]+){0,2}(-[A-Za-z0-9.-]+)?$ ]]; then
            docker_runtime[node]+="${BASH_REMATCH[1]}"$'\n'
          else
            fail "$file 的 node 映像標籤無法解析出版本：$image"
          fi
          ;;
        python)
          if [[ "$tag" =~ ^([0-9]+\.[0-9]+)(\.[0-9]+)?(-[A-Za-z0-9.-]+)?$ ]]; then
            docker_runtime[python]+="${BASH_REMATCH[1]}"$'\n'
          else
            fail "$file 的 python 映像標籤無法解析出版本：$image"
          fi
          ;;
      esac
      if [[ "${words[index + 1]:-}" =~ ^[Aa][Ss]$ ]]; then
        ref="${words[index + 2]:-}"
        stages+="${ref,,} "
      fi
      ;;
    COPY | ADD | RUN)
      for word in "${words[@]:1}"; do
        if [[ "$word" == --from=* ]]; then
          ref="${word#--from=}"
        elif [[ "$word" == --mount=*from=* ]]; then
          ref="${word#*from=}"
          ref="${ref%%,*}"
        else
          continue
        fi
        # 純數字是建置階段的序號
        [[ "$ref" =~ ^[0-9]+$ ]] || check_image "$file" "$ref" "$stages"
      done
      ;;
  esac
}

# check_dockerfile <檔案>
check_dockerfile() {
  local file="$1" line buffer="" stages=" scratch "
  local -a lines
  # mapfile 會保留沒有換行結尾的最後一行
  mapfile -t lines < "$file"
  for line in ${lines[@]+"${lines[@]}"}; do
    line="${line%$'\r'}"
    if [[ "$line" =~ ^[[:space:]]*# ]]; then
      # syntax 指示詞會下載並執行該映像來解析 Dockerfile
      if [[ "$line" =~ ^#[[:space:]]*[Ss][Yy][Nn][Tt][Aa][Xx][[:space:]]*=[[:space:]]*([^[:space:]]+) ]]; then
        check_image "$file" "${BASH_REMATCH[1]}" " "
      fi
      continue
    fi
    if [[ "$line" =~ ^(.*)\\[[:space:]]*$ ]]; then
      buffer+="${BASH_REMATCH[1]} "
      continue
    fi
    check_instruction "$file" "$buffer$line"
    buffer=""
  done
  check_instruction "$file" "$buffer"
}

for file in "${composes[@]}" "${workflows[@]}"; do
  check_yaml "$file"
done
for file in "${dockerfiles[@]}"; do
  check_dockerfile "$file"
done

# postgres：CI 測試的資料庫須與實際執行的是同一個映像
compose_postgres="$(tr ' ' '\n' <<< "${postgres[$compose]:-}" | sed '/^$/d' | sort -u)"
ci_postgres="$(tr ' ' '\n' <<< "${postgres[$ci]:-}" | sed '/^$/d' | sort -u)"
if [[ -z "$compose_postgres" || "$compose_postgres" != "$ci_postgres" ]]; then
  fail "postgres 映像引用不一致：$compose 為「$compose_postgres」，$ci 為「$ci_postgres」"
fi

# uv：CI 與映像須用同一版，鎖定檔的解讀才一致
for file in "$ci" "$api_dockerfile"; do
  [[ -n "${uv_files[$file]:-}" ]] || fail "$file 找不到 pip install uv==X.Y.Z"
done
if [[ ${#uv_versions[@]} -gt 1 ]]; then
  fail "uv 版本須全部相同，目前為：${!uv_versions[*]}"
fi

# check_runtime <名稱> <鍵>
check_runtime() {
  local in_ci in_docker
  in_ci="$(sed '/^$/d' <<< "${ci_runtime[$2]:-}" | sort -u)"
  in_docker="$(sed '/^$/d' <<< "${docker_runtime[$2]:-}" | sort -u)"
  if [[ -z "$in_ci" || "$in_ci" == *$'\n'* || "$in_ci" != "$in_docker" ]]; then
    fail "$1不一致：workflow 為「${in_ci//$'\n'/、}」，Dockerfile 為「${in_docker//$'\n'/、}」"
  fi
}

check_runtime "Node 主版本" node
check_runtime "Python 次版本" python

[[ "$failed" -eq 0 ]] || exit 1
echo "版本固定檢查通過"
