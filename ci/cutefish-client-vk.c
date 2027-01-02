// SPDX-License-Identifier: GPL-3.0-or-later
// Draw directly to the private Wayland swapchain. The frame checker inspects
// only this process's roleless surface, after each vkQueuePresentKHR.
#define _GNU_SOURCE
#define VK_USE_PLATFORM_WAYLAND_KHR
#include <stdio.h>
#include <string.h>
#include <wayland-client.h>
#include <vulkan/vulkan.h>
#include "luminux-frame-check-client-protocol.h"

static struct wl_compositor *compositor;
static struct luminux_frame_check_v1 *check;
static uint32_t status;

static void result(void *data, struct luminux_frame_check_v1 *proxy, uint32_t value)
{
    status = value;
}

static const struct luminux_frame_check_v1_listener response = {result};

static void bind_global(void *data, struct wl_registry *registry, uint32_t name,
                        const char *interface, uint32_t version)
{
    if (!compositor && version && !strcmp(interface, "wl_compositor"))
        compositor = wl_registry_bind(registry, name, &wl_compositor_interface, 1);
    if (!check && version && !strcmp(interface, "luminux_frame_check_v1")) {
        check = wl_registry_bind(registry, name, &luminux_frame_check_v1_interface, 1);
        if (check) luminux_frame_check_v1_add_listener(check, &response, NULL);
    }
}

static void removed(void *data, struct wl_registry *registry, uint32_t name) {}
static const struct wl_registry_listener listener = {bind_global, removed};

enum { width = 760, height = 450 };

// Four independent clears exercise color writes, layout transitions, alpha,
// orientation and stale frames without a shader compiler or client readback.
static void pattern(VkCommandBuffer cmd, int phase, int blank)
{
    const float colors[4][4] = {
        {1,0,0,1}, {0,0.5f,0,0.5f}, {0,0,1,1}, {1,1,0,1}
    };
    for (int y = 0; y < 2; ++y) for (int x = 0; x < 2; ++x) {
        VkClearAttachment clear = {.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT};
        if (phase != blank)
            memcpy(clear.clearValue.color.float32, colors[(2 * (1-y) + x) ^ phase], sizeof(colors[0]));
        VkClearRect rect = {.rect = {{x * width/2, y * height/2}, {width/2, height/2}}, .layerCount = 1};
        vkCmdClearAttachments(cmd, 1, &clear, 1, &rect);
    }
}

static int hardware(const VkPhysicalDeviceProperties *p)
{
    if (p->deviceType != VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU &&
        p->deviceType != VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) return 0;
    const char *cpu[] = {"llvmpipe","lavapipe","swiftshader","softpipe","swrast","software",NULL};
    for (int i = 0; cpu[i]; ++i) if (strcasestr(p->deviceName, cpu[i])) return 0;
    return 1;
}

// The supervisor bounds this one-shot process, including WSI and Wayland RPCs.
#define VK_CHECK(call) do { VkResult rc = (call); if (rc != VK_SUCCESS && rc != VK_SUBOPTIMAL_KHR) { \
    fprintf(stderr, "Cutefish Vulkan check failed at line %d (%d)\n", __LINE__, rc); return 9; \
} } while (0)

int main(int argc, char **argv)
{
    int blank = -1;
    if (argc == 2 && !strcmp(argv[1], "--blank-first")) blank = 0;
    else if (argc == 2 && !strcmp(argv[1], "--blank-second")) blank = 1;
    else if (argc != 1) return 1;
    struct wl_display *wl = wl_display_connect(NULL);
    if (!wl) return 1;
    struct wl_registry *registry = wl_display_get_registry(wl);
    if (!registry || wl_registry_add_listener(registry, &listener, NULL) ||
        wl_display_roundtrip(wl) < 0 || !compositor || !check) return 2;
    struct wl_surface *window = wl_compositor_create_surface(compositor);
    if (!window) return 3;

    const char *ext[] = {VK_KHR_SURFACE_EXTENSION_NAME, VK_KHR_WAYLAND_SURFACE_EXTENSION_NAME};
    VkInstanceCreateInfo info = {.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
        .enabledExtensionCount = 2, .ppEnabledExtensionNames = ext};
    VkInstance instance;
    VK_CHECK(vkCreateInstance(&info, NULL, &instance));
    VkWaylandSurfaceCreateInfoKHR ws = {.sType = VK_STRUCTURE_TYPE_WAYLAND_SURFACE_CREATE_INFO_KHR,
        .display = wl, .surface = window};
    VkSurfaceKHR surface;
    VK_CHECK(vkCreateWaylandSurfaceKHR(instance, &ws, NULL, &surface));
    VkPhysicalDevice devices[16], gpu = VK_NULL_HANDLE;
    uint32_t count = 16, family = 0;
    VK_CHECK(vkEnumeratePhysicalDevices(instance, &count, devices));
    VkPhysicalDeviceProperties props = {0};
    for (uint32_t i = 0; i < count; ++i) {
        VkPhysicalDeviceProperties p;
        vkGetPhysicalDeviceProperties(devices[i], &p);
        if (gpu && !hardware(&p)) continue;
        VkQueueFamilyProperties queues[64];
        uint32_t n = 64;
        vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &n, queues);
        for (uint32_t j = 0; j < n; ++j) {
            VkBool32 supported;
            if ((queues[j].queueFlags & VK_QUEUE_GRAPHICS_BIT) &&
                vkGetPhysicalDeviceSurfaceSupportKHR(devices[i], j, surface, &supported) == VK_SUCCESS && supported) {
                family = j;
                gpu = devices[i];
                props = p;
                break;
            }
        }
        if (gpu && hardware(&props)) break;
    }
    if (!gpu) return 4;
    fprintf(stderr, "Cutefish Vulkan client device: %.150s\n", props.deviceName);
    const float priority = 1;
    VkDeviceQueueCreateInfo qi = {.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
        .queueFamilyIndex = family, .queueCount = 1, .pQueuePriorities = &priority};
    const char *swapExt = VK_KHR_SWAPCHAIN_EXTENSION_NAME;
    VkDeviceCreateInfo di = {.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
        .queueCreateInfoCount = 1, .pQueueCreateInfos = &qi,
        .enabledExtensionCount = 1, .ppEnabledExtensionNames = &swapExt};
    VkDevice device;
    VK_CHECK(vkCreateDevice(gpu, &di, NULL, &device));
    VkQueue queue;
    vkGetDeviceQueue(device, family, 0, &queue);

    VkSurfaceCapabilitiesKHR caps;
    VK_CHECK(vkGetPhysicalDeviceSurfaceCapabilitiesKHR(gpu, surface, &caps));
    if (!(caps.supportedCompositeAlpha & VK_COMPOSITE_ALPHA_PRE_MULTIPLIED_BIT_KHR) ||
        !(caps.supportedUsageFlags & VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT)) return 5;
    VkSurfaceFormatKHR formats[256];
    count = 256;
    VK_CHECK(vkGetPhysicalDeviceSurfaceFormatsKHR(gpu, surface, &count, formats));
    VkFormat format = VK_FORMAT_UNDEFINED;
    for (uint32_t i = 0; i < count; ++i)
        if (formats[i].colorSpace == VK_COLOR_SPACE_SRGB_NONLINEAR_KHR &&
            (formats[i].format == VK_FORMAT_B8G8R8A8_UNORM || formats[i].format == VK_FORMAT_R8G8B8A8_UNORM)) {
            format = formats[i].format;
            break;
        }
    if (format == VK_FORMAT_UNDEFINED) return 6;
    // A roleless surface need not receive a FIFO animation callback.
    VkPresentModeKHR modes[32], mode = VK_PRESENT_MODE_FIFO_KHR;
    count = 32;
    VK_CHECK(vkGetPhysicalDeviceSurfacePresentModesKHR(gpu, surface, &count, modes));
    for (uint32_t i = 0; i < count; ++i)
        if (modes[i] == VK_PRESENT_MODE_MAILBOX_KHR) mode = modes[i];
    VkSwapchainCreateInfoKHR sc = {.sType = VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR,
        .surface = surface, .minImageCount = caps.minImageCount, .imageFormat = format,
        .imageColorSpace = VK_COLOR_SPACE_SRGB_NONLINEAR_KHR, .imageExtent = {width,height},
        .imageArrayLayers = 1, .imageUsage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT,
        .preTransform = caps.currentTransform, .compositeAlpha = VK_COMPOSITE_ALPHA_PRE_MULTIPLIED_BIT_KHR,
        .presentMode = mode, .clipped = VK_FALSE};
    VkSwapchainKHR swap;
    VK_CHECK(vkCreateSwapchainKHR(device, &sc, NULL, &swap));
    VkImage images[32];
    count = 32;
    VK_CHECK(vkGetSwapchainImagesKHR(device, swap, &count, images));
    if (count < 2) return 7;
    VkAttachmentDescription color = {.format = format, .samples = VK_SAMPLE_COUNT_1_BIT,
        .loadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE, .storeOp = VK_ATTACHMENT_STORE_OP_STORE,
        .stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE, .stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE,
        .initialLayout = VK_IMAGE_LAYOUT_UNDEFINED, .finalLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR};
    VkAttachmentReference ref = {0, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
    VkSubpassDescription sub = {.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS,
        .colorAttachmentCount = 1, .pColorAttachments = &ref};
    VkRenderPassCreateInfo rp = {.sType = VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO,
        .attachmentCount = 1, .pAttachments = &color, .subpassCount = 1, .pSubpasses = &sub};
    VkRenderPass pass;
    VK_CHECK(vkCreateRenderPass(device, &rp, NULL, &pass));
    VkCommandPoolCreateInfo pc = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, .queueFamilyIndex = family};
    VkCommandPool pool;
    VK_CHECK(vkCreateCommandPool(device, &pc, NULL, &pool));
    VkCommandBufferAllocateInfo alloc = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
        .commandPool = pool, .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 2};
    VkCommandBuffer cmds[2];
    VK_CHECK(vkAllocateCommandBuffers(device, &alloc, cmds));
    VkImageView views[2];
    VkFramebuffer frames[2];
    VkSemaphore acquired[2], ready[2];
    for (int phase = 0; phase < 2; ++phase) {
        VkSemaphoreCreateInfo sem = {.sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO};
        VK_CHECK(vkCreateSemaphore(device, &sem, NULL, &acquired[phase]));
        VK_CHECK(vkCreateSemaphore(device, &sem, NULL, &ready[phase]));
        uint32_t index;
        VK_CHECK(vkAcquireNextImageKHR(device, swap, 1000000000ULL, acquired[phase], VK_NULL_HANDLE, &index));
        VkImageViewCreateInfo vi = {.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO,
            .image = images[index], .viewType = VK_IMAGE_VIEW_TYPE_2D, .format = format,
            .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1}};
        VK_CHECK(vkCreateImageView(device, &vi, NULL, &views[phase]));
        VkFramebufferCreateInfo fb = {.sType = VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO,
            .renderPass = pass, .attachmentCount = 1, .pAttachments = &views[phase],
            .width = width, .height = height, .layers = 1};
        VK_CHECK(vkCreateFramebuffer(device, &fb, NULL, &frames[phase]));
        VkCommandBufferBeginInfo begin = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
            .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
        VK_CHECK(vkBeginCommandBuffer(cmds[phase], &begin));
        VkRenderPassBeginInfo render = {.sType = VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO,
            .renderPass = pass, .framebuffer = frames[phase], .renderArea = {{0,0},{width,height}}};
        vkCmdBeginRenderPass(cmds[phase], &render, VK_SUBPASS_CONTENTS_INLINE);
        pattern(cmds[phase], phase, blank);
        vkCmdEndRenderPass(cmds[phase]);
        VK_CHECK(vkEndCommandBuffer(cmds[phase]));
        VkPipelineStageFlags stage = VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT;
        VkSubmitInfo submit = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO, .waitSemaphoreCount = 1,
            .pWaitSemaphores = &acquired[phase], .pWaitDstStageMask = &stage, .commandBufferCount = 1,
            .pCommandBuffers = &cmds[phase], .signalSemaphoreCount = 1, .pSignalSemaphores = &ready[phase]};
        VK_CHECK(vkQueueSubmit(queue, 1, &submit, VK_NULL_HANDLE));
        VkPresentInfoKHR present = {.sType = VK_STRUCTURE_TYPE_PRESENT_INFO_KHR, .waitSemaphoreCount = 1,
            .pWaitSemaphores = &ready[phase], .swapchainCount = 1, .pSwapchains = &swap, .pImageIndices = &index};
        VK_CHECK(vkQueuePresentKHR(queue, &present));
        status = LUMINUX_FRAME_CHECK_V1_STATUS_UNAVAILABLE;
        luminux_frame_check_v1_verify(check, window, phase);
        if (wl_display_roundtrip(wl) < 0 || status != LUMINUX_FRAME_CHECK_V1_STATUS_MATCHED) {
            fprintf(stderr, "Cutefish rejected Vulkan frame %d after present (status %u)\n", phase+1, status);
            return 10;
        }
    }
    VK_CHECK(vkDeviceWaitIdle(device));
    for (int i = 0; i < 2; ++i) {
        vkDestroySemaphore(device, acquired[i], NULL);
        vkDestroySemaphore(device, ready[i], NULL);
        vkDestroyFramebuffer(device, frames[i], NULL);
        vkDestroyImageView(device, views[i], NULL);
    }
    vkDestroyCommandPool(device, pool, NULL);
    vkDestroyRenderPass(device, pass, NULL);
    vkDestroySwapchainKHR(device, swap, NULL);
    vkDestroyDevice(device, NULL);
    vkDestroySurfaceKHR(instance, surface, NULL);
    vkDestroyInstance(instance, NULL);
    wl_surface_destroy(window);
    luminux_frame_check_v1_destroy(check);
    wl_compositor_destroy(compositor);
    wl_registry_destroy(registry);
    wl_display_disconnect(wl);
    puts(hardware(&props) ? "hardware" : "unverified");
    return 0;
}
