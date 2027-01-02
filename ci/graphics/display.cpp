// SPDX-License-Identifier: GPL-3.0
// Android presentation only. No driver or Android loader is mapped into the guest.
#include <android/native_window_jni.h>
#include <android/hardware_buffer_jni.h>
#include <cstring>
#include <cstdlib>
#include <memory>
#include <vector>
#include <algorithm>
#include <string>
#include <utility>
#include "present_slot.h"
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
// Failed Vulkan calls can leave the output parameter undefined. Never put
// that value into a field the destructor (or the import fallback) owns.
template<class Handle, class Function, class... Args>
VkResult createHandle(Handle& owner, Function fn, Args... args) {
    Handle candidate{};
    auto result=fn(args...,&candidate);
    if (result==VK_SUCCESS) owner=candidate;
    return result;
}

struct Display {
    vk_api vk{};
    VkInstance instance{};
    VkPhysicalDevice gpu{};
    VkSurfaceKHR surface{};
    VkDevice device{};
    VkQueue queue{};
    VkSwapchainKHR swap{};
    VkSurfaceTransformFlagBitsKHR transform{};
    VkCommandPool pool{};
    VkCommandBuffer cmd{};
    VkBuffer buffer{};
    VkDeviceMemory memory{};
    void *mapped{};
    VkFence fence{};
    VkSemaphore imageAvailable{};
    std::vector<VkImage> images;
    std::vector<VkSemaphore> ready;
    std::vector<PresentSlot<VkFence>> presents;
    struct Retired {
        VkSwapchainKHR chain;
        std::vector<VkSemaphore> waits;
    };
    std::vector<Retired> retired;
    bool presentFences=false;
    ANativeWindow *window{};
    uint32_t w{},h{};
    std::string renderer;
    struct Source {
        uint64_t id{};
        VkImage image{};
        VkDeviceMemory allocation{};
    } sources[3]{};
    PFN_vkCmdCopyImage copyImage{};
    uint32_t familyIndex{};
    bool imported=false;

    void drop(Source& source) {
        if (source.image) vk.DestroyImage(device,source.image,nullptr);
        if (source.allocation) vk.FreeMemory(device,source.allocation,nullptr);
        source={};
    }

    // The display process owns its VkDevice. Cache only the three buffers
    // in this session, and never use private gralloc handle layouts or fds.
    bool importSource(Source& source, AHardwareBuffer* ahb, uint64_t id) {
        if (!copyImage || !vk.GetAndroidHardwareBufferPropertiesANDROID || !id) return false;
        if (source.id==id) return source.image!=VK_NULL_HANDLE;
        drop(source);
        VkAndroidHardwareBufferFormatPropertiesANDROID fmt{VK_STRUCTURE_TYPE_ANDROID_HARDWARE_BUFFER_FORMAT_PROPERTIES_ANDROID};
        VkAndroidHardwareBufferPropertiesANDROID props{VK_STRUCTURE_TYPE_ANDROID_HARDWARE_BUFFER_PROPERTIES_ANDROID};
        props.pNext=&fmt;
        OK(vk.GetAndroidHardwareBufferPropertiesANDROID(device,ahb,&props));
        if (fmt.format!=VK_FORMAT_R8G8B8A8_UNORM ||
            !props.allocationSize || !props.memoryTypeBits) return false;
        VkExternalMemoryImageCreateInfo ext{VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_IMAGE_CREATE_INFO};
        ext.handleTypes=VK_EXTERNAL_MEMORY_HANDLE_TYPE_ANDROID_HARDWARE_BUFFER_BIT_ANDROID;
        VkImageCreateInfo image{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        image.pNext=&ext;
        image.format=fmt.format;
        image.imageType=VK_IMAGE_TYPE_2D;
        image.extent={w,h,1};
        image.mipLevels=image.arrayLayers=1;
        image.samples=VK_SAMPLE_COUNT_1_BIT;
        image.tiling=VK_IMAGE_TILING_OPTIMAL;
        image.usage=VK_IMAGE_USAGE_SAMPLED_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
        OK(createHandle(source.image,vk.CreateImage,device,&image,nullptr));
        VkImportAndroidHardwareBufferInfoANDROID info{VK_STRUCTURE_TYPE_IMPORT_ANDROID_HARDWARE_BUFFER_INFO_ANDROID};
        info.buffer=ahb;
        VkMemoryDedicatedAllocateInfo dedicated{VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO};
        dedicated.image=source.image;
        dedicated.pNext=&info;
        VkMemoryAllocateInfo alloc{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        alloc.pNext=&dedicated;
        alloc.allocationSize=props.allocationSize;
        alloc.memoryTypeIndex=__builtin_ctz(props.memoryTypeBits);
        OK(createHandle(source.allocation,vk.AllocateMemory,device,&alloc,nullptr));
        OK(vk.BindImageMemory(device,source.image,source.allocation,0));
        source.id=id;
        return true;
    }
    void releaseRetired() {
        for (auto& old:retired) {
            for (auto s:old.waits) vk.DestroySemaphore(device,s,nullptr);
            vk.DestroySwapchainKHR(device,old.chain,nullptr);
        }
        retired.clear();
    }

    // Device idle covers copies but does not in general retire presentation.
    // On maintenance1 wait for actual presentation queue operations. Legacy
    // WSI must keep old waits until a new presented image has been reacquired.
    void releaseSwapchain(bool replacing=false) {
        if (imageAvailable) vk.DestroySemaphore(device,imageAvailable,nullptr);
        imageAvailable=VK_NULL_HANDLE;
        if (replacing && !presentFences && swap) {
            retired.push_back({swap,std::move(ready)});
            swap=VK_NULL_HANDLE;
            ready.clear();
        }
        for (auto& p:presents) p.retire(
            [&](VkFence f) { vk.WaitForFences(device,1,&f,VK_TRUE,UINT64_MAX); },
            [&](VkFence f) { vk.DestroyFence(device,f,nullptr); });
        presents.clear();
        for (auto sem:ready) if (sem) vk.DestroySemaphore(device,sem,nullptr);
        ready.clear();
        images.clear();
        if (swap) vk.DestroySwapchainKHR(device,swap,nullptr);
        swap=VK_NULL_HANDLE;
        // No further acquisitions are possible on final legacy teardown.
        if (!replacing) releaseRetired();
    }

    void releaseDevice() {
        if (device) {
            vk.DeviceWaitIdle(device);
            for(auto &source:sources) drop(source);
            releaseSwapchain();
            if (pool) vk.DestroyCommandPool(device,pool,nullptr);
            if (fence) vk.DestroyFence(device,fence,nullptr);
            if (mapped) vk.UnmapMemory(device,memory);
            if (buffer) vk.DestroyBuffer(device,buffer,nullptr);
            if (memory) vk.FreeMemory(device,memory,nullptr);
            vk.DestroyDevice(device,nullptr);
            device=VK_NULL_HANDLE;
            pool=VK_NULL_HANDLE;
            fence=VK_NULL_HANDLE;
            copyImage=nullptr;
            presentFences=false;
        }
    }
    ~Display() {
        releaseDevice();
        if (surface) vk.DestroySurfaceKHR(instance,surface,nullptr);
        if (instance) vk.DestroyInstance(instance,nullptr);
        if (window) ANativeWindow_release(window);
    }

    bool init(const char *dir, const char *lib, const char *nativeDir, int family) {
        if (!window || ANativeWindow_setBuffersGeometry(window,w,h,WINDOW_FORMAT_RGBA_8888)) return false;
        unsetenv("LUMINUX_LOADED_HAL");
        if (vk_loader_open(*dir ? dir : nullptr,lib,nativeDir)) return false;
        const char *ext[]={VK_KHR_SURFACE_EXTENSION_NAME,VK_KHR_ANDROID_SURFACE_EXTENSION_NAME,
                           VK_KHR_GET_SURFACE_CAPABILITIES_2_EXTENSION_NAME,
                           VK_EXT_SURFACE_MAINTENANCE_1_EXTENSION_NAME,"VK_KHR_surface_maintenance1"};
        VkInstanceCreateInfo ci{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        auto version=reinterpret_cast<PFN_vkEnumerateInstanceVersion>(
            vk_loader_gipa()(nullptr,"vkEnumerateInstanceVersion"));
        uint32_t api=VK_API_VERSION_1_0;
        if (version && version(&api)!=VK_SUCCESS) api=VK_API_VERSION_1_0;
        VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        app.apiVersion=std::min(api,uint32_t(VK_API_VERSION_1_1));
        ci.pApplicationInfo=&app;
        ci.enabledExtensionCount=2;
        bool extSurface=false,khrSurface=false;
        uint32_t count=0;
        if (app.apiVersion>=VK_API_VERSION_1_1 && g_vk.EnumerateInstanceExtensionProperties &&
            g_vk.EnumerateInstanceExtensionProperties(nullptr,&count,nullptr)==VK_SUCCESS && count && count<=4096) {
            std::vector<VkExtensionProperties> available(count);
            if (g_vk.EnumerateInstanceExtensionProperties(nullptr,&count,available.data())==VK_SUCCESS) {
                const auto has=[&](const char* name) {
                    return std::any_of(available.begin(),available.end(),[&](const auto& e) {
                        return strcmp(name,e.extensionName)==0;
                    });
                };
                if (has(ext[2])) {
                    extSurface=has(ext[3]);
                    khrSurface=has(ext[4]);
                    if (extSurface || khrSurface) {
                        ci.enabledExtensionCount=3;
                        if (extSurface) ++ci.enabledExtensionCount;
                        if (khrSurface) ext[ci.enabledExtensionCount++]=ext[4];
                    }
                }
            }
        }
        ci.ppEnabledExtensionNames=ext;
        if (createHandle(instance,g_vk.CreateInstance,&ci,nullptr)!=VK_SUCCESS) {
            if (ci.enabledExtensionCount==2) return false;
            ci.enabledExtensionCount=2;
            extSurface=khrSurface=false;
            OK(createHandle(instance,g_vk.CreateInstance,&ci,nullptr));
        }
        vk_loader_load_instance(instance);
        vk=g_vk;
        const char *loaded=getenv("LUMINUX_LOADED_HAL");
        if (*dir && (!loaded || strcmp(loaded,dir))) return false;
        VkAndroidSurfaceCreateInfoKHR si{VK_STRUCTURE_TYPE_ANDROID_SURFACE_CREATE_INFO_KHR};
        si.window=window;
        OK(createHandle(surface,vk.CreateAndroidSurfaceKHR,instance,&si,nullptr));
        uint32_t n=0;
        OK(vk.EnumeratePhysicalDevices(instance,&n,nullptr));
        if (!n || n>16) return false;
        std::vector<VkPhysicalDevice> phys(n);
        OK(vk.EnumeratePhysicalDevices(instance,&n,phys.data()));
        for (uint32_t i=0;i<n;++i) {
            gpu=phys[i];
            if (tryDevice(family,app.apiVersion,extSurface,khrSurface)) return true;
            // Failures after logical-device creation own partial resources.
            releaseDevice();
        }
        return false;
    }

    bool tryDevice(int family,uint32_t api,bool extSurface,bool khrSurface) {
        uint32_t n=0;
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
            if (families[index].queueCount && (families[index].queueFlags&VK_QUEUE_GRAPHICS_BIT) &&
                vk.GetPhysicalDeviceSurfaceSupportKHR(gpu,index,surface,&present)==VK_SUCCESS && present) break;
        }
        if (index==n) return false;
        float priority=1;
        VkDeviceQueueCreateInfo qi{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        qi.queueFamilyIndex=index;
        qi.queueCount=1;
        qi.pQueuePriorities=&priority;
        familyIndex=index;
        const char *extensions[]={VK_KHR_SWAPCHAIN_EXTENSION_NAME,
            VK_ANDROID_EXTERNAL_MEMORY_ANDROID_HARDWARE_BUFFER_EXTENSION_NAME,
            VK_EXT_QUEUE_FAMILY_FOREIGN_EXTENSION_NAME,nullptr};
        OK(vk.EnumerateDeviceExtensionProperties(gpu,nullptr,&n,nullptr));
        if (!n || n>4096) return false;
        std::vector<VkExtensionProperties> features(n);
        OK(vk.EnumerateDeviceExtensionProperties(gpu,nullptr,&n,features.data()));
        auto supported=[&](const char *name) {
            return std::any_of(features.begin(),features.end(),[name](auto &f) {
                return !strcmp(f.extensionName,name);
            });
        };
        if (!supported(extensions[0])) return false;
        bool allowImport=api>=VK_API_VERSION_1_1 && props.apiVersion>=VK_API_VERSION_1_1 &&
            supported(extensions[1]) && supported(extensions[2]);
        VkDeviceCreateInfo di{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        di.pQueueCreateInfos=&qi;
        di.queueCreateInfoCount=1;
        if (allowImport && vk.GetPhysicalDeviceImageFormatProperties2) {
            VkPhysicalDeviceExternalImageFormatInfo info{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_EXTERNAL_IMAGE_FORMAT_INFO};
            info.handleType=VK_EXTERNAL_MEMORY_HANDLE_TYPE_ANDROID_HARDWARE_BUFFER_BIT_ANDROID;
            VkPhysicalDeviceImageFormatInfo2 query{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_FORMAT_INFO_2};
            query.pNext=&info;
            query.format=VK_FORMAT_R8G8B8A8_UNORM;
            query.type=VK_IMAGE_TYPE_2D;
            query.tiling=VK_IMAGE_TILING_OPTIMAL;
            query.usage=VK_IMAGE_USAGE_SAMPLED_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
            VkExternalImageFormatProperties external{VK_STRUCTURE_TYPE_EXTERNAL_IMAGE_FORMAT_PROPERTIES};
            VkImageFormatProperties2 result{VK_STRUCTURE_TYPE_IMAGE_FORMAT_PROPERTIES_2};
            result.pNext=&external;
            allowImport=vk.GetPhysicalDeviceImageFormatProperties2(gpu,&query,&result)==VK_SUCCESS &&
                (external.externalMemoryProperties.externalMemoryFeatures&VK_EXTERNAL_MEMORY_FEATURE_IMPORTABLE_BIT);
        } else allowImport=false;
        // The KHR feature and fence structures alias their EXT predecessors.
        // Query support, including instance dependencies, before opting in.
        VkPhysicalDeviceSwapchainMaintenance1FeaturesEXT maintenance{
            VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SWAPCHAIN_MAINTENANCE_1_FEATURES_EXT};
        const char *opt=nullptr;
        if (khrSurface && supported("VK_KHR_swapchain_maintenance1")) opt="VK_KHR_swapchain_maintenance1";
        else if (extSurface && supported(VK_EXT_SWAPCHAIN_MAINTENANCE_1_EXTENSION_NAME))
            opt=VK_EXT_SWAPCHAIN_MAINTENANCE_1_EXTENSION_NAME;
        if (opt && props.apiVersion>=VK_API_VERSION_1_1) {
            auto query=reinterpret_cast<PFN_vkGetPhysicalDeviceFeatures2>(
                vk_loader_gipa()(instance,"vkGetPhysicalDeviceFeatures2"));
            VkPhysicalDeviceFeatures2 flags{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2};
            flags.pNext=&maintenance;
            if (query) query(gpu,&flags);
            presentFences=maintenance.swapchainMaintenance1;
        }
        di.enabledExtensionCount=allowImport?3:1;
        if (presentFences) {
            di.pNext=&maintenance;
            extensions[di.enabledExtensionCount++]=opt;
        }
        di.ppEnabledExtensionNames=extensions;
        VkResult created=createHandle(device,vk.CreateDevice,gpu,&di,nullptr);
        if (created!=VK_SUCCESS && presentFences) {
            presentFences=false;
            di.pNext=nullptr;
            --di.enabledExtensionCount;
            created=createHandle(device,vk.CreateDevice,gpu,&di,nullptr);
        }
        if (created!=VK_SUCCESS) {
            if (!allowImport) return false;
            di.enabledExtensionCount=1;
            allowImport=false;
            OK(createHandle(device,vk.CreateDevice,gpu,&di,nullptr));
        }
        vk_loader_load_device(device);
        vk=g_vk; // Snapshot this driver's function table before another screen starts.
        if (allowImport && vk.GetDeviceProcAddr)
            copyImage=reinterpret_cast<PFN_vkCmdCopyImage>(vk.GetDeviceProcAddr(device,"vkCmdCopyImage"));
        vk.GetDeviceQueue(device,index,0,&queue);
        VkCommandPoolCreateInfo pi{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        pi.flags=VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
        pi.queueFamilyIndex=index;
        OK(createHandle(pool,vk.CreateCommandPool,device,&pi,nullptr));
        VkCommandBufferAllocateInfo ca{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        ca.commandPool=pool;
        ca.commandBufferCount=1;
        OK(createHandle(cmd,vk.AllocateCommandBuffers,device,&ca));
        VkFenceCreateInfo fi{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        OK(createHandle(fence,vk.CreateFence,device,&fi,nullptr));
        VkSurfaceCapabilitiesKHR caps{};
        OK(vk.GetPhysicalDeviceSurfaceCapabilitiesKHR(gpu,surface,&caps));
        return createSwapchain(caps);
    }

    bool createSwapchain(const VkSurfaceCapabilitiesKHR& caps) {
        if (!(caps.supportedUsageFlags&VK_IMAGE_USAGE_TRANSFER_DST_BIT)) return false;
        if (w<caps.minImageExtent.width || w>caps.maxImageExtent.width ||
            h<caps.minImageExtent.height || h>caps.maxImageExtent.height) return false;
        uint32_t n=0;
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
        sc.oldSwapchain=swap;
        sc.minImageCount=caps.minImageCount+1;
        if (caps.maxImageCount) sc.minImageCount=std::min(sc.minImageCount,caps.maxImageCount);
        sc.imageFormat=format->format;
        sc.imageColorSpace=format->colorSpace;
        sc.imageExtent={w,h};
        sc.imageArrayLayers=1;
        sc.imageUsage=VK_IMAGE_USAGE_TRANSFER_DST_BIT;
        // We copy unrotated Android pixels. Ask WSI to apply any rotation.
        sc.preTransform=(caps.supportedTransforms&VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR)?
            VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR:caps.currentTransform;
        sc.compositeAlpha=(caps.supportedCompositeAlpha&VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR)?
            VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR:VK_COMPOSITE_ALPHA_INHERIT_BIT_KHR;
        sc.presentMode=VK_PRESENT_MODE_FIFO_KHR;
        sc.clipped=VK_TRUE;
        VkSwapchainKHR replacement{};
        OK(vk.CreateSwapchainKHR(device,&sc,nullptr,&replacement));
        releaseSwapchain(true);
        swap=replacement;
        transform=caps.currentTransform;
        OK(vk.GetSwapchainImagesKHR(device,swap,&n,nullptr));
        if (!n || n>32) return false;
        images.resize(n);
        OK(vk.GetSwapchainImagesKHR(device,swap,&n,images.data()));
        ready.resize(n);
        presents.resize(n);
        VkSemaphoreCreateInfo sem{VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO};
        // One submission per output is in flight. Its completion fence
        // retires the acquire wait. Present waits are per swapchain image.
        OK(createHandle(imageAvailable,vk.CreateSemaphore,device,&sem,nullptr));
        for (auto &s:ready) OK(createHandle(s,vk.CreateSemaphore,device,&sem,nullptr));
        if (presentFences) {
            VkFenceCreateInfo fi{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
            for (auto& p:presents) OK(createHandle(p.fence,vk.CreateFence,device,&fi,nullptr));
        }
        return true;
    }

    bool staging() {
        if (mapped) return true;
        VkBufferCreateInfo bi{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        bi.size=w*h*4;
        bi.usage=VK_BUFFER_USAGE_TRANSFER_SRC_BIT;
        OK(createHandle(buffer,vk.CreateBuffer,device,&bi,nullptr));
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
        OK(createHandle(memory,vk.AllocateMemory,device,&ai,nullptr));
        OK(vk.BindBufferMemory(device,buffer,memory,0));
        OK(createHandle(mapped,vk.MapMemory,device,memory,0,bi.size,0));
        return true;
    }

    bool draw(void *rgba, AHardwareBuffer* ahb=nullptr, uint64_t id=0, int slot=0) {
        if (slot<0 || slot>=3) return false;
        Source& source=sources[slot];
        imported=false;
        if (ahb) {
            AHardwareBuffer_Desc d{};
            AHardwareBuffer_describe(ahb,&d);
            if (d.width!=w || d.height!=h || d.layers!=1 || d.format!=AHARDWAREBUFFER_FORMAT_R8G8B8A8_UNORM ||
                    d.stride<w || !(d.usage&AHARDWAREBUFFER_USAGE_GPU_SAMPLED_IMAGE)) return false;
            imported=importSource(source,ahb,id);
            if (!imported) {
                drop(source);
                // Older HALs can still skip the Bitmap and Binder pixel copies.
                if (!(d.usage&AHARDWAREBUFFER_USAGE_CPU_READ_MASK) || !staging()) return false;
                void *p=nullptr;
                if (AHardwareBuffer_lock(ahb,AHARDWAREBUFFER_USAGE_CPU_READ_RARELY,-1,nullptr,&p)) return false;
                for (uint32_t y=0;y<h;y++)
                    memcpy(static_cast<uint8_t*>(mapped)+size_t(y)*w*4,
                           static_cast<uint8_t*>(p)+size_t(y)*d.stride*4,w*4);
                if (AHardwareBuffer_unlock(ahb,nullptr)) return false;
            }
        } else if (rgba && staging()) memcpy(mapped,rgba,w*h*4);
        else return false;
        return presentPrepared(source,true);
    }

    bool recover(Source& source,bool outOfDate) {
        VkSurfaceCapabilitiesKHR caps{};
        OK(vk.GetPhysicalDeviceSurfaceCapabilitiesKHR(gpu,surface,&caps));
        // SUBOPTIMAL can be persistent. Only rebuild for a new transform,
        // including a half-turn that leaves the desktop size unchanged.
        if (!outOfDate && caps.currentTransform==transform) return true;
        OK(vk.DeviceWaitIdle(device));
        // Keep the original ticket, imports, staging bytes and copy fence.
        // Retry the same image once, even if the desktop has gone idle.
        return createSwapchain(caps) && presentPrepared(source,false);
    }

    bool presentPrepared(Source& source,bool mayRebuild) {
        OK(vk.ResetCommandBuffer(cmd,0));
        uint32_t idx;
        constexpr uint64_t timeout=1500000000ULL;
        auto acquired=vk.AcquireNextImageKHR(device,swap,timeout,imageAvailable,VK_NULL_HANDLE,&idx);
        if (acquired==VK_ERROR_OUT_OF_DATE_KHR) return mayRebuild && recover(source,true);
        if (acquired!=VK_SUCCESS && acquired!=VK_SUBOPTIMAL_KHR) return false;
        auto& last=presents.at(idx);
        const bool reacquired=last.pending;
        if (!last.reuse(
            [&](VkFence f) { return vk.WaitForFences(device,1,&f,VK_TRUE,timeout)==VK_SUCCESS; },
            [&](VkFence f) { return vk.ResetFences(device,1,&f)==VK_SUCCESS; })) return false;
        VkCommandBufferBeginInfo begin{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        begin.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        OK(vk.BeginCommandBuffer(cmd,&begin));
        // Chain the layout transition to the acquire semaphore's queue
        // wait. The worker can record commands while the image is busy.
        const VkPipelineStageFlags acquireStage=VK_PIPELINE_STAGE_TRANSFER_BIT;
        VkImageMemoryBarrier barrier{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
        barrier.image=images.at(idx);
        barrier.srcQueueFamilyIndex=barrier.dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED;
        barrier.subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1};
        barrier.dstAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT;
        barrier.newLayout=VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
        vk.CmdPipelineBarrier(cmd,acquireStage,VK_PIPELINE_STAGE_TRANSFER_BIT,0,
                              0,nullptr,0,nullptr,1,&barrier);
        if (imported) {
            // CPU unlock has completed. Acquire from the foreign owner, then
            // return ownership before acknowledging the shared buffer lease.
            VkImageMemoryBarrier src{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
            src.image=source.image;
            src.subresourceRange=barrier.subresourceRange;
            src.srcQueueFamilyIndex=VK_QUEUE_FAMILY_FOREIGN_EXT;
            src.dstQueueFamilyIndex=familyIndex;
            src.oldLayout=VK_IMAGE_LAYOUT_GENERAL;
            src.newLayout=VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
            src.dstAccessMask=VK_ACCESS_TRANSFER_READ_BIT;
            vk.CmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,
                                  0,nullptr,0,nullptr,1,&src);
            VkImageCopy copy{};
            copy.srcSubresource=copy.dstSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1};
            copy.extent={w,h,1};
            copyImage(cmd,source.image,src.newLayout,images[idx],barrier.newLayout,1,&copy);
            std::swap(src.srcQueueFamilyIndex,src.dstQueueFamilyIndex);
            std::swap(src.oldLayout,src.newLayout);
            std::swap(src.srcAccessMask,src.dstAccessMask);
            vk.CmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,0,
                                  0,nullptr,0,nullptr,1,&src);
        } else {
            VkBufferImageCopy copy{};
            copy.imageSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1};
            copy.imageExtent={w,h,1};
            vk.CmdCopyBufferToImage(cmd,buffer,images[idx],barrier.newLayout,1,&copy);
        }
        barrier.srcAccessMask=barrier.dstAccessMask;
        barrier.dstAccessMask=0;
        barrier.oldLayout=barrier.newLayout;
        barrier.newLayout=VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;
        vk.CmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,0,
                              0,nullptr,0,nullptr,1,&barrier);
        OK(vk.EndCommandBuffer(cmd));
        VkSubmitInfo submit{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        submit.waitSemaphoreCount=1;
        submit.pWaitSemaphores=&imageAvailable;
        submit.pWaitDstStageMask=&acquireStage;
        submit.commandBufferCount=submit.signalSemaphoreCount=1;
        submit.pCommandBuffers=&cmd;
        submit.pSignalSemaphores=&ready[idx];
        OK(vk.QueueSubmit(queue,1,&submit,fence));
        VkPresentInfoKHR present{VK_STRUCTURE_TYPE_PRESENT_INFO_KHR};
        present.waitSemaphoreCount=present.swapchainCount=1;
        present.pWaitSemaphores=&ready[idx];
        present.pSwapchains=&swap;
        present.pImageIndices=&idx;
        VkSwapchainPresentFenceInfoEXT completion{VK_STRUCTURE_TYPE_SWAPCHAIN_PRESENT_FENCE_INFO_EXT};
        if (last.fence) {
            completion.swapchainCount=1;
            completion.pFences=&last.fence;
            present.pNext=&completion;
        }
        auto rc=vk.QueuePresentKHR(queue,&present);
        // A presentation-engine rejection still enqueues the semaphore wait.
        last.pending=rc==VK_SUCCESS || rc==VK_SUBOPTIMAL_KHR ||
            rc==VK_ERROR_OUT_OF_DATE_KHR || rc==VK_ERROR_SURFACE_LOST_KHR;
        // Keep the input lease until the copy and FOREIGN release complete,
        // including when presentation is rejected. Errors close this output.
        OK(vk.WaitForFences(device,1,&fence,VK_TRUE,timeout));
        // The copy fence also proves the acquire semaphore was waited on.
        if (reacquired && !retired.empty()) releaseRetired();
        OK(vk.ResetFences(device,1,&fence));
        if (rc==VK_ERROR_OUT_OF_DATE_KHR) return mayRebuild && recover(source,true);
        if (rc!=VK_SUCCESS && rc!=VK_SUBOPTIMAL_KHR) return false;
        if (mayRebuild && (acquired==VK_SUBOPTIMAL_KHR || rc==VK_SUBOPTIMAL_KHR))
            return recover(source,false);
        return true;
    }
};
}

#define JNI_FN(n) extern "C" JNIEXPORT n JNICALL
JNI_FN(jlong) Java_app_luminux_android_DisplayService_create(JNIEnv *e,jobject,jobject surface,
    jint w,jint h,jstring path,jstring lib,jstring hooks,jint family) {
    if ((h!=720 && h!=900 && h!=1080) || w!=h*16/9) return 0;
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

JNI_FN(jint) Java_app_luminux_android_DisplayService_presentBuffer(JNIEnv *e,jobject,jlong ptr,
        jobject data,jlong id,jint slot) {
    auto d=reinterpret_cast<Display *>(ptr);
    auto ahb=AHardwareBuffer_fromHardwareBuffer(e,data);
    if (!d || !ahb || !d->draw(nullptr,ahb,uint64_t(id),slot)) return 0;
    return d->imported ? 2 : 1;
}
