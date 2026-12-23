/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once

#include "overlay_input.h"
#include <vulkan/vulkan.h>

void overlay_draw(PFN_vkCmdClearAttachments clear, VkCommandBuffer cmd,
                  VkExtent2D extent, bool show_fps, unsigned fps);
