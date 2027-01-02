"""預設具名民用海事關注區域定義（提供一致的區域查詢鍵與邊界框）。"""

from __future__ import annotations

from dataclasses import dataclass

from api.ais_sources.models import BBox


@dataclass(frozen=True)
class NamedRegion:
    """具名海域設定，用於區域查詢、路由狀態追蹤與切換稽核標籤。"""

    region_id: str
    label: str
    bbox: BBox
    description: str


NAMED_REGIONS: dict[str, NamedRegion] = {
    "taiwan_strait": NamedRegion(
        region_id="taiwan_strait",
        label="台灣海峽",
        bbox=BBox(min_lat=21.0, min_lon=118.0, max_lat=26.0, max_lon=123.0),
        description="東亞主要商船航道與離島航線海域",
    ),
    "gulf_of_finland": NamedRegion(
        region_id="gulf_of_finland",
        label="芬蘭灣",
        bbox=BBox(min_lat=59.0, min_lon=22.0, max_lat=60.8, max_lon=30.2),
        description="波羅的海東部主要商港進出水道",
    ),
    "norway_coast": NamedRegion(
        region_id="norway_coast",
        label="挪威沿岸",
        bbox=BBox(min_lat=57.5, min_lon=4.0, max_lat=71.5, max_lon=31.5),
        description="北海與挪威海沿線航運與離岸作業海域",
    ),
    "strait_of_hormuz": NamedRegion(
        region_id="strait_of_hormuz",
        label="荷莫茲海峽",
        bbox=BBox(min_lat=24.5, min_lon=54.0, max_lat=27.5, max_lon=58.0),
        description="波斯灣進出印度洋的國際航運通道",
    ),
    "strait_of_malacca": NamedRegion(
        region_id="strait_of_malacca",
        label="麻六甲海峽",
        bbox=BBox(min_lat=0.5, min_lon=98.5, max_lat=6.5, max_lon=105.0),
        description="連接印度洋與南海的繁忙商船航道",
    ),
    "suez_canal": NamedRegion(
        region_id="suez_canal",
        label="蘇伊士運河",
        bbox=BBox(min_lat=29.5, min_lon=31.8, max_lat=31.8, max_lon=33.2),
        description="連接地中海與紅海的國際人工運河區域",
    ),
    "panama_canal": NamedRegion(
        region_id="panama_canal",
        label="巴拿馬運河",
        bbox=BBox(min_lat=8.5, min_lon=-80.4, max_lat=9.8, max_lon=-79.2),
        description="連接大西洋與太平洋的跨洋運河區域",
    ),
    "english_channel": NamedRegion(
        region_id="english_channel",
        label="英吉利海峽",
        bbox=BBox(min_lat=48.8, min_lon=-5.5, max_lat=51.5, max_lon=2.5),
        description="連接大西洋與北海的高密度分道通航水域",
    ),
    "gibraltar": NamedRegion(
        region_id="gibraltar",
        label="直布羅陀海峽",
        bbox=BBox(min_lat=35.5, min_lon=-6.5, max_lat=36.5, max_lon=-4.5),
        description="連接大西洋與地中海的國際通航水道",
    ),
    "bosphorus": NamedRegion(
        region_id="bosphorus",
        label="博斯普魯斯海峽",
        bbox=BBox(min_lat=40.8, min_lon=28.6, max_lat=41.4, max_lon=29.4),
        description="連接黑海與馬爾馬拉海的狹窄商船通道",
    ),
    "cape_of_good_hope": NamedRegion(
        region_id="cape_of_good_hope",
        label="好望角",
        bbox=BBox(min_lat=-36.5, min_lon=16.5, max_lat=-33.0, max_lon=21.5),
        description="大西洋與印度洋之間的繞航樞紐海域",
    ),
    "us_east_coast": NamedRegion(
        region_id="us_east_coast",
        label="美國東岸",
        bbox=BBox(min_lat=24.5, min_lon=-82.0, max_lat=45.0, max_lon=-66.0),
        description="北美大西洋沿岸主要港群與航道海域",
    ),
    "us_west_coast": NamedRegion(
        region_id="us_west_coast",
        label="美國西岸",
        bbox=BBox(min_lat=32.0, min_lon=-126.0, max_lat=49.0, max_lon=-116.5),
        description="北美太平洋沿岸主要貨櫃港群與航道海域",
    ),
    "japan_coast": NamedRegion(
        region_id="japan_coast",
        label="日本沿岸",
        bbox=BBox(min_lat=30.0, min_lon=128.0, max_lat=46.0, max_lon=146.5),
        description="西北太平洋列島沿岸港群與主要航線海域",
    ),
    "australia_coast": NamedRegion(
        region_id="australia_coast",
        label="澳洲沿岸",
        bbox=BBox(min_lat=-44.5, min_lon=111.0, max_lat=-10.0, max_lon=155.0),
        description="澳洲周邊散裝航運與主要港群海域",
    ),
}


def get_region(region_id: str) -> NamedRegion:
    """依 region_id 查詢具名海域；未知識別碼拋出 KeyError。"""
    if region_id not in NAMED_REGIONS:
        raise KeyError(f"Unknown named region: {region_id!r}")
    return NAMED_REGIONS[region_id]


def list_regions() -> tuple[NamedRegion, ...]:
    """回傳所有預設具名海域，依 region_id 排序。"""
    return tuple(NAMED_REGIONS[key] for key in sorted(NAMED_REGIONS))
