# Virtual 3D-Mouse

A Blender 5.3 add-on for Linux/SteamOS that orbits, pans, and zooms the 3D Viewport directly from controller inputs via `/dev/input/event*`.

## Requirements
- **Blender:** 5.3 or newer
- **OS:** Linux (tested on SteamOS / Steam Deck) with read access to `/dev/input/event*` nodes

## Installation

1. Create the add-on folder in your Blender scripts directory:
   `~/.config/blender/5.3/scripts/addons/deck_gyro_orbit/`
2. Place `__init__.py` inside that folder.
3. Open Blender 5.3 and go to **Edit > Preferences > Add-ons**.
4. Search for **Virtual 3D-Mouse** and enable its checkbox.
5. *(Optional)* To keep your add-on settings across new Blender sessions, adjust your preferences in the panel and save your startup file via **File > Defaults > Save Startup File**.

## Using the Add-On

Open the **N-Panel** (`N` key) in the **3D Viewport** and select the **v3Dm** tab.

### Main Controls
- **Active:** Turns camera orbit, pan, and zoom on or off.
- **Orbit Sensitivity / Pan Sensitivity / Zoom Sensitivity:** Adjusts movement speed for each action.
- **Stick/Pad Deadzone / Trigger Deadzone:** Ignores small resting drift or light accidental touches before movement starts.
- **Interval (s):** Sets how often the timer checks for new input events (default `0.01` s). Movement speed stays consistent across intervals thanks to `dt` time scaling.

### Direction & Horizon Toggles
- **Invert Orbit X / Invert Orbit Y:** Flips horizontal or vertical gyro orbit direction.
- **Invert Pan X / Invert Pan Y:** Flips horizontal or vertical pan direction.
- **Invert Zoom:** Reverses zoom-in and zoom-out directions.
- **Level Horizon:** Keeps the camera horizon level relative to world Z so orbiting does not introduce roll tilt.

### Controller Inputs
- Use the dropdown menus (**Gyro X Input**, **Gyro Y Input**, **Pan X Input**, **Pan Y Input**, **Zoom In Input**, **Zoom Out Input**) to assign controller inputs by Xbox 360 virtual input name.
- Click **Rescan Input Devices** if you reconnect or hot-plug input devices while Blender is open.

### Diagnostics (Hidden by Default)
- Toggle **Show Diagnostics** on only when troubleshooting axes, deadzones, or device detection.
- When enabled, it displays live readouts, recent input/button history, **Reset Input Stats**, and **Copy Diagnostics** (copies a full diagnostic report to the clipboard).
