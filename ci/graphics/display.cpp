// SPDX-License-Identifier: GPL-3.0
// Android presentation only. No driver or Android loader is mapped into the guest.
#include <android/native_window_jni.h>
#include <cstring>
#include <cstdlib>
#include <memory>
#include <vector>
#include <algorithm>
#include <string>
extern "C" {
#include "waylandcomp/src/vk_loader.h"
}

namespace {
struct Utf {
    JNIEnv *env;
    jstring ref;
    const char *s;
    Utf(JNIEnv *e, jstring r) : env(e), ref(r), s(e->GetStringUTFChars(r,nullptr)) {}
    ~Utf() { if (s) env->ReleaseStringUTFChars(ref,s); }
};

#define OK(call) do { if ((call) != VK_SUCCESS) return false; } while (0)
struct Display {
    vk_api vk{};
    VkInstance instance{};
    VkSurfaceKHR surface{};
    VkDevice device{};
    VkQueue queue{};
    VkSwapchainKHR swap{};
    VkCommandPool pool{};
    VkCommandBuffer cmd{};
    VkBuffer buffer{};
    VkDeviceMemory memory{};
    void *mapped{};
    VkFence fence{};
    std::vector<VkImage> images;
    std::vector<VkSemaphore> ready;
    ANativeWindow *window{};
    uint32_t w{},h{};
    std::string renderer;
    ~Display() {
        if (device) {
            vk.DeviceWaitIdle(device);
            for (auto sem:ready) if (sem) vk.DestroySemaphore(device,sem,nullptr);
            if (pool) vk.DestroyCommandPool(device,pool,nullptr);
            if (fence) vk.DestroyFence(device,fence,nullptr);
            if (mapped) vk.UnmapMemory(device,memory);
            if (buffer) vk.DestroyBuffer(device,buffer,nullptr);
            if (memory) vk.FreeMemory(device,memory,nullptr);
            if (swap) vk.DestroySwapchainKHR(device,swap,nullptr);
            vk.DestroyDevice(device,nullptr);
        }
        if (surface) vk.DestroySurfaceKHR(instance,surface,nullptr);
        if (instance) vk.DestroyInstance(instance,nullptr);
        if (window) ANativeWindow_release(window);
    }

    bool init(const char *dir, const char *lib, const char *nativeDir, int family) {
        if (!window || ANativeWindow_setBuffersGeometry(window,w,h,WINDOW_FORMAT_RGBA_8888)) return false;
        unsetenv("LUMINUX_LOADED_HAL");
        if (vk_loader_open(*dir ? dir : nullptr,lib,nativeDir)) return false;
        const char *ext[]={VK_KHR_SURFACE_EXTENSION_NAME,VK_KHR_ANDROID_SURFACE_EXTENSION_NAME};
        VkInstanceCreateInfo ci{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        ci.enabledExtensionCount=2;
        ci.ppEnabledExtensionNames=ext;
        OK(g_vk.CreateInstance(&ci,nullptr,&instance));
        vk_loader_load_instance(instance);
        vk=g_vk;
        const char *loaded=getenv("LUMINUX_LOADED_HAL");
        if (*dir && (!loaded || strcmp(loaded,dir))) return false;
        VkAndroidSurfaceCreateInfoKHR si{VK_STRUCTURE_TYPE_ANDROID_SURFACE_CREATE_INFO_KHR};
        si.window=window;
        OK(vk.CreateAndroidSurfaceKHR(instance,&si,nullptr,&surface));
        uint32_t n=0;
        OK(vk.EnumeratePhysicalDevices(instance,&n,nullptr));
        if (!n || n>16) return false;
        std::vector<VkPhysicalDevice> phys(n);
        OK(vk.EnumeratePhysicalDevices(instance,&n,phys.data()));
        auto gpu=phys[0];
        VkPhysicalDeviceProperties props{};
        vk.GetPhysicalDeviceProperties(gpu,&props);
        if (props.deviceType==VK_PHYSICAL_DEVICE_TYPE_CPU) return false;
        if (family==1 && props.vendorID!=0x5143) return false;
        if (family==2 && props.vendorID!=0x1002 && props.vendorID!=0x144d &&
            !strstr(props.deviceName,"Xclipse")) return false;
        renderer=props.deviceName;
        vk.GetPhysicalDeviceQueueFamilyProperties(gpu,&n,nullptr);
        if (!n || n>256) return false;
        std::vector<VkQueueFamilyProperties> families(n);
        vk.GetPhysicalDeviceQueueFamilyProperties(gpu,&n,families.data());
        uint32_t index=0;
        for (;index<n;index++) {
            VkBool32 present=0;
            OK(vk.GetPhysicalDeviceSurfaceSupportKHR(gpu,index,surface,&present));
            if (present && (families[index].queueFlags&VK_QUEUE_GRAPHICS_BIT)) break;
        }
        if (index==n) return false;
        float priority=1;
        VkDeviceQueueCreateInfo qi{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        qi.queueFamilyIndex=index;
        qi.queueCount=1;
        qi.pQueuePriorities=&priority;
        const char *extension=VK_KHR_SWAPCHAIN_EXTENSION_NAME;
        VkDeviceCreateInfo di{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        di.pQueueCreateInfos=&qi;
        di.queueCreateInfoCount=1;
        di.enabledExtensionCount=1;
        di.ppEnabledExtensionNames=&extension;
        OK(vk.CreateDevice(gpu,&di,nullptr,&device));
        vk_loader_load_device(device);
        vk=g_vk; // Snapshot this driver's function table before another screen starts.
        vk.GetDeviceQueue(device,index,0,&queue);
        VkSurfaceCapabilitiesKHR caps{};
        OK(vk.GetPhysicalDeviceSurfaceCapabilitiesKHR(gpu,surface,&caps));
        if (!(caps.supportedUsageFlags&VK_IMAGE_USAGE_TRANSFER_DST_BIT)) return false;
        OK(vk.GetPhysicalDeviceSurfaceFormatsKHR(gpu,surface,&n,nullptr));
        if (!n || n>512) return false;
        std::vector<VkSurfaceFormatKHR> formats(n);
        OK(vk.GetPhysicalDeviceSurfaceFormatsKHR(gpu,surface,&n,formats.data()));
        auto format=std::find_if(formats.begin(),formats.end(),[](auto f){
            return f.format==VK_FORMAT_R8G8B8A8_UNORM && f.colorSpace==VK_COLOR_SPACE_SRGB_NONLINEAR_KHR;
        });
        if (format==formats.end()) return false;
        VkSwapchainCreateInfoKHR sc{VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR};
        sc.surface=surface;
        sc.minImageCount=caps.minImageCount+1;
        if (caps.maxImageCount) sc.minImageCount=std::min(sc.minImageCount,caps.maxImageCount);
        sc.imageFormat=format->format;
        sc.imageColorSpace=format->colorSpace;
        sc.imageExtent={w,h};
        sc.imageArrayLayers=1;
        sc.imageUsage=VK_IMAGE_USAGE_TRANSFER_DST_BIT;
        sc.preTransform=caps.currentTransform;
        sc.compositeAlpha=(caps.supportedCompositeAlpha&VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR)?
            VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR:VK_COMPOSITE_ALPHA_INHERIT_BIT_KHR;
        sc.presentMode=VK_PRESENT_MODE_FIFO_KHR;
        sc.clipped=VK_TRUE;
        OK(vk.CreateSwapchainKHR(device,&sc,nullptr,&swap));
        OK(vk.GetSwapchainImagesKHR(device,swap,&n,nullptr));
        if (!n || n>32) return false;
        images.resize(n);
        OK(vk.GetSwapchainImagesKHR(device,swap,&n,images.data()));
        ready.resize(n);
        VkSemaphoreCreateInfo sem{VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO};
        for(auto &s:ready) OK(vk.CreateSemaphore(device,&sem,nullptr,&s));
        VkBufferCreateInfo bi{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        bi.size=w*h*4;
        bi.usage=VK_BUFFER_USAGE_TRANSFER_SRC_BIT;
        OK(vk.CreateBuffer(device,&bi,nullptr,&buffer));
        VkMemoryRequirements req{};
        vk.GetBufferMemoryRequirements(device,buffer,&req);
        VkPhysicalDeviceMemoryProperties mp{};
        vk.GetPhysicalDeviceMemoryProperties(gpu,&mp);
        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        ai.allocationSize=req.size;
        const auto flags=VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
        auto &i=ai.memoryTypeIndex;
        for (;i<mp.memoryTypeCount;i++)
            if ((req.memoryTypeBits&(1u<<i)) && (mp.memoryTypes[i].propertyFlags&flags)==flags) break;
        if (i==mp.memoryTypeCount) return false;
        OK(vk.AllocateMemory(device,&ai,nullptr,&memory));
        OK(vk.BindBufferMemory(device,buffer,memory,0));
        OK(vk.MapMemory(device,memory,0,bi.size,0,&mapped));
        VkCommandPoolCreateInfo pi{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        pi.flags=VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
        pi.queueFamilyIndex=index;
        OK(vk.CreateCommandPool(device,&pi,nullptr,&pool));
        VkCommandBufferAllocateInfo ca{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        ca.commandPool=pool;
        ca.commandBufferCount=1;
        OK(vk.AllocateCommandBuffers(device,&ca,&cmd));
        VkFenceCreateInfo fi{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        OK(vk.CreateFence(device,&fi,nullptr,&fence));
        return true;
    }

    bool draw(void *rgba) {
        uint32_t idx;
        constexpr uint64_t timeout=1500000000ULL;
        auto acquired=vk.AcquireNextImageKHR(device,swap,timeout,VK_NULL_HANDLE,fence,&idx);
        if (acquired!=VK_SUCCESS && acquired!=VK_SUBOPTIMAL_KHR) return false;
        OK(vk.WaitForFences(device,1,&fence,VK_TRUE,timeout));
        OK(vk.ResetFences(device,1,&fence));
        memcpy(mapped,rgba,w*h*4);
        OK(vk.ResetCommandBuffer(cmd,0));
        VkCommandBufferBeginInfo begin{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        begin.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        OK(vk.BeginCommandBuffer(cmd,&begin));
        VkImageMemoryBarrier barrier{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
        barrier.image=images.at(idx);
        barrier.srcQueueFamilyIndex=barrier.dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED;
        barrier.subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1};
        barrier.dstAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT;
        barrier.newLayout=VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
        vk.CmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,
                              0,nullptr,0,nullptr,1,&barrier);
        VkBufferImageCopy copy{};
        copy.imageSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1};
        copy.imageExtent={w,h,1};
        vk.CmdCopyBufferToImage(cmd,buffer,images[idx],barrier.newLayout,1,&copy);
        barrier.srcAccessMask=barrier.dstAccessMask;
        barrier.dstAccessMask=0;
        barrier.oldLayout=barrier.newLayout;
        barrier.newLayout=VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;
        vk.CmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,0,
                              0,nullptr,0,nullptr,1,&barrier);
        OK(vk.EndCommandBuffer(cmd));
        VkSubmitInfo submit{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        submit.commandBufferCount=submit.signalSemaphoreCount=1;
        submit.pCommandBuffers=&cmd;
        submit.pSignalSemaphores=&ready[idx];
        OK(vk.QueueSubmit(queue,1,&submit,fence));
        VkPresentInfoKHR present{VK_STRUCTURE_TYPE_PRESENT_INFO_KHR};
        present.waitSemaphoreCount=present.swapchainCount=1;
        present.pWaitSemaphores=&ready[idx];
        present.pSwapchains=&swap;
        present.pImageIndices=&idx;
        auto rc=vk.QueuePresentKHR(queue,&present);
        OK(vk.WaitForFences(device,1,&fence,VK_TRUE,timeout));
        OK(vk.ResetFences(device,1,&fence));
        return rc==VK_SUCCESS || rc==VK_SUBOPTIMAL_KHR;
    }
};
}

#define JNI_FN(n) extern "C" JNIEXPORT n JNICALL
JNI_FN(jlong) Java_app_luminux_android_DisplayService_create(JNIEnv *e,jobject,jobject surface,
    jint w,jint h,jstring path,jstring lib,jstring hooks,jint family) {
    if ((h!=720 && h!=900 && h!=1080) || w<h || w>h*12/5 || w%4) return 0;
    Utf dp(e,path),name(e,lib),nd(e,hooks);
    auto d=std::make_unique<Display>();
    d->window=ANativeWindow_fromSurface(e,surface);
    d->w=w; d->h=h;
    if (!d->init(dp.s,name.s,nd.s,family)) return 0;
    return reinterpret_cast<jlong>(d.release());
}
JNI_FN(jstring) Java_app_luminux_android_DisplayService_present(JNIEnv *e,jobject,jlong ptr,jobject data) {
    auto d=reinterpret_cast<Display *>(ptr);
    auto bytes=e->GetDirectBufferAddress(data);
    if (!bytes || e->GetDirectBufferCapacity(data)<d->w*d->h*4 || !d->draw(bytes)) return nullptr;
    return e->NewStringUTF(d->renderer.c_str());
}
JNI_FN(void) Java_app_luminux_android_DisplayService_release(JNIEnv *,jobject,jlong ptr) {
    delete reinterpret_cast<Display *>(ptr);
}
