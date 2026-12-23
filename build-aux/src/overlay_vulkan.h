/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once

#include "overlay_draw.h"
#include <time.h>

struct overlay_frame {
    VkImageView view;
    VkFramebuffer framebuffer;
    VkCommandBuffer command;
    VkSemaphore ready;
    VkFence fence;
    bool submitted;
};

struct overlay_swapchain {
    VkSwapchainKHR handle;
    VkExtent2D extent;
    VkFormat format;
    xcb_window_t window;
    VkRenderPass pass;
    VkCommandPool pool;
    struct overlay_frame *frames;
    uint32_t frame_count;
    struct overlay_input input;
    pthread_mutex_t lock;
    bool initialized, failed;
    struct timespec sample;
    unsigned frames_sampled, fps;
    struct overlay_swapchain *next;
};

struct instance;

struct overlay_device {
    struct instance *instance;
    void *key;
    VkDevice handle;
    PFN_vkGetDeviceProcAddr next_proc;
    VkResult (VKAPI_PTR *set_loader_data)(VkDevice, void *);
    uint32_t family;
    bool graphics;
    struct overlay_swapchain *swaps;
    struct overlay_device *next;
};

#define DEVICE_FN(dev, name) ((PFN_vk##name)(dev)->next_proc((dev)->handle, "vk" #name))

void overlay_release_swapchain(struct overlay_device *dev, struct overlay_swapchain *swap);
VkResult overlay_present(struct overlay_device *dev, struct overlay_swapchain *swap,
                         VkQueue queue, const VkPresentInfoKHR *info);
