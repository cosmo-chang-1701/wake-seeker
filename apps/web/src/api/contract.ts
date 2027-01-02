// 僅包含型別斷言，不產生執行期程式碼。
// 驗證 src/api/client.ts 與 src/api/types.ts 對齊後端 OpenAPI 產生檔（schema.generated.ts）；
// 若後端改欄位、改為可空、增刪選填欄位、改動 readonly、擴充回應列舉或出現 any，
// typecheck 必須立即失敗直到 types.ts 同步更新。
import type {
  fetchBatches,
  fetchDashboardSummary,
  fetchDetections,
  fetchEvaluationReport,
  fetchEventCorrelations,
  fetchEventDetail,
  fetchEventDisposition,
  fetchEventEvidence,
  fetchEvents,
  fetchModels,
  fetchPipelineRuns,
  fetchQualityReport,
  fetchQuarantine,
  fetchStations,
  fetchVesselTrack,
  fetchVessels,
  runPipeline,
  submitDisposition,
} from "./client";
import type { ApiOperations, ApiSchemas } from "./schema.generated";
import type { ApiErrorBody } from "./types";

type IsAny<T> = 0 extends 1 & T ? true : false;
type IsNever<T> = [T] extends [never] ? true : false;

/** 將介面繼承、交集與 Record<K, V> 展開為等價物件型別，同時保留 readonly、選填與 any。 */
type DeepSimplify<T> = IsAny<T> extends true
  ? T
  : T extends (...args: never[]) => unknown
    ? T
    : T extends readonly unknown[]
      ? T extends unknown[]
        ? Array<DeepSimplify<T[number]>>
        : ReadonlyArray<DeepSimplify<T[number]>>
      : T extends object
        ? { [K in keyof T]: DeepSimplify<T[K]> }
        : T;

type ExactEquals<A, B> = (<T>() => T extends A ? 1 : 2) extends <T>() => T extends B ? 1 : 2
  ? true
  : false;

type StrictEquals<A, B> = ExactEquals<DeepSimplify<A>, DeepSimplify<B>>;

type HasAnyProperty<T> = true extends {
  [K in keyof T]: IsAny<T[K]>;
}[keyof T]
  ? true
  : false;

/** 驗證輸入物件（query / body）不含 any、不為 vacuous never、無多餘或改名鍵值，且可被操作接受。 */
type IsInputAssignable<Actual, Expected> = IsAny<Actual> extends true
  ? false
  : IsAny<Expected> extends true
    ? false
    : IsNever<Actual> extends true
      ? false
      : IsNever<Expected> extends true
        ? false
        : HasAnyProperty<Actual> extends true
          ? false
          : HasAnyProperty<Expected> extends true
            ? false
            : [keyof Actual] extends [keyof Expected]
              ? [Actual] extends [Expected]
                ? true
                : false
              : false;

type AssertTrue<T extends true> = T;
type ExpectAllTrue<T extends Record<string, true>> = T;

type EmptyQuery = Record<never, never>;

type CheckQuery<K extends keyof ApiOperations, Contract> =
  IsAny<ApiOperations[K]["query"]> extends true
    ? false
    : Contract extends { query: infer Query }
      ? IsInputAssignable<Query, ApiOperations[K]["query"]>
      : [ApiOperations[K]["query"]] extends [never]
        ? true
        : [EmptyQuery] extends [ApiOperations[K]["query"]]
          ? true
          : false;

type CheckBody<K extends keyof ApiOperations, Contract> =
  IsAny<ApiOperations[K]["body"]> extends true
    ? false
    : Contract extends { body: infer Body }
      ? IsInputAssignable<Body, ApiOperations[K]["body"]>
      : [ApiOperations[K]["body"]] extends [never]
        ? true
        : false;

type ClientOperationContracts = {
  "GET /api/vessels": {
    response: Awaited<ReturnType<typeof fetchVessels>>;
  };
  "GET /api/vessels/{mmsi}/track": {
    response: Awaited<ReturnType<typeof fetchVesselTrack>>;
    query: NonNullable<Parameters<typeof fetchVesselTrack>[1]>;
  };
  "GET /api/detections": {
    response: Awaited<ReturnType<typeof fetchDetections>>;
    query: NonNullable<Parameters<typeof fetchDetections>[0]>;
  };
  "GET /api/events": {
    response: Awaited<ReturnType<typeof fetchEvents>>;
    query: NonNullable<Parameters<typeof fetchEvents>[0]>;
  };
  "GET /api/events/{event_id}": {
    response: Awaited<ReturnType<typeof fetchEventDetail>>;
  };
  "GET /api/events/{event_id}/correlations": {
    response: Awaited<ReturnType<typeof fetchEventCorrelations>>;
    query: { offset: Parameters<typeof fetchEventCorrelations>[1] };
  };
  "GET /api/events/{event_id}/evidence": {
    response: Awaited<ReturnType<typeof fetchEventEvidence>>;
    query: { offset: Parameters<typeof fetchEventEvidence>[1] };
  };
  "GET /api/events/{event_id}/dispositions/{disposition_id}": {
    response: Awaited<ReturnType<typeof fetchEventDisposition>>;
  };
  "POST /api/events/{event_id}/disposition": {
    response: Awaited<ReturnType<typeof submitDisposition>>;
    body: Parameters<typeof submitDisposition>[1];
  };
  "GET /api/dashboard/summary": {
    response: Awaited<ReturnType<typeof fetchDashboardSummary>>;
  };
  "GET /api/stations": {
    response: Awaited<ReturnType<typeof fetchStations>>;
  };
  "GET /api/models": {
    response: Awaited<ReturnType<typeof fetchModels>>;
  };
  "GET /api/batches": {
    response: Awaited<ReturnType<typeof fetchBatches>>;
    query: NonNullable<Parameters<typeof fetchBatches>[0]>;
  };
  "GET /api/pipeline/runs": {
    response: Awaited<ReturnType<typeof fetchPipelineRuns>>;
    query: NonNullable<Parameters<typeof fetchPipelineRuns>[0]>;
  };
  "POST /api/pipeline/run": {
    response: Awaited<ReturnType<typeof runPipeline>>;
    body: {
      batch_id: Parameters<typeof runPipeline>[0];
      stage: Parameters<typeof runPipeline>[1];
    };
  };
  "GET /api/quality/report": {
    response: Awaited<ReturnType<typeof fetchQualityReport>>;
    query: { batch_id: Parameters<typeof fetchQualityReport>[0] };
  };
  "GET /api/quarantine": {
    response: Awaited<ReturnType<typeof fetchQuarantine>>;
    query: NonNullable<Parameters<typeof fetchQuarantine>[0]>;
  };
  "GET /api/evaluation/report": {
    response: Awaited<ReturnType<typeof fetchEvaluationReport>>;
    query: { batch_id: Parameters<typeof fetchEvaluationReport>[0] };
  };
};

/** 前端 UI 不呼叫的後端端點（批次上傳與容器探針）。 */
type UnusedOperations = "POST /api/ingest/batch" | "GET /healthz" | "GET /readyz";

export type ApiContractChecks = {
  responses: ExpectAllTrue<{
    [K in keyof ClientOperationContracts]: StrictEquals<
      ClientOperationContracts[K]["response"],
      ApiOperations[K]["response"]
    >;
  }>;
  queries: ExpectAllTrue<{
    [K in keyof ClientOperationContracts]: CheckQuery<K, ClientOperationContracts[K]>;
  }>;
  bodies: ExpectAllTrue<{
    [K in keyof ClientOperationContracts]: CheckBody<K, ClientOperationContracts[K]>;
  }>;
  allOperationsCovered: AssertTrue<
    ExactEquals<keyof ClientOperationContracts | UnusedOperations, keyof ApiOperations>
  >;
  noOperationOverlap: AssertTrue<
    ExactEquals<Extract<keyof ClientOperationContracts, UnusedOperations>, never>
  >;
  errorBody: AssertTrue<StrictEquals<ApiErrorBody, ApiSchemas["ErrorBody"]>>;
};
