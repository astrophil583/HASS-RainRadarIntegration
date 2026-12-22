"""Constants for the Rain Radar integration."""

DOMAIN = "rain_radar"

CONF_LATITUDE = "latitude"
CONF_LONGITUDE = "longitude"
CONF_RADIUS = "radius"
CONF_MIN_INTENSITY = "min_intensity"
CONF_LOCATION_MODE = "location_mode"
CONF_DEVICE_TRACKER = "device_tracker"
CONF_ARRIVAL_ESTIMATE = "arrival_estimate"

LOCATION_MODE_FIXED = "fixed"
LOCATION_MODE_TRACKER = "tracker"

DEFAULT_RADIUS = 50         # km
DEFAULT_MIN_INTENSITY = 0   # dBZ — deliberately cautious: very weak echoes count too
LEGACY_DEFAULT_MIN_INTENSITY = 10  # default up to 1.0.0
DEFAULT_ARRIVAL_ESTIMATE = False

UPDATE_INTERVAL_MINUTES = 5
ATTRIBUTION = "Weather data by RainViewer (https://www.rainviewer.com/)"

RAINVIEWER_API_URL = "https://api.rainviewer.com/public/weather-maps.json"
TILE_URL = "https://tilecache.rainviewer.com{path}/256/{zoom}/{x}/{y}/2/1_1.png"

MAX_PARALLEL_DOWNLOADS = 4
MOTION_FRAMES = 4  # radar frames compared by the arrival estimate (30 minutes)
