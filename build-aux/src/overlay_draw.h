/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once

#include "overlay_input.h"
#include <vulkan/vulkan.h>

void overlay_panel_open(struct overlay_input *input);
void overlay_panel_close(struct overlay_input *input);
bool overlay_panel_poll(struct overlay_input *input);
bool overlay_panel_draw(struct overlay_input *input, PFN_vkCmdClearAttachments clear, VkCommandBuffer cmd);

void overlay_draw(PFN_vkCmdClearAttachments clear, VkCommandBuffer cmd,
                  VkExtent2D extent, bool show_fps, unsigned fps);
