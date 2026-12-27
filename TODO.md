# To do

- [x] **Limit the actions a device can ask for** (2026-12-27): a minimum time between two actions on an entity, and a maximum number of the same action in a rolling window (`custom_components/openmixpad/action_limiter.py`). The thresholds are to be checked on a real device: long slider drags, held volume buttons, fast taps.
- [x] **Limit the buttons of the notifications** (2026-12-27), which can start automations (`openmixpad_notification_action`): the same two limits, for all of them together.
- [ ] **Limit the device's other requests too.** Nothing limits the camera streams the device asks for (`ha_request_stream`), and the requests for the entity catalogue and the light icon.
- [ ] **Limit actions on the device as well**, in the firmware, before they are sent. It protects from a bug or a stuck touch, not from a hijacked device, which would ignore it.
