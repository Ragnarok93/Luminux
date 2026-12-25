// SPDX-License-Identifier: GPL-3.0
// Deterministic presentation fault injection. No JNI runtime or Vulkan device required.
#include <jni.h>
#define VK_USE_PLATFORM_ANDROID_KHR
#include <vulkan/vulkan.h>
#include <cassert>
#include <cstdio>
#include <set>
#include <cstdint>

struct ANativeWindow {} windowStub;
struct AHardwareBuffer {} hardwareStub;
constexpr int WINDOW_FORMAT_RGBA_8888=1;
constexpr unsigned AHARDWAREBUFFER_FORMAT_R8G8B8A8_UNORM=1;
constexpr uint64_t AHARDWAREBUFFER_USAGE_GPU_SAMPLED_IMAGE=256;
constexpr uint64_t AHARDWAREBUFFER_USAGE_CPU_READ_MASK=15;
constexpr uint64_t AHARDWAREBUFFER_USAGE_CPU_READ_RARELY=2;
struct AHardwareBuffer_Desc {
    uint32_t width=16,height=9,layers=1,format=1,stride=16;
    uint64_t usage=AHARDWAREBUFFER_USAGE_GPU_SAMPLED_IMAGE;
};
int ANativeWindow_setBuffersGeometry(ANativeWindow*,int,int,int) { return 0; }
ANativeWindow *ANativeWindow_fromSurface(JNIEnv*,jobject) { return nullptr; }
void ANativeWindow_release(ANativeWindow*) {}
AHardwareBuffer *AHardwareBuffer_fromHardwareBuffer(JNIEnv*,jobject) { return nullptr; }
void AHardwareBuffer_describe(AHardwareBuffer*,AHardwareBuffer_Desc *d) { *d={}; }
int AHardwareBuffer_lock(AHardwareBuffer*,uint64_t,int,void*,void**) { return -1; }
int AHardwareBuffer_unlock(AHardwareBuffer*,int*) { return -1; }

#include "display.cpp"

namespace {
constexpr VkResult stale=VK_ERROR_OUT_OF_DATE_KHR, sub=VK_SUBOPTIMAL_KHR;
struct Script {
    int failAt=0, creates=0, caps=0, chains=0, acquires=0, submits=0, presents=0, waits=0, resets=0;
    int copies=0, foreignAcquires=0, foreignReleases=0, idle=0;
    VkResult acquire[2]={},present[2]={};
    bool rotate=false, pending=false, signaled=false;
    VkSwapchainKHR active{};
    VkFence fence{};
    VkImage source{};
    VkSemaphore acquired{},ready{};
    std::set<uintptr_t> live;
} s;

template<class H> H fake(uintptr_t id) { return reinterpret_cast<H>(id); }
template<class H> VkResult make(H* output) {
    if (++s.creates==s.failAt) {
        *output=fake<H>(0xdead); // Emulate an undefined output on failure.
        return VK_ERROR_OUT_OF_DEVICE_MEMORY;
    }
    const uintptr_t id=100+s.creates;
    assert(s.live.insert(id).second);
    *output=fake<H>(id);
    return VK_SUCCESS;
}
template<class H> void destroy(H handle) {
    assert(!s.pending && s.live.erase(reinterpret_cast<uintptr_t>(handle))==1);
}

void mockDriver() {
    auto &v=g_vk;
    v.CreateInstance=[](auto,auto,auto h){ return make(h); };
    v.DestroyInstance=[](auto h,auto){ destroy(h); };
    v.CreateAndroidSurfaceKHR=[](auto,auto,auto,auto h){ return make(h); };
    v.DestroySurfaceKHR=[](auto,auto h,auto){ destroy(h); };
    v.EnumeratePhysicalDevices=[](auto,auto n,auto p) {
        *n=1;
        if (p) *p=fake<VkPhysicalDevice>(1);
        return VK_SUCCESS;
    };
    v.GetPhysicalDeviceProperties=[](auto,auto p){ *p={}; };
    v.GetPhysicalDeviceQueueFamilyProperties=[](auto,auto n,auto p){
        *n=1;
        if (p) p->queueFlags=VK_QUEUE_GRAPHICS_BIT;
    };
    v.GetPhysicalDeviceSurfaceSupportKHR=[](auto,auto,auto,auto p){ *p=VK_TRUE; return VK_SUCCESS; };
    v.EnumerateDeviceExtensionProperties=[](auto,auto,auto n,auto p){
        *n=1;
        if (p) strcpy(p->extensionName,VK_KHR_SWAPCHAIN_EXTENSION_NAME);
        return VK_SUCCESS;
    };
    v.CreateDevice=[](auto,auto,auto,auto h){ return make(h); };
    v.DestroyDevice=[](auto h,auto){ destroy(h); };
    v.GetDeviceQueue=[](auto,auto,auto,auto q){ *q=fake<VkQueue>(2); };
    v.DeviceWaitIdle=[](auto){ assert(!s.pending && !s.signaled); ++s.idle; return VK_SUCCESS; };
    v.CreateCommandPool=[](auto,auto,auto,auto h){ return make(h); };
    v.DestroyCommandPool=[](auto,auto h,auto){ destroy(h); };
    v.AllocateCommandBuffers=[](auto,auto,auto h){
        auto rc=make(h);
        if (rc==VK_SUCCESS) destroy(*h); // Pool owns its command buffers.
        return rc;
    };
    v.CreateFence=[](auto,auto,auto,auto h){
        auto rc=make(h);
        if (rc==VK_SUCCESS) s.fence=*h;
        return rc;
    };
    v.DestroyFence=[](auto,auto h,auto){ destroy(h); };
    v.GetPhysicalDeviceSurfaceCapabilitiesKHR=[](auto,auto,auto c){
        assert(!s.pending && !s.signaled);
        ++s.caps;
        c->currentTransform=s.rotate && s.caps>1 ? VK_SURFACE_TRANSFORM_ROTATE_180_BIT_KHR :
            VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR;
        c->supportedUsageFlags=VK_IMAGE_USAGE_TRANSFER_DST_BIT;
        c->supportedCompositeAlpha=VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR;
        c->minImageCount=1;
        c->maxImageExtent={4096,4096};
        return VK_SUCCESS;
    };
    v.GetPhysicalDeviceSurfaceFormatsKHR=[](auto,auto,auto n,auto p){
        *n=1;
        if (p) *p={VK_FORMAT_R8G8B8A8_UNORM,VK_COLOR_SPACE_SRGB_NONLINEAR_KHR};
        return VK_SUCCESS;
    };
    v.CreateSwapchainKHR=[](auto,auto info,auto,auto h){
        assert(info->oldSwapchain==s.active && s.chains==s.idle && s.chains<2);
        if (s.rotate && s.chains) assert(info->preTransform==VK_SURFACE_TRANSFORM_ROTATE_180_BIT_KHR);
        auto rc=make(h);
        if (rc==VK_SUCCESS) { s.active=*h; ++s.chains; }
        return rc;
    };
    v.DestroySwapchainKHR=[](auto,auto h,auto){ destroy(h); };
    v.GetSwapchainImagesKHR=[](auto,auto,auto n,auto p){
        *n=2;
        if (p) { p[0]=fake<VkImage>(3); p[1]=fake<VkImage>(4); }
        return VK_SUCCESS;
    };
    v.CreateSemaphore=[](auto,auto,auto,auto h){ return make(h); };
    v.DestroySemaphore=[](auto,auto h,auto){ destroy(h); };
    v.GetAndroidHardwareBufferPropertiesANDROID=[](auto,auto,auto p){
        static_cast<VkAndroidHardwareBufferFormatPropertiesANDROID*>(p->pNext)->format=VK_FORMAT_R8G8B8A8_UNORM;
        p->allocationSize=16*9*4;
        p->memoryTypeBits=1;
        return VK_SUCCESS;
    };
    v.CreateImage=[](auto,auto,auto,auto h){
        assert(!s.source);
        auto rc=make(h);
        if (rc==VK_SUCCESS) s.source=*h;
        return rc;
    };
    v.DestroyImage=[](auto,auto h,auto){ destroy(h); };
    v.AllocateMemory=[](auto,auto,auto,auto h){ return make(h); };
    v.FreeMemory=[](auto,auto h,auto){ destroy(h); };
    v.BindImageMemory=[](auto,auto,auto,auto){ return VK_SUCCESS; };
    v.ResetCommandBuffer=[](auto,auto){ assert(!s.pending && !s.signaled); return VK_SUCCESS; };
    v.AcquireNextImageKHR=[](auto,auto swap,auto,auto sem,auto,auto idx){
        assert(swap==s.active && s.acquires<2 && !s.pending && !s.signaled);
        *idx=1;
        s.acquired=sem;
        return s.acquire[s.acquires++];
    };
    v.BeginCommandBuffer=[](auto,auto){ return VK_SUCCESS; };
    v.CmdPipelineBarrier=[](auto,auto,auto,auto,auto,auto,auto,auto,auto,auto barrier){
        if (barrier->image!=s.source) return;
        if (barrier->srcQueueFamilyIndex==VK_QUEUE_FAMILY_FOREIGN_EXT) ++s.foreignAcquires;
        if (barrier->dstQueueFamilyIndex==VK_QUEUE_FAMILY_FOREIGN_EXT) ++s.foreignReleases;
    };
    v.EndCommandBuffer=[](auto){ return VK_SUCCESS; };
    v.QueueSubmit=[](auto,auto,auto info,auto fence){
        assert(!s.pending && !s.signaled && fence==s.fence && *info->pWaitSemaphores==s.acquired);
        s.pending=true;
        s.ready=*info->pSignalSemaphores;
        ++s.submits;
        assert(s.foreignAcquires==s.submits && s.foreignReleases==s.submits && s.copies==s.submits);
        return VK_SUCCESS;
    };
    v.QueuePresentKHR=[](auto,auto info){
        assert(s.pending && s.presents<2 && *info->pSwapchains==s.active && *info->pWaitSemaphores==s.ready);
        return s.present[s.presents++];
    };
    v.WaitForFences=[](auto,auto,auto f,auto,auto){
        assert(s.pending && *f==s.fence && s.presents==s.submits);
        s.pending=false;
        s.signaled=true;
        ++s.waits;
        return VK_SUCCESS;
    };
    v.ResetFences=[](auto,auto,auto f){
        assert(s.signaled && *f==s.fence);
        s.signaled=false;
        ++s.resets;
        return VK_SUCCESS;
    };
}

bool start(Display &d) {
    d.window=&windowStub;
    d.w=16; d.h=9;
    return d.init("","","",0);
}

void frame(VkResult acq,VkResult present,bool rotate,int chains,int attempts,int submitted,
           bool ok=true,VkResult retryAcquire=VK_SUCCESS,VkResult retryPresent=VK_SUCCESS,int failAt=0) {
    s=Script{};
    s.acquire[0]=acq; s.acquire[1]=retryAcquire;
    s.present[0]=present; s.present[1]=retryPresent;
    s.rotate=rotate;
    s.failAt=failAt;
    {
        Display d;
        assert(start(d));
        // Inject the supported import entry point after the minimal device negotiation.
        d.copyImage=[](auto,auto image,auto,auto,auto,auto,auto){
            assert(image==s.source && s.foreignAcquires>s.foreignReleases);
            ++s.copies;
        };
        assert(d.draw(nullptr,&hardwareStub,7)==ok);
        assert(s.acquires==attempts && s.chains==chains);
        assert(s.waits==submitted && s.resets==submitted && s.submits==submitted);
        assert(!s.pending && !s.signaled);
        assert(s.caps==(acq==VK_SUCCESS && present==VK_SUCCESS ? 1 : 2));
        if (ok) assert(d.imported && d.sources[0].id==7 && d.sources[0].image==s.source);
    }
    assert(s.live.empty());
}
}

int main() {
    mockDriver();
    for (int i=1;i<=10;i++) {
        s=Script{};
        s.failAt=i;
        { Display d; assert(!start(d)); }
        assert(s.live.empty() && s.creates==i);
    }
    puts("Startup fault cleanup passed");
    frame(VK_SUCCESS,VK_SUCCESS,false,1,1,1);
    frame(stale,VK_SUCCESS,false,2,2,1);
    frame(VK_SUCCESS,stale,false,2,2,2);
    frame(stale,VK_SUCCESS,false,2,2,0,false,stale);
    frame(VK_SUCCESS,stale,false,2,2,2,false,VK_SUCCESS,stale);
    frame(sub,VK_SUCCESS,false,1,1,1);
    frame(VK_SUCCESS,sub,false,1,1,1);
    frame(sub,VK_SUCCESS,true,2,2,2,true,sub);
    frame(VK_SUCCESS,sub,true,2,2,2,true,VK_SUCCESS,sub);
    // Startup creates ten handles and importing the AHB creates two more.
    frame(VK_SUCCESS,stale,false,1,1,1,false,VK_SUCCESS,VK_SUCCESS,13);
    frame(VK_SUCCESS,stale,false,2,1,1,false,VK_SUCCESS,VK_SUCCESS,16);
    puts("Swapchain replay, bounded retries, transform, fence and import ownership checks passed");
}
