# <img src="custom_components/rain_radar_alert/brand/icon@2x.png" width="48" align="center" alt=""> Rain Radar Alert

Home Assistant custom integration that detects precipitation near your location using the [RainViewer](https://www.rainviewer.com/api.html) public radar API.

---

## How it works

Every 5 minutes the integration checks whether RainViewer has published a new radar frame. If so, it downloads the map tiles for your area and scans each pixel inside your configured radius. Pixel colour is converted to radar reflectivity (dBZ) with RainViewer's official palette to determine whether rain is present and how intense it is. Optionally, it compares the latest frames to estimate when the rain will reach you.

**Cautious by design:** with the default threshold (0 dBZ) even very weak echoes are reported, including some that may never reach the ground. For fewer alerts, raise the minimum intensity to 15–20 dBZ.

---

## Installation

### Via HACS (recommended)

1. **Install.** Open the repository in HACS, confirm adding it if asked, and click **Download** (or **Install**):

   [![Open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=astrophil583&repository=HASS-RainRadarIntegration&category=integration)

2. **Restart Home Assistant.**
3. **Configure — only after steps 1 and 2.** This button does not install anything:

   [![Set up Rain Radar Alert.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=rain_radar_alert)

<details>
<summary>Something not working?</summary>

**"This integration does not support configuration via the UI"**: the integration is not installed yet, or Home Assistant has not been restarted. Go back to step 1.

**HACS still shows the old name "Rain Radar"**: in HACS open **⋮ → Custom repositories**, delete this repository, restart Home Assistant and start again from step 1.

**The buttons do not open your Home Assistant**: do it by hand.

1. In HACS, click the three-dot menu **⋮** in the top-right corner and choose **Custom repositories**.
2. Paste `https://github.com/astrophil583/HASS-RainRadarIntegration`, select the type **Integration** and click **Add**.
3. Search for **Rain Radar Alert**, click **Download** and restart Home Assistant.
4. Go to **Settings → Devices & Services → Add integration** and search for **Rain Radar Alert**.

</details>

Future updates will appear in Home Assistant: click **Update** and restart.

### Manual

1. Copy the `custom_components/rain_radar_alert` folder into your Home Assistant `custom_components` directory.
2. Restart Home Assistant.
3. Go to **Settings → Devices & Services → Add integration** and search for **Rain Radar Alert**.

**Requirement:** [Pillow](https://pypi.org/project/Pillow/) ≥ 9.0.0 (installed automatically by HA).

---

## Upgrading from 1.x ("Rain Radar")

Version 2.0.0 has a new name and a new internal identifier. Home Assistant treats it as a new integration, so it has to be set up again:

1. Note your settings, then delete **Rain Radar** from **Settings → Devices & Services**.
2. Install the new version by following [Installation](#installation) up to the restart. If `custom_components/rain_radar` is still there, delete it before restarting.
3. Add **Rain Radar Alert** and enter your settings again. The arrival estimate is off by default: turn it on if you want it.
4. Check your automations. Entity IDs normally stay the same if you use the same position or tracker and had not renamed them.

---

## Setup

### Step 1 — choose a location mode

| Mode | Description |
|------|-------------|
| **Fixed position** | Monitor a static set of coordinates |
| **Device tracker** | Follow a mobile device; coordinates are read live each update |

### Step 2 — configure the area

| Option | Default | Range | Notes |
|--------|---------|-------|-------|
| Latitude / Longitude | HA location | — | Fixed mode only |
| Device tracker | — | — | Tracker mode only; must have GPS attributes |
| Search radius | 50 km | 1–500 km | Circle around the position to scan |
| Min intensity | 0 dBZ | 0–70 dBZ | Pixels below this threshold are ignored |
| Estimate rain arrival ![BETA](https://img.shields.io/badge/BETA-orange) | off | on/off | Adds the speed and ETA sensors (see below) |

> **Intensity reference:** 0–10 dBZ ≈ very weak echo, may not reach the ground · 15 dBZ ≈ drizzle · 30 dBZ ≈ moderate rain · 45 dBZ ≈ heavy rain

All options can be changed later via **Configure** in the integration card without reinstalling.

---

## Entities

Each entry creates one device with four entities, plus two when the arrival estimate is on.

| Entity | Type | Unit | Description |
|--------|------|------|-------------|
| Rain detected | `binary_sensor` | on/off | ON when rain is found inside the radius |
| Nearest precipitation | `sensor` | km | Distance to the closest rain pixel |
| Nearest precipitation bearing | `sensor` | ° | Compass bearing to the closest rain (0° = N, 90° = E, …) |
| Storm approach speed ![BETA](https://img.shields.io/badge/BETA-orange) | `sensor` | km/h | Speed of the rain heading towards you (arrival estimate only) |
| Rain ETA ![BETA](https://img.shields.io/badge/BETA-orange) | `sensor` | min | Estimated minutes until rain reaches your position (arrival estimate only) |
| Maximum intensity | `sensor` | dBZ | Highest reflectivity value found inside the radius |

Sensors that have no meaningful value return **unknown**: the distance/bearing/intensity sensors when no rain is detected, and the approach/ETA sensors when no rain is expected to reach you within the hour. When rain is already overhead (distance 0 km), bearing and approach speed are **unknown** too. If the radar image cannot be downloaded, all entities become **unavailable** instead of reporting dry weather.

---

## Rain arrival estimate ![BETA](https://img.shields.io/badge/BETA-orange)

Off by default for new entries: enable it during setup or later via **Configure**. Turning it off removes the two sensors.

The integration compares the last **4 radar frames (30 minutes)** to find how the whole rain area is moving, then checks whether that movement brings rain over your position within the next **60 minutes**. Past frames are already available from RainViewer, so an estimate is possible right after a restart.

The ETA sensor shows **0** when rain is already overhead and **unknown** when no arrival is expected. Its attributes explain the result:

| Attribute | Meaning |
|-----------|---------|
| `status` | `arriving`, `not_arriving`, `rain_overhead`, `no_rain`, or `motion_uncertain` (the frames are missing or too different to tell) |
| `rain_speed_kmh`, `rain_direction_deg` | How fast the rain moves and where it is heading |
| `match_error` | 0 = the frames match perfectly; above 0.5 the estimate is discarded |
| `radar_time` | Time of the radar frame in use |

It assumes that rain keeps moving in a straight line without growing or fading, so it works best with well-defined fronts and is less reliable with scattered showers that form and dissolve on the spot. In a small test on real radar data, about 3 predictions out of 10 were wrong.

---

## Device tracker mode

When a `device_tracker` entity is selected, the coordinator reads the tracker's `latitude` and `longitude` attributes at every update. This means the monitored circle automatically follows wherever the device is.

If the tracker is unavailable or has no GPS fix, the update is skipped and Home Assistant marks the entities as unavailable until the next successful fetch.

---

## Automation examples

Entity IDs normally include the entry name (coordinates or tracker). Replace the shortened IDs below with your own.

### Alert when rain is approaching

```yaml
automation:
  - alias: "Storm approaching alert"
    trigger:
      - platform: state
        entity_id: sensor.rain_radar_rain_eta
    condition:
      - condition: template
        value_template: "{{ states('sensor.rain_radar_rain_eta') not in ['unknown', 'unavailable'] }}"
      - condition: numeric_state
        entity_id: sensor.rain_radar_rain_eta
        below: 30
    action:
      - service: notify.mobile_app
        data:
          title: "Rain in {{ states('sensor.rain_radar_rain_eta') | int }} minutes"
          message: >
            Storm approaching from {{ states('sensor.rain_radar_nearest_precipitation_bearing') }}°
            at {{ states('sensor.rain_radar_storm_approach_speed') }} km/h,
            currently {{ states('sensor.rain_radar_nearest_precipitation') }} km away.
```

### Alert when rain is detected nearby

```yaml
automation:
  - alias: "Rain nearby alert"
    trigger:
      - platform: state
        entity_id: binary_sensor.rain_radar_rain_detected
        to: "on"
    condition:
      - condition: numeric_state
        entity_id: sensor.rain_radar_nearest_precipitation
        below: 20
    action:
      - service: notify.mobile_app
        data:
          title: "Rain incoming"
          message: >
            Rain detected {{ states('sensor.rain_radar_nearest_precipitation') }} km away
            (bearing {{ states('sensor.rain_radar_nearest_precipitation_bearing') }}°),
            intensity {{ states('sensor.rain_radar_maximum_intensity') }} dBZ.
```

---

## Limitations

- Radar data is updated by RainViewer roughly every 10 minutes; the integration checks every 5 minutes and downloads each radar tile only once.
- At very small radii (< 5 km) the tile zoom may not have sufficient resolution to detect small cells.
- The arrival estimate is experimental: it can miss showers or announce rain that never arrives.
- RainViewer coverage varies by region; areas without radar stations will show no data.

---

## Credits and terms of use

Weather data by [RainViewer](https://www.rainviewer.com/). Its public API is free for personal and educational use and allows 100 requests per minute per IP address.
