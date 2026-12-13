# Virtual 3D-Mouse - Blender add-on for 3D viewport navigation via evdev
# Copyright (C) 2026 Blissful
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

bl_info = {
    "name": "Virtual 3D-Mouse",
    "author": "Blissful",
    "version": (1, 0, 0, 0),
    "blender": (5, 3, 0),
    "location": "View3D > Sidebar (N) > v3Dm",
    "description": "Orbit, pan, and zoom 3D viewport using controller inputs",
    "category": "3D View",
}

import errno
import fcntl
import glob
import math
import os
import struct
import time
import traceback
import bpy
from mathutils import Matrix, Quaternion, Vector

EV_FORMAT = "llHHi"
EV_SIZE = struct.calcsize(EV_FORMAT)
EV_KEY = 1
EV_ABS = 3
ABS_X = 0
ABS_Y = 1
ABS_Z = 2
ABS_RX = 3
ABS_RY = 4
ABS_RZ = 5

XBOX_AXIS_ITEMS = (
    ("0", "Left Stick X", "Horizontal movement on the left stick (or mapped input)"),
    ("1", "Left Stick Y", "Vertical movement on the left stick (or mapped input)"),
    ("2", "Left Trigger", "Analog pull on the left trigger (or mapped input)"),
    ("3", "Right Stick X", "Horizontal movement on the right stick (or mapped input)"),
    ("4", "Right Stick Y", "Vertical movement on the right stick (or mapped input)"),
    ("5", "Right Trigger", "Analog pull on the right trigger (or mapped input)"),
)

EVIOCGNAME_256 = 0x81004506
EVIOCGABS_BASE = 0x80184540
ABSINFO_FMT = "6i"  # value, minimum, maximum, fuzz, flat, resolution
MAX_STORED_ERRORS = 50
BASELINE_INTERVAL = 0.01
_LAST_TICK_TIME = None

_INPUT_STATE = {
    "devs": [],         # dicts: path, name, fd, abs_info, reads, abs_events, key_events, seen_abs, seen_key
    "errors": [],       # open/read error strings (capped at MAX_STORED_ERRORS)
    "last_error": "none",
    "gyro_x_norm": 0.0,
    "gyro_y_norm": 0.0,
    "pan_x_norm": 0.0,
    "pan_y_norm": 0.0,
    "zoom_in_norm": 0.0,
    "zoom_out_norm": 0.0,
    "last_abs": "none",
    "last_key": "none",
    "seen_summary": "none",
    "seen_key_summary": "none",
    "recent_abs": [],   # last ~12 (path:cX=val) entries
    "matched_pads": [],
}


def _axis_code(enum_val: str) -> int:
    try:
        return int(enum_val)
    except (TypeError, ValueError):
        return 0


def _record_error(msg: str):
    errs = _INPUT_STATE["errors"]
    errs.append(msg)
    if len(errs) > MAX_STORED_ERRORS:
        del errs[:-MAX_STORED_ERRORS]


def _reset_live_inputs():
    _INPUT_STATE["gyro_x_norm"] = 0.0
    _INPUT_STATE["gyro_y_norm"] = 0.0
    _INPUT_STATE["pan_x_norm"] = 0.0
    _INPUT_STATE["pan_y_norm"] = 0.0
    _INPUT_STATE["zoom_in_norm"] = 0.0
    _INPUT_STATE["zoom_out_norm"] = 0.0


def _is_pad_device(name: str, abs_info: dict) -> bool:
    return (
        "X-Box 360 pad" in name
        or "Steam Controller" in name
        or "Valve" in name
        or ABS_RZ in abs_info
        or ABS_Z in abs_info
    )


def _close_input_devices():
    for item in _INPUT_STATE["devs"]:
        try:
            os.close(item["fd"])
        except OSError:
            pass
    _INPUT_STATE["devs"] = []
    _INPUT_STATE["matched_pads"] = []
    _reset_live_inputs()


def _open_input_devices():
    _close_input_devices()
    _INPUT_STATE["errors"] = []
    _INPUT_STATE["last_error"] = "none"
    matched = []

    paths = sorted(glob.glob("/dev/input/event*"))
    if not paths:
        _record_error("No /dev/input/event* nodes found")

    for path in paths:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            name_buf = bytearray(256)
            fcntl.ioctl(fd, EVIOCGNAME_256, name_buf)
            name = name_buf.split(b"\x00", 1)[0].decode("utf-8", errors="replace")

            abs_info = {}
            for code in range(0, 64):
                try:
                    info_buf = bytearray(struct.calcsize(ABSINFO_FMT))
                    fcntl.ioctl(fd, EVIOCGABS_BASE + code, info_buf)
                    val, minimum, maximum, _fuzz, _flat, _res = struct.unpack(ABSINFO_FMT, info_buf)
                    if maximum > minimum:
                        abs_info[code] = (val, minimum, maximum)
                except OSError:
                    continue

            if _is_pad_device(name, abs_info):
                matched.append(path)

            _INPUT_STATE["devs"].append({
                "path": path,
                "name": name,
                "fd": fd,
                "abs_info": abs_info,
                "reads": 0,
                "abs_events": 0,
                "key_events": 0,
                "seen_abs": {},  # code -> {"min": int, "max": int, "last": int, "count": int}
                "seen_key": {},  # code -> {"last": int, "count": int}
            })
        except OSError as exc:
            _record_error(f"{path}: {exc}")

    _INPUT_STATE["matched_pads"] = matched


def _rebuild_seen_summary():
    parts = []
    key_parts = []
    for d in _INPUT_STATE["devs"]:
        bname = os.path.basename(d["path"])
        if d["seen_abs"]:
            codes = ", ".join(
                f"c{c}[{st['min']}..{st['max']},last={st['last']}]"
                for c, st in sorted(d["seen_abs"].items())
            )
            parts.append(f"{bname}: {codes}")
        if d["seen_key"]:
            kcodes = ", ".join(
                f"k{k}[last={st['last']},n={st['count']}]"
                for k, st in sorted(d["seen_key"].items())
            )
            key_parts.append(f"{bname}: {kcodes}")
    _INPUT_STATE["seen_summary"] = " | ".join(parts) if parts else "none"
    _INPUT_STATE["seen_key_summary"] = " | ".join(key_parts) if key_parts else "none"


def _reset_abs_stats():
    for dev in _INPUT_STATE["devs"]:
        dev["seen_abs"].clear()
        dev["seen_key"].clear()
        dev["abs_events"] = 0
        dev["key_events"] = 0
        dev["reads"] = 0
    _INPUT_STATE["recent_abs"].clear()
    _INPUT_STATE["seen_summary"] = "none"
    _INPUT_STATE["seen_key_summary"] = "none"
    _INPUT_STATE["last_abs"] = "none"
    _INPUT_STATE["last_key"] = "none"
    _reset_live_inputs()


def _normalize_axis(raw_val: int, minimum: int, maximum: int, deadzone: float) -> float:
    span = maximum - minimum
    if span <= 0:
        return 0.0
    center = (minimum + maximum) * 0.5
    half_span = span * 0.5
    norm = (raw_val - center) / half_span
    norm = max(-1.0, min(1.0, norm))
    if abs(norm) < deadzone:
        return 0.0
    sign = 1.0 if norm > 0.0 else -1.0
    return sign * ((abs(norm) - deadzone) / max(1e-6, 1.0 - deadzone))


def _normalize_trigger(raw_val: int, minimum: int, maximum: int, deadzone: float) -> float:
    span = maximum - minimum
    if span <= 0:
        return 0.0
    frac = (raw_val - minimum) / span
    frac = max(0.0, min(1.0, frac))
    dz = max(0.0, min(0.95, deadzone))
    if frac <= dz:
        return 0.0
    return (frac - dz) / max(1e-6, 1.0 - dz)


def _record_abs(dev: dict, code: int, val: int, track_history: bool):
    if not track_history:
        return
    path = dev["path"]
    _INPUT_STATE["last_abs"] = f"{os.path.basename(path)} c{code}={val}"
    hist = _INPUT_STATE["recent_abs"]
    hist.append(f"{os.path.basename(path)}:c{code}={val}")
    if len(hist) > 12:
        del hist[:-12]

    seen = dev["seen_abs"].get(code)
    if seen is None:
        dev["seen_abs"][code] = {"min": val, "max": val, "last": val, "count": 1}
    else:
        if val < seen["min"]:
            seen["min"] = val
        if val > seen["max"]:
            seen["max"] = val
        seen["last"] = val
        seen["count"] += 1


def _record_key(dev: dict, code: int, val: int, track_history: bool):
    if not track_history:
        return
    path = dev["path"]
    _INPUT_STATE["last_key"] = f"{os.path.basename(path)} k{code}={val}"
    seen = dev["seen_key"].get(code)
    if seen is None:
        dev["seen_key"][code] = {"last": val, "count": 1}
    else:
        seen["last"] = val
        seen["count"] += 1


def _poll_evdev(
    gyro_x_code: int,
    gyro_y_code: int,
    pan_x_code: int,
    pan_y_code: int,
    zoom_in_axis: int,
    zoom_out_axis: int,
    deadzone: float,
    trigger_deadzone: float,
    track_history: bool,
):
    any_new_ev = False
    dead_devs = []

    for dev in _INPUT_STATE["devs"]:
        fd = dev["fd"]
        abs_info = dev["abs_info"]
        while True:
            try:
                data = os.read(fd, EV_SIZE * 128)
            except BlockingIOError:
                break
            except OSError as exc:
                if exc.errno == errno.ENODEV:
                    dead_devs.append(dev)
                else:
                    _record_error(f"read {dev['path']}: {exc}")
                break
            if not data:
                break

            dev["reads"] += 1
            for off in range(0, len(data) - EV_SIZE + 1, EV_SIZE):
                _, _, etype, code, val = struct.unpack(EV_FORMAT, data[off:off + EV_SIZE])

                if etype == EV_ABS:
                    any_new_ev = True
                    dev["abs_events"] += 1
                    if code in abs_info:
                        _, minimum, maximum = abs_info[code]
                        abs_info[code] = (val, minimum, maximum)
                    else:
                        minimum, maximum = (-32768, 32767) if val < 0 else (0, 255)
                        abs_info[code] = (val, minimum, maximum)

                    _record_abs(dev, code, val, track_history)

                    if code == gyro_x_code:
                        _INPUT_STATE["gyro_x_norm"] = _normalize_axis(val, minimum, maximum, deadzone)
                    elif code == gyro_y_code:
                        _INPUT_STATE["gyro_y_norm"] = _normalize_axis(val, minimum, maximum, deadzone)
                    if code == pan_x_code:
                        _INPUT_STATE["pan_x_norm"] = _normalize_axis(val, minimum, maximum, deadzone)
                    elif code == pan_y_code:
                        _INPUT_STATE["pan_y_norm"] = _normalize_axis(val, minimum, maximum, deadzone)
                    if code == zoom_in_axis:
                        _INPUT_STATE["zoom_in_norm"] = _normalize_trigger(val, minimum, maximum, trigger_deadzone)
                    if code == zoom_out_axis:
                        _INPUT_STATE["zoom_out_norm"] = _normalize_trigger(val, minimum, maximum, trigger_deadzone)

                elif etype == EV_KEY:
                    any_new_ev = True
                    dev["key_events"] += 1
                    _record_key(dev, code, val, track_history)

    if dead_devs:
        dead_ids = {id(d) for d in dead_devs}
        for d in dead_devs:
            try:
                os.close(d["fd"])
            except OSError:
                pass
        _INPUT_STATE["devs"] = [d for d in _INPUT_STATE["devs"] if id(d) not in dead_ids]
        _INPUT_STATE["matched_pads"] = [
            d["path"] for d in _INPUT_STATE["devs"]
            if _is_pad_device(d["name"], d["abs_info"])
        ]
        if not _INPUT_STATE["matched_pads"]:
            _reset_live_inputs()

    if any_new_ev and track_history:
        _rebuild_seen_summary()


def _iter_view3d_targets():
    wm = bpy.context.window_manager
    if not wm:
        return
    for win in wm.windows:
        screen = win.screen
        if not screen:
            continue
        for area in screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if space and region and space.region_3d:
                    yield area, region, space.region_3d


def _level_rotation_from_forward(forward_dir: Vector) -> Quaternion:
    """Build a level-horizon camera rotation (world Z up) looking along forward_dir in world space."""
    world_up = Vector((0.0, 0.0, 1.0))
    fwd = forward_dir.normalized()

    max_z = math.cos(math.radians(0.5))
    if abs(fwd.z) > max_z:
        horiz = Vector((fwd.x, fwd.y, 0.0))
        if horiz.length < 1e-6:
            horiz = Vector((1.0, 0.0, 0.0))
        else:
            horiz.normalize()
        sign_z = 1.0 if fwd.z >= 0.0 else -1.0
        fwd = (horiz * max_z + world_up * (sign_z * math.sin(math.radians(0.5)))).normalized()

    cam_right = fwd.cross(world_up)
    if cam_right.length < 1e-6:
        cam_right = Vector((1.0, 0.0, 0.0))
    else:
        cam_right.normalize()

    cam_up = cam_right.cross(fwd).normalized()
    cam_back = (-fwd).normalized()

    view_to_world = Matrix((
        (cam_right.x, cam_up.x, cam_back.x),
        (cam_right.y, cam_up.y, cam_back.y),
        (cam_right.z, cam_up.z, cam_back.z),
    ))
    return view_to_world.to_quaternion().normalized()


def _orbit_rv3d(rv3d, dx: float, dy: float, sensitivity: float, rate_scale: float, level_horizon: bool = True):
    yaw_angle = -dx * sensitivity * rate_scale
    pitch_angle = -dy * sensitivity * rate_scale

    q_yaw_world = Quaternion((0.0, 0.0, 1.0), yaw_angle)
    rot_after_yaw = (q_yaw_world @ rv3d.view_rotation).normalized()

    q_pitch_local = Quaternion((1.0, 0.0, 0.0), pitch_angle)
    new_rot = (rot_after_yaw @ q_pitch_local).normalized()

    if level_horizon:
        new_fwd_world = (new_rot @ Vector((0.0, 0.0, -1.0))).normalized()
        new_rot = _level_rotation_from_forward(new_fwd_world)

    pivot = rv3d.view_location.copy()
    rv3d.view_rotation = new_rot
    rv3d.view_location = pivot


def _pan_rv3d(rv3d, px: float, py: float, pan_sensitivity: float, rate_scale: float):
    rot = rv3d.view_rotation
    cam_right = (rot @ Vector((1.0, 0.0, 0.0))).normalized()
    cam_up = (rot @ Vector((0.0, 1.0, 0.0))).normalized()
    scale = max(0.05, rv3d.view_distance) * pan_sensitivity * rate_scale
    rv3d.view_location = rv3d.view_location + (cam_right * (-px * scale)) + (cam_up * (-py * scale))


def _zoom_rv3d(rv3d, zoom_signed: float, zoom_sensitivity: float, rate_scale: float):
    # zoom_signed in [-1.0, +1.0]: positive zooms in (reduces view_distance), negative zooms out.
    step = max(-0.5, min(0.5, zoom_signed * zoom_sensitivity * rate_scale))
    factor = max(0.5, min(2.0, 1.0 - step))
    rv3d.view_distance = max(0.001, min(100000.0, rv3d.view_distance * factor))


def _build_diagnostics_text(props) -> str:
    gx_code = _axis_code(props.gyro_x_axis)
    gy_code = _axis_code(props.gyro_y_axis)
    px_code = _axis_code(props.pan_x_axis)
    py_code = _axis_code(props.pan_y_axis)
    zin_code = _axis_code(props.zoom_in_axis)
    zout_code = _axis_code(props.zoom_out_axis)

    lines = [
        f"Blender: {bpy.app.version_string}",
        f"DISPLAY: {os.environ.get('DISPLAY', '<unset>')}",
        f"Enabled: {props.enabled} | Ticks: {props.ticks} | Updates: {props.applied_updates}",
        (
            f"GyroAxes: X={gx_code}, Y={gy_code} | "
            f"PanAxes: X={px_code}, Y={py_code} | "
            f"ZoomAxes: In={zin_code}, Out={zout_code} | "
            f"Deadzone: {props.deadzone:.3f} | TrigDZ: {props.trigger_deadzone:.3f} | "
            f"Interval: {props.poll_interval:.3f}s | Level: {props.level_horizon}"
        ),
        (
            f"Live: Gyro=({props.live_gx:+.3f}, {props.live_gy:+.3f}) | "
            f"Pan=({props.live_px:+.3f}, {props.live_py:+.3f}) | "
            f"ZoomTrig=({props.live_zoom_in_norm:+.2f}, {props.live_zoom_out_norm:+.2f}) | "
            f"LastABS={props.live_last_abs} | LastKEY={props.live_last_key}"
        ),
        f"LastError: {_INPUT_STATE['last_error']}",
        f"MatchedPads: {_INPUT_STATE['matched_pads']}",
        "Devices:",
    ]
    for d in _INPUT_STATE["devs"]:
        abs_codes = sorted(d["abs_info"].keys())
        lines.append(
            f"  {d['path']} | name={d['name']!r} | reads={d['reads']} | abs_ev={d['abs_events']} | key_ev={d['key_events']} | abs={abs_codes}"
        )
    lines.append("SeenABS:")
    any_seen = False
    for d in _INPUT_STATE["devs"]:
        if not d["seen_abs"]:
            continue
        any_seen = True
        bname = os.path.basename(d["path"])
        parts = []
        for code in sorted(d["seen_abs"].keys()):
            st = d["seen_abs"][code]
            parts.append(f"c{code}[min={st['min']},max={st['max']},last={st['last']},n={st['count']}]")
        lines.append(f"  {bname}: " + ", ".join(parts))
    if not any_seen:
        lines.append("  <none>")
    lines.append("SeenKEY:")
    any_key = False
    for d in _INPUT_STATE["devs"]:
        if not d["seen_key"]:
            continue
        any_key = True
        bname = os.path.basename(d["path"])
        kparts = [f"k{k}[last={st['last']},n={st['count']}]" for k, st in sorted(d["seen_key"].items())]
        lines.append(f"  {bname}: " + ", ".join(kparts))
    if not any_key:
        lines.append("  <none>")
    if _INPUT_STATE["errors"]:
        lines.append("Errors:")
        for err in _INPUT_STATE["errors"][-10:]:
            lines.append(f"  {err}")
    if _INPUT_STATE["recent_abs"]:
        lines.append("RecentABS: " + ", ".join(_INPUT_STATE["recent_abs"]))
    return "\n".join(lines)


def _gyro_timer():
    global _LAST_TICK_TIME
    now = time.monotonic()
    if _LAST_TICK_TIME is None:
        dt = BASELINE_INTERVAL
    else:
        dt = max(0.0005, min(0.1, now - _LAST_TICK_TIME))
    _LAST_TICK_TIME = now
    rate_scale = dt / BASELINE_INTERVAL

    scene = bpy.context.scene
    props = getattr(scene, "deck_gyro_props", None)
    if not props:
        return 0.05

    props.ticks += 1

    try:
        if not _INPUT_STATE["devs"] and not _INPUT_STATE["errors"]:
            _open_input_devices()

        _poll_evdev(
            _axis_code(props.gyro_x_axis),
            _axis_code(props.gyro_y_axis),
            _axis_code(props.pan_x_axis),
            _axis_code(props.pan_y_axis),
            _axis_code(props.zoom_in_axis),
            _axis_code(props.zoom_out_axis),
            props.deadzone,
            props.trigger_deadzone,
            props.show_diagnostics,
        )

        gx = _INPUT_STATE["gyro_x_norm"]
        gy = _INPUT_STATE["gyro_y_norm"]
        px = _INPUT_STATE["pan_x_norm"]
        py = _INPUT_STATE["pan_y_norm"]
        zin_norm = _INPUT_STATE["zoom_in_norm"]
        zout_norm = _INPUT_STATE["zoom_out_norm"]
        zoom_signed = zin_norm - zout_norm

        if props.show_diagnostics:
            props.live_gx = gx
            props.live_gy = gy
            props.live_px = px
            props.live_py = py
            props.live_zoom_in_norm = zin_norm
            props.live_zoom_out_norm = zout_norm
            props.live_last_abs = _INPUT_STATE["last_abs"]
            props.live_last_key = _INPUT_STATE["last_key"]
            props.live_seen_abs = _INPUT_STATE["seen_summary"]
            props.live_seen_key = _INPUT_STATE["seen_key_summary"]
        props.dev_count = len(_INPUT_STATE["matched_pads"])
        props.open_dev_count = len(_INPUT_STATE["devs"])
        props.err_count = len(_INPUT_STATE["errors"])

        did_orbit = props.enabled and (gx != 0.0 or gy != 0.0)
        did_pan = props.enabled and (px != 0.0 or py != 0.0)
        did_zoom = props.enabled and (abs(zoom_signed) > 1e-6)

        if did_orbit or did_pan or did_zoom:
            inv_x = -1.0 if props.invert_x else 1.0
            inv_y = -1.0 if props.invert_y else 1.0
            pan_inv_x = -1.0 if props.invert_pan_x else 1.0
            pan_inv_y = -1.0 if props.invert_pan_y else 1.0
            zoom_inv = -1.0 if props.invert_zoom else 1.0
            targets = list(_iter_view3d_targets())
            for area, region, rv3d in targets:
                if did_orbit:
                    _orbit_rv3d(rv3d, gx * inv_x, gy * inv_y, props.sensitivity, rate_scale, props.level_horizon)
                if did_pan:
                    _pan_rv3d(rv3d, px * pan_inv_x, py * pan_inv_y, props.pan_sensitivity, rate_scale)
                if did_zoom:
                    _zoom_rv3d(rv3d, zoom_signed * zoom_inv, props.zoom_sensitivity, rate_scale)
                region.tag_redraw()
                area.tag_redraw()
            props.applied_updates += 1
    except Exception as exc:
        _INPUT_STATE["last_error"] = f"{type(exc).__name__}: {exc}"
        _record_error(f"timer: {type(exc).__name__}: {exc}")
        traceback.print_exc()

    return max(0.005, props.poll_interval)


class DECKGYRO_Props(bpy.types.PropertyGroup):
    enabled: bpy.props.BoolProperty(
        name="Active",
        description="Turn on camera orbit, pan, and zoom",
        default=False,
    )
    show_diagnostics: bpy.props.BoolProperty(
        name="Show Diagnostics",
        description="Show live readouts, event history, stats reset, and clipboard diagnostics",
        default=False,
    )
    sensitivity: bpy.props.FloatProperty(
        name="Orbit Sensitivity",
        description="Radians per baseline tick at full gyro joystick deflection",
        default=0.03,
        min=0.0005,
        max=0.25,
        precision=4,
    )
    pan_sensitivity: bpy.props.FloatProperty(
        name="Pan Sensitivity",
        description="Viewport distance fraction panned per baseline tick at full deflection",
        default=0.03,
        min=0.001,
        max=0.25,
        precision=4,
    )
    zoom_sensitivity: bpy.props.FloatProperty(
        name="Zoom Sensitivity",
        description="Max zoom step fraction per baseline tick at full trigger pull",
        default=0.05,
        min=0.002,
        max=0.40,
        precision=4,
    )
    deadzone: bpy.props.FloatProperty(
        name="Stick/Pad Deadzone",
        description="Normalized axis deadzone (0.0 to 0.5)",
        default=0.05,
        min=0.0,
        max=0.5,
        precision=3,
    )
    trigger_deadzone: bpy.props.FloatProperty(
        name="Trigger Deadzone",
        description="Normalized trigger deadzone (0.0 to 0.5)",
        default=0.04,
        min=0.0,
        max=0.5,
        precision=3,
    )
    gyro_x_axis: bpy.props.EnumProperty(
        name="Gyro X Input",
        description="Controller input used for horizontal gyro orbit",
        items=XBOX_AXIS_ITEMS,
        default=str(ABS_RX),
    )
    gyro_y_axis: bpy.props.EnumProperty(
        name="Gyro Y Input",
        description="Controller input used for vertical gyro orbit",
        items=XBOX_AXIS_ITEMS,
        default=str(ABS_RY),
    )
    pan_x_axis: bpy.props.EnumProperty(
        name="Pan X Input",
        description="Controller input used for horizontal panning",
        items=XBOX_AXIS_ITEMS,
        default=str(ABS_X),
    )
    pan_y_axis: bpy.props.EnumProperty(
        name="Pan Y Input",
        description="Controller input used for vertical panning",
        items=XBOX_AXIS_ITEMS,
        default=str(ABS_Y),
    )
    zoom_in_axis: bpy.props.EnumProperty(
        name="Zoom In Input",
        description="Controller input used for zooming in",
        items=XBOX_AXIS_ITEMS,
        default=str(ABS_Z),
    )
    zoom_out_axis: bpy.props.EnumProperty(
        name="Zoom Out Input",
        description="Controller input used for zooming out",
        items=XBOX_AXIS_ITEMS,
        default=str(ABS_RZ),
    )
    invert_x: bpy.props.BoolProperty(name="Invert Orbit X", default=False)
    invert_y: bpy.props.BoolProperty(name="Invert Orbit Y", default=False)
    invert_pan_x: bpy.props.BoolProperty(name="Invert Pan X", default=False)
    invert_pan_y: bpy.props.BoolProperty(name="Invert Pan Y", default=False)
    invert_zoom: bpy.props.BoolProperty(name="Invert Zoom", default=False)
    level_horizon: bpy.props.BoolProperty(
        name="Level Horizon",
        description="Keep camera horizon level against world Z with zero roll drift",
        default=True,
    )
    poll_interval: bpy.props.FloatProperty(
        name="Interval (s)",
        description="Timer interval in seconds",
        default=0.01,
        min=0.005,
        max=0.25,
        precision=3,
    )

    ticks: bpy.props.IntProperty(name="Ticks", default=0)
    dev_count: bpy.props.IntProperty(name="Matched Pads", default=0)
    open_dev_count: bpy.props.IntProperty(name="Opened Nodes", default=0)
    err_count: bpy.props.IntProperty(name="Errors", default=0)
    live_gx: bpy.props.FloatProperty(name="Gyro X", default=0.0)
    live_gy: bpy.props.FloatProperty(name="Gyro Y", default=0.0)
    live_px: bpy.props.FloatProperty(name="Pan X", default=0.0)
    live_py: bpy.props.FloatProperty(name="Pan Y", default=0.0)
    live_zoom_in_norm: bpy.props.FloatProperty(name="Zoom In", default=0.0)
    live_zoom_out_norm: bpy.props.FloatProperty(name="Zoom Out", default=0.0)
    live_last_abs: bpy.props.StringProperty(name="Last ABS", default="none")
    live_last_key: bpy.props.StringProperty(name="Last KEY", default="none")
    live_seen_abs: bpy.props.StringProperty(name="Seen ABS", default="none")
    live_seen_key: bpy.props.StringProperty(name="Seen KEY", default="none")
    applied_updates: bpy.props.IntProperty(name="Applied Updates", default=0)


class VIEW3D_OT_deck_gyro_rescan(bpy.types.Operator):
    bl_idname = "view3d.deck_gyro_rescan"
    bl_label = "Rescan Input Devices"
    bl_description = "Re-open /dev/input/event* devices"

    def execute(self, context):
        _open_input_devices()
        props = context.scene.deck_gyro_props
        props.dev_count = len(_INPUT_STATE["matched_pads"])
        props.open_dev_count = len(_INPUT_STATE["devs"])
        props.err_count = len(_INPUT_STATE["errors"])
        return {"FINISHED"}


class VIEW3D_OT_deck_gyro_reset_stats(bpy.types.Operator):
    bl_idname = "view3d.deck_gyro_reset_stats"
    bl_label = "Reset Input Stats"
    bl_description = "Clear tracked input stats before a test"

    def execute(self, context):
        _reset_abs_stats()
        props = context.scene.deck_gyro_props
        props.live_gx = 0.0
        props.live_gy = 0.0
        props.live_px = 0.0
        props.live_py = 0.0
        props.live_zoom_in_norm = 0.0
        props.live_zoom_out_norm = 0.0
        props.live_last_abs = "none"
        props.live_last_key = "none"
        props.live_seen_abs = "none"
        props.live_seen_key = "none"
        props.applied_updates = 0
        return {"FINISHED"}


class VIEW3D_OT_deck_gyro_copy_diag(bpy.types.Operator):
    bl_idname = "view3d.deck_gyro_copy_diag"
    bl_label = "Copy Diagnostics"
    bl_description = "Copy input devices, input states, stats, and errors to clipboard"

    def execute(self, context):
        text = _build_diagnostics_text(context.scene.deck_gyro_props)
        context.window_manager.clipboard = text
        self.report({"INFO"}, "Copied gyro diagnostics to clipboard")
        return {"FINISHED"}


class VIEW3D_PT_deck_gyro(bpy.types.Panel):
    bl_label = "Virtual 3D-Mouse"
    bl_idname = "VIEW3D_PT_deck_gyro"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "v3Dm"

    def draw(self, context):
        layout = self.layout
        props = context.scene.deck_gyro_props

        layout.prop(props, "enabled")
        layout.prop(props, "sensitivity")
        layout.prop(props, "pan_sensitivity")
        layout.prop(props, "zoom_sensitivity")
        layout.prop(props, "deadzone")
        layout.prop(props, "trigger_deadzone")
        layout.prop(props, "poll_interval")

        row = layout.row(align=True)
        row.prop(props, "invert_x", toggle=True)
        row.prop(props, "invert_y", toggle=True)
        prow = layout.row(align=True)
        prow.prop(props, "invert_pan_x", toggle=True)
        prow.prop(props, "invert_pan_y", toggle=True)
        zrow = layout.row(align=True)
        zrow.prop(props, "invert_zoom", toggle=True)
        zrow.prop(props, "level_horizon", toggle=True)

        axes = layout.box()
        axes.label(text="Controller Inputs")
        axes.prop(props, "gyro_x_axis")
        axes.prop(props, "gyro_y_axis")
        axes.prop(props, "pan_x_axis")
        axes.prop(props, "pan_y_axis")
        axes.prop(props, "zoom_in_axis")
        axes.prop(props, "zoom_out_axis")
        axes.operator("view3d.deck_gyro_rescan", icon="FILE_REFRESH")

        diag = layout.box()
        diag.label(text="Diagnostics")
        diag.prop(props, "show_diagnostics", toggle=True)
        status = f"Controller: Ready ({props.dev_count})" if props.dev_count > 0 else "Controller: Not Found"
        diag.label(text=status)
        if props.show_diagnostics:
            diag.label(text=f"Ticks: {props.ticks} | Updates: {props.applied_updates}")
            diag.label(text=f"Gyro X/Y: {props.live_gx:+.2f}, {props.live_gy:+.2f}")
            diag.label(text=f"Pan X/Y: {props.live_px:+.2f}, {props.live_py:+.2f}")
            diag.label(text=f"Zoom Trig: +{props.live_zoom_in_norm:.2f} / -{props.live_zoom_out_norm:.2f}")
            diag.label(text=f"Last Input: {props.live_last_abs}")
            diag.label(text=f"Last Button: {props.live_last_key}")
            diag.label(text=f"Seen Inputs: {props.live_seen_abs}")
            diag.label(text=f"Seen Buttons: {props.live_seen_key}")
            diag.operator("view3d.deck_gyro_reset_stats", icon="LOOP_BACK")
            diag.operator("view3d.deck_gyro_copy_diag", icon="COPYDOWN")


CLASSES = (
    DECKGYRO_Props,
    VIEW3D_OT_deck_gyro_rescan,
    VIEW3D_OT_deck_gyro_reset_stats,
    VIEW3D_OT_deck_gyro_copy_diag,
    VIEW3D_PT_deck_gyro,
)


def register():
    global _LAST_TICK_TIME
    _LAST_TICK_TIME = None
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.deck_gyro_props = bpy.props.PointerProperty(type=DECKGYRO_Props)
    _open_input_devices()
    if not bpy.app.timers.is_registered(_gyro_timer):
        bpy.app.timers.register(_gyro_timer, persistent=True)


def unregister():
    global _LAST_TICK_TIME
    if bpy.app.timers.is_registered(_gyro_timer):
        bpy.app.timers.unregister(_gyro_timer)
    _close_input_devices()
    _LAST_TICK_TIME = None
    if hasattr(bpy.types.Scene, "deck_gyro_props"):
        del bpy.types.Scene.deck_gyro_props
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
