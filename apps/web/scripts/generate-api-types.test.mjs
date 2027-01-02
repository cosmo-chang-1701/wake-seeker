import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { generateApiTypes } from "./generate-api-types.mjs";

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = join(SCRIPT_DIR, "..", "..", "..");
const SCRIPT_PATH = join(SCRIPT_DIR, "generate-api-types.mjs");
const OPENAPI_PATH = join(SCRIPT_DIR, "..", "..", "api", "openapi.json");
const GENERATED_PATH = join(SCRIPT_DIR, "..", "src", "api", "schema.generated.ts");

function makeSpec(overrides = {}) {
  return {
    openapi: "3.1.0",
    components: {
      schemas: {
        Sample: {
          type: "object",
          properties: {
            id: { type: "string" },
          },
          required: ["id"],
        },
        ...(overrides.schemas ?? {}),
      },
    },
    paths: overrides.paths ?? {
      "/api/sample": {
        get: {
          responses: {
            200: {
              content: {
                "application/json": {
                  schema: { $ref: "#/components/schemas/Sample" },
                },
              },
            },
          },
        },
      },
    },
  };
}

describe("generate-api-types", () => {
  it("產出檔與 apps/api/openapi.json 保持一致（自 repo 根目錄執行 --check）", () => {
    const result = spawnSync(process.execPath, [SCRIPT_PATH, "--check"], {
      cwd: REPO_ROOT,
      encoding: "utf8",
    });
    expect(result.stderr).toBe("");
    expect(result.status).toBe(0);

    const spec = JSON.parse(readFileSync(OPENAPI_PATH, "utf8"));
    const current = readFileSync(GENERATED_PATH, "utf8");
    expect(generateApiTypes(spec)).toBe(current);
  });

  it("拒絕不支援的命令列參數", () => {
    const result = spawnSync(process.execPath, [SCRIPT_PATH, "--unknown"], {
      cwd: REPO_ROOT,
      encoding: "utf8",
    });
    expect(result.status).toBe(1);
    expect(result.stderr).toContain("不支援的參數");
  });

  it("將 propertyNames.enum 與 additionalProperties 轉為 Record<Enum, T>", () => {
    const spec = makeSpec({
      schemas: {
        Counts: {
          type: "object",
          propertyNames: { enum: ["alpha", "beta"] },
          additionalProperties: { type: "integer" },
        },
      },
    });
    const output = generateApiTypes(spec);
    expect(output).toContain('Counts: Record<"alpha" | "beta", number>;');
  });

  it("propertyNames 搭配 required 時拋出例外，不靜默忽略", () => {
    const spec = makeSpec({
      schemas: {
        Counts: {
          type: "object",
          propertyNames: { enum: ["alpha", "beta"] },
          additionalProperties: { type: "integer" },
          required: ["alpha"],
        },
      },
    });
    expect(() => generateApiTypes(spec)).toThrow(/required/);
  });

  it.each([
    ["allOf", { allOf: [{ $ref: "#/components/schemas/Sample" }] }],
    ["oneOf 缺少 discriminator", { oneOf: [{ $ref: "#/components/schemas/Sample" }] }],
    [
      "discriminator 缺少 oneOf",
      {
        discriminator: {
          propertyName: "kind",
          mapping: { a: "#/components/schemas/Sample" },
        },
      },
    ],
    [
      "anyOf 超過兩個成員",
      { anyOf: [{ type: "string" }, { type: "number" }, { type: "null" }] },
    ],
    ["anyOf 不是 nullable 聯集", { anyOf: [{ type: "string" }, { type: "number" }] }],
    ["additionalProperties 為 true", { type: "object", properties: {}, additionalProperties: true }],
    [
      "additionalProperties 缺少 propertyNames",
      { type: "object", additionalProperties: { type: "string" } },
    ],
    [
      "propertyNames 缺少 enum",
      {
        type: "object",
        propertyNames: { pattern: "^[a-z]+$" },
        additionalProperties: { type: "number" },
      },
    ],
    [
      "同時使用 properties 與 propertyNames",
      {
        type: "object",
        properties: { a: { type: "string" } },
        propertyNames: { enum: ["a"] },
        additionalProperties: { type: "string" },
      },
    ],
    ["陣列型別的 type", { type: ["string", "null"] }],
    ["未知的 type", { type: "tuple" }],
    ["一般 schema 含有 format", { type: "string", format: "date-time" }],
    ["非字串 enum", { enum: [1, 2] }],
    ["非字串 const", { const: 42 }],
    ["外部 $ref", { $ref: "https://example.org/schema.json" }],
    ["不存在的 $ref", { $ref: "#/components/schemas/Missing" }],
    [
      "required 指向不存在的欄位",
      {
        type: "object",
        properties: { id: { type: "string" } },
        required: ["id", "ghost"],
      },
    ],
    ["patternProperties", { type: "object", patternProperties: { "^x-": { type: "string" } } }],
    ["nullable 關鍵字", { type: "string", nullable: true }],
    ["if 條件語法", { type: "object", properties: {}, if: { required: ["a"] } }],
    ["enum 混用額外關鍵字", { type: "string", enum: ["a"], properties: { x: { type: "string" } } }],
    ["const 混用額外關鍵字", { type: "string", const: "a", properties: { x: { type: "string" } } }],
  ])("遇到不支援的 schema 語法「%s」時拋出例外", (_, badSchema) => {
    const spec = makeSpec({ schemas: { Bad: badSchema } });
    expect(() => generateApiTypes(spec)).toThrow();
  });

  it("遇到不支援的 OpenAPI 版本時拋出例外", () => {
    const spec = { ...makeSpec(), openapi: "3.0.3" };
    expect(() => generateApiTypes(spec)).toThrow(/3\.1\.x/);
  });

  it("遇到不支援的參數位置時拋出例外", () => {
    const spec = makeSpec({
      paths: {
        "/api/sample": {
          get: {
            parameters: [{ name: "X-Custom", in: "header", schema: { type: "string" } }],
            responses: {
              200: {
                content: {
                  "application/json": { schema: { $ref: "#/components/schemas/Sample" } },
                },
              },
            },
          },
        },
      },
    });
    expect(() => generateApiTypes(spec)).toThrow(/header/);
  });

  it("遇到不支援的 requestBody content type 或非必填 requestBody 時拋出例外", () => {
    const spec = makeSpec({
      paths: {
        "/api/sample": {
          post: {
            requestBody: {
              required: true,
              content: {
                "multipart/form-data": { schema: { type: "string" } },
              },
            },
            responses: {
              200: {
                content: {
                  "application/json": { schema: { $ref: "#/components/schemas/Sample" } },
                },
              },
            },
          },
        },
      },
    });
    expect(() => generateApiTypes(spec)).toThrow(/multipart\/form-data/);

    const optionalBodySpec = makeSpec({
      paths: {
        "/api/sample": {
          post: {
            requestBody: {
              content: {
                "application/json": { schema: { $ref: "#/components/schemas/Sample" } },
              },
            },
            responses: {
              200: {
                content: {
                  "application/json": { schema: { $ref: "#/components/schemas/Sample" } },
                },
              },
            },
          },
        },
      },
    });
    expect(() => generateApiTypes(optionalBodySpec)).toThrow(/required: true/);
  });

  it("遇到不支援的回應 content type 或多個 2xx 回應時拋出例外", () => {
    const textSpec = makeSpec({
      paths: {
        "/api/sample": {
          get: {
            responses: {
              200: { content: { "text/plain": { schema: { type: "string" } } } },
            },
          },
        },
      },
    });
    expect(() => generateApiTypes(textSpec)).toThrow(/application\/json/);

    const multi2xxSpec = makeSpec({
      paths: {
        "/api/sample": {
          get: {
            responses: {
              200: {
                content: {
                  "application/json": { schema: { $ref: "#/components/schemas/Sample" } },
                },
              },
              201: {
                content: {
                  "application/json": { schema: { $ref: "#/components/schemas/Sample" } },
                },
              },
            },
          },
        },
      },
    });
    expect(() => generateApiTypes(multi2xxSpec)).toThrow(/2xx/);
  });
});
