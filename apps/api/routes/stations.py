"""感測站狀態端點。"""

from typing import Annotated

from fastapi import APIRouter, Depends

from api.db import Database
from api.dependencies import get_database, get_service_config
from api.schemas.stations import StationList
from api.service_config import ServiceConfig
from api.station_health import load_stations

router = APIRouter()


@router.get("/stations")
def list_stations(
    database: Annotated[Database, Depends(get_database, scope="function")],
    config: Annotated[ServiceConfig, Depends(get_service_config)],
) -> StationList:
    return load_stations(database, config.stations.heartbeat_stale_after_s)
