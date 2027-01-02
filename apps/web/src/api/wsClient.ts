/**
 * M8 WebSocket 即時事件客戶端（WS /api/ws/events）。
 * 支援指數退避自動重連、ping/pong 心跳逾時偵測與資料時效中繼資料追蹤。
 */
import type { AisMode, FreshnessLayer } from "./types";

export type RealtimeEventType =
  | "heartbeat"
  | "situation_update"
  | "freshness_alert"
  | "workflow_update";

export interface RealtimeEventMessage {
  event_type: RealtimeEventType;
  timestamp: string;
  data_mode: AisMode;
  source: string;
  station: string | null;
  position_at: string | null;
  age_s: number | null;
  staleness_level: FreshnessLayer;
  payload_summary: string;
}

export type WsConnectionStatus =
  | "idle"
  | "connecting"
  | "connected"
  | "reconnecting"
  | "closed";

export interface WsFreshnessMetadata {
  lastEventType: RealtimeEventType | null;
  lastMessageAt: string | null;
  lastPositionAt: string | null;
  lastAgeS: number | null;
  lastStalenessLevel: FreshnessLayer | null;
  lastDataMode: AisMode | null;
  lastSource: string | null;
  lastStation: string | null;
  lastPayloadSummary: string | null;
}

export interface WsClientState {
  status: WsConnectionStatus;
  reconnectAttempt: number;
  freshness: WsFreshnessMetadata;
}

/** 與標準 WebSocket 相容之最小介面，便於離線單元測試注入假實作。 */
export interface WsSocketLike {
  readonly readyState: number;
  onopen: (() => void) | null;
  onmessage: ((event: { readonly data: unknown }) => void) | null;
  onerror: ((event: unknown) => void) | null;
  onclose: (() => void) | null;
  send(data: string): void;
  close(code?: number, reason?: string): void;
}

export type WsFactory = (url: string) => WsSocketLike;

export interface WsClientOptions {
  url: string;
  /** 首次重連等待毫秒數（預設 500 ms） */
  initialBackoffMs?: number;
  /** 重連退避上限毫秒數（預設 30_000 ms） */
  maxBackoffMs?: number;
  /** 指數退避倍率（預設 2） */
  backoffFactor?: number;
  /** 最大自動重連次數；預設 Infinity */
  maxReconnectAttempts?: number;
  /** 主動送出 ping 的間隔毫秒數（預設 15_000 ms） */
  heartbeatIntervalMs?: number;
  /** 等待 pong 或任何合法訊息回應的逾時毫秒數（預設 5_000 ms） */
  heartbeatTimeoutMs?: number;
  /** 可選自訂 WebSocket 建構函式（預設使用全域 WebSocket） */
  webSocketFactory?: WsFactory;
  onMessage?: (message: RealtimeEventMessage) => void;
  onStateChange?: (state: WsClientState) => void;
  onError?: (reason: string, cause?: unknown) => void;
}

const WS_READY_STATE_OPEN = 1;
const DEFAULT_INITIAL_BACKOFF_MS = 500;
const DEFAULT_MAX_BACKOFF_MS = 30_000;
const DEFAULT_BACKOFF_FACTOR = 2;
const DEFAULT_HEARTBEAT_INTERVAL_MS = 15_000;
const DEFAULT_HEARTBEAT_TIMEOUT_MS = 5_000;
const HEARTBEAT_PING_TEXT = "ping";

const REALTIME_EVENT_TYPES = new Set<string>([
  "heartbeat",
  "situation_update",
  "freshness_alert",
  "workflow_update",
]);
const DATA_MODES = new Set<string>(["synthetic", "live"]);
const FRESHNESS_LAYERS = new Set<string>(["live", "stale", "expired"]);

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function isNullableFiniteNumber(value: unknown): value is number | null {
  return value === null || (typeof value === "number" && Number.isFinite(value));
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 嚴格驗證並解析後端推送之 RealtimeEventMessage JSON 字串。 */
export function parseRealtimeEventMessage(raw: string): RealtimeEventMessage | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }

  if (!isRecord(parsed)) {
    return null;
  }

  const {
    event_type,
    timestamp,
    data_mode,
    source,
    station,
    position_at,
    age_s,
    staleness_level,
    payload_summary,
  } = parsed;

  if (typeof event_type !== "string" || !REALTIME_EVENT_TYPES.has(event_type)) {
    return null;
  }
  if (typeof timestamp !== "string" || timestamp.length === 0) {
    return null;
  }
  if (typeof data_mode !== "string" || !DATA_MODES.has(data_mode)) {
    return null;
  }
  if (typeof source !== "string" || source.length === 0) {
    return null;
  }
  if (!isNullableString(station)) {
    return null;
  }
  if (!isNullableString(position_at)) {
    return null;
  }
  if (!isNullableFiniteNumber(age_s)) {
    return null;
  }
  if (typeof staleness_level !== "string" || !FRESHNESS_LAYERS.has(staleness_level)) {
    return null;
  }
  if (typeof payload_summary !== "string") {
    return null;
  }

  return {
    event_type: event_type as RealtimeEventType,
    timestamp,
    data_mode: data_mode as AisMode,
    source,
    station,
    position_at,
    age_s,
    staleness_level: staleness_level as FreshnessLayer,
    payload_summary,
  };
}

function createEmptyFreshness(): WsFreshnessMetadata {
  return {
    lastEventType: null,
    lastMessageAt: null,
    lastPositionAt: null,
    lastAgeS: null,
    lastStalenessLevel: null,
    lastDataMode: null,
    lastSource: null,
    lastStation: null,
    lastPayloadSummary: null,
  };
}

function defaultWebSocketFactory(url: string): WsSocketLike {
  const socket = new WebSocket(url);
  const wrapper: WsSocketLike = {
    get readyState(): number {
      return socket.readyState;
    },
    onopen: null,
    onmessage: null,
    onerror: null,
    onclose: null,
    send(data: string): void {
      socket.send(data);
    },
    close(code?: number, reason?: string): void {
      socket.close(code, reason);
    },
  };
  socket.onopen = () => {
    wrapper.onopen?.();
  };
  socket.onmessage = (event: MessageEvent<unknown>) => {
    wrapper.onmessage?.({ data: event.data });
  };
  socket.onerror = (event: Event) => {
    wrapper.onerror?.(event);
  };
  socket.onclose = () => {
    wrapper.onclose?.();
  };
  return wrapper;
}

function validatePositiveFinite(name: string, value: number): void {
  if (!Number.isFinite(value) || value <= 0) {
    throw new Error(`${name} 必須為大於 0 的有限數值`);
  }
}

export class EventsWebSocketClient {
  private readonly url: string;
  private readonly initialBackoffMs: number;
  private readonly maxBackoffMs: number;
  private readonly backoffFactor: number;
  private readonly maxReconnectAttempts: number;
  private readonly heartbeatIntervalMs: number;
  private readonly heartbeatTimeoutMs: number;
  private readonly factory: WsFactory;
  private readonly onMessage?: (message: RealtimeEventMessage) => void;
  private readonly onStateChange?: (state: WsClientState) => void;
  private readonly onError?: (reason: string, cause?: unknown) => void;

  private socket: WsSocketLike | null = null;
  private status: WsConnectionStatus = "idle";
  private reconnectAttempt = 0;
  private closedManually = false;
  private freshness: WsFreshnessMetadata = createEmptyFreshness();

  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private heartbeatTimeoutTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(options: WsClientOptions) {
    if (options.url.trim().length === 0) {
      throw new Error("WebSocket URL 不可為空");
    }

    this.url = options.url;
    this.initialBackoffMs = options.initialBackoffMs ?? DEFAULT_INITIAL_BACKOFF_MS;
    this.maxBackoffMs = options.maxBackoffMs ?? DEFAULT_MAX_BACKOFF_MS;
    this.backoffFactor = options.backoffFactor ?? DEFAULT_BACKOFF_FACTOR;
    this.maxReconnectAttempts = options.maxReconnectAttempts ?? Number.POSITIVE_INFINITY;
    this.heartbeatIntervalMs = options.heartbeatIntervalMs ?? DEFAULT_HEARTBEAT_INTERVAL_MS;
    this.heartbeatTimeoutMs = options.heartbeatTimeoutMs ?? DEFAULT_HEARTBEAT_TIMEOUT_MS;

    validatePositiveFinite("initialBackoffMs", this.initialBackoffMs);
    validatePositiveFinite("maxBackoffMs", this.maxBackoffMs);
    validatePositiveFinite("backoffFactor", this.backoffFactor);
    validatePositiveFinite("heartbeatIntervalMs", this.heartbeatIntervalMs);
    validatePositiveFinite("heartbeatTimeoutMs", this.heartbeatTimeoutMs);

    if (this.maxReconnectAttempts < 0) {
      throw new Error("maxReconnectAttempts 不可為負數");
    }

    this.factory = options.webSocketFactory ?? defaultWebSocketFactory;
    this.onMessage = options.onMessage;
    this.onStateChange = options.onStateChange;
    this.onError = options.onError;
  }

  /** 取得目前連線狀態與最新時效中繼資料的唯讀快照。 */
  getState(): WsClientState {
    return {
      status: this.status,
      reconnectAttempt: this.reconnectAttempt,
      freshness: { ...this.freshness },
    };
  }

  /** 建立 WebSocket 連線；若已連線或連線中則略過。 */
  connect(): void {
    if (this.socket !== null && (this.status === "connecting" || this.status === "connected")) {
      return;
    }
    this.closedManually = false;
    this.clearReconnectTimer();
    this.openSocket();
  }

  /** 手動送出 ping 心跳；僅在連線處於 OPEN 狀態時生效。 */
  sendPing(): boolean {
    if (this.socket === null || this.socket.readyState !== WS_READY_STATE_OPEN) {
      return false;
    }
    try {
      this.socket.send(HEARTBEAT_PING_TEXT);
      this.armHeartbeatTimeout();
      return true;
    } catch (cause) {
      this.onError?.("ping_send_failed", cause);
      return false;
    }
  }

  /** 關閉連線並清除所有心跳與重連計時器，之後不會再自動重連。 */
  close(code?: number, reason?: string): void {
    this.closedManually = true;
    this.clearAllTimers();
    const active = this.socket;
    this.socket = null;
    this.updateStatus("closed");
    if (active !== null) {
      // 先解除監聽器，避免同步或非同步 close 事件誤觸重連流程
      active.onopen = null;
      active.onmessage = null;
      active.onerror = null;
      active.onclose = null;
      try {
        active.close(code, reason);
      } catch (cause) {
        this.onError?.("socket_close_failed", cause);
      }
    }
  }

  private openSocket(): void {
    this.updateStatus(this.reconnectAttempt === 0 ? "connecting" : "reconnecting");

    let socket: WsSocketLike;
    try {
      socket = this.factory(this.url);
    } catch (cause) {
      this.onError?.("socket_create_failed", cause);
      this.scheduleReconnect();
      return;
    }

    this.socket = socket;

    socket.onopen = () => {
      if (this.socket !== socket || this.closedManually) {
        return;
      }
      this.reconnectAttempt = 0;
      this.updateStatus("connected");
      this.startHeartbeat();
    };

    socket.onmessage = (event) => {
      if (this.socket !== socket || this.closedManually) {
        return;
      }
      this.handleIncomingData(event.data);
    };

    socket.onerror = (event) => {
      if (this.socket !== socket || this.closedManually) {
        return;
      }
      this.onError?.("socket_error", event);
    };

    socket.onclose = () => {
      if (this.socket !== socket) {
        return;
      }
      this.socket = null;
      this.stopHeartbeat();
      if (this.closedManually) {
        this.updateStatus("closed");
        return;
      }
      this.scheduleReconnect();
    };
  }

  private handleIncomingData(raw: unknown): void {
    if (typeof raw !== "string") {
      this.onError?.("invalid_message_type");
      return;
    }

    const message = parseRealtimeEventMessage(raw);
    if (message === null) {
      this.onError?.("invalid_message_payload");
      return;
    }

    // 收到合法訊息（包含 pong 心跳）即代表連線存活，解除當前逾時計時器
    this.clearHeartbeatTimeout();
    this.freshness = {
      lastEventType: message.event_type,
      lastMessageAt: message.timestamp,
      lastPositionAt: message.position_at,
      lastAgeS: message.age_s,
      lastStalenessLevel: message.staleness_level,
      lastDataMode: message.data_mode,
      lastSource: message.source,
      lastStation: message.station,
      lastPayloadSummary: message.payload_summary,
    };
    this.emitState();
    this.onMessage?.(message);
  }

  private startHeartbeat(): void {
    this.stopHeartbeat();
    this.heartbeatTimer = setInterval(() => {
      if (this.closedManually || this.socket === null) {
        return;
      }
      this.sendPing();
    }, this.heartbeatIntervalMs);
  }

  private armHeartbeatTimeout(): void {
    this.clearHeartbeatTimeout();
    this.heartbeatTimeoutTimer = setTimeout(() => {
      this.heartbeatTimeoutTimer = null;
      if (this.closedManually || this.socket === null) {
        return;
      }
      this.onError?.("heartbeat_timeout");
      const staleSocket = this.socket;
      this.socket = null;
      this.stopHeartbeat();
      staleSocket.onopen = null;
      staleSocket.onmessage = null;
      staleSocket.onerror = null;
      staleSocket.onclose = null;
      try {
        staleSocket.close(4000, "heartbeat_timeout");
      } catch (cause) {
        this.onError?.("socket_close_failed", cause);
      }
      this.scheduleReconnect();
    }, this.heartbeatTimeoutMs);
  }

  private stopHeartbeat(): void {
    if (this.heartbeatTimer !== null) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
    this.clearHeartbeatTimeout();
  }

  private clearHeartbeatTimeout(): void {
    if (this.heartbeatTimeoutTimer !== null) {
      clearTimeout(this.heartbeatTimeoutTimer);
      this.heartbeatTimeoutTimer = null;
    }
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private clearAllTimers(): void {
    this.stopHeartbeat();
    this.clearReconnectTimer();
  }

  private scheduleReconnect(): void {
    if (this.closedManually) {
      return;
    }
    if (this.reconnectAttempt >= this.maxReconnectAttempts) {
      this.updateStatus("closed");
      this.onError?.("max_reconnect_attempts_reached");
      return;
    }

    const exponent = this.reconnectAttempt;
    const delayMs = Math.min(
      this.maxBackoffMs,
      this.initialBackoffMs * Math.pow(this.backoffFactor, exponent),
    );
    this.reconnectAttempt += 1;
    this.updateStatus("reconnecting");

    this.clearReconnectTimer();
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (!this.closedManually) {
        this.openSocket();
      }
    }, delayMs);
  }

  private updateStatus(next: WsConnectionStatus): void {
    this.status = next;
    this.emitState();
  }

  private emitState(): void {
    this.onStateChange?.(this.getState());
  }
}

export function createEventsWebSocketClient(options: WsClientOptions): EventsWebSocketClient {
  return new EventsWebSocketClient(options);
}
