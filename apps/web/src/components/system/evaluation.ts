import { ApiError, fetchEvaluationReport } from "../../api/client";
import type { EvaluationReport } from "../../api/types";

export type EvaluationResult =
  | { kind: "report"; report: EvaluationReport }
  | { kind: "prerequisite"; message: string };

/**
 * 管線未完成是預期狀態，轉成一般結果而非錯誤：
 * 如此會取代先前載入的分數，重新載入期間也不會再露出過期成績。
 */
export async function loadEvaluation(
  batchId: string,
  signal: AbortSignal,
): Promise<EvaluationResult> {
  try {
    return { kind: "report", report: await fetchEvaluationReport(batchId, signal) };
  } catch (cause) {
    if (cause instanceof ApiError && cause.code === "stage_prerequisite") {
      return { kind: "prerequisite", message: cause.message };
    }
    throw cause;
  }
}
