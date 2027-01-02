// 由後端 OpenAPI 規格（apps/api/openapi.json）產生前端型別契約檔（src/api/schema.generated.ts）。
// 用法：node apps/web/scripts/generate-api-types.mjs [--check]
// 使用 .mjs 而非 TypeScript：開發機與建置環境的 Node 版本未必能直接執行 .ts。
// 僅支援目前 OpenAPI 規格實際用到的 JSON Schema 子集；遇到未支援語法立即失敗，
// 避免靜默退化成寬鬆型別而失去契約檢查的效果。
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));
const OPENAPI_PATH = join(SCRIPT_DIR, "..", "..", "api", "openapi.json");
const OUTPUT_PATH = join(SCRIPT_DIR, "..", "src", "api", "schema.generated.ts");

const SCHEMA_REF_PREFIX = "#/components/schemas/";
const HTTP_METHODS = new Set(["get", "post", "put", "patch", "delete", "head", "options"]);
const SUPPORTED_PARAM_LOCATIONS = new Set(["query", "path"]);
const PRIMITIVE_TYPES = new Map([
  ["string", "string"],
  ["number", "number"],
  ["integer", "number"],
  ["boolean", "boolean"],
  ["null", "null"],
]);
const METADATA_KEYWORDS = new Set([
  "title",
  "description",
  "default",
  "pattern",
  "minLength",
  "maxLength",
  "minItems",
  "maxItems",
  "maximum",
  "minimum",
]);
const ALLOWED_SCHEMA_KEYWORDS = new Set([
  ...METADATA_KEYWORDS,
  "$ref",
  "type",
  "enum",
  "const",
  "items",
  "properties",
  "required",
  "additionalProperties",
  "propertyNames",
  "anyOf",
  "oneOf",
  "discriminator",
]);
const ALLOWED_DISCRIMINATOR_KEYS = new Set(["propertyName", "mapping"]);
const IDENTIFIER_PATTERN = /^[A-Za-z_$][A-Za-z0-9_$]*$/;

function compareAscii(a, b) {
  if (a < b) {
    return -1;
  }
  if (a > b) {
    return 1;
  }
  return 0;
}

function isPlainObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function formatPropertyKey(key) {
  return IDENTIFIER_PATTERN.test(key) ? key : JSON.stringify(key);
}

function assertOnlyKeys(obj, allowed, context) {
  for (const key of Object.keys(obj)) {
    if (!allowed.has(key)) {
      throw new Error(`${context} 含有不支援的關鍵字：${key}`);
    }
  }
}

function extractStringEnum(values, context) {
  if (!Array.isArray(values) || values.length === 0) {
    throw new Error(`${context}.enum 必須為非空字串陣列`);
  }
  for (const value of values) {
    if (typeof value !== "string") {
      throw new Error(`${context}.enum 僅支援字串，實際遇到 ${typeof value}`);
    }
  }
  return values.map((value) => JSON.stringify(value)).join(" | ");
}

function isNullSchema(schema) {
  if (!isPlainObject(schema) || schema.type !== "null") {
    return false;
  }
  for (const key of Object.keys(schema)) {
    if (key !== "type" && !METADATA_KEYWORDS.has(key)) {
      return false;
    }
  }
  return true;
}

function resolveSchemaRef(ref, knownSchemas, context) {
  if (typeof ref !== "string" || !ref.startsWith(SCHEMA_REF_PREFIX)) {
    throw new Error(`${context}.$ref 僅支援 ${SCHEMA_REF_PREFIX}*，實際為 ${String(ref)}`);
  }
  const schemaName = ref.slice(SCHEMA_REF_PREFIX.length);
  if (!knownSchemas.has(schemaName)) {
    throw new Error(`${context}.$ref 指向不存在的 schema：${ref}`);
  }
  return schemaName;
}

function renderOneOf(schema, knownSchemas, indent, context) {
  const { oneOf, discriminator } = schema;
  if (!Array.isArray(oneOf) || oneOf.length === 0) {
    throw new Error(`${context}.oneOf 必須為非空陣列`);
  }
  if (!isPlainObject(discriminator)) {
    throw new Error(`${context}.oneOf 必須搭配 discriminator`);
  }
  assertOnlyKeys(discriminator, ALLOWED_DISCRIMINATOR_KEYS, `${context}.discriminator`);
  if (typeof discriminator.propertyName !== "string" || discriminator.propertyName === "") {
    throw new Error(`${context}.discriminator.propertyName 必須為非空字串`);
  }
  if (!isPlainObject(discriminator.mapping)) {
    throw new Error(`${context}.discriminator.mapping 必須為物件`);
  }

  const mappedRefs = new Set();
  for (const [discValue, ref] of Object.entries(discriminator.mapping)) {
    resolveSchemaRef(ref, knownSchemas, `${context}.discriminator.mapping.${discValue}`);
    mappedRefs.add(ref);
  }

  const branchTypes = oneOf.map((branch, index) => {
    const branchContext = `${context}.oneOf[${index}]`;
    if (!isPlainObject(branch) || typeof branch.$ref !== "string") {
      throw new Error(`${branchContext} 僅支援 $ref 分支`);
    }
    assertOnlyKeys(branch, new Set(["$ref"]), branchContext);
    if (!mappedRefs.has(branch.$ref)) {
      throw new Error(`${branchContext} 的 $ref 未出現在 discriminator.mapping：${branch.$ref}`);
    }
    const schemaName = resolveSchemaRef(branch.$ref, knownSchemas, branchContext);
    return `ApiSchemas[${JSON.stringify(schemaName)}]`;
  });

  if (branchTypes.length !== mappedRefs.size) {
    throw new Error(`${context}.oneOf 與 discriminator.mapping 的分支數量不一致`);
  }
  void indent;
  return branchTypes.join(" | ");
}

function renderAnyOf(schema, knownSchemas, indent, context) {
  const { anyOf } = schema;
  if (!Array.isArray(anyOf) || anyOf.length !== 2) {
    throw new Error(`${context}.anyOf 僅支援兩成員的 nullable 聯集（[T, { type: "null" }]）`);
  }
  const nullCount = anyOf.filter((branch) => isNullSchema(branch)).length;
  if (nullCount !== 1) {
    throw new Error(`${context}.anyOf 必須恰好包含一個 { type: "null" } 成員`);
  }
  const nonNullIndex = isNullSchema(anyOf[0]) ? 1 : 0;
  const nonNullType = renderSchema(anyOf[nonNullIndex], knownSchemas, indent, `${context}.anyOf[${nonNullIndex}]`);
  return `${nonNullType} | null`;
}

function renderObjectSchema(schema, knownSchemas, indent, context) {
  const hasProperties = schema.properties !== undefined;
  const hasPropertyNames = schema.propertyNames !== undefined;
  const hasAdditionalProperties = schema.additionalProperties !== undefined;

  if (hasPropertyNames) {
    if (hasProperties) {
      throw new Error(`${context} 不支援同時使用 properties 與 propertyNames`);
    }
    // Record<Enum, T> 沒有必填概念；required 等關鍵字若被靜默忽略，產出型別會與 OpenAPI 不一致
    assertOnlyKeys(
      schema,
      new Set([...METADATA_KEYWORDS, "type", "additionalProperties", "propertyNames"]),
      context,
    );
    if (!hasAdditionalProperties || !isPlainObject(schema.additionalProperties)) {
      throw new Error(`${context}.propertyNames 必須搭配物件型別的 additionalProperties`);
    }
    if (!isPlainObject(schema.propertyNames)) {
      throw new Error(`${context}.propertyNames 必須為物件`);
    }
    assertOnlyKeys(
      schema.propertyNames,
      new Set([...METADATA_KEYWORDS, "enum"]),
      `${context}.propertyNames`,
    );
    const keyUnion = extractStringEnum(schema.propertyNames.enum, `${context}.propertyNames`);
    const valueType = renderSchema(
      schema.additionalProperties,
      knownSchemas,
      indent,
      `${context}.additionalProperties`,
    );
    return `Record<${keyUnion}, ${valueType}>`;
  }

  if (hasAdditionalProperties && schema.additionalProperties !== false) {
    throw new Error(`${context}.additionalProperties 僅支援 false 或搭配 propertyNames.enum`);
  }

  if (!hasProperties || !isPlainObject(schema.properties)) {
    throw new Error(`${context} 的 object schema 必須定義 properties 或 propertyNames.enum`);
  }

  const requiredSet = new Set();
  if (schema.required !== undefined) {
    if (!Array.isArray(schema.required)) {
      throw new Error(`${context}.required 必須為字串陣列`);
    }
    for (const key of schema.required) {
      if (typeof key !== "string" || !Object.hasOwn(schema.properties, key)) {
        throw new Error(`${context}.required 含有不存在於 properties 的欄位：${String(key)}`);
      }
      requiredSet.add(key);
    }
  }

  const entries = Object.keys(schema.properties).sort(compareAscii);
  if (entries.length === 0) {
    return "Record<string, never>";
  }
  const innerIndent = `${indent}  `;
  const lines = entries.map((key) => {
    const optionalMark = requiredSet.has(key) ? "" : "?";
    const propType = renderSchema(
      schema.properties[key],
      knownSchemas,
      innerIndent,
      `${context}.properties.${key}`,
    );
    return `${innerIndent}${formatPropertyKey(key)}${optionalMark}: ${propType};`;
  });
  return `{\n${lines.join("\n")}\n${indent}}`;
}

function renderSchema(schema, knownSchemas, indent, context) {
  if (!isPlainObject(schema)) {
    throw new Error(`${context} 必須為 JSON Schema 物件`);
  }
  assertOnlyKeys(schema, ALLOWED_SCHEMA_KEYWORDS, context);

  if (schema.$ref !== undefined) {
    assertOnlyKeys(schema, new Set([...METADATA_KEYWORDS, "$ref"]), context);
    const schemaName = resolveSchemaRef(schema.$ref, knownSchemas, context);
    return `ApiSchemas[${JSON.stringify(schemaName)}]`;
  }

  if (schema.oneOf !== undefined) {
    assertOnlyKeys(schema, new Set([...METADATA_KEYWORDS, "oneOf", "discriminator"]), context);
    return renderOneOf(schema, knownSchemas, indent, context);
  }
  if (schema.discriminator !== undefined) {
    throw new Error(`${context}.discriminator 必須搭配 oneOf`);
  }

  if (schema.anyOf !== undefined) {
    assertOnlyKeys(schema, new Set([...METADATA_KEYWORDS, "anyOf"]), context);
    return renderAnyOf(schema, knownSchemas, indent, context);
  }

  if (schema.const !== undefined) {
    assertOnlyKeys(schema, new Set([...METADATA_KEYWORDS, "type", "const"]), context);
    if (typeof schema.const !== "string") {
      throw new Error(`${context}.const 僅支援字串，實際遇到 ${typeof schema.const}`);
    }
    if (schema.type !== undefined && schema.type !== "string") {
      throw new Error(`${context}.const 的 type 必須為 string，實際為 ${String(schema.type)}`);
    }
    return JSON.stringify(schema.const);
  }

  if (schema.enum !== undefined) {
    assertOnlyKeys(schema, new Set([...METADATA_KEYWORDS, "type", "enum"]), context);
    if (schema.type !== undefined && schema.type !== "string") {
      throw new Error(`${context}.enum 的 type 必須為 string，實際為 ${String(schema.type)}`);
    }
    return extractStringEnum(schema.enum, context);
  }

  if (typeof schema.type !== "string") {
    throw new Error(`${context} 缺少受支援的 type、$ref、anyOf、oneOf、const 或 enum`);
  }

  const primitive = PRIMITIVE_TYPES.get(schema.type);
  if (primitive !== undefined) {
    assertOnlyKeys(schema, new Set([...METADATA_KEYWORDS, "type"]), context);
    return primitive;
  }

  if (schema.type === "array") {
    assertOnlyKeys(schema, new Set([...METADATA_KEYWORDS, "type", "items"]), context);
    if (!isPlainObject(schema.items)) {
      throw new Error(`${context}.items 必須為 JSON Schema 物件`);
    }
    const itemType = renderSchema(schema.items, knownSchemas, indent, `${context}.items`);
    return `Array<${itemType}>`;
  }

  if (schema.type === "object") {
    assertOnlyKeys(
      schema,
      new Set([
        ...METADATA_KEYWORDS,
        "type",
        "properties",
        "required",
        "additionalProperties",
        "propertyNames",
      ]),
      context,
    );
    return renderObjectSchema(schema, knownSchemas, indent, context);
  }

  throw new Error(`${context} 含有不支援的 type：${schema.type}`);
}

function renderQueryType(parameters, knownSchemas, indent, context) {
  const queryParams = [];
  for (const param of parameters) {
    if (!isPlainObject(param) || typeof param.in !== "string") {
      throw new Error(`${context} 含有無效的參數定義`);
    }
    if (!SUPPORTED_PARAM_LOCATIONS.has(param.in)) {
      throw new Error(`${context} 含有不支援的參數位置：${param.in}`);
    }
    if (param.in === "query") {
      queryParams.push(param);
    }
  }
  if (queryParams.length === 0) {
    return "never";
  }

  queryParams.sort((a, b) => compareAscii(String(a.name), String(b.name)));
  const innerIndent = `${indent}  `;
  const lines = queryParams.map((param) => {
    if (typeof param.name !== "string" || param.name === "") {
      throw new Error(`${context} 含有缺少名稱的 query 參數`);
    }
    const optionalMark = param.required === true ? "" : "?";
    const paramType = renderSchema(
      param.schema,
      knownSchemas,
      innerIndent,
      `${context}.query.${param.name}`,
    );
    return `${innerIndent}${formatPropertyKey(param.name)}${optionalMark}: ${paramType};`;
  });
  return `{\n${lines.join("\n")}\n${indent}}`;
}

function renderBodyType(requestBody, knownSchemas, indent, context) {
  if (requestBody === undefined) {
    return "never";
  }
  if (!isPlainObject(requestBody) || !isPlainObject(requestBody.content)) {
    throw new Error(`${context}.requestBody 缺少 content`);
  }
  if (requestBody.required !== true) {
    throw new Error(`${context}.requestBody 目前僅支援 required: true`);
  }
  const contentTypes = Object.keys(requestBody.content);
  if (contentTypes.length !== 1) {
    throw new Error(`${context}.requestBody 僅支援單一 content type，實際為 ${contentTypes.join(", ")}`);
  }
  const [contentType] = contentTypes;
  const media = requestBody.content[contentType];
  if (!isPlainObject(media) || !isPlainObject(media.schema)) {
    throw new Error(`${context}.requestBody.content.${contentType} 缺少 schema`);
  }

  if (contentType === "application/json") {
    return renderSchema(media.schema, knownSchemas, indent, `${context}.body`);
  }

  // 上傳批次端點使用 NDJSON 二進位串流；不將 format: binary 擴展到一般 JSON schema。
  if (
    contentType === "application/x-ndjson" &&
    media.schema.type === "string" &&
    media.schema.format === "binary" &&
    Object.keys(media.schema).every((key) => key === "type" || key === "format" || METADATA_KEYWORDS.has(key))
  ) {
    return "string";
  }

  throw new Error(`${context}.requestBody 含有不支援的 content type：${contentType}`);
}

function renderResponseType(responses, knownSchemas, indent, context) {
  if (!isPlainObject(responses)) {
    throw new Error(`${context} 缺少 responses`);
  }
  const successCodes = Object.keys(responses).filter((code) => /^2\d\d$/.test(code));
  if (successCodes.length !== 1) {
    throw new Error(`${context} 必須恰好有一個 2xx 回應，實際為：${successCodes.join(", ") || "無"}`);
  }
  const [statusCode] = successCodes;
  const response = responses[statusCode];
  if (!isPlainObject(response) || !isPlainObject(response.content)) {
    throw new Error(`${context}.responses.${statusCode} 缺少 content`);
  }
  const contentTypes = Object.keys(response.content);
  if (contentTypes.length !== 1 || contentTypes[0] !== "application/json") {
    throw new Error(
      `${context}.responses.${statusCode} 僅支援 application/json，實際為：${contentTypes.join(", ")}`,
    );
  }
  const media = response.content["application/json"];
  if (!isPlainObject(media) || !isPlainObject(media.schema)) {
    throw new Error(`${context}.responses.${statusCode}.content.application/json 缺少 schema`);
  }
  return renderSchema(media.schema, knownSchemas, indent, `${context}.response.${statusCode}`);
}

/** 將 OpenAPI 3.1 物件轉成 TypeScript 契約原始碼。 */
export function generateApiTypes(spec) {
  if (!isPlainObject(spec)) {
    throw new Error("OpenAPI 規格必須為 JSON 物件");
  }
  if (typeof spec.openapi !== "string" || !spec.openapi.startsWith("3.1.")) {
    throw new Error(`僅支援 OpenAPI 3.1.x，實際版本為 ${String(spec.openapi)}`);
  }
  if (!isPlainObject(spec.components) || !isPlainObject(spec.components.schemas)) {
    throw new Error("OpenAPI 規格缺少 components.schemas");
  }
  if (!isPlainObject(spec.paths)) {
    throw new Error("OpenAPI 規格缺少 paths");
  }

  const schemaNames = Object.keys(spec.components.schemas).sort(compareAscii);
  const knownSchemas = new Set(schemaNames);

  const schemaLines = schemaNames.map((name) => {
    const rendered = renderSchema(
      spec.components.schemas[name],
      knownSchemas,
      "  ",
      `components.schemas.${name}`,
    );
    return `  ${formatPropertyKey(name)}: ${rendered};`;
  });

  const operations = [];
  for (const path of Object.keys(spec.paths).sort(compareAscii)) {
    const pathItem = spec.paths[path];
    if (!isPlainObject(pathItem)) {
      throw new Error(`paths.${path} 必須為物件`);
    }
    for (const method of Object.keys(pathItem).sort(compareAscii)) {
      if (!HTTP_METHODS.has(method)) {
        throw new Error(`paths.${path} 含有不支援的 HTTP 方法：${method}`);
      }
      const operation = pathItem[method];
      if (!isPlainObject(operation)) {
        throw new Error(`paths.${path}.${method} 必須為物件`);
      }
      const key = `${method.toUpperCase()} ${path}`;
      const parameters = operation.parameters ?? [];
      if (!Array.isArray(parameters)) {
        throw new Error(`${key}.parameters 必須為陣列`);
      }
      const queryType = renderQueryType(parameters, knownSchemas, "    ", key);
      const bodyType = renderBodyType(operation.requestBody, knownSchemas, "    ", key);
      const responseType = renderResponseType(operation.responses, knownSchemas, "    ", key);
      operations.push(
        [
          `  ${JSON.stringify(key)}: {`,
          `    query: ${queryType};`,
          `    body: ${bodyType};`,
          `    response: ${responseType};`,
          "  };",
        ].join("\n"),
      );
    }
  }

  return [
    "// 此檔案由 apps/web/scripts/generate-api-types.mjs 依 apps/api/openapi.json 自動產生。",
    "// 請勿手動編輯；後端 schema 變更後請執行 npm --prefix apps/web run generate:api。",
    "",
    "export interface ApiSchemas {",
    schemaLines.join("\n"),
    "}",
    "",
    "export interface ApiOperations {",
    operations.join("\n"),
    "}",
    "",
  ].join("\n");
}

function runCli(argv) {
  let checkOnly = false;
  if (argv.length === 1 && argv[0] === "--check") {
    checkOnly = true;
  } else if (argv.length > 0) {
    throw new Error(`不支援的參數：${argv.join(" ")}（用法：node generate-api-types.mjs [--check]）`);
  }

  const spec = JSON.parse(readFileSync(OPENAPI_PATH, "utf8"));
  const generated = generateApiTypes(spec);

  if (checkOnly) {
    let current;
    try {
      current = readFileSync(OUTPUT_PATH, "utf8");
    } catch {
      throw new Error(
        "找不到 src/api/schema.generated.ts；請先執行 npm --prefix apps/web run generate:api",
      );
    }
    if (current !== generated) {
      throw new Error(
        "src/api/schema.generated.ts 與 apps/api/openapi.json 不一致；請執行 npm --prefix apps/web run generate:api",
      );
    }
    return;
  }

  writeFileSync(OUTPUT_PATH, generated, "utf8");
}

const isMainModule =
  process.argv[1] !== undefined && resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isMainModule) {
  try {
    runCli(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`generate-api-types: ${error instanceof Error ? error.message : error}\n`);
    process.exitCode = 1;
  }
}
