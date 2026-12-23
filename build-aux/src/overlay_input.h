/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once

#include <pthread.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stdint.h>
#include <xcb/xcb.h>

struct overlay_rect {
    int32_t x, y;
    uint32_t width, height;
};

enum { PANEL_WIDTH = 320, PANEL_HEIGHT = 132, QT_PANEL_HEIGHT = 200, FPS_ROW_BOTTOM = 88 };

enum { NAV_UP, NAV_DOWN, NAV_LEFT, NAV_RIGHT, NAV_ENTER, NAV_PREV, NAV_NEXT, NAV_COUNT };

struct overlay_input {
    struct overlay_pixels *pixels;
    int panel_socket;
    uint32_t sent_state[2];
    atomic_uint fps;
    xcb_connection_t *connection;
    xcb_window_t window;
    xcb_keycode_t end, escape, navigation[NAV_COUNT];
    pthread_t thread;
    atomic_uint_fast64_t heartbeat, panel_deadline;
    atomic_bool visible, show_fps, stop;
    uint32_t width, height;
    bool running;
};

bool overlay_input_init(struct overlay_input *input, xcb_window_t window, uint32_t width, uint32_t height);
void overlay_input_close(struct overlay_input *input);
void overlay_input_heartbeat(struct overlay_input *input);
struct overlay_rect overlay_panel(uint32_t width, uint32_t height);
