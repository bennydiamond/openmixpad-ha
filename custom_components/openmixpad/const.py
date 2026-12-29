"""Constants for the OpenMixPad integration."""

DOMAIN = "openmixpad"

CONF_PORT_DEFAULT = 443
CONF_CERT_SHA256 = "cert_sha256"
CONF_CONFIRM_PASSWORD = "confirm_password"  # a field of the config flow, never stored
CONF_HA_TOKEN = "ha_token"
CONF_GITHUB_TOKEN = "github_token"
FIRMWARE_REPOSITORY = "bennydiamond/openmixpad-fw-d1"
CONF_EXPOSED_ENTITIES = "exposed_entities"
CONF_CONTROLLABLE_ENTITIES = "controllable_entities"
SUPPORTED_CONTROLLABLE_DOMAINS = (
    "media_player",
    "light",
    "switch",
    "input_boolean",
    "automation",
    "button",
    "input_button",
    "scene",
    "script",
    "cover",
    "valve",
    "climate",
    "fan",
    "humidifier",
    "water_heater",
    "lock",
    "alarm_control_panel",
    "vacuum",
    "lawn_mower",
    "todo",
    "number",
    "input_number",
    "select",
    "input_select",
    "date",
    "time",
    "datetime",
    "input_datetime",
    "siren",
    "remote",
    "update",
    "timer",
    "counter",
)
SUPPORTED_EXPOSED_DOMAINS = (
    "sensor",
    "binary_sensor",
    "weather",
    "climate",
    "lock",
    "cover",
    "alarm_control_panel",
    "vacuum",
    "lawn_mower",
    "person",
    "device_tracker",
    "media_player",
    "light",
    "calendar",
    "todo",
    "fan",
    "humidifier",
    "water_heater",
    "valve",
    "air_quality",
    # Entities that hold one value, shown by the sensor widget.
    "number",
    "select",
    "text",
    "date",
    "time",
    "datetime",
    "button",
    "scene",
    "script",
    "switch",
    "automation",
    "event",
    "input_boolean",
    "input_number",
    "input_select",
    "input_text",
    "input_datetime",
    "input_button",
    "update",
    "siren",
    "remote",
    "camera",
    "image",
    "geo_location",
    "timer",
    "counter",
)

# The device pushes a `sensors` frame every 5 s, so any silence longer than this means the link is
# dead (the device only pings every 30 s and never times a silent client out, so we do it here).
HEARTBEAT_INTERVAL = 5.0
HEARTBEAT_TIMEOUT = 15.0
RECONNECT_MIN = 1.0
RECONNECT_MAX = 10.0
COMMAND_TIMEOUT = 5.0
FIRST_STATE_TIMEOUT = 10.0
# Long enough that a restart, a firmware update or a short Wi-Fi drop raises no repair issue.
OFFLINE_ISSUE_DELAY = 600.0
