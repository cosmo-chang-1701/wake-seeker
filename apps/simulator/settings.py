"""模擬器的所有數值設定。

註解中的來源標籤：
- 規格：docs/spec/03-simulator.md 明定。
- 專案約定：本專案自行選定，且有其他程式、設定或測試依賴，改動時須一併調整。
- 經驗值：為讓合成資料看起來合理而自訂，並非實測結果。
  測試仍可能固定其結果（含種子 42 的輸出雜湊），改動時須一併更新測試。
"""

from datetime import datetime, timezone

# 期間：固定起點使相同種子可重現（起點時刻為專案約定）
PERIOD_START = datetime(2026, 1, 1, tzinfo=timezone.utc)
PERIOD_SECONDS = 24 * 3600  # 規格：24 小時

# 感測站（規格：3 座；編號與座標為專案約定）。
# 座標須與 pipeline.toml 的 [events.station_positions] 一致，其 [enrichment] coastline
# 參考線也通過這些座標。所在地理位置僅作地圖背景，不代表真實部署
STATIONS: tuple[tuple[str, float, float], ...] = (
    ("ST-01", 24.95, 121.92),
    ("ST-02", 24.70, 121.83),
    ("ST-03", 24.45, 121.80),
)

# 船舶
VESSEL_COUNT = 40  # 規格：約 40 艘
MMSI_BASE = 999000000  # 專案約定：999 開頭，避開真實識別碼
# 船舶活動海域，專案約定。所在地理位置僅作地圖背景，不代表真實部署
VESSEL_LAT_RANGE = (24.45, 24.95)  # 專案約定
VESSEL_LON_RANGE = (122.02, 122.70)  # 專案約定
# 各船型航速（節），經驗值，皆低於 40 節
SHIP_SPEED_KNOTS: tuple[tuple[str, float, float], ...] = (
    ("cargo", 10.0, 16.0),
    ("tanker", 8.0, 14.0),
    ("fishing", 3.0, 9.0),
    ("passenger", 18.0, 28.0),
    ("tug", 5.0, 10.0),
)
AIS_INTERVAL_S = 120  # 經驗值
HEARTBEAT_INTERVAL_S = 60  # 經驗值

# RF 偵測
RF_INTERVAL_RANGE_S = (900, 2700)  # 經驗值：平均約 30 分鐘
RF_UNCERTAINTY_RANGE_M = (200, 800)  # 經驗值
# 估計位置落在不確定半徑內的比例上限，經驗值：保留座標四捨五入的餘裕
RF_ERROR_FRACTION = 0.98
RF_FREQ_RANGE_MHZ = (9300.0, 9500.0)  # 經驗值：航海雷達常見頻段
RF_FREQ_JITTER_MHZ = 0.5  # 經驗值
# 經驗值：刻意與 DARK_SIGNAL_RANGE_DBM 重疊，使訊號強度本身無法辨識無 AIS 目標
RF_SIGNAL_RANGE_DBM = (-95.0, -60.0)
RF_NULL_FINGERPRINT_RATE = 0.10  # 經驗值：約 10 %
# 經驗值：指紋編號自 1 起的抽樣池，隨機抽號使編號與 MMSI、注入身分無關
FINGERPRINT_POOL_SIZE = 9999

# 接收延遲
LATENCY_RANGE_MS = (200, 5000)  # 經驗值：0.2–5 秒

# 注入 1：重複
DUPLICATE_RATE = 0.02  # 經驗值：約 2 %
DUPLICATE_TOTAL_COPIES = (2, 3)  # 規格：重複 2–3 次
DUPLICATE_DELAY_RANGE_MS = (1_000, 120_000)  # 經驗值：1–120 秒

# 注入 2：補傳延遲
OUTAGE_COUNT = 3  # 經驗值
OUTAGE_DURATION_S = 40 * 60  # 經驗值
LATE_RATE = 0.5  # 經驗值：約半數
LATE_DELAY_RANGE_MS = (600_000, 3_600_000)  # 規格：10–60 分鐘

# 注入 3：時鐘偏移
OFFSET_STATION_ID = "ST-02"  # 專案約定
OFFSET_START_S = 6 * 3600  # 專案約定：06:00:00 起至期末，恰落在心跳上
OFFSET_MS = 90_000  # 規格：+90 秒

# 注入 4：缺值
MISSING_RATE = 0.01  # 經驗值：約 1 % 的 AIS
MISSING_POSITION_SHARE = 0.5  # 經驗值：缺座標與缺 sog 各半

# 注入 5：格式不一致
FORMAT_RATE: dict[str, float] = {"ais": 0.10, "rf": 0.10, "heartbeat": 0.05}  # 經驗值
FORMAT_UTC_OFFSET_HOURS = 8  # 經驗值：+08:00
FORMAT_EXTRA_DIGIT_RANGE = (11, 49)  # 專案約定：四捨五入到 5 位後必定還原

# 注入 6：AIS 消失
GAP_VESSEL_COUNT = 3  # 經驗值
GAP_DURATION_S = 2 * 3600  # 規格
GAP_MIN_RF = 3  # 經驗值
GAP_START_RANGE_S = (3600, 21 * 3600)  # 經驗值：前後保留正常回報

# 注入 7：無 AIS 目標
# 依放置類別排列，編號 DT-01 起依此順序給定。remote 遠離船舶活動海域（經驗值：4 個）；
# lane 與 near_vessel 是偵測器可能漏掉的困難案例，數量為經驗值
DARK_PLACEMENT_COUNTS: tuple[tuple[str, int], ...] = (
    ("remote", 4),
    ("lane", 2),
    ("near_vessel", 1),
)
DARK_PLACEMENTS: tuple[str, ...] = tuple(
    placement for placement, count in DARK_PLACEMENT_COUNTS for _ in range(count)
)
DARK_TARGET_COUNT = len(DARK_PLACEMENTS)
# near_vessel 與所依附船舶真實位置的固定間距（公尺），經驗值
DARK_NEAR_SEPARATION_RANGE_M = (500.0, 2000.0)
DARK_DETECTION_RANGE = (3, 5)  # 經驗值
# DARK_LAT_RANGE、DARK_LON_RANGE 僅用於 remote；lane 用船舶範圍，near_vessel 依船舶位置決定。
# 專案約定：remote 的估計位置須落在緯度 24.45–24.95、經度 122.80–122.90 內；
# 真實位置範圍較此內縮，使加上估計誤差（最多 800 公尺）後仍不超出
DARK_LAT_RANGE = (24.46, 24.94)
DARK_LON_RANGE = (122.81, 122.89)
DARK_DRIFT_DEG = 0.002  # 經驗值：兩次偵測間的小幅漂移
DARK_INTERVAL_RANGE_S = (600, 1800)  # 經驗值
# 經驗值：整體偏強，但刻意與 RF_SIGNAL_RANGE_DBM 重疊，避免僅憑訊號強度辨識
DARK_SIGNAL_RANGE_DBM = (-82.0, -45.0)

# 注入 8：位置跳變
JUMP_VESSEL_COUNT = 3  # 經驗值
JUMP_DISTANCE_NM = 5.0  # 規格
JUMP_TIME_RANGE_S = (3600, 23 * 3600)  # 經驗值：避開期間邊界
