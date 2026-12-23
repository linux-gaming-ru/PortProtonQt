# PortProtonQt in-game overlay

PortProtonQt has an experimental, opt-in Vulkan layer for X11 and XWayland.
It draws a small panel into the game's swapchain, not into a separate desktop
window. It does not depend on vkDaedalus, a background daemon, or a virtual
controller. The rendering and input separation follows the same general
approach as vkDaedalus, without importing its post-processing code.

## Try it

1. Build and install PortProtonQt with Vulkan and XCB development packages.
   Pass `-Dvulkan_overlay=enabled` to Meson to require the layer at build time;
   `auto` builds it when the dependencies are available.
2. In the settings of a Windows game, enable **PortProtonQt in-game overlay**.
   For this version, use an X11/XWayland Wine launch **without the PortProton
   runtime**. The setting is off by default.
3. In the game, press **End**. Click the FPS row to toggle the FPS display.
   With PortProtonQt running and the on-screen keyboard hidden, hold **Start**
   and press **X** (Xbox) or **Square** (PlayStation) to open or close the panel.
   Opening sends **End** to the focused application via `/dev/uinput`, even if
   the overlay is disabled. While the Qt panel is open, move up or down with
   the D-pad or left stick, press **A / Cross** to toggle FPS or select Close,
   and press **B / Circle** or **Start + X / Square** to dismiss it.
   Press **End**, **Escape**, or click **X** to close the panel. While open,
   it reserves Escape and left clicks in the game window. The Qt panel also
   uses the **arrow keys** to change selection and **Enter** to activate it.
   It does not grab the entire keyboard and pointer. Screenshot tools can grab both devices for region
   selection. Other keys and mouse buttons can still reach the game.
   The panel closes if the game loses focus or stops presenting frames.

The Vulkan loader must see the installed manifest in its implicit-layer search
path. For a manually launched application, set `PORTPROTONQT_INGAME_OVERLAY=1`
on the application process. `DISABLE_PORTPROTONQT_INGAME_OVERLAY=1` overrides it.

PortProtonQt renders the panel into a PySide6 QImage on menu changes. The
layer receives sealed frames over a local Unix socket, maps them read-only,
and batches same-color spans in the existing Vulkan render pass. Without
PortProtonQt the built-in keyboard/mouse panel remains available. Controller
navigation does not create a virtual pad or block the game's own SDL input.

## Limits

The first version supports ordinary SDR Vulkan swapchains on a device using a
single graphics queue family. It skips unsupported swapchains and presentation
extensions rather than changing their behavior. It does not cover native
Wayland, OpenGL-only games, protected images, HDR, or Steam
launches from PortProtonQt. The library must match the Vulkan application's
architecture; this build does not produce a second, 32-bit library.

Input handling uses X11 grabs, not filtering every path a game could use to read
input. A game or compositor that already owns the required grabs can prevent the
panel from opening. Do not enable experimental Vulkan layers in games that
prohibit third-party overlays.

## Smoke test

With Xvfb, vkcube, xdotool, xwininfo, and an available Vulkan driver:

```sh
PORTPROTONQT_TEST_OVERLAY_LIBRARY="$PWD/builddir/libportprotonqt_overlay.so" \
    uv run pytest tests/test_vulkan_overlay.py
```

The test uses an isolated X server and checks actual pixels, a mouse click, and
keyboard delivery to the application after closing the panel.
