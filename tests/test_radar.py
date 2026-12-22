"""Tests for the radar analysis (no Home Assistant needed)."""
import io

import pytest
from PIL import Image, ImageDraw

from custom_components.rain_radar_alert import radar
from custom_components.rain_radar_alert.palette import RAIN_COLORS, SNOW_COLORS

KPP = 0.87


def png(color: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (256, 256), tuple(bytes.fromhex(color))).save(out, "PNG")
    return out.getvalue()


@pytest.mark.parametrize("colors", [RAIN_COLORS, SNOW_COLORS])
def test_palette_round_trip(colors):
    for dbz in (-5, 0, 5, 10, 15, 20, 30, 45, 60):
        value = radar.decode_tile(png(colors[dbz + 10])).getpixel((0, 0))
        assert value - radar.ECHO_OFFSET == dbz


def test_transparent_and_unknown_colours():
    assert radar.decode_tile(png("00000000")).getpixel((0, 0)) == 0
    # one step away from the official 30 dBZ colour
    assert radar.decode_tile(png("005589ff")).getpixel((0, 0)) == 30 + radar.ECHO_OFFSET


def mosaic(*blobs, dbz=30):
    image = Image.new("L", (512, 512))
    draw = ImageDraw.Draw(image)
    for x, y, r in blobs:
        draw.ellipse((x - r, y - r, x + r, y + r), fill=dbz + radar.ECHO_OFFSET)
    return radar.Mosaic(image, 0, 0)


def test_scan():
    rain = mosaic((290, 256, 5))
    result = radar.scan(rain, 256, 256, 58, KPP, 0)
    assert result.nearest_km == pytest.approx(29 * KPP, abs=KPP)
    assert result.bearing_deg == pytest.approx(90, abs=3)
    assert result.max_dbz == 30
    assert not radar.scan(rain, 256, 256, 58, KPP, 31).is_raining
    assert not radar.scan(rain, 256, 256, 20, KPP, 0).is_raining
    overhead = radar.scan(rain, 290, 256, 58, KPP, 0)
    assert overhead.nearest_km == 0
    assert overhead.bearing_deg is None


def moving(vx, vy):
    """Four frames, 10 minutes apart, moving by (vx, vy) pixels per frame."""
    cells = [(215, 250, 8), (200, 270, 5), (225, 230, 4)]
    return [
        (i * 600, mosaic(*((x + (i - 3) * vx, y + (i - 3) * vy, r) for x, y, r in cells)))
        for i in range(4)
    ]


@pytest.mark.parametrize("velocity", [(9, 0), (-6, 4), (0, 0)])
def test_motion(velocity):
    motion = radar.estimate_motion(moving(*velocity), 256, 256, 58, KPP)
    assert motion.vx * 600 == pytest.approx(velocity[0], abs=0.4)
    assert motion.vy * 600 == pytest.approx(velocity[1], abs=0.4)


def test_arrival():
    frames = moving(9, 0)
    motion = radar.estimate_motion(frames, 256, 256, 58, KPP)
    args = (frames[-1][1], motion, 256, 256, 58, 0)
    eta = radar.estimate_arrival(*args, 0)  # edge is 33 px away at 0.9 px/min
    assert eta == pytest.approx(35, abs=5)
    assert radar.estimate_arrival(*args, 600) == pytest.approx(eta - 10, abs=1)


def test_rain_moving_away_has_no_arrival():
    frames = moving(-9, 0)
    motion = radar.estimate_motion(frames, 256, 256, 58, KPP)
    assert radar.estimate_arrival(frames[-1][1], motion, 256, 256, 58, 0, 0) is None


def test_no_motion_without_rain_or_resemblance():
    empty = [(i * 600, mosaic()) for i in range(4)]
    assert radar.estimate_motion(empty, 256, 256, 58, KPP) is None
    spots = [(210, 210, 6), (300, 300, 6), (210, 300, 6), (300, 210, 6)]
    random = [(i * 600, mosaic(spot)) for i, spot in enumerate(spots)]
    assert radar.estimate_motion(random, 256, 256, 58, KPP) is None


def test_tiles_around():
    assert radar.tiles_around(300, 300, 10, 7) == [(1, 1)]
    assert len(radar.tiles_around(256, 256, 10, 7)) == 4
    assert radar.tiles_around(5, 300, 10, 7) == [(-1, 1), (0, 1)]
