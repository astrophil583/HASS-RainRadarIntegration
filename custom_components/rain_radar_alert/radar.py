"""Radar image analysis: projection, colour decoding, motion and arrival estimate.

This module has no Home Assistant dependency so it can be tested on its own.
Everything here is CPU-bound and must run in an executor thread.
"""
from __future__ import annotations

import io
import math
import sys
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageFilter

from .palette import PALETTE_MIN_DBZ, RAIN_COLORS, SNOW_COLORS

TILE_SIZE = 256
ZOOM_MIN = 4
ZOOM_MAX = 7  # hard limit of the RainViewer public API
EARTH_CIRCUMFERENCE_KM = 40_075.0

# Pixels are stored as one byte: 0 = no echo, otherwise dBZ + ECHO_OFFSET.
ECHO_OFFSET = 1 - PALETTE_MIN_DBZ
ALPHA_THRESHOLD = 10  # more transparent than this = no echo

# Motion estimate
MOTION_STEP_S = 600.0           # displacements are expressed in pixels per 10 min
MAX_STORM_SPEED_KMH = 130.0
MIN_MOTION_HALF_WINDOW_PX = 40  # context needed around the position to match frames
MAX_MATCH_ERROR = 0.5           # 0 = frames match perfectly, 1 = nothing in common
MIN_ECHO_PIXELS = 30            # fewer than this is not enough texture to match

# Arrival estimate
ETA_HORIZON_MIN = 60
POSITION_TOLERANCE = 0.1        # cone half-width, as a fraction of the distance travelled


# ---------------------------------------------------------------------------
# Projection
# ---------------------------------------------------------------------------

def km_per_pixel(lat: float, zoom: int) -> float:
    """Ground distance (km) per pixel at the given latitude and zoom level."""
    return EARTH_CIRCUMFERENCE_KM * math.cos(math.radians(lat)) / (2**zoom * TILE_SIZE)


def calculate_zoom(lat: float, radius_km: float) -> int:
    """Pick a zoom level so the radius spans roughly 60 pixels."""
    zoom = math.log2(km_per_pixel(lat, 0) / (radius_km / 60.0))
    return max(ZOOM_MIN, min(ZOOM_MAX, round(zoom)))


def lat_lon_to_global_pixel(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    """Convert lat/lon to fractional global pixel coordinates (origin = top-left)."""
    n = 2**zoom * TILE_SIZE
    gx = (lon + 180.0) / 360.0 * n
    gy = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    return gx, gy


def tiles_around(
    gx: float, gy: float, half_px: float, zoom: int
) -> list[tuple[int, int]]:
    """Tiles overlapping the square of half-side half_px centred on (gx, gy).

    x is not wrapped at the antimeridian: use `x % 2**zoom` when building the URL.
    """
    last = 2**zoom - 1
    x0, x1 = (math.floor((gx + s * half_px) / TILE_SIZE) for s in (-1, 1))
    y0, y1 = (
        max(0, min(last, math.floor((gy + s * half_px) / TILE_SIZE))) for s in (-1, 1)
    )
    return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


# ---------------------------------------------------------------------------
# Decoding
# ---------------------------------------------------------------------------

def _build_palette() -> dict[int, int]:
    table: dict[int, int] = {}
    for colors in (RAIN_COLORS, SNOW_COLORS):
        for index, color in enumerate(colors):
            rgba = bytes.fromhex(color)
            if rgba[3] >= ALPHA_THRESHOLD:
                # Repeated colours keep the lowest dBZ.
                table.setdefault(int.from_bytes(rgba, sys.byteorder), index + 1)
    return table


_PALETTE = _build_palette()


def _nearest_echo(key: int) -> int:
    """Closest palette entry for a colour that is not in the official table."""
    rgba = key.to_bytes(4, sys.byteorder)
    if rgba[3] < ALPHA_THRESHOLD:
        return 0
    best = min(
        _PALETTE,
        key=lambda ref: sum(
            (a - b) ** 2 for a, b in zip(rgba, ref.to_bytes(4, sys.byteorder))
        ),
    )
    return _PALETTE[best]


def decode_tile(png: bytes) -> Image.Image:
    """Turn a radar PNG into a single-channel image of echo values."""
    rgba = Image.open(io.BytesIO(png)).convert("RGBA")
    if rgba.size != (TILE_SIZE, TILE_SIZE):
        raise ValueError(f"unexpected tile size {rgba.size}")
    keys = memoryview(rgba.tobytes()).cast("I")
    lookup = {
        key: _PALETTE[key] if key in _PALETTE else _nearest_echo(key)
        for key in set(keys)
    }
    return Image.frombytes("L", rgba.size, bytes(map(lookup.__getitem__, keys)))


@dataclass
class Mosaic:
    """Adjacent decoded tiles joined together; (x0, y0) is the global pixel origin."""

    image: Image.Image
    x0: int
    y0: int


def build_mosaic(tiles: dict[tuple[int, int], Image.Image]) -> Mosaic:
    """Join decoded tiles into one image."""
    xs = [x for x, _ in tiles]
    ys = [y for _, y in tiles]
    x0, y0 = min(xs), min(ys)
    size = ((max(xs) - x0 + 1) * TILE_SIZE, (max(ys) - y0 + 1) * TILE_SIZE)
    image = Image.new("L", size)
    for (x, y), tile in tiles.items():
        image.paste(tile, ((x - x0) * TILE_SIZE, (y - y0) * TILE_SIZE))
    return Mosaic(image, x0 * TILE_SIZE, y0 * TILE_SIZE)


# ---------------------------------------------------------------------------
# Scan
# ---------------------------------------------------------------------------

@dataclass
class Scan:
    """What the latest radar frame shows inside the radius."""

    nearest_km: float | None = None
    bearing_deg: float | None = None
    max_dbz: float | None = None

    @property
    def is_raining(self) -> bool:
        return self.nearest_km is not None


def scan(
    mosaic: Mosaic, gx: float, gy: float, radius_px: float, kpp: float, min_dbz: float
) -> Scan:
    """Find the nearest and the strongest echo within radius_px of (gx, gy)."""
    cx, cy = gx - mosaic.x0, gy - mosaic.y0
    width, height = mosaic.image.size
    pixels = mosaic.image.load()
    threshold = max(1, min_dbz + ECHO_OFFSET)
    limit = radius_px**2
    nearest: tuple[float, float, float] | None = None
    strongest = 0

    for y in range(max(0, int(cy - radius_px)), min(height, int(cy + radius_px) + 1)):
        dy = y + 0.5 - cy
        for x in range(max(0, int(cx - radius_px)), min(width, int(cx + radius_px) + 1)):
            value = pixels[x, y]
            if value < threshold:
                continue
            dx = x + 0.5 - cx
            dist = dx * dx + dy * dy
            if dist > limit:
                continue
            strongest = max(strongest, value)
            if nearest is None or dist < nearest[0]:
                nearest = (dist, dx, dy)

    if nearest is None:
        return Scan()
    dist_px = math.sqrt(nearest[0])
    # Closer than one pixel means overhead: the rest is quantisation error,
    # so the rain has no meaningful direction either.
    overhead = dist_px < 1.0
    return Scan(
        nearest_km=0.0 if overhead else dist_px * kpp,
        bearing_deg=None if overhead else _bearing(nearest[1], nearest[2]),
        max_dbz=float(strongest - ECHO_OFFSET),
    )


def _bearing(dx: float, dy: float) -> float:
    """Compass bearing of a pixel offset (y grows southwards)."""
    return math.degrees(math.atan2(dx, -dy)) % 360.0


# ---------------------------------------------------------------------------
# Motion
# ---------------------------------------------------------------------------

@dataclass
class Motion:
    """Displacement of the whole rain area, in pixels per second."""

    vx: float
    vy: float
    match_error: float

    def speed_kmh(self, kpp: float) -> float:
        return math.hypot(self.vx, self.vy) * kpp * 3600.0

    @property
    def direction_deg(self) -> float:
        """Compass direction the rain is moving towards."""
        return _bearing(self.vx, self.vy)


def _total(image: Image.Image) -> int:
    return sum(value * count for value, count in enumerate(image.histogram()))


def _match_error(
    old: Image.Image,
    new: Image.Image,
    window: tuple[int, int, int, int],
    dx: int,
    dy: int,
) -> float | None:
    """Mismatch (0–1) inside window once `old` is moved by (dx, dy)."""
    width, height = new.size
    # Ignore the part that would have come from outside the downloaded area.
    left, top = max(window[0], dx), max(window[1], dy)
    right, bottom = min(window[2], width + dx), min(window[3], height + dy)
    full = (window[2] - window[0]) * (window[3] - window[1])
    if right <= left or bottom <= top or (right - left) * (bottom - top) < full / 2:
        return None
    a = old.crop((left - dx, top - dy, right - dx, bottom - dy))
    b = new.crop((left, top, right, bottom))
    total = _total(a) + _total(b)
    return _total(ImageChops.difference(a, b)) / total if total else None


def estimate_motion(
    frames: list[tuple[int, Mosaic]], gx: float, gy: float, radius_px: float, kpp: float
) -> Motion | None:
    """Find the single displacement that best explains the last radar frames.

    `frames` is ordered oldest to newest as (unix time, mosaic), all covering the
    same tiles. Returns None when there is too little rain, or when the frames do
    not resemble each other enough to trust the result.
    """
    if len(frames) < 3:
        return None
    times = [time for time, _ in frames]
    images = [m.image.filter(ImageFilter.BoxBlur(1)) for _, m in frames]
    newest = frames[-1][1]
    half = max(radius_px, MIN_MOTION_HALF_WINDOW_PX)
    cx, cy = gx - newest.x0, gy - newest.y0
    window = (
        max(0, int(cx - half)),
        max(0, int(cy - half)),
        min(newest.image.width, int(cx + half) + 1),
        min(newest.image.height, int(cy + half) + 1),
    )
    if sum(newest.image.crop(window).histogram()[1:]) < MIN_ECHO_PIXELS:
        return None

    consecutive = [(i, i + 1) for i in range(len(frames) - 1)]

    def error(pairs: list[tuple[int, int]], vx: float, vy: float) -> float:
        total = 0.0
        for i, j in pairs:
            steps = (times[j] - times[i]) / MOTION_STEP_S
            value = _match_error(
                images[i], images[j], window, round(vx * steps), round(vy * steps)
            )
            if value is None:
                return 1.0
            total += value
        return total / len(pairs)

    def search(
        pairs: list[tuple[int, int]], x: float, y: float, step: float, reach: int
    ) -> tuple[float, float, float]:
        # On equal error prefer the smallest displacement from the starting point.
        best = min(
            (error(pairs, x + i * step, y + j * step), i * i + j * j, i, j)
            for i in range(-reach, reach + 1)
            for j in range(-reach, reach + 1)
        )
        return x + best[2] * step, y + best[3] * step, best[0]

    max_shift = MAX_STORM_SPEED_KMH * (MOTION_STEP_S / 3600.0) / kpp
    vx, vy, _ = search(consecutive, 0.0, 0.0, 2.0, math.ceil(max_shift / 2.0))
    vx, vy, match_error = search(consecutive, vx, vy, 1.0, 1)
    # The oldest and newest frames are further apart: use them for sub-pixel speed.
    span = (times[-1] - times[0]) / MOTION_STEP_S
    vx, vy, _ = search([(0, len(frames) - 1)], vx, vy, 1.0 / span, 2)

    if match_error > MAX_MATCH_ERROR:
        return None
    return Motion(vx / MOTION_STEP_S, vy / MOTION_STEP_S, match_error)


# ---------------------------------------------------------------------------
# Arrival
# ---------------------------------------------------------------------------

def estimate_arrival(
    mosaic: Mosaic,
    motion: Motion,
    gx: float,
    gy: float,
    radius_px: float,
    min_dbz: float,
    frame_age_s: float,
) -> float | None:
    """Minutes from now until the moving rain reaches (gx, gy), or None.

    Looks upstream along the motion vector for the first echo, inside a cone that
    widens with distance to allow for errors in the estimated direction.
    """
    cx, cy = gx - mosaic.x0, gy - mosaic.y0
    width, height = mosaic.image.size
    pixels = mosaic.image.load()
    threshold = max(1, min_dbz + ECHO_OFFSET)

    for minute in range(ETA_HORIZON_MIN + 1):
        elapsed = max(0.0, frame_age_s) + minute * 60.0
        ux, uy = motion.vx * elapsed, motion.vy * elapsed
        travelled = math.hypot(ux, uy)
        if travelled > radius_px:
            return None
        x, y = cx - ux, cy - uy
        reach = max(1.0, travelled * POSITION_TOLERANCE)
        for py in range(max(0, int(y - reach)), min(height, int(y + reach) + 1)):
            for px in range(max(0, int(x - reach)), min(width, int(x + reach) + 1)):
                if (
                    pixels[px, py] >= threshold
                    and math.hypot(px + 0.5 - x, py + 0.5 - y) <= reach
                ):
                    return float(minute)
    return None
