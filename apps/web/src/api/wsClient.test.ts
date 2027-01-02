import { afterEach, describe, expect, it, vi } from "vitest";

import {
  EventsWebSocketClient,
  type RealtimeEventMessage,
  type WsClientState,
  type WsSocketLike,
  parseRealtimeEventMessage,
} from "./wsClient";

class FakeWebSocket implements WsSocketLike {
  readyState = 0; // CONNECTING
  readonly url: string;
  readonly sent: string[] = [];
  closeCalls: Array<{ code?: number; reason?: string }> = [];

  onopen: (() => void) | null = null;
  onmessage: ((event: { readonly data: unknown }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;
  onclose: (() => void) | null = null;

  constructor(url: string) {
    this.url = url;
  }

  simulateOpen(): void {
    this.readyState = 1; // OPEN
    this.onopen?.();
  }

  simulateMessage(data: unknown): void {
    this.onmessage?.({ data });
  }

  simulateError(event: unknown = new Error("ws error")): void {
    this.onerror?.(event);
  }

  simulateClose(): void {
    this.readyState = 3; // CLOSED
    this.onclose?.();
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(code?: number, reason?: string): void {
    this.closeCalls.push({ code, reason });
    this.readyState = 3;
  }
}

function makeHeartbeat(overrides: Partial<RealtimeEventMessage> = {}): RealtimeEventMessage {
  return {
    event_type: "heartbeat",
    timestamp: "2027-01-02T12:00:00.000Z",
    data_mode: "synthetic",
    source: "synthetic",
    station: "ST-01",
    position_at: "2027-01-02T11:59:30.000Z",
    age_s: 30,
    staleness_level: "live",
    payload_summary: "connected",
    ...overrides,
  };
}

describe("parseRealtimeEventMessage", () => {
  it("解析合法的即時事件訊息並保留時效中繼資料", () => {
    const sample = makeHeartbeat({
      event_type: "freshness_alert",
      data_mode: "live",
      source: "open_waters",
      station: null,
      age_s: 1800,
      staleness_level: "stale",
      payload_summary: "stale_window",
    });

    expect(parseRealtimeEventMessage(JSON.stringify(sample))).toStrictEqual(sample);
  });

  it.each([
    ["非 JSON 字串", "{not-json"],
    ["JSON 陣列", "[]"],
    ["未知 event_type", JSON.stringify({ ...makeHeartbeat(), event_type: "unknown" })],
    ["未知 data_mode", JSON.stringify({ ...makeHeartbeat(), data_mode: "mock" })],
    ["未知 staleness_level", JSON.stringify({ ...makeHeartbeat(), staleness_level: "old" })],
    ["age_s 為字串", JSON.stringify({ ...makeHeartbeat(), age_s: "30" })],
    ["缺少 timestamp", JSON.stringify({ ...makeHeartbeat(), timestamp: "" })],
  ])("拒絕畸形訊息：%s", (_label, raw) => {
    expect(parseRealtimeEventMessage(raw)).toBeNull();
  });
});

describe("EventsWebSocketClient", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("建立連線後追蹤狀態與最新時效中繼資料，並忽略無效訊息", () => {
    const sockets: FakeWebSocket[] = [];
    const messages: RealtimeEventMessage[] = [];
    const errors: string[] = [];
    const states: WsClientState[] = [];

    const client = new EventsWebSocketClient({
      url: "ws://localhost/api/ws/events",
      webSocketFactory: (url) => {
        const ws = new FakeWebSocket(url);
        sockets.push(ws);
        return ws;
      },
      onMessage: (msg) => messages.push(msg),
      onError: (reason) => errors.push(reason),
      onStateChange: (state) => states.push(state),
    });

    expect(client.getState().status).toBe("idle");
    client.connect();
    expect(sockets).toHaveLength(1);
    expect(client.getState().status).toBe("connecting");

    sockets[0]?.simulateOpen();
    expect(client.getState().status).toBe("connected");

    const incoming = makeHeartbeat({
      event_type: "workflow_update",
      source: "synthetic",
      age_s: 120,
      staleness_level: "live",
      payload_summary: "case_updated",
    });
    sockets[0]?.simulateMessage(JSON.stringify(incoming));
    sockets[0]?.simulateMessage("{invalid-json");
    sockets[0]?.simulateMessage(12345);

    expect(messages).toStrictEqual([incoming]);
    expect(errors).toStrictEqual(["invalid_message_payload", "invalid_message_type"]);
    expect(client.getState().freshness).toStrictEqual({
      lastEventType: "workflow_update",
      lastMessageAt: "2027-01-02T12:00:00.000Z",
      lastPositionAt: "2027-01-02T11:59:30.000Z",
      lastAgeS: 120,
      lastStalenessLevel: "live",
      lastDataMode: "synthetic",
      lastSource: "synthetic",
      lastStation: "ST-01",
      lastPayloadSummary: "case_updated",
    });
    expect(states[0]?.status).toBe("connecting");
    expect(states[1]?.status).toBe("connected");

    client.close();
  });

  it("週期送出 ping 心跳，收到 pong 後清除逾時，未回應時關閉並重連", () => {
    vi.useFakeTimers();
    const sockets: FakeWebSocket[] = [];
    const errors: string[] = [];

    const client = new EventsWebSocketClient({
      url: "ws://localhost/api/ws/events",
      heartbeatIntervalMs: 1_000,
      heartbeatTimeoutMs: 500,
      initialBackoffMs: 200,
      webSocketFactory: (url) => {
        const ws = new FakeWebSocket(url);
        sockets.push(ws);
        return ws;
      },
      onError: (reason) => errors.push(reason),
    });

    client.connect();
    sockets[0]?.simulateOpen();

    // 第一次心跳送出並於 300ms 內收到 pong：不觸發逾時
    vi.advanceTimersByTime(1_000);
    expect(sockets[0]?.sent).toStrictEqual(["ping"]);
    vi.advanceTimersByTime(300);
    sockets[0]?.simulateMessage(JSON.stringify(makeHeartbeat({ payload_summary: "pong" })));
    vi.advanceTimersByTime(300);
    expect(errors).toStrictEqual([]);
    expect(sockets[0]?.closeCalls).toHaveLength(0);

    // 第二次心跳未收到 pong：逾時關閉舊連線並啟動重連
    vi.advanceTimersByTime(400);
    expect(sockets[0]?.sent).toStrictEqual(["ping", "ping"]);
    vi.advanceTimersByTime(500);
    expect(errors).toStrictEqual(["heartbeat_timeout"]);
    expect(sockets[0]?.closeCalls).toStrictEqual([{ code: 4000, reason: "heartbeat_timeout" }]);
    expect(client.getState().status).toBe("reconnecting");

    vi.advanceTimersByTime(200);
    expect(sockets).toHaveLength(2);
    client.close();
  });

  it("意外斷線時依指數退避自動重連，連線成功後歸零重試次數", () => {
    vi.useFakeTimers();
    const sockets: FakeWebSocket[] = [];

    const client = new EventsWebSocketClient({
      url: "ws://localhost/api/ws/events",
      initialBackoffMs: 100,
      backoffFactor: 2,
      maxBackoffMs: 350,
      heartbeatIntervalMs: 60_000,
      webSocketFactory: (url) => {
        const ws = new FakeWebSocket(url);
        sockets.push(ws);
        return ws;
      },
    });

    client.connect();
    sockets[0]?.simulateClose(); // 第 1 次重試：等待 100ms
    expect(client.getState().reconnectAttempt).toBe(1);
    vi.advanceTimersByTime(99);
    expect(sockets).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(sockets).toHaveLength(2);

    sockets[1]?.simulateClose(); // 第 2 次重試：等待 200ms
    expect(client.getState().reconnectAttempt).toBe(2);
    vi.advanceTimersByTime(200);
    expect(sockets).toHaveLength(3);

    sockets[2]?.simulateClose(); // 第 3 次重試：上限鉗制在 350ms
    expect(client.getState().reconnectAttempt).toBe(3);
    vi.advanceTimersByTime(349);
    expect(sockets).toHaveLength(3);
    vi.advanceTimersByTime(1);
    expect(sockets).toHaveLength(4);

    // 連線成功後重試次數歸零
    sockets[3]?.simulateOpen();
    expect(client.getState().status).toBe("connected");
    expect(client.getState().reconnectAttempt).toBe(0);

    client.close();
  });

  it("達到 maxReconnectAttempts 時停止重連並轉為 closed", () => {
    vi.useFakeTimers();
    const sockets: FakeWebSocket[] = [];
    const errors: string[] = [];

    const client = new EventsWebSocketClient({
      url: "ws://localhost/api/ws/events",
      initialBackoffMs: 100,
      maxReconnectAttempts: 1,
      heartbeatIntervalMs: 60_000,
      webSocketFactory: (url) => {
        const ws = new FakeWebSocket(url);
        sockets.push(ws);
        return ws;
      },
      onError: (reason) => errors.push(reason),
    });

    client.connect();
    sockets[0]?.simulateClose();
    vi.advanceTimersByTime(100);
    expect(sockets).toHaveLength(2);

    sockets[1]?.simulateClose();
    vi.advanceTimersByTime(10_000);
    expect(sockets).toHaveLength(2);
    expect(client.getState().status).toBe("closed");
    expect(errors).toStrictEqual(["max_reconnect_attempts_reached"]);
  });

  it("close() 會清除計時器、關閉連線且不再觸發重連", () => {
    vi.useFakeTimers();
    const sockets: FakeWebSocket[] = [];

    const client = new EventsWebSocketClient({
      url: "ws://localhost/api/ws/events",
      initialBackoffMs: 100,
      heartbeatIntervalMs: 500,
      heartbeatTimeoutMs: 200,
      webSocketFactory: (url) => {
        const ws = new FakeWebSocket(url);
        sockets.push(ws);
        return ws;
      },
    });

    client.connect();
    sockets[0]?.simulateOpen();
    client.close(1000, "manual_close");

    expect(client.getState().status).toBe("closed");
    expect(sockets[0]?.closeCalls).toStrictEqual([{ code: 1000, reason: "manual_close" }]);

    // 即使之後再快轉或補發 onclose，也不會送出 ping 或建立新連線
    sockets[0]?.simulateClose();
    vi.advanceTimersByTime(10_000);
    expect(sockets).toHaveLength(1);
    expect(sockets[0]?.sent).toStrictEqual([]);
  });
});
