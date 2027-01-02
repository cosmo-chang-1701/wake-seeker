import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { afterAll, describe, expect, it } from "vitest";

import { DEFAULT_TILE_SOURCE, resolveTileSource } from "../src/components/map/tileSource";

const directory = dirname(fileURLToPath(import.meta.url));
const script = join(directory, "render-nginx-conf.mjs");
const config = join(directory, "..", "nginx.conf");
const work = mkdtempSync(join(tmpdir(), "render-nginx-conf-"));
const ATTRIBUTION = '&copy; <a href="https://tiles.example.org/">Example Tiles</a>';
const TEMPLATE_PATH = "/{z}/{x}/{y}.png";

afterAll(() => rmSync(work, { recursive: true, force: true }));

/** 以實際的命令列執行，結束碼與 stderr 才是建置階段看到的結果 */
function run(variables, input = config) {
  const env = { ...process.env };
  delete env.VITE_TILE_URL;
  delete env.VITE_TILE_ATTRIBUTION;
  return spawnSync(process.execPath, [script, input], {
    env: { ...env, ...variables },
    encoding: "utf8",
  });
}

const custom = (url) => run({ VITE_TILE_URL: url, VITE_TILE_ATTRIBUTION: ATTRIBUTION });

const cspLine = (source) =>
  `add_header Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: ${source}; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'" always;`;

describe("render-nginx-conf", () => {
  it.each([
    ["未設定", {}],
    ["設為空字串", { VITE_TILE_URL: "", VITE_TILE_ATTRIBUTION: "" }],
  ])("底圖變數%s時維持原本的 CSP", (_, variables) => {
    const result = run(variables);
    expect(result.status).toBe(0);
    expect(result.stdout.split("\n")).toContain(cspLine("https://tile.openstreetmap.org"));
    // 啟動時才代換的變數須原樣保留，且不可留下其他佔位符
    expect(result.stdout).toContain("${EXTRA_ALLOWED_HOSTS}");
    expect(result.stdout.match(/\$\{/g)).toHaveLength(1);
  });

  it("保留 /api/ws/events WebSocket 反向代理與四個上游轉發設定", () => {
    const result = run({});
    expect(result.status).toBe(0);
    expect(result.stdout).toContain("map $http_upgrade $connection_upgrade");
    expect(result.stdout).toContain("location = /api/ws/events");
    const wsMatch = result.stdout.match(/^[ \t]*location = \/api\/ws\/events\s*\{([^}]*)\}/m);
    expect(wsMatch).not.toBeNull();
    const wsBlock = wsMatch[1];
    for (const directive of [
      "proxy_http_version 1.1;",
      "proxy_set_header Upgrade $http_upgrade;",
      "proxy_set_header Connection $connection_upgrade;",
      "proxy_set_header Host $http_host;",
      "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
      "proxy_set_header X-Forwarded-Proto $scheme;",
      "proxy_pass $api_upstream;",
    ]) {
      expect(wsBlock).toContain(directive);
    }
    expect(result.stdout.match(/proxy_pass \$api_upstream;/g)).toHaveLength(4);
  });

  it.each([
    [`https://tiles.example.org${TEMPLATE_PATH}`, "https://tiles.example.org"],
    [`HTTPS://Tiles.Example.org:443${TEMPLATE_PATH}`, "https://tiles.example.org"],
    [`http://tiles.example.org:8081${TEMPLATE_PATH}?key=abc`, "http://tiles.example.org:8081"],
    [`http://localhost:9000${TEMPLATE_PATH}`, "http://localhost:9000"],
    [`https://{s}.tiles.example.org${TEMPLATE_PATH}`, "https://*.tiles.example.org"],
    [`https://{s}.example.org:8443/{z}/{x}/{y}{r}.png`, "https://*.example.org:8443"],
  ])("%s 只放行 %s", (url, source) => {
    const result = custom(url);
    expect(result.stderr).toBe("");
    expect(result.status).toBe(0);
    expect(result.stdout.split("\n")).toContain(cspLine(source));
  });

  it.each([
    ["相對路徑", `/tiles${TEMPLATE_PATH}`],
    ["省略協定", `//tiles.example.org${TEMPLATE_PATH}`],
    ["非 http 協定", `ftp://tiles.example.org${TEMPLATE_PATH}`],
    ["帳號密碼", `https://user:pass@tiles.example.org${TEMPLATE_PATH}`],
    ["缺少 {z}", "https://tiles.example.org/{x}/{y}.png"],
    ["缺少 {x}", "https://tiles.example.org/{z}/{y}.png"],
    ["缺少 {y}", "https://tiles.example.org/{z}/{x}.png"],
    ["萬用字元主機", `https://*${TEMPLATE_PATH}`],
    ["分號", `https://tiles.example.org;script-src${TEMPLATE_PATH}`],
    ["引號", `https://tiles.example.org"${TEMPLATE_PATH}`],
    ["空格", `https://tiles.example.org https:${TEMPLATE_PATH}`],
    ["nginx 變數", `https://$host${TEMPLATE_PATH}`],
    ["IPv6 位址", `https://[::1]${TEMPLATE_PATH}`],
    ["空白段落", `https://tiles..example.org${TEMPLATE_PATH}`],
    ["埠號不是數字", `https://tiles.example.org:abc${TEMPLATE_PATH}`],
    ["埠號超出範圍", `https://tiles.example.org:70000${TEMPLATE_PATH}`],
    ["{s} 在第二段", `https://tiles.{s}.example.org${TEMPLATE_PATH}`],
    ["{s} 只是第一段的一部分", `https://mt{s}.example.org${TEMPLATE_PATH}`],
    ["主機只有 {s}", `https://{s}${TEMPLATE_PATH}`],
    ["{s} 之後只剩一段", `https://{s}.org${TEMPLATE_PATH}`],
    ["{s} 之後只剩一段與結尾句點", `https://{s}.org.${TEMPLATE_PATH}`],
    ["{s} 在路徑", "https://tiles.example.org/{s}/{z}/{x}/{y}.png"],
    ["{s} 出現兩次", `https://{s}.{s}.example.org${TEMPLATE_PATH}`],
    ["{s} 接 IPv4 位址", `https://{s}.168.1.1${TEMPLATE_PATH}`],
    ["{s} 接完整 IPv4 位址", `https://{s}.192.168.1.1${TEMPLATE_PATH}`],
    ["{s} 接十六進位位址", `https://{s}.0x7f.0x1${TEMPLATE_PATH}`],
    ["{s} 接結尾為數字的主機", `https://{s}.tiles.example.1.${TEMPLATE_PATH}`],
  ])("拒絕%s", (_, url) => {
    const result = custom(url);
    expect(result.status).not.toBe(0);
    expect(result.stdout).toBe("");
    expect(result.stderr).toContain("render-nginx-conf: VITE_TILE_URL");
  });

  it.each(["{8f3a9c2b1d}", "{sk_live_4eC39H}", "{abcdefghijklmnopqrstuvwxyz}", "{a.b:c}"])(
    "拒絕 %s，但不把可能是金鑰的內容寫進錯誤訊息",
    (token) => {
      const result = custom(`https://tiles.example.org${TEMPLATE_PATH}?v=${token}`);
      expect(result.status).not.toBe(0);
      expect(result.stdout).toBe("");
      expect(result.stderr).toContain("含有不支援的變數");
      expect(result.stderr).not.toContain(token.slice(1, -1));
    },
  );

  it.each([
    ["網址", { VITE_TILE_URL: `https://tiles.example.org${TEMPLATE_PATH}` }],
    ["來源標示", { VITE_TILE_ATTRIBUTION: ATTRIBUTION }],
  ])("只設定%s時失敗", (_, variables) => {
    const result = run(variables);
    expect(result.status).not.toBe(0);
    expect(result.stdout).toBe("");
    expect(result.stderr).toContain("必須一起設定");
  });

  // 腳本與前端各自實作判斷（建置階段無法直接執行 .ts），以下確保兩者一致
  describe("與 tileSource.ts 一致", () => {
    const SUPPORTED_TOKENS = ["{z}", "{x}", "{y}", "{s}", "{r}"];
    const UNSUPPORTED_TOKENS = ["{apikey}", "{-y}", "{ z }", "{Z}", "{quadkey}", "{}"];

    it("預設底圖的來源相同", () => {
      const { origin } = new URL(DEFAULT_TILE_SOURCE.url);
      expect(run({}).stdout.split("\n")).toContain(cspLine(origin));
    });

    it("兩者都接受支援的變數", () => {
      const url = "https://{s}.tiles.example.org/{z}/{x}/{y}{r}.png";
      expect(SUPPORTED_TOKENS.filter((token) => !url.includes(token))).toEqual([]);
      expect(custom(url).status).toBe(0);
      expect(resolveTileSource(url, ATTRIBUTION).url).toBe(url);
    });

    it.each(UNSUPPORTED_TOKENS)("兩者都拒絕 %s", (token) => {
      const url = `https://tiles.example.org${TEMPLATE_PATH}?v=${token}`;
      const result = custom(url);
      expect(result.status).not.toBe(0);
      expect(result.stderr).toContain("含有不支援的變數");
      expect(resolveTileSource(url, ATTRIBUTION)).toEqual(DEFAULT_TILE_SOURCE);
    });

    it.each(["{apikey}", "{-y}", "{ z }"])("錯誤訊息指出變數名稱 %s", (token) => {
      const result = custom(`https://tiles.example.org${TEMPLATE_PATH}?v=${token}`);
      expect(result.stderr).toContain(`不支援的變數 ${token}`);
    });
  });

  it.each([
    ["沒有", "server {}\n"],
    ["有兩個", "${TILE_IMG_SOURCE} ${TILE_IMG_SOURCE}\n"],
  ])("範本%s佔位符時失敗", (name, content) => {
    const input = join(work, `${name}.conf`);
    writeFileSync(input, content);
    const result = run({}, input);
    expect(result.status).not.toBe(0);
    expect(result.stdout).toBe("");
    expect(result.stderr).toContain("恰好出現一次");
  });
});
