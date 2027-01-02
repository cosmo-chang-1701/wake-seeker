"""AIS 資料來源覆蓋聲明登錄表與依網格自動產生的備援優先鏈。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from api.ais_sources.grid import GlobalGrid, GridCell, split_antimeridian_bbox
from api.ais_sources.models import AreaQuery, BBox

CoverageType = Literal[
    "official_live",
    "volunteer_live",
    "historical",
    "density",
    "synthetic",
]

# 優先順序預設值（數值越小越優先，依官方即時→志工即時→歷史→密度→合成排序）
COVERAGE_PRIORITY: dict[CoverageType, int] = {
    "official_live": 0,
    "volunteer_live": 1,
    "historical": 2,
    "density": 3,
    "synthetic": 4,
}


def _axis_overlaps_cell(
    seg_min: float,
    seg_max: float,
    cell_min: float,
    cell_max: float,
    *,
    is_upper_edge_cell: bool,
) -> bool:
    """判斷單一座標軸區段是否與網格單元重疊，避免邊界格線造成鄰格誤判。"""
    if seg_min == seg_max:
        if is_upper_edge_cell:
            return cell_min <= seg_min <= cell_max
        return cell_min <= seg_min < cell_max
    return seg_max > cell_min and seg_min < cell_max


@dataclass(frozen=True)
class CoverageDeclaration:
    """單一 AIS 來源的覆蓋類型、地理範圍與歸屬聲明。"""

    source_name: str
    coverage_type: CoverageType
    bboxes: tuple[BBox, ...] = ()
    global_coverage: bool = False
    attribution: str = ""
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.source_name or not self.source_name.strip():
            raise ValueError("source_name must be a non-empty string")
        if self.coverage_type not in COVERAGE_PRIORITY:
            raise ValueError(f"Unsupported coverage_type: {self.coverage_type!r}")
        if not self.global_coverage and not self.bboxes:
            raise ValueError("declaration must set global_coverage=True or provide bboxes")

    def covers_cell(self, cell: GridCell) -> bool:
        """判斷此覆蓋聲明是否涵蓋指定網格單元（支援跨換日線邊界框）。"""
        if self.global_coverage:
            return True
        is_top_lat_cell = cell.max_lat == 90.0
        is_right_lon_cell = cell.max_lon == 180.0
        for bbox in self.bboxes:
            for segment in split_antimeridian_bbox(bbox):
                lat_match = _axis_overlaps_cell(
                    segment.min_lat,
                    segment.max_lat,
                    cell.min_lat,
                    cell.max_lat,
                    is_upper_edge_cell=is_top_lat_cell,
                )
                lon_match = _axis_overlaps_cell(
                    segment.min_lon,
                    segment.max_lon,
                    cell.min_lon,
                    cell.max_lon,
                    is_upper_edge_cell=is_right_lon_cell,
                )
                if lat_match and lon_match:
                    return True
        return False


class CoverageRegistry:
    """管理所有 AIS 來源覆蓋聲明，並自動推導網格與區域備援鏈。"""

    def __init__(self) -> None:
        self._declarations: dict[str, CoverageDeclaration] = {}

    def register(self, declaration: CoverageDeclaration) -> None:
        """註冊來源覆蓋聲明；若 source_name 重複則立即拒絕以免覆寫既有路由規則。"""
        if declaration.source_name in self._declarations:
            raise ValueError(
                f"Coverage declaration already registered for source: {declaration.source_name!r}"
            )
        self._declarations[declaration.source_name] = declaration

    def declarations(self) -> tuple[CoverageDeclaration, ...]:
        """回傳所有已註冊聲明，依 source_name 排序確保順序穩定。"""
        return tuple(
            self._declarations[name] for name in sorted(self._declarations)
        )

    def get(self, source_name: str) -> CoverageDeclaration | None:
        return self._declarations.get(source_name)

    def chain_for_cell(
        self,
        cell: GridCell,
        *,
        fallback_source: str | None = None,
    ) -> tuple[str, ...]:
        """依優先級與名稱排序回傳涵蓋指定網格的來源鏈；僅於指定 fallback_source 時附於尾端。"""
        matching = [
            decl
            for decl in self._declarations.values()
            if decl.source_name != fallback_source and decl.covers_cell(cell)
        ]
        matching.sort(
            key=lambda decl: (COVERAGE_PRIORITY[decl.coverage_type], decl.source_name)
        )
        chain = tuple(decl.source_name for decl in matching)
        if fallback_source is None:
            return chain
        return chain + (fallback_source,)

    def chain_for_bbox(
        self,
        bbox: BBox,
        grid: GlobalGrid,
        *,
        fallback_source: str | None = None,
    ) -> dict[str, tuple[str, ...]]:
        """針對邊界框涵蓋的每個網格單元各自建立備援優先鏈。"""
        return {
            cell.cell_id: self.chain_for_cell(cell, fallback_source=fallback_source)
            for cell in grid.cells_for_bbox(bbox)
        }

    def resolve_area_chain(
        self,
        area: AreaQuery,
        grid: GlobalGrid,
        *,
        fallback_source: str | None = None,
    ) -> tuple[str, ...]:
        """彙整查詢區域內所有涵蓋網格的候選來源，去重排序後依需要於尾端附上 fallback_source。"""
        cells = grid.cells_for_bbox(area.to_bbox())
        matching_by_name: dict[str, CoverageDeclaration] = {}
        for cell in cells:
            for decl in self._declarations.values():
                if decl.source_name == fallback_source or decl.source_name in matching_by_name:
                    continue
                if decl.covers_cell(cell):
                    matching_by_name[decl.source_name] = decl
        ordered = sorted(
            matching_by_name.values(),
            key=lambda decl: (COVERAGE_PRIORITY[decl.coverage_type], decl.source_name),
        )
        chain = tuple(decl.source_name for decl in ordered)
        if fallback_source is None:
            return chain
        return chain + (fallback_source,)
