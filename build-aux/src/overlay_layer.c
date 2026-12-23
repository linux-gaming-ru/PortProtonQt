/* SPDX-License-Identifier: GPL-3.0-or-later */
#define VK_USE_PLATFORM_XCB_KHR
#define VK_USE_PLATFORM_XLIB_KHR
#include "overlay_vulkan.h"

#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <vulkan/vk_layer.h>

struct surface {
    VkSurfaceKHR handle;
    xcb_window_t window;
    struct surface *next;
};

struct instance {
    void *key;
    VkInstance handle;
    PFN_vkGetInstanceProcAddr next_proc;
    PFN_GetPhysicalDeviceProcAddr physical_proc;
    struct surface *surfaces;
    struct instance *next;
};

static pthread_mutex_t registry = PTHREAD_MUTEX_INITIALIZER;
static struct instance *instances;
static struct overlay_device *devices;

static void *dispatch_key(const void *handle)
{
    return *(void *const *)handle;
}

static struct instance *find_instance(const void *handle)
{
    if (!handle)
        return NULL;
    void *key = dispatch_key(handle);
    for (struct instance *it = instances; it; it = it->next) {
        if (it->key == key)
            return it;
    }
    return NULL;
}

static struct overlay_device *find_device(const void *handle)
{
    if (!handle)
        return NULL;
    void *key = dispatch_key(handle);
    for (struct overlay_device *it = devices; it; it = it->next) {
        if (it->key == key)
            return it;
    }
    return NULL;
}

static void *loader_info(const void *next, VkStructureType type, VkLayerFunction function)
{
    for (const VkBaseInStructure *it = next; it; it = it->pNext) {
        if (it->sType != type)
            continue;
        VkLayerFunction value = type == VK_STRUCTURE_TYPE_LOADER_INSTANCE_CREATE_INFO
            ? ((const VkLayerInstanceCreateInfo *)it)->function
            : ((const VkLayerDeviceCreateInfo *)it)->function;
        if (value == function)
            return (void *)it;
    }
    return NULL;
}

static VKAPI_ATTR VkResult VKAPI_CALL layer_CreateInstance(const VkInstanceCreateInfo *info,
    const VkAllocationCallbacks *allocator, VkInstance *handle)
{
    VkLayerInstanceCreateInfo *chain = loader_info(info->pNext,
        VK_STRUCTURE_TYPE_LOADER_INSTANCE_CREATE_INFO, VK_LAYER_LINK_INFO);
    if (!chain || !chain->u.pLayerInfo)
        return VK_ERROR_INITIALIZATION_FAILED;
    struct instance *inst = calloc(1, sizeof(*inst));
    if (!inst)
        return VK_ERROR_OUT_OF_HOST_MEMORY;
    inst->next_proc = chain->u.pLayerInfo->pfnNextGetInstanceProcAddr;
    inst->physical_proc = chain->u.pLayerInfo->pfnNextGetPhysicalDeviceProcAddr;
    chain->u.pLayerInfo = chain->u.pLayerInfo->pNext;
    PFN_vkCreateInstance create = (PFN_vkCreateInstance)inst->next_proc(NULL, "vkCreateInstance");
    VkResult result = create(info, allocator, handle);
    if (result != VK_SUCCESS) {
        free(inst);
        return result;
    }
    inst->key = dispatch_key(*handle);
    inst->handle = *handle;
    pthread_mutex_lock(&registry);
    inst->next = instances;
    instances = inst;
    pthread_mutex_unlock(&registry);
    return VK_SUCCESS;
}

static VKAPI_ATTR void VKAPI_CALL layer_DestroyInstance(VkInstance handle, const VkAllocationCallbacks *allocator)
{
    pthread_mutex_lock(&registry);
    struct instance **link = &instances;
    while (*link && (*link)->handle != handle)
        link = &(*link)->next;
    struct instance *inst = *link;
    if (inst)
        *link = inst->next;
    pthread_mutex_unlock(&registry);
    if (!inst)
        return;
    while (inst->surfaces) {
        struct surface *item = inst->surfaces;
        inst->surfaces = item->next;
        free(item);
    }
    PFN_vkDestroyInstance destroy = (PFN_vkDestroyInstance)inst->next_proc(handle, "vkDestroyInstance");
    destroy(handle, allocator);
    free(inst);
}

static bool graphics_family(struct instance *inst, VkPhysicalDevice physical,
                            const VkDeviceCreateInfo *info)
{
    if (info->queueCreateInfoCount != 1 || info->pQueueCreateInfos[0].flags)
        return false;
    PFN_vkGetPhysicalDeviceQueueFamilyProperties get = (PFN_vkGetPhysicalDeviceQueueFamilyProperties)
        inst->next_proc(inst->handle, "vkGetPhysicalDeviceQueueFamilyProperties");
    uint32_t count = 0;
    get(physical, &count, NULL);
    VkQueueFamilyProperties *families = calloc(count, sizeof(*families));
    if (!families)
        return false;
    get(physical, &count, families);
    uint32_t family = info->pQueueCreateInfos[0].queueFamilyIndex;
    bool supported = family < count && (families[family].queueFlags & VK_QUEUE_GRAPHICS_BIT);
    free(families);
    return supported;
}

static VKAPI_ATTR VkResult VKAPI_CALL layer_CreateDevice(VkPhysicalDevice physical,
    const VkDeviceCreateInfo *info, const VkAllocationCallbacks *allocator, VkDevice *handle)
{
    VkLayerDeviceCreateInfo *chain = loader_info(info->pNext,
        VK_STRUCTURE_TYPE_LOADER_DEVICE_CREATE_INFO, VK_LAYER_LINK_INFO);
    VkLayerDeviceCreateInfo *data = loader_info(info->pNext,
        VK_STRUCTURE_TYPE_LOADER_DEVICE_CREATE_INFO, VK_LOADER_DATA_CALLBACK);
    pthread_mutex_lock(&registry);
    struct instance *inst = find_instance(physical);
    pthread_mutex_unlock(&registry);
    if (!inst || !chain || !chain->u.pLayerInfo)
        return VK_ERROR_INITIALIZATION_FAILED;
    struct overlay_device *dev = calloc(1, sizeof(*dev));
    if (!dev)
        return VK_ERROR_OUT_OF_HOST_MEMORY;
    PFN_vkGetInstanceProcAddr next_instance = chain->u.pLayerInfo->pfnNextGetInstanceProcAddr;
    dev->next_proc = chain->u.pLayerInfo->pfnNextGetDeviceProcAddr;
    dev->set_loader_data = data ? data->u.pfnSetDeviceLoaderData : NULL;
    dev->graphics = dev->set_loader_data && graphics_family(inst, physical, info);
    if (dev->graphics)
        dev->family = info->pQueueCreateInfos[0].queueFamilyIndex;
    chain->u.pLayerInfo = chain->u.pLayerInfo->pNext;
    PFN_vkCreateDevice create = (PFN_vkCreateDevice)next_instance(inst->handle, "vkCreateDevice");
    VkResult result = create(physical, info, allocator, handle);
    if (result != VK_SUCCESS) {
        free(dev);
        return result;
    }
    dev->instance = inst;
    dev->key = dispatch_key(*handle);
    dev->handle = *handle;
    pthread_mutex_lock(&registry);
    dev->next = devices;
    devices = dev;
    pthread_mutex_unlock(&registry);
    return VK_SUCCESS;
}

static VKAPI_ATTR void VKAPI_CALL layer_DestroyDevice(VkDevice handle, const VkAllocationCallbacks *allocator)
{
    pthread_mutex_lock(&registry);
    struct overlay_device **link = &devices;
    while (*link && (*link)->handle != handle)
        link = &(*link)->next;
    struct overlay_device *dev = *link;
    if (dev)
        *link = dev->next;
    pthread_mutex_unlock(&registry);
    if (!dev)
        return;
    while (dev->swaps) {
        struct overlay_swapchain *swap = dev->swaps;
        dev->swaps = swap->next;
        overlay_release_swapchain(dev, swap);
    }
    DEVICE_FN(dev, DestroyDevice)(handle, allocator);
    free(dev);
}

static void remember_surface(struct instance *inst, VkSurfaceKHR handle, xcb_window_t window)
{
    struct surface *surface = malloc(sizeof(*surface));
    if (!surface)
        return;
    pthread_mutex_lock(&registry);
    *surface = (struct surface){handle, window, inst->surfaces};
    inst->surfaces = surface;
    pthread_mutex_unlock(&registry);
}

#define SURFACE_WRAPPER(platform) \
static VKAPI_ATTR VkResult VKAPI_CALL layer_Create##platform##SurfaceKHR(VkInstance handle, \
    const Vk##platform##SurfaceCreateInfoKHR *info, const VkAllocationCallbacks *allocator, VkSurfaceKHR *surface) \
{ \
    pthread_mutex_lock(&registry); \
    struct instance *inst = find_instance(handle); \
    pthread_mutex_unlock(&registry); \
    PFN_vkCreate##platform##SurfaceKHR create = (PFN_vkCreate##platform##SurfaceKHR) \
        inst->next_proc(handle, "vkCreate" #platform "SurfaceKHR"); \
    VkResult result = create(handle, info, allocator, surface); \
    if (result == VK_SUCCESS) \
        remember_surface(inst, *surface, (xcb_window_t)info->window); \
    return result; \
}

SURFACE_WRAPPER(Xcb)
SURFACE_WRAPPER(Xlib)

static VKAPI_ATTR void VKAPI_CALL layer_DestroySurfaceKHR(VkInstance handle, VkSurfaceKHR surface,
    const VkAllocationCallbacks *allocator)
{
    pthread_mutex_lock(&registry);
    struct instance *inst = find_instance(handle);
    struct surface **link = &inst->surfaces;
    while (*link && (*link)->handle != surface)
        link = &(*link)->next;
    if (*link) {
        struct surface *item = *link;
        *link = item->next;
        free(item);
    }
    pthread_mutex_unlock(&registry);
    PFN_vkDestroySurfaceKHR destroy = (PFN_vkDestroySurfaceKHR)inst->next_proc(handle, "vkDestroySurfaceKHR");
    destroy(handle, surface, allocator);
}

static xcb_window_t surface_window(const struct instance *inst, VkSurfaceKHR handle)
{
    for (const struct surface *item = inst->surfaces; item; item = item->next) {
        if (item->handle == handle)
            return item->window;
    }
    return XCB_NONE;
}

static bool supported_swapchain(const VkSwapchainCreateInfoKHR *info)
{
    return !(info->flags & ~VK_SWAPCHAIN_CREATE_MUTABLE_FORMAT_BIT_KHR) && info->imageArrayLayers == 1 &&
           (info->imageUsage & VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT) &&
           info->imageColorSpace == VK_COLOR_SPACE_SRGB_NONLINEAR_KHR &&
           info->preTransform == VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR &&
           info->presentMode != VK_PRESENT_MODE_SHARED_DEMAND_REFRESH_KHR &&
           info->presentMode != VK_PRESENT_MODE_SHARED_CONTINUOUS_REFRESH_KHR &&
           info->imageExtent.width >= 320 && info->imageExtent.height >= 132 &&
           (info->imageFormat == VK_FORMAT_B8G8R8A8_UNORM || info->imageFormat == VK_FORMAT_B8G8R8A8_SRGB ||
            info->imageFormat == VK_FORMAT_R8G8B8A8_UNORM || info->imageFormat == VK_FORMAT_R8G8B8A8_SRGB);
}

static struct overlay_swapchain *find_swapchain(struct overlay_device *dev, VkSwapchainKHR handle)
{
    for (struct overlay_swapchain *it = dev->swaps; it; it = it->next) {
        if (it->handle == handle)
            return it;
    }
    return NULL;
}

static VKAPI_ATTR VkResult VKAPI_CALL layer_CreateSwapchainKHR(VkDevice handle,
    const VkSwapchainCreateInfoKHR *info, const VkAllocationCallbacks *allocator, VkSwapchainKHR *swapchain)
{
    pthread_mutex_lock(&registry);
    struct overlay_device *dev = find_device(handle);
    xcb_window_t window = surface_window(dev->instance, info->surface);
    struct overlay_swapchain *old = find_swapchain(dev, info->oldSwapchain);
    pthread_mutex_unlock(&registry);
    if (old) {
        pthread_mutex_lock(&old->lock);
        overlay_input_close(&old->input);
        old->failed = true;
        pthread_mutex_unlock(&old->lock);
    }
    VkResult result = DEVICE_FN(dev, CreateSwapchainKHR)(handle, info, allocator, swapchain);
    if (result != VK_SUCCESS || !window || !dev->graphics || !supported_swapchain(info))
        return result;
    struct overlay_swapchain *swap = calloc(1, sizeof(*swap));
    if (swap && pthread_mutex_init(&swap->lock, NULL) != 0) {
        free(swap);
        swap = NULL;
    }
    if (swap) {
        swap->handle = *swapchain;
        swap->extent = info->imageExtent;
        swap->format = info->imageFormat;
        swap->window = window;
        pthread_mutex_lock(&registry);
        swap->next = dev->swaps;
        dev->swaps = swap;
        pthread_mutex_unlock(&registry);
    }
    return result;
}

static VKAPI_ATTR void VKAPI_CALL layer_DestroySwapchainKHR(VkDevice handle, VkSwapchainKHR swapchain,
    const VkAllocationCallbacks *allocator)
{
    pthread_mutex_lock(&registry);
    struct overlay_device *dev = find_device(handle);
    struct overlay_swapchain **link = &dev->swaps;
    while (*link && (*link)->handle != swapchain)
        link = &(*link)->next;
    struct overlay_swapchain *swap = *link;
    if (swap)
        *link = swap->next;
    pthread_mutex_unlock(&registry);
    if (swap)
        overlay_release_swapchain(dev, swap);
    DEVICE_FN(dev, DestroySwapchainKHR)(handle, swapchain, allocator);
}

static VKAPI_ATTR VkResult VKAPI_CALL layer_QueuePresentKHR(VkQueue queue, const VkPresentInfoKHR *info)
{
    pthread_mutex_lock(&registry);
    struct overlay_device *dev = find_device(queue);
    struct overlay_swapchain *swap = info->swapchainCount == 1 && !info->pNext
        ? find_swapchain(dev, info->pSwapchains[0]) : NULL;
    pthread_mutex_unlock(&registry);
    if (!swap)
        return DEVICE_FN(dev, QueuePresentKHR)(queue, info);
    pthread_mutex_lock(&swap->lock);
    VkResult result = overlay_present(dev, swap, queue, info);
    pthread_mutex_unlock(&swap->lock);
    return result;
}

#define ENTRY(name) if (strcmp(symbol, "vk" #name) == 0) return (PFN_vkVoidFunction)layer_##name
#define IF_AVAILABLE(name) if (next && strcmp(symbol, "vk" #name) == 0) return (PFN_vkVoidFunction)layer_##name

static VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL layer_GetDeviceProcAddr(VkDevice handle, const char *symbol)
{
    ENTRY(GetDeviceProcAddr);
    pthread_mutex_lock(&registry);
    struct overlay_device *dev = find_device(handle);
    pthread_mutex_unlock(&registry);
    PFN_vkVoidFunction next = dev ? dev->next_proc(handle, symbol) : NULL;
    IF_AVAILABLE(DestroyDevice);
    IF_AVAILABLE(CreateSwapchainKHR);
    IF_AVAILABLE(DestroySwapchainKHR);
    IF_AVAILABLE(QueuePresentKHR);
    return next;
}

static VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL layer_GetInstanceProcAddr(VkInstance handle, const char *symbol)
{
    ENTRY(GetInstanceProcAddr);
    ENTRY(CreateInstance);
    if (!handle)
        return NULL;
    ENTRY(GetDeviceProcAddr);
    ENTRY(CreateDevice);
    ENTRY(DestroyInstance);
    ENTRY(DestroyDevice);
    pthread_mutex_lock(&registry);
    struct instance *inst = find_instance(handle);
    pthread_mutex_unlock(&registry);
    PFN_vkVoidFunction next = inst ? inst->next_proc(handle, symbol) : NULL;
    IF_AVAILABLE(CreateSwapchainKHR);
    IF_AVAILABLE(DestroySwapchainKHR);
    IF_AVAILABLE(QueuePresentKHR);
    IF_AVAILABLE(CreateXcbSurfaceKHR);
    IF_AVAILABLE(CreateXlibSurfaceKHR);
    IF_AVAILABLE(DestroySurfaceKHR);
    return next;
}

static VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL layer_GetPhysicalDeviceProcAddr(VkInstance handle, const char *symbol)
{
    pthread_mutex_lock(&registry);
    struct instance *inst = find_instance(handle);
    pthread_mutex_unlock(&registry);
    return inst && inst->physical_proc ? inst->physical_proc(handle, symbol) : NULL;
}

__attribute__((visibility("default"))) VKAPI_ATTR VkResult VKAPI_CALL
vkNegotiateLoaderLayerInterfaceVersion(VkNegotiateLayerInterface *info)
{
    if (!info || info->sType != LAYER_NEGOTIATE_INTERFACE_STRUCT || info->loaderLayerInterfaceVersion < 2)
        return VK_ERROR_INITIALIZATION_FAILED;
    info->loaderLayerInterfaceVersion = 2;
    info->pfnGetInstanceProcAddr = layer_GetInstanceProcAddr;
    info->pfnGetDeviceProcAddr = layer_GetDeviceProcAddr;
    info->pfnGetPhysicalDeviceProcAddr = layer_GetPhysicalDeviceProcAddr;
    return VK_SUCCESS;
}
