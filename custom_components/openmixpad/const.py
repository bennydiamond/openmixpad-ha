"""Constants for the OpenMixPad integration."""

DOMAIN = "openmixpad"

CONF_PORT_DEFAULT = 8080

# The device pushes a `sensors` frame every 5 s, so any silence longer than this means the link is
# dead (the device only pings every 30 s and never times a silent client out, so we do it here).
HEARTBEAT_INTERVAL = 5.0
HEARTBEAT_TIMEOUT = 15.0
RECONNECT_MIN = 1.0
RECONNECT_MAX = 10.0
COMMAND_TIMEOUT = 5.0
FIRST_STATE_TIMEOUT = 10.0
