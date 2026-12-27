import type {
  ApiErrorBody,
  Detection,
  DetectionQuery,
  DispositionRequest,
  DispositionResult,
  EventDetail,
  EventQuery,
  EventSummary,
  ItemList,
  TrackQuery,
  Vessel,
  VesselTrack,
} from "./types";

export class ApiError extends Error {
  /** HTTP 狀態碼；未收到回應時為 0 */
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

type QueryValues = Record<string, string | number | boolean | undefined>;

function withQuery(path: string, query: QueryValues): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(query)) {
    // 未設定的篩選條件不送出，避免後端把空字串當成條件值
    if (value !== undefined && value !== "") {
      params.set(name, String(value));
    }
  }
  const search = params.toString();
  return search === "" ? path : `${path}?${search}`;
}

function isErrorBody(body: unknown): body is ApiErrorBody {
  if (typeof body !== "object" || body === null || !("error" in body)) {
    return false;
  }
  const { error } = body;
  return (
    typeof error === "object" &&
    error !== null &&
    "code" in error &&
    typeof error.code === "string" &&
    "message" in error &&
    typeof error.message === "string"
  );
}

async function request<T>(path: string, init: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch (cause) {
    // 主動取消不是錯誤，原樣拋出讓呼叫端辨識
    if (init.signal?.aborted) {
      throw cause;
    }
    throw new ApiError(0, "network_error", "無法連線到伺服器，請確認網路與服務狀態。");
  }

  let body: unknown;
  try {
    body = await response.json();
  } catch (cause) {
    if (init.signal?.aborted) {
      throw cause;
    }
    throw new ApiError(
      response.status,
      "invalid_response",
      `伺服器回應格式無法解讀（HTTP ${response.status}）。`,
    );
  }

  if (!response.ok) {
    if (isErrorBody(body)) {
      throw new ApiError(response.status, body.error.code, body.error.message);
    }
    throw new ApiError(response.status, "invalid_response", `請求失敗（HTTP ${response.status}）。`);
  }
  return body as T;
}

function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  return request<T>(path, { signal, headers: { Accept: "application/json" } });
}

export function fetchVessels(signal?: AbortSignal): Promise<ItemList<Vessel>> {
  return get("/api/vessels", signal);
}

export function fetchVesselTrack(
  mmsi: string,
  query: TrackQuery = {},
  signal?: AbortSignal,
): Promise<VesselTrack> {
  return get(withQuery(`/api/vessels/${encodeURIComponent(mmsi)}/track`, { ...query }), signal);
}

export function fetchDetections(
  query: DetectionQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<Detection>> {
  return get(withQuery("/api/detections", { ...query }), signal);
}

export function fetchEvents(
  query: EventQuery = {},
  signal?: AbortSignal,
): Promise<ItemList<EventSummary>> {
  return get(withQuery("/api/events", { ...query }), signal);
}

export function fetchEventDetail(eventId: string, signal?: AbortSignal): Promise<EventDetail> {
  return get(`/api/events/${encodeURIComponent(eventId)}`, signal);
}

export function submitDisposition(
  eventId: string,
  disposition: DispositionRequest,
  signal?: AbortSignal,
): Promise<DispositionResult> {
  return request(`/api/events/${encodeURIComponent(eventId)}/disposition`, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify(disposition),
    signal,
  });
}
