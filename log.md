# Changelog

All notable changes to **Deck Gyro Orbit** are documented in this file.

## [1.0.0.0] - 2026-12-13

### Added
- Non-blocking `bpy.app.timers` polling loop reading `/dev/input/event*` nodes directly via `evdev` (`EV_ABS` and `EV_KEY`).
- Frame-rate and interval-independent scaling using `time.monotonic()` elapsed delta time (`dt`) normalized against a `0.01` s baseline (`rate_scale`).
- Level-horizon 3D viewport orbiting (`level_horizon`) keeping world Z up and preventing roll drift, alongside viewport panning and trigger-driven variable-speed zooming.
- Controller input dropdowns using Xbox 360 virtual input names (`Left Stick X`, `Left Stick Y`, `Left Trigger`, `Right Stick X`, `Right Stick Y`, `Right Trigger`).
- **Show Diagnostics** toggle (default `OFF`) that hides live telemetry readouts, input event history, stat reset, and clipboard diagnostics export until needed.
- **Rescan Input Devices** operator to re-open `/dev/input/event*` device nodes on demand.

### Removed
- Gate mode, gate axis, and gate threshold settings (gyro gating is handled directly in Steam Input).
- D-pad vertical zoom axis (`zoom_hat_y_axis`) and digital button zoom fallbacks (`zoom_in_key`, `zoom_out_key`).
- Raw `EV_ABS` / `EV_KEY` technical labels in the sidebar UI.


## [1.0.0.1] - 2026-12-13


### Added
- LICENSE file.
- LICENSE header in the .py file.
