/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "overlay_draw.h"

#include <X11/keysym.h>
#include <poll.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <time.h>

enum { INPUT_POLL_MS = 20, INPUT_IDLE_MS = 750, PANEL_TIMEOUT_MS = 500, NS_PER_MS = 1000000 };

static void *input_worker(void *opaque);

static uint64_t monotonic_ms(void)
{
    struct timespec now = {0};
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000 + now.tv_nsec / NS_PER_MS;
}

void overlay_input_heartbeat(struct overlay_input *input)
{
    atomic_store(&input->heartbeat, monotonic_ms());
}

static void find_keys(struct overlay_input *input)
{
    const xcb_setup_t *setup = xcb_get_setup(input->connection);
    uint8_t first = setup->min_keycode;
    xcb_get_keyboard_mapping_cookie_t cookie = xcb_get_keyboard_mapping(
        input->connection, first, setup->max_keycode - first + 1);
    xcb_get_keyboard_mapping_reply_t *reply = xcb_get_keyboard_mapping_reply(
        input->connection, cookie, NULL);
    if (!reply)
        return;
    const xcb_keysym_t *keys = xcb_get_keyboard_mapping_keysyms(reply);
    const xcb_keysym_t navigation[NAV_COUNT] = {
        XK_Up, XK_Down, XK_Left, XK_Right, XK_Return, XK_Page_Up, XK_Page_Down};
    int length = xcb_get_keyboard_mapping_keysyms_length(reply);
    for (int i = 0; i < length; i++) {
        xcb_keycode_t code = first + i / reply->keysyms_per_keycode;
        if (keys[i] == XK_End)
            input->end = code;
        if (keys[i] == XK_Escape)
            input->escape = code;
        for (int key = 0; key < NAV_COUNT; key++) {
            if (keys[i] == navigation[key])
                input->navigation[key] = code;
        }
    }
    free(reply);
}

bool overlay_input_init(struct overlay_input *input, xcb_window_t window, uint32_t width, uint32_t height)
{
    input->panel_socket = -1;
    input->window = window;
    input->width = width;
    input->height = height;
    overlay_input_heartbeat(input);
    input->connection = xcb_connect(NULL, NULL);
    if (xcb_connection_has_error(input->connection)) {
        overlay_input_close(input);
        return false;
    }
    find_keys(input);
    if (!input->end || !input->escape) {
        overlay_input_close(input);
        return false;
    }
    const uint32_t focus_events = XCB_EVENT_MASK_FOCUS_CHANGE;
    xcb_change_window_attributes(input->connection, window, XCB_CW_EVENT_MASK, &focus_events);
    xcb_void_cookie_t cookie = xcb_grab_key_checked(input->connection, false, window,
        XCB_MOD_MASK_ANY, input->end, XCB_GRAB_MODE_ASYNC, XCB_GRAB_MODE_ASYNC);
    xcb_generic_error_t *error = xcb_request_check(input->connection, cookie);
    if (error) {
        free(error);
        overlay_input_close(input);
        return false;
    }
    input->running = pthread_create(&input->thread, NULL, input_worker, input) == 0;
    if (!input->running)
        overlay_input_close(input);
    return input->running;
}

static void release_input(struct overlay_input *input)
{
    xcb_ungrab_key(input->connection, input->escape, input->window, XCB_MOD_MASK_ANY);
    xcb_ungrab_button(input->connection, XCB_BUTTON_INDEX_1, input->window, XCB_MOD_MASK_ANY);
    xcb_flush(input->connection);
    input->visible = false;
    overlay_panel_close(input);
}

void overlay_input_close(struct overlay_input *input)
{
    if (input->running) {
        atomic_store(&input->stop, true);
        pthread_join(input->thread, NULL);
    }
    if (input->connection)
        xcb_disconnect(input->connection);
    *input = (struct overlay_input){0};
}

static bool grab_input(struct overlay_input *input)
{
    xcb_connection_t *conn = input->connection;
    /* Passive grabs leave global shortcuts and screenshot selection available. */
    xcb_void_cookie_t escape = xcb_grab_key_checked(conn, false, input->window,
        XCB_MOD_MASK_ANY, input->escape, XCB_GRAB_MODE_ASYNC, XCB_GRAB_MODE_ASYNC);
    xcb_void_cookie_t click = xcb_grab_button_checked(conn, false, input->window,
        XCB_EVENT_MASK_BUTTON_PRESS | XCB_EVENT_MASK_BUTTON_RELEASE, XCB_GRAB_MODE_ASYNC,
        XCB_GRAB_MODE_ASYNC, XCB_NONE, XCB_NONE, XCB_BUTTON_INDEX_1, XCB_MOD_MASK_ANY);
    xcb_generic_error_t *key_error = xcb_request_check(conn, escape);
    xcb_generic_error_t *button_error = xcb_request_check(conn, click);
    bool ready = !key_error && !button_error;
    free(key_error);
    free(button_error);
    if (!ready)
        release_input(input);
    else {
        overlay_panel_open(input);
        if (input->panel_socket >= 0)
            input->panel_deadline = monotonic_ms() + PANEL_TIMEOUT_MS;
    }
    return ready;
}

struct overlay_rect overlay_panel(uint32_t width, uint32_t height)
{
    uint32_t panel_width = width > PANEL_WIDTH ? PANEL_WIDTH : width;
    uint32_t panel_height = height > PANEL_HEIGHT ? PANEL_HEIGHT : height;
    return (struct overlay_rect){width - panel_width, 0, panel_width, panel_height};
}

static void on_click(struct overlay_input *input, const xcb_button_press_event_t *event,
                     struct overlay_rect panel)
{
    if (event->detail != XCB_BUTTON_INDEX_1)
        return;
    if (input->panel_socket >= 0) {
        int16_t point[] = {event->event_x - panel.x, event->event_y};
        if (send(input->panel_socket, point, sizeof(point), MSG_NOSIGNAL) != sizeof(point))
            overlay_panel_close(input);
        return;
    }
    if (event->event_x < panel.x || event->event_y >= (int32_t)panel.height ||
        (event->event_x >= panel.x + (int32_t)panel.width - 34 && event->event_y < 34)) {
        release_input(input);
    } else if (event->event_y >= FPS_ROW_BOTTOM) {
        release_input(input);
    } else if (event->event_y >= 48) {
        input->show_fps = !input->show_fps;
    }
}

static void navigate(struct overlay_input *input, xcb_keycode_t code)
{
    for (int i = 0; i < NAV_COUNT; i++) {
        if (input->navigation[i] != code)
            continue;
        const char actions[NAV_COUNT] = {'N', 'N', 'L', 'R', 'A', 'P', 'S'};
        char action = actions[i];
        if (send(input->panel_socket, &action, 1, MSG_NOSIGNAL) != 1)
            overlay_panel_close(input);
        return;
    }
}

static void handle_event(struct overlay_input *input, const xcb_generic_event_t *event)
{
    switch (event->response_type & 0x7f) {
    case XCB_KEY_RELEASE: {
        const xcb_key_release_event_t *key = (const void *)event;
        uint64_t heartbeat = atomic_load(&input->heartbeat);
        if (key->detail == input->end && !input->visible && monotonic_ms() - heartbeat < INPUT_IDLE_MS)
            input->visible = grab_input(input);
        else if (input->visible && (key->detail == input->end || key->detail == input->escape))
            release_input(input);
        else if (input->visible && input->panel_socket >= 0)
            navigate(input, key->detail);
        break;
    }
    case XCB_BUTTON_RELEASE:
        if (input->visible)
            on_click(input, (const void *)event, overlay_panel(input->width, input->height));
        break;
    case XCB_FOCUS_OUT: {
        const xcb_focus_out_event_t *focus = (const void *)event;
        if (input->visible && focus->mode != XCB_NOTIFY_MODE_GRAB &&
            focus->mode != XCB_NOTIFY_MODE_UNGRAB && focus->detail != XCB_NOTIFY_DETAIL_INFERIOR)
            release_input(input);
        break;
    }
    }
}

static void *input_worker(void *opaque)
{
    struct overlay_input *input = opaque;
    struct pollfd fd = {.fd = xcb_get_file_descriptor(input->connection), .events = POLLIN};
    while (!atomic_load(&input->stop) && !xcb_connection_has_error(input->connection)) {
        xcb_generic_event_t *event;
        while ((event = xcb_poll_for_event(input->connection))) {
            handle_event(input, event);
            free(event);
        }
        uint64_t heartbeat = atomic_load(&input->heartbeat);
        if (input->visible && (monotonic_ms() - heartbeat >= INPUT_IDLE_MS || !overlay_panel_poll(input)))
            release_input(input);
        if (input->panel_deadline && monotonic_ms() >= input->panel_deadline)
            overlay_panel_close(input);
        poll(&fd, 1, INPUT_POLL_MS);
    }
    if (input->visible)
        release_input(input);
    return NULL;
}
