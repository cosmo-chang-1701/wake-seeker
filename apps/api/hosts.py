"""Host 標頭白名單。

本系統沒有登入機制。惡意網站把自己的網域改解析到 127.0.0.1（DNS rebinding）後，瀏覽器會視為同源、
不送 preflight，故必須拒絕不認得的 Host。非 Docker 的啟動方式沒有 nginx 擋在前面，API 需自行檢查。
"""

import ipaddress
import os
import re

from starlette.types import ASGIApp, Receive, Scope, Send

from api.errors import error_response

# 須與 apps/web/nginx.conf 的 server_name 一致。/api 的 Host 以此處的檢查為準：nginx 依去掉結尾句點的
# 名稱或 absolute-form 請求行選擇 server，可能放行本檢查拒絕的 Host
DEFAULT_ALLOWED_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]"})

# DNS 規定單一標籤最多 63 字元、整個名稱最多 253 字元
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_MAX_HOSTNAME_LENGTH = 253
# IPv4 位址的寫法也符合此式
_HOSTNAME = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")
_HOST_HEADER = re.compile(r"(?P<name>\[[^\[\]]*\]|[^:\[\]]*)(?::[0-9]*)?")


def allowed_hosts_from_env() -> frozenset[str]:
    """預設名稱加上 EXTRA_ALLOWED_HOSTS；有不合法的值即拋出 ValueError。

    同一字串也會代入 nginx 的 server_name，萬用字元、正規表示式或分號會放寬或破壞其設定，
    因此只接受單純的主機名稱與位址，寧可無法啟動也不略過。
    """
    extra = os.environ.get("EXTRA_ALLOWED_HOSTS", "").split()
    for value in extra:
        problem = _extra_host_problem(value)
        if problem is not None:
            raise ValueError(f"EXTRA_ALLOWED_HOSTS 含有不合法的值 {value!r}：{problem}")
    return DEFAULT_ALLOWED_HOSTS | {value.lower() for value in extra}


def _extra_host_problem(value: str) -> str | None:
    """回傳不接受該值的原因；合法時回傳 None。"""
    unsupported = "僅接受主機名稱、IPv4 位址或加方括號的 IPv6 位址（不含埠號），多個值以空格分隔"
    # 先擋非 ASCII：部分字元轉小寫後會變成英文字母而通過比對
    if not value.isascii():
        return unsupported
    name = value.lower()
    if not (name.startswith("[") and name.endswith("]")):
        if len(name) > _MAX_HOSTNAME_LENGTH or _HOSTNAME.fullmatch(name) is None:
            return unsupported
        # 最後一段是數字時瀏覽器視為 IPv4 並改寫成標準寫法，其他寫法永遠不會相符
        if name.rsplit(".", 1)[-1].isdigit() and not _is_canonical_ipv4(name):
            return "最後一段是數字時，必須是標準寫法的 IPv4 位址"
        return None
    address = name[1:-1]
    # ipaddress 接受 %zone 寫法，但瀏覽器送出的 Host 不會帶
    if "%" in address:
        return unsupported
    try:
        canonical = _browser_form(ipaddress.IPv6Address(address))
    except ValueError:
        return unsupported
    # 瀏覽器一律送出標準寫法，比對又是逐字進行，其他寫法永遠不會相符
    if address != canonical:
        return f"IPv6 位址需使用標準寫法 [{canonical}]"
    return None


def _is_canonical_ipv4(name: str) -> bool:
    try:
        return str(ipaddress.IPv4Address(name)) == name
    except ValueError:
        return False


def _browser_form(address: ipaddress.IPv6Address) -> str:
    """瀏覽器放進 Host 的寫法（WHATWG URL）。"""
    mapped = address.ipv4_mapped
    if mapped is None:
        return address.compressed
    # 瀏覽器一律用十六進位；Python 依版本可能把 IPv4-mapped 位址寫成點分十進位
    high, low = divmod(int(mapped), 0x10000)
    return f"::ffff:{high:x}:{low:x}"


def _host_name(scope: Scope) -> str | None:
    """Host 標頭去掉埠號後的小寫名稱；缺少、重複或格式不符時回傳 None。

    實際執行時，h11（uvicorn）與 nginx 對 HTTP/1.1 缺少 Host 或重複 Host 的請求會先回它們自己的
    400，不會走到本專案的錯誤格式；此處的判斷是其他伺服器或 HTTP 版本的保底。
    """
    values: list[bytes] = [value for name, value in scope["headers"] if name == b"host"]
    if len(values) != 1:
        return None
    match = _HOST_HEADER.fullmatch(values[0].decode("latin-1").lower())
    return None if match is None else match["name"]


class HostGuardMiddleware:
    """在讀取請求內容與路由之前拒絕不在白名單的 Host。"""

    def __init__(self, app: ASGIApp, allowed_hosts: frozenset[str]) -> None:
        self._app = app
        self._allowed_hosts = allowed_hosts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # 只有 lifespan 沒有 Host 可檢查，其他類型的連線一律比對
        if scope["type"] == "lifespan" or _host_name(scope) in self._allowed_hosts:
            await self._app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            # 接受前就關閉，伺服器會以 403 拒絕交握；1008 表示違反政策
            await send({"type": "websocket.close", "code": 1008})
            return
        # 訊息不回顯收到的 Host；須與 apps/web/nginx.conf 的同一錯誤一致
        response = error_response(400, "host_not_allowed", "不允許以此主機名稱存取本服務")
        await response(scope, receive, send)
