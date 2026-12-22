"""DataUpdateCoordinator for Rain Radar Alert."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import aiohttp
from PIL import Image

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import radar
from .const import (
    MAX_PARALLEL_DOWNLOADS,
    MOTION_FRAMES,
    RAINVIEWER_API_URL,
    TILE_URL,
    UPDATE_INTERVAL_MINUTES,
)

_LOGGER = logging.getLogger(__name__)

# Outcome of the arrival estimate, exposed as an attribute of the ETA sensor.
STATUS_NO_RAIN = "no_rain"
STATUS_OVERHEAD = "rain_overhead"
STATUS_ARRIVING = "arriving"
STATUS_NOT_ARRIVING = "not_arriving"
STATUS_UNCERTAIN = "motion_uncertain"

_TileKey = tuple[str, int, int, int]  # (frame path, zoom, x, y)


@dataclass
class RainRadarData:
    """Processed result from one radar scan."""

    is_raining: bool
    nearest_distance_km: float | None    # None when no rain detected
    nearest_bearing_deg: float | None    # degrees from N clockwise; None when dry or overhead
    max_intensity_dbz: float | None      # None when no rain detected
    frame_time: datetime
    # Arrival estimate — left empty when the option is off
    approach_speed_kmh: float | None = None
    eta_minutes: float | None = None     # 0.0 = rain already overhead
    arrival_status: str | None = None
    motion_speed_kmh: float | None = None
    motion_direction_deg: float | None = None  # where the rain is heading
    match_error: float | None = None


class RainRadarCoordinator(DataUpdateCoordinator[RainRadarData]):
    """Fetch and analyse radar tiles every UPDATE_INTERVAL_MINUTES minutes."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        latitude: float | None = None,
        longitude: float | None = None,
        device_tracker_entity_id: str | None = None,
        radius_km: int,
        min_intensity_dbz: int,
        arrival_estimate: bool,
    ) -> None:
        if device_tracker_entity_id:
            name = f"Rain Radar → {device_tracker_entity_id}"
        else:
            name = f"Rain Radar ({latitude:.2f}, {longitude:.2f})"

        super().__init__(
            hass,
            _LOGGER,
            name=name,
            update_interval=timedelta(minutes=UPDATE_INTERVAL_MINUTES),
        )
        self._fixed_lat = latitude
        self._fixed_lon = longitude
        self._device_tracker_entity_id = device_tracker_entity_id
        self.radius_km = radius_km
        self.min_intensity_dbz = min_intensity_dbz
        self.arrival_estimate = arrival_estimate

        # A published radar frame never changes, so each tile is downloaded once.
        self._tiles: dict[_TileKey, Image.Image] = {}
        self._motion: tuple[tuple, radar.Motion | None] | None = None

    # ------------------------------------------------------------------
    # Position resolution
    # ------------------------------------------------------------------

    def _resolve_position(self) -> tuple[float, float]:
        """Return (lat, lon) either from fixed config or from the tracker entity."""
        if self._device_tracker_entity_id is None:
            return self._fixed_lat, self._fixed_lon  # type: ignore[return-value]

        state = self.hass.states.get(self._device_tracker_entity_id)
        if state is None or state.state == "unavailable":
            raise UpdateFailed(
                f"Device tracker {self._device_tracker_entity_id!r} is unavailable"
            )
        lat = state.attributes.get("latitude")
        lon = state.attributes.get("longitude")
        if lat is None or lon is None:
            raise UpdateFailed(
                f"Device tracker {self._device_tracker_entity_id!r} has no GPS coordinates. "
                "Make sure location tracking is enabled on the device."
            )
        return float(lat), float(lon)

    # ------------------------------------------------------------------
    # RainViewer requests
    # ------------------------------------------------------------------

    async def _fetch_frames(self) -> list[dict]:
        """Return the available radar frames, oldest first."""
        session = async_get_clientsession(self.hass)
        # Retry to survive "Network unreachable" blips that resolve in a few seconds.
        last_err: Exception | None = None
        for attempt in range(3):
            if attempt:
                await asyncio.sleep(3)
            try:
                async with asyncio.timeout(15):
                    async with session.get(RAINVIEWER_API_URL) as resp:
                        resp.raise_for_status()
                        data = await resp.json(content_type=None)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
                last_err = err
                _LOGGER.debug("API attempt %d/3 failed: %s", attempt + 1, err)
                continue
            frames = data.get("radar", {}).get("past", [])
            if not frames:
                raise UpdateFailed("RainViewer returned no radar frames")
            return frames
        raise UpdateFailed(f"Cannot reach RainViewer API: {last_err}") from last_err

    async def _load_tiles(self, keys: list[_TileKey]) -> list[_TileKey]:
        """Download the tiles not in memory yet. Returns the ones that failed."""
        session = async_get_clientsession(self.hass)
        semaphore = asyncio.Semaphore(MAX_PARALLEL_DOWNLOADS)

        async def load(key: _TileKey) -> None:
            path, zoom, x, y = key
            url = TILE_URL.format(path=path, zoom=zoom, x=x, y=y)
            try:
                async with semaphore, asyncio.timeout(10):
                    async with session.get(url) as resp:
                        resp.raise_for_status()
                        png = await resp.read()
                self._tiles[key] = await self.hass.async_add_executor_job(
                    radar.decode_tile, png
                )
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as err:
                _LOGGER.debug("Tile %s failed: %s", url, err)

        await asyncio.gather(*(load(key) for key in keys if key not in self._tiles))
        return [key for key in keys if key not in self._tiles]

    # ------------------------------------------------------------------
    # Main update method
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> RainRadarData:
        """Fetch the latest radar frame and analyse it."""
        lat, lon = self._resolve_position()
        frames = (await self._fetch_frames())[-MOTION_FRAMES:]
        path = frames[-1]["path"]

        zoom = radar.calculate_zoom(lat, self.radius_km)
        kpp = radar.km_per_pixel(lat, zoom)
        radius_px = self.radius_km / kpp
        gx, gy = radar.lat_lon_to_global_pixel(lat, lon, zoom)
        half_px = radius_px
        if self.arrival_estimate:
            half_px = max(half_px, radar.MIN_MOTION_HALF_WINDOW_PX)
        tiles = radar.tiles_around(gx, gy, half_px, zoom)

        def keys_for(frame_path: str) -> dict[tuple[int, int], _TileKey]:
            return {(x, y): (frame_path, zoom, x % 2**zoom, y) for x, y in tiles}

        def mosaic_for(frame_path: str) -> radar.Mosaic:
            blank = Image.new("L", (radar.TILE_SIZE, radar.TILE_SIZE))
            return radar.build_mosaic(
                {
                    xy: self._tiles.get(key, blank)
                    for xy, key in keys_for(frame_path).items()
                }
            )

        # Forget frames that are no longer needed and areas the tracker has left.
        wanted = {key for frame in frames for key in keys_for(frame["path"]).values()}
        self._tiles = {k: v for k, v in self._tiles.items() if k in wanted}

        missing = await self._load_tiles(list(keys_for(path).values()))
        if len(missing) == len(tiles):
            raise UpdateFailed("Cannot download the radar image from RainViewer")

        mosaic = mosaic_for(path)
        scan = await self.hass.async_add_executor_job(
            radar.scan, mosaic, gx, gy, radius_px, kpp, self.min_intensity_dbz
        )
        if missing and not scan.is_raining:
            # The rain could be in the missing part: do not claim it is dry.
            raise UpdateFailed("The radar image from RainViewer is incomplete")

        data = RainRadarData(
            is_raining=scan.is_raining,
            nearest_distance_km=scan.nearest_km,
            nearest_bearing_deg=scan.bearing_deg,
            max_intensity_dbz=scan.max_dbz,
            frame_time=datetime.fromtimestamp(frames[-1]["time"], timezone.utc),
        )
        if not self.arrival_estimate:
            return data
        if not scan.is_raining:
            data.arrival_status = STATUS_NO_RAIN
            return data

        # ---- Arrival estimate -------------------------------------------
        motion_key = (path, zoom, tuple(tiles), int(gx) // 32, int(gy) // 32)
        if self._motion is not None and self._motion[0] == motion_key:
            motion = self._motion[1]
        elif await self._load_tiles(list(wanted)):
            motion = None  # incomplete history: try again at the next update
        else:
            history = [(frame["time"], mosaic_for(frame["path"])) for frame in frames]
            motion = await self.hass.async_add_executor_job(
                radar.estimate_motion, history, gx, gy, radius_px, kpp
            )
            self._motion = (motion_key, motion)

        if motion is not None:
            data.motion_speed_kmh = round(motion.speed_kmh(kpp), 1)
            data.motion_direction_deg = round(motion.direction_deg)
            data.match_error = round(motion.match_error, 2)

        if scan.nearest_km == 0.0:
            data.arrival_status = STATUS_OVERHEAD
            data.eta_minutes = 0.0
        elif motion is None:
            data.arrival_status = STATUS_UNCERTAIN
        else:
            age = (dt_util.utcnow() - data.frame_time).total_seconds()
            data.eta_minutes = await self.hass.async_add_executor_job(
                radar.estimate_arrival,
                mosaic, motion, gx, gy, radius_px, self.min_intensity_dbz, age,
            )
            data.arrival_status = (
                STATUS_NOT_ARRIVING if data.eta_minutes is None else STATUS_ARRIVING
            )
        if data.arrival_status == STATUS_ARRIVING:
            data.approach_speed_kmh = data.motion_speed_kmh
        return data
