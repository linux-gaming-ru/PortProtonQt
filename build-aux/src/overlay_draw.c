/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "overlay_draw.h"

#include <stdio.h>

struct painter {
    PFN_vkCmdClearAttachments clear;
    VkCommandBuffer cmd;
};

static const uint8_t glyphs[128][7] = {
    ['0']={14,17,19,21,25,17,14}, ['1']={4,12,4,4,4,4,14},
    ['2']={14,17,1,2,4,8,31}, ['3']={30,1,1,14,1,1,30},
    ['4']={2,6,10,18,31,2,2}, ['5']={31,16,16,30,1,1,30},
    ['6']={14,16,16,30,17,17,14}, ['7']={31,1,2,4,8,8,8},
    ['8']={14,17,17,14,17,17,14}, ['9']={14,17,17,15,1,1,14},
    ['A']={14,17,17,31,17,17,17}, ['C']={14,17,16,16,16,17,14},
    ['D']={30,17,17,17,17,17,30}, ['E']={31,16,16,30,16,16,31},
    ['F']={31,16,16,30,16,16,16}, ['L']={16,16,16,16,16,16,31},
    ['N']={17,25,21,19,17,17,17}, ['O']={14,17,17,17,17,17,14},
    ['P']={30,17,17,30,16,16,16}, ['Q']={14,17,17,17,21,18,13},
    ['R']={30,17,17,30,20,18,17}, ['S']={15,16,16,14,1,1,30},
    ['T']={31,4,4,4,4,4,4}, ['V']={17,17,17,17,17,10,4},
    ['X']={17,17,10,4,10,17,17}, ['Y']={17,17,10,4,4,4,4},
};

static void fill(struct painter painter, struct overlay_rect box, VkClearColorValue color)
{
    VkClearAttachment attachment = {VK_IMAGE_ASPECT_COLOR_BIT, 0, {.color = color}};
    VkClearRect rect = {{{box.x, box.y}, {box.width, box.height}}, 0, 1};
    painter.clear(painter.cmd, 1, &attachment, 1, &rect);
}

static void draw_text(struct painter painter, const char *text, int32_t x, int32_t y)
{
    const int32_t scale = 2;
    VkClearRect pixels[24 * 7 * 5];
    uint32_t count = 0;
    for (uint32_t i = 0; text[i] && i < 24; i++) {
        const uint8_t *glyph = glyphs[(unsigned char)text[i] & 0x7f];
        for (int32_t row = 0; row < 7; row++) {
            for (int32_t col = 0; col < 5; col++) {
                if (glyph[row] & (16 >> col))
                    pixels[count++] = (VkClearRect){
                        {{x + (6 * (int32_t)i + col) * scale, y + row * scale}, {scale, scale}}, 0, 1};
            }
        }
    }
    VkClearAttachment light = {VK_IMAGE_ASPECT_COLOR_BIT, 0, {.color.float32 = {0.92, 0.94, 1, 1}}};
    if (count)
        painter.clear(painter.cmd, 1, &light, count, pixels);
}

void overlay_draw(PFN_vkCmdClearAttachments clear, VkCommandBuffer cmd,
                  VkExtent2D extent, bool show_fps, unsigned fps)
{
    struct painter painter = {clear, cmd};
    struct overlay_rect panel = overlay_panel(extent.width, extent.height);
    int32_t x = panel.x;
    fill(painter, panel, (VkClearColorValue){.float32 = {0.025, 0.034, 0.055, 1}});
    fill(painter, (struct overlay_rect){x + 12, 48, panel.width - 24, 40},
         (VkClearColorValue){.float32 = {0.10, 0.16, 0.25, 1}});
    draw_text(painter, "PORTPROTONQT OVERLAY", x + 12, 12);
    draw_text(painter, "X", x + panel.width - 24, 12);
    char label[24] = "FPS OFF";
    if (show_fps)
        snprintf(label, sizeof(label), "FPS %u", fps);
    draw_text(painter, label, x + 24, 61);
    draw_text(painter, "END ESC CLOSE", x + 12, 104);
}
