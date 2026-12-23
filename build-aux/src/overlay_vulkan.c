/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "overlay_vulkan.h"

#include <stdlib.h>

void overlay_release_swapchain(struct overlay_device *dev, struct overlay_swapchain *swap)
{
    overlay_input_close(&swap->input);
    for (uint32_t i = 0; i < swap->frame_count; i++) {
        const struct overlay_frame *frame = &swap->frames[i];
        if (frame->submitted)
            DEVICE_FN(dev, WaitForFences)(dev->handle, 1, &frame->fence, VK_TRUE, UINT64_MAX);
    }
    if (swap->pool)
        DEVICE_FN(dev, DestroyCommandPool)(dev->handle, swap->pool, NULL);
    for (uint32_t i = 0; i < swap->frame_count; i++) {
        struct overlay_frame *frame = &swap->frames[i];
        if (frame->framebuffer)
            DEVICE_FN(dev, DestroyFramebuffer)(dev->handle, frame->framebuffer, NULL);
        if (frame->view)
            DEVICE_FN(dev, DestroyImageView)(dev->handle, frame->view, NULL);
        if (frame->ready)
            DEVICE_FN(dev, DestroySemaphore)(dev->handle, frame->ready, NULL);
        if (frame->fence)
            DEVICE_FN(dev, DestroyFence)(dev->handle, frame->fence, NULL);
    }
    if (swap->pass)
        DEVICE_FN(dev, DestroyRenderPass)(dev->handle, swap->pass, NULL);
    free(swap->frames);
    pthread_mutex_destroy(&swap->lock);
    free(swap);
}

static VkResult make_pass(struct overlay_device *dev, struct overlay_swapchain *swap)
{
    VkAttachmentDescription attachment = {
        .format = swap->format, .samples = VK_SAMPLE_COUNT_1_BIT,
        .loadOp = VK_ATTACHMENT_LOAD_OP_LOAD, .storeOp = VK_ATTACHMENT_STORE_OP_STORE,
        .stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE,
        .stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE,
        .initialLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR,
        .finalLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR,
    };
    VkAttachmentReference color = {0, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
    VkSubpassDescription subpass = {
        .pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS,
        .colorAttachmentCount = 1, .pColorAttachments = &color,
    };
    VkRenderPassCreateInfo info = {
        .sType = VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO,
        .attachmentCount = 1, .pAttachments = &attachment,
        .subpassCount = 1, .pSubpasses = &subpass,
    };
    return DEVICE_FN(dev, CreateRenderPass)(dev->handle, &info, NULL, &swap->pass);
}

static bool make_frame(struct overlay_device *dev, struct overlay_swapchain *swap,
                       VkImage image, struct overlay_frame *frame)
{
    VkImageViewCreateInfo view = {
        .sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, .image = image,
        .viewType = VK_IMAGE_VIEW_TYPE_2D, .format = swap->format,
        .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1},
    };
    if (DEVICE_FN(dev, CreateImageView)(dev->handle, &view, NULL, &frame->view) != VK_SUCCESS)
        return false;
    VkFramebufferCreateInfo fb = {
        .sType = VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO, .renderPass = swap->pass,
        .attachmentCount = 1, .pAttachments = &frame->view,
        .width = swap->extent.width, .height = swap->extent.height, .layers = 1,
    };
    if (DEVICE_FN(dev, CreateFramebuffer)(dev->handle, &fb, NULL, &frame->framebuffer) != VK_SUCCESS)
        return false;
    VkCommandBufferAllocateInfo cmd = {
        .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = swap->pool,
        .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1,
    };
    if (DEVICE_FN(dev, AllocateCommandBuffers)(dev->handle, &cmd, &frame->command) != VK_SUCCESS ||
        dev->set_loader_data(dev->handle, frame->command) != VK_SUCCESS)
        return false;
    VkSemaphoreCreateInfo semaphore = {.sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO};
    VkFenceCreateInfo fence = {
        .sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO, .flags = VK_FENCE_CREATE_SIGNALED_BIT,
    };
    return DEVICE_FN(dev, CreateSemaphore)(dev->handle, &semaphore, NULL, &frame->ready) == VK_SUCCESS &&
           DEVICE_FN(dev, CreateFence)(dev->handle, &fence, NULL, &frame->fence) == VK_SUCCESS;
}

static bool init_swapchain(struct overlay_device *dev, struct overlay_swapchain *swap)
{
    VkCommandPoolCreateInfo pool = {
        .sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
        .flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT, .queueFamilyIndex = dev->family,
    };
    if (make_pass(dev, swap) != VK_SUCCESS ||
        DEVICE_FN(dev, CreateCommandPool)(dev->handle, &pool, NULL, &swap->pool) != VK_SUCCESS)
        return false;
    PFN_vkGetSwapchainImagesKHR get_images = DEVICE_FN(dev, GetSwapchainImagesKHR);
    uint32_t count = 0;
    if (get_images(dev->handle, swap->handle, &count, NULL) != VK_SUCCESS || !count)
        return false;
    VkImage *images = calloc(count, sizeof(*images));
    swap->frames = calloc(count, sizeof(*swap->frames));
    bool ok = images && swap->frames && get_images(dev->handle, swap->handle, &count, images) == VK_SUCCESS;
    if (ok) {
        swap->frame_count = count;
        for (uint32_t i = 0; i < count && ok; i++)
            ok = make_frame(dev, swap, images[i], &swap->frames[i]);
    }
    free(images);
    return ok && overlay_input_init(&swap->input, swap->window, swap->extent.width, swap->extent.height);
}

static bool record(struct overlay_device *dev, struct overlay_swapchain *swap,
                   struct overlay_frame *frame)
{
    VkCommandBuffer cmd = frame->command;
    VkCommandBufferBeginInfo begin = {
        .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
        .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
    };
    if (DEVICE_FN(dev, BeginCommandBuffer)(cmd, &begin) != VK_SUCCESS)
        return false;
    VkRenderPassBeginInfo render = {
        .sType = VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO, .renderPass = swap->pass,
        .framebuffer = frame->framebuffer, .renderArea = {{0, 0}, swap->extent},
    };
    DEVICE_FN(dev, CmdBeginRenderPass)(cmd, &render, VK_SUBPASS_CONTENTS_INLINE);
    PFN_vkCmdClearAttachments clear = DEVICE_FN(dev, CmdClearAttachments);
    if (!overlay_panel_draw(&swap->input, clear, cmd) && swap->input.visible && !swap->input.panel_deadline)
        overlay_draw(clear, cmd, swap->extent, swap->input.show_fps, swap->fps);
    DEVICE_FN(dev, CmdEndRenderPass)(cmd);
    return DEVICE_FN(dev, EndCommandBuffer)(cmd) == VK_SUCCESS;
}

static void sample_fps(struct overlay_swapchain *swap)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0)
        return;
    swap->frames_sampled++;
    double elapsed = difftime(now.tv_sec, swap->sample.tv_sec) +
                     (now.tv_nsec - swap->sample.tv_nsec) / 1e9;
    if (elapsed >= 1.0) {
        swap->fps = (unsigned)(swap->frames_sampled / elapsed + 0.5);
        swap->input.fps = swap->fps;
        swap->sample = now;
        swap->frames_sampled = 0;
    }
}

static VkResult submit(struct overlay_device *dev, struct overlay_frame *frame,
                       VkQueue queue, const VkPresentInfoKHR *info)
{
    VkPipelineStageFlags *stages = NULL;
    if (info->waitSemaphoreCount) {
        stages = calloc(info->waitSemaphoreCount, sizeof(*stages));
        if (!stages)
            return VK_ERROR_OUT_OF_HOST_MEMORY;
        for (uint32_t i = 0; i < info->waitSemaphoreCount; i++)
            stages[i] = VK_PIPELINE_STAGE_ALL_COMMANDS_BIT;
    }
    VkSubmitInfo submission = {
        .sType = VK_STRUCTURE_TYPE_SUBMIT_INFO,
        .waitSemaphoreCount = info->waitSemaphoreCount, .pWaitSemaphores = info->pWaitSemaphores,
        .pWaitDstStageMask = stages, .commandBufferCount = 1, .pCommandBuffers = &frame->command,
        .signalSemaphoreCount = 1, .pSignalSemaphores = &frame->ready,
    };
    frame->submitted = false;
    VkResult result = DEVICE_FN(dev, ResetFences)(dev->handle, 1, &frame->fence);
    if (result == VK_SUCCESS) {
        result = DEVICE_FN(dev, QueueSubmit)(queue, 1, &submission, frame->fence);
        frame->submitted = result == VK_SUCCESS;
    }
    free(stages);
    return result;
}

VkResult overlay_present(struct overlay_device *dev, struct overlay_swapchain *swap,
                         VkQueue queue, const VkPresentInfoKHR *info)
{
    PFN_vkQueuePresentKHR present = DEVICE_FN(dev, QueuePresentKHR);
    if (!swap->initialized && !swap->failed) {
        swap->initialized = init_swapchain(dev, swap);
        swap->failed = !swap->initialized;
    }
    if (swap->failed)
        return present(queue, info);
    sample_fps(swap);
    overlay_input_heartbeat(&swap->input);
    uint32_t index = info->pImageIndices[0];
    if (!swap->input.visible || swap->input.panel_deadline || index >= swap->frame_count)
        return present(queue, info);
    struct overlay_frame *frame = &swap->frames[index];
    if (DEVICE_FN(dev, GetFenceStatus)(dev->handle, frame->fence) != VK_SUCCESS || !record(dev, swap, frame))
        return present(queue, info);
    VkResult result = submit(dev, frame, queue, info);
    if (result == VK_SUCCESS) {
        VkPresentInfoKHR with_overlay = *info;
        with_overlay.waitSemaphoreCount = 1;
        with_overlay.pWaitSemaphores = &frame->ready;
        result = present(queue, &with_overlay);
        if (result >= VK_SUCCESS)
            return result;
    } else if (info->pResults) {
        info->pResults[0] = result;
    }
    swap->failed = true;
    overlay_input_close(&swap->input);
    return result;
}
