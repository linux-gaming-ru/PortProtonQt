/* SPDX-License-Identifier: GPL-3.0-or-later */
#define _GNU_SOURCE
#include "overlay_draw.h"

#include <errno.h>
#include <fcntl.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

/* Qt sends sealed RGBA8888 frames only when the menu changes. */
enum { FRAME_BYTES = PANEL_WIDTH * QT_PANEL_HEIGHT * 4, MAX_COLORS = 8, MAX_SPANS = 4096 };
struct batch {
    uint32_t rgba, count;
    VkClearAttachment color;
    VkClearRect spans[MAX_SPANS];
};
struct overlay_pixels {
    uint32_t count;
    struct batch batches[MAX_COLORS];
};
static pthread_mutex_t pixels_lock = PTHREAD_MUTEX_INITIALIZER;

static struct batch *batch_for(struct overlay_pixels *pixels, uint32_t rgba)
{
    for (unsigned i = 0; i < pixels->count; i++) {
        if (pixels->batches[i].rgba == rgba)
            return &pixels->batches[i];
    }
    if (pixels->count == MAX_COLORS)
        return NULL;
    struct batch *batch = &pixels->batches[pixels->count++];
    batch->rgba = rgba;
    batch->color.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    const unsigned char *channels = (const unsigned char *)&rgba;
    for (unsigned i = 0; i < 4; i++)
        batch->color.clearValue.color.float32[i] = channels[i] / 255.0f;
    return batch;
}

static bool build_spans(struct overlay_pixels *pixels, const uint32_t *image, int32_t offset)
{
    for (int32_t y = 0; y < QT_PANEL_HEIGHT; y++, image += PANEL_WIDTH) {
        for (int32_t x = 0; x < PANEL_WIDTH;) {
            int32_t start = x++;
            while (x < PANEL_WIDTH && image[x] == image[start])
                x++;
            struct batch *batch = batch_for(pixels, image[start]);
            if (!batch || batch->count == MAX_SPANS)
                return false;
            batch->spans[batch->count++] = (VkClearRect){
                {{offset + start, y}, {(uint32_t)(x - start), 1}}, 0, 1};
        }
    }
    return true;
}

static void publish(struct overlay_input *input, struct overlay_pixels *pixels)
{
    pthread_mutex_lock(&pixels_lock);
    struct overlay_pixels *old = input->pixels;
    input->pixels = pixels;
    input->panel_deadline = 0;
    pthread_mutex_unlock(&pixels_lock);
    free(old);
}

static bool load_frame(struct overlay_input *input, int fd)
{
    struct stat st;
    int required = F_SEAL_WRITE | F_SEAL_SHRINK | F_SEAL_GROW;
    int seals = fcntl(fd, F_GET_SEALS);
    if (seals < 0 || (seals & required) != required || fstat(fd, &st) || st.st_size != FRAME_BYTES)
        return false;
    void *image = mmap(NULL, FRAME_BYTES, PROT_READ, MAP_SHARED, fd, 0);
    if (image == MAP_FAILED)
        return false;
    struct overlay_pixels *pixels = calloc(1, sizeof(*pixels));
    bool ok = pixels && build_spans(pixels, image, input->width - PANEL_WIDTH);
    munmap(image, FRAME_BYTES);
    if (ok)
        publish(input, pixels);
    else
        free(pixels);
    return ok;
}

bool overlay_panel_draw(struct overlay_input *input, PFN_vkCmdClearAttachments clear, VkCommandBuffer cmd)
{
    pthread_mutex_lock(&pixels_lock);
    struct overlay_pixels *pixels = input->pixels;
    bool ready = pixels != NULL;
    for (unsigned i = 0; ready && i < pixels->count; i++) {
        struct batch *batch = &pixels->batches[i];
        clear(cmd, 1, &batch->color, batch->count, batch->spans);
    }
    pthread_mutex_unlock(&pixels_lock);
    return ready;
}

static void navigation_keys(struct overlay_input *input, bool enable)
{
    /* Leave modified shortcuts (e.g. Super+Arrow) to the desktop. */
    const uint16_t locks[] = {0, XCB_MOD_MASK_LOCK, XCB_MOD_MASK_2, XCB_MOD_MASK_LOCK | XCB_MOD_MASK_2};
    for (int i = 0; i < NAV_COUNT; i++) {
        xcb_keycode_t key = input->navigation[i];
        if (!key)
            continue;
        if (!enable) {
            xcb_ungrab_key(input->connection, key, input->window, XCB_MOD_MASK_ANY);
            continue;
        }
        for (unsigned j = 0; j < sizeof(locks) / sizeof(locks[0]); j++)
            xcb_grab_key(input->connection, false, input->window, locks[j], key,
                         XCB_GRAB_MODE_ASYNC, XCB_GRAB_MODE_ASYNC);
    }
    xcb_flush(input->connection);
}

void overlay_panel_close(struct overlay_input *input)
{
    if (input->panel_socket >= 0) {
        navigation_keys(input, false);
        close(input->panel_socket);
    }
    input->panel_socket = -1;
    publish(input, NULL);
}

void overlay_panel_open(struct overlay_input *input)
{
    if (input->height < QT_PANEL_HEIGHT)
        return;
    struct sockaddr_un addr = {.sun_family = AF_UNIX};
    int len = snprintf(addr.sun_path + 1, sizeof(addr.sun_path) - 1,
                       "portprotonqt-overlay-v2-%u", getuid());
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return;
    struct ucred peer;
    socklen_t size = sizeof(peer);
    if (connect(fd, (struct sockaddr *)&addr, offsetof(struct sockaddr_un, sun_path) + 1 + len) ||
        getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &size) || peer.uid != getuid()) {
        close(fd);
        return;
    }
    navigation_keys(input, true);
    input->panel_socket = fd;
    input->sent_state[0] = UINT32_MAX;
}

static bool receive_action(struct overlay_input *input, char *action)
{
    struct iovec data = {action, 1};
    union { struct cmsghdr align; char bytes[CMSG_SPACE(sizeof(int))]; } control;
    struct msghdr msg = {.msg_iov = &data, .msg_iovlen = 1,
                          .msg_control = control.bytes, .msg_controllen = sizeof(control.bytes)};
    ssize_t n = recvmsg(input->panel_socket, &msg, MSG_CMSG_CLOEXEC);
    if (n < 0)
        return errno == EAGAIN || errno == EINTR;
    bool valid = n == 1 && !(msg.msg_flags & (MSG_CTRUNC | MSG_TRUNC));
    bool frame = false;
    for (struct cmsghdr *c = CMSG_FIRSTHDR(&msg); c; c = CMSG_NXTHDR(&msg, c)) {
        if (c->cmsg_level != SOL_SOCKET || c->cmsg_type != SCM_RIGHTS)
            continue;
        size_t count = (c->cmsg_len - CMSG_LEN(0)) / sizeof(int);
        for (size_t i = 0; i < count; i++) {
            int fd;
            memcpy(&fd, CMSG_DATA(c) + i * sizeof(fd), sizeof(fd));
            frame = valid && count == 1 && *action == 'F' && load_frame(input, fd);
            close(fd);
        }
    }
    return valid && (*action == 'F' ? frame : *action == 'T' || *action == 'C');
}

bool overlay_panel_poll(struct overlay_input *input)
{
    if (input->panel_socket < 0)
        return true;
    char action = 0;
    if (!receive_action(input, &action)) {
        overlay_panel_close(input);
        return true;
    }
    if (action == 'C')
        return false;
    if (action == 'T')
        input->show_fps = !input->show_fps;
    uint32_t state[] = {input->show_fps, input->fps};
    if (memcmp(input->sent_state, state, sizeof(state))) {
        if (send(input->panel_socket, state, sizeof(state), MSG_NOSIGNAL) == sizeof(state))
            memcpy(input->sent_state, state, sizeof(state));
        else if (errno != EAGAIN && errno != EINTR)
            overlay_panel_close(input);
    }
    return true;
}
