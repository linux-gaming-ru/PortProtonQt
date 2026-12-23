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

struct overlay_input {
    xcb_connection_t *connection;
    xcb_window_t window;
    xcb_keycode_t end, escape;
    pthread_t thread;
    atomic_uint_fast64_t heartbeat;
    atomic_bool visible, show_fps, stop;
    uint32_t width, height;
    bool running;
};

bool overlay_input_init(struct overlay_input *input, xcb_window_t window, uint32_t width, uint32_t height);
void overlay_input_close(struct overlay_input *input);
void overlay_input_heartbeat(struct overlay_input *input);
struct overlay_rect overlay_panel(uint32_t width, uint32_t height);
