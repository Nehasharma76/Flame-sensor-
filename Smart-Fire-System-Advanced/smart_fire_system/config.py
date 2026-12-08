"""Central configuration for the Smart Fire Detection & Evacuation System.

Everything a student may want to change WITHOUT touching the logic lives here:
sensor -> room mapping, serial-port settings, wording and map colours.
"""
from __future__ import annotations

from pathlib import Path

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
BUILDING_FILE = BASE_DIR / "data" / "building.json"
DB_FILE = BASE_DIR / "data" / "fire_system.db"      # SQLite event / reading log (git-ignored)

# --------------------------------------------------------------------------
# Wording (kept in one place so the safety wording is always consistent)
# --------------------------------------------------------------------------
APP_TITLE = "Smart Fire Detection & Evacuation System"
ROUTE_LABEL = "Recommended available evacuation route based on detected fire zones."
DISCLAIMER = (
    "College prototype - not a certified fire-safety or emergency-evacuation system. "
    "Routes are calculated on a simplified model of the building and must not be "
    "used for real-world emergency decisions."
)

# --------------------------------------------------------------------------
# Sensor mapping:  sensor id  ->  building node id (must be a "room" in building.json)
# Change this dictionary if you move a sensor to a different room.
# --------------------------------------------------------------------------
SENSOR_MAP: dict[str, str] = {
    "S1": "ROOM_101",
    "S2": "ROOM_102",
    "S3": "ROOM_103",
    "S4": "ROOM_104",
    "S5": "ROOM_105",
    "S6": "ROOM_106",
    "S7": "ROOM_107",
    "S8": "ROOM_108",
}

# --------------------------------------------------------------------------
# Status / event names
# --------------------------------------------------------------------------
STATUS_NORMAL = "NORMAL"
STATUS_WARNING = "WARNING"   # early warning: abnormal readings, fire NOT confirmed
STATUS_FIRE = "FIRE"

EVENT_FIRE = "FIRE"
EVENT_CLEARED = "CLEARED"
EVENT_WARNING = "WARNING"
EVENT_WARNING_CLEARED = "WARNING CLEARED"
EVENT_OFFLINE = "SENSOR OFFLINE"
EVENT_ONLINE = "SENSOR ONLINE"
EVENT_BLOCKED = "BLOCKED"
EVENT_UNBLOCKED = "UNBLOCKED"
EVENT_ALERT = "ALERT SENT"

MAX_EVENT_LOG = 500  # oldest events are dropped after this many

# --------------------------------------------------------------------------
# Data source modes (Streamlit sidebar)
# --------------------------------------------------------------------------
MODE_SIMULATION = "Simulation Mode"
MODE_SERIAL = "Arduino Serial Mode"

# --------------------------------------------------------------------------
# Serial (Arduino) settings - only used in Arduino Serial Mode
# --------------------------------------------------------------------------
SERIAL_DEFAULT_PORT = "COM3"          # Windows example; Linux: /dev/ttyACM0
SERIAL_BAUD_RATES = [9600, 19200, 38400, 57600, 115200]
SERIAL_DEFAULT_BAUD = 9600            # must match Serial.begin(...) in the Arduino sketch
SERIAL_READ_TIMEOUT_S = 0.1
SERIAL_POLL_SECONDS = 1.0             # dashboard refresh rate in serial mode

SENSOR_TIMEOUT_S = 5.0                # no data for this long -> sensor shown as OFFLINE

# Sidebar selectbox sentinel: "route starts at each fire zone"
ROUTE_ORIGIN_DEFAULT = "__fire_zones__"

# --------------------------------------------------------------------------
# Map colours.  Colour is never the ONLY signal - every state also has a
# text label and an icon (see modules/map_view.py).
#   state -> (fill, border, text colour, border width)
# --------------------------------------------------------------------------
MAP_STYLES: dict[str, tuple[str, str, str, float]] = {
    "normal":           ("#dcfce7", "#16a34a", "#14532d", 2),
    "fire":             ("#ef4444", "#7f1d1d", "#ffffff", 4),
    "blocked":          ("#d1d5db", "#4b5563", "#111827", 3),
    "route":            ("#dbeafe", "#1d4ed8", "#1e3a8a", 3),
    "corridor":         ("#e2e8f0", "#64748b", "#0f172a", 2),
    "exit":             ("#f0fdf4", "#15803d", "#14532d", 3),
    "exit_recommended": ("#22c55e", "#166534", "#052e16", 4),
    "warning":          ("#fef3c7", "#d97706", "#78350f", 4),   # early warning (sensor level)
    "at_risk":          ("#ffedd5", "#ea580c", "#7c2d12", 3),   # predicted fire spread
    "offline":          ("#e5e7eb", "#9ca3af", "#374151", 2),   # sensor not reporting
}
MAP_BACKGROUND = "#f1f5f9"
DOOR_COLOR = "#94a3b8"
ROUTE_COLORS = ["#1d4ed8", "#7c3aed", "#c2410c", "#0e7490"]
ROUTE_DASHES = ["solid", "dash", "dot", "dashdot"]


# ==========================================================================
# ADVANCED FEATURES (v2)
# ==========================================================================

# --------------------------------------------------------------------------
# Multi-sensor fusion (flame + smoke/gas + temperature per room)
#   Raw readings come from: KY-026 flame (0/1), MQ-2 smoke (ADC 0-1023), LM35 / DHT22 (deg C)
# --------------------------------------------------------------------------
SMOKE_WARN_ADC = 300          # MQ-2 value where smoke starts to count
SMOKE_FIRE_ADC = 600          # MQ-2 value that counts as "full" smoke evidence
TEMP_WARN_C = 40.0            # temperature where heat starts to count
TEMP_FIRE_C = 65.0            # temperature that counts as "full" heat evidence
TEMP_HARD_C = 80.0            # absolute limit: at/above this the room is on FIRE
W_FLAME, W_SMOKE, W_TEMP = 0.40, 0.30, 0.30     # fusion weights (sum = 1.0)

RATE_WINDOW_S = 10.0          # window for the rate-of-rise (least-squares slope)
RATE_MIN_SPAN_S = 3.0         # need at least this much history before using the slope
RATE_THRESHOLD_C_PER_MIN = 8.3  # classic rate-of-rise heat-detector threshold (~15 F/min)
RATE_BONUS = 0.15             # added to the score when the threshold is exceeded

WARN_SCORE = 0.20             # score >= this  -> WARNING
FIRE_SCORE = 0.55             # score >= this  -> FIRE
FLAME_CONFIRM_SAMPLES = 3     # flame alone must persist this many samples to become FIRE
CLEAR_CONFIRM_SAMPLES = 3     # calm samples needed before the level is lowered (hysteresis)

# Plausible sensor ranges. A value outside the range is a SENSOR FAULT and is ignored.
VALID_TEMP_RANGE_C = (-40.0, 125.0)
VALID_SMOKE_RANGE = (0.0, 1023.0)

HISTORY_POINTS = 300          # per-sensor samples kept for the live charts

# --------------------------------------------------------------------------
# Simulator (physical model of a growing fire)
# --------------------------------------------------------------------------
SIM_GROWTH_S = 30.0           # seconds for a triggered fire to reach full intensity
SIM_FLAME_ONSET = 0.55        # fire intensity at which the flame sensor starts to see it
SIM_AMBIENT_TEMP_C = 24.0
SIM_AMBIENT_SMOKE = 120.0
SIM_FIRE_TEMP_RISE_C = 60.0   # temperature rise at full intensity
SIM_FIRE_SMOKE_RISE = 650.0   # smoke (ADC) rise at full intensity
SIM_COOKING_SMOKE = 520.0     # false-alarm scenario: smoke only, no heat, no flame
SIM_TEMP_NOISE_C = 0.25
SIM_SMOKE_NOISE = 8.0

# --------------------------------------------------------------------------
# Time-aware evacuation routing + fire-spread prediction
# --------------------------------------------------------------------------
WALK_SPEED_MPS = 1.2          # evacuee walking speed (m/s)
SAFETY_MARGIN_S = 5.0         # a route must reach a place this many seconds BEFORE the fire
SPREAD_SECONDS = {"room": 60.0, "corridor": 30.0}   # time for fire to enter a neighbouring place
DEFAULT_HORIZON_S = 60        # map shows places the fire may reach within this many seconds
MAX_HORIZON_S = 180

# --------------------------------------------------------------------------
# Persistent storage (SQLite)
# --------------------------------------------------------------------------
READING_LOG_INTERVAL_S = 5.0  # store a sensor snapshot at most this often
MAX_STORED_ROWS = 200_000     # oldest readings are purged beyond this

# --------------------------------------------------------------------------
# Alert delivery.  Credentials are read from ENVIRONMENT VARIABLES (never hard-code them):
#   FIRE_TELEGRAM_TOKEN, FIRE_TELEGRAM_CHAT_ID
#   FIRE_SMTP_HOST, FIRE_SMTP_PORT, FIRE_SMTP_USER, FIRE_SMTP_PASSWORD, FIRE_EMAIL_FROM, FIRE_EMAIL_TO
#   FIRE_TWILIO_SID, FIRE_TWILIO_TOKEN, FIRE_TWILIO_FROM, FIRE_SMS_TO
#   FIRE_WEBHOOK_URL            (Slack / Discord / any HTTP endpoint, JSON POST)
#   FIRE_ESP32_URL              (e.g. http://192.168.1.50 - remote siren/relay node)
# --------------------------------------------------------------------------
ALERT_COOLDOWN_S = 15.0       # minimum gap between two alert messages
ALERT_REPEAT_S = 120.0        # reminder interval while the fire is still active
ALERT_HTTP_TIMEOUT_S = 6.0
