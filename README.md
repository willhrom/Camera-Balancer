# PTZ Color Match

A Mac app that balances Panasonic PTZ cameras to a color chart. It changes a camera setting over the network, looks at the chart through that camera, and keeps what measurably brings the colors closer to their published values.

> New software, so far tested only against simulated AW-UE150 and AW-HE40 cameras. Try it off air first, and please open an issue with your camera model and what happened.

## Install

1. Download the disk image from **Releases**: `Apple-Silicon` for M-series Macs, `Intel` for older ones. It is built for macOS 14 or later.
2. Open it and drag **PTZ Color Match** to Applications.
3. The first time, macOS says it cannot verify the app, because it is not notarized by Apple. Press Done, then go to System Settings, Privacy & Security, scroll down and press **Open Anyway**.
4. Allow local network access when asked. Without it the app cannot reach your cameras.

Press **Try demo camera** to see it work without hardware.

**Updates:** the app asks GitHub for a newer version when it opens and once a day, and installs one only when you click **Install and restart**. macOS may ask for local network access again after an update.

## Calibrate a camera

1. Take the camera off air. Set the exposure so the white patch is bright but not clipped (75 to 90%). Turn off Dynamic Range Stretch.
2. Put the chart where your subject will be, evenly lit, filling about a third of the picture or more.
3. Enter the camera's IP address and press **Connect**. If the chart is not outlined, drag the corners to the outer corners of the patch area.
4. Press **Calibrate** and keep the camera and chart still.
5. Compare with **Show old settings on camera** and **Use new settings**.

Results are saved in `PTZ Color Match` in your home folder and can be sent back to the same model later. Closing the app during a calibration puts the old settings back first.

## Card or screen?

- **Printed 24 patch card** (ColorChecker Classic layout): use this for people and objects under your lights.
- **X-Rite / Calibrite ColorChecker Video**: also fine for people under your lights. No color values are published for it, so the app aims for what the card is made for: strong and pale colors on their vectorscope hue lines, skin around the skin tone line, grays neutral. You choose the saturation. To match cameras, calibrate the best one first, then pick **Match ...** on the others with the card in the same spot and light.
- **Chart on a screen**: neutralizes the camera to that screen, not to the room. Use it for LED walls, on-set monitors, or matching several cameras to each other. Turn off night mode, True Tone and auto brightness.
- **75% boxes, chart on a screen**: shows the exact 75% color bar colors and tunes the camera until they sit in the vectorscope boxes. Set the iris first so the 75% gray patch reads 75% in the app. Like any screen chart, it balances to the screen.
- **Gray or white card**: white balance only.

The built-in vectorscope shows where each patch lands. Do not push a printed ColorChecker out to the 75% boxes: most of its colors are less saturated than that by design (green reaches about 45% of the way, magenta 54%, red 68%), so skin would turn far too strong. The small crosses mark where its patches belong.

## Picture source

- **Camera's web preview**: easiest. JPEG transmission must be on in the camera's web page.
- **RTSP**: H.264 stream 1 must be on.
- **SDI or HDMI capture card**: closest to what your switcher sees. On a Mac with a built-in camera, the card is often device 1 rather than 0.

## What it adjusts

White balance mode (VAR, or AWB memory if there is no VAR), color temperature, R and B gain, the USER linear matrix, and per-hue color correction. The app asks the camera which of these it has and skips the rest. It does not touch iris, gamma, pedestal or detail. The target is Rec.709; HLG/HDR is not supported.

## Scenes

Panasonic cameras keep the matrix, color correction and white balance separately in each scene. The app works only in the scene the camera is on when you press Calibrate, and shows its name on the button.

- It confirms the active scene before every change. If someone switches scenes, it stops, writes nothing more, and offers to put the first scene's old settings back once you select it again.
- It never selects a scene by itself, unless you tick **Check that the other scenes did not change**. Then it reads every other scene before and after and compares them.
- Settings without scenes, on cameras that do not report one, go to the camera's current settings.

If a PTZ preset is set to recall color (Preset Scope Mode A), recalling it can replace the calibrated settings.

## Development

See [PUBLISHING.md](PUBLISHING.md) for how to publish the app and send out updates. Every push also makes a test build under **Actions**.

Run from source with Python 3.9 or newer: `pip install -r requirements.txt`, then `python run.py`. Windows users can double-click `Start (Windows).bat`.

Simulated calibration tests: `python -m tests.test_loop`. Scene safety: `python -m tests.test_scene`. Updater: `python -m tests.test_update`

Not affiliated with or endorsed by Panasonic.
