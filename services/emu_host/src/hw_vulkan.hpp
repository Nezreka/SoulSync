#pragma once
#ifdef SOULSYNC_VK
#include "libretro_vulkan.h"
#include <algorithm>
#include <mutex>
#include <vector>

// one synchronous slot: the encoder always sees a completed frame
class HwVulkan {
    VkInstance instance{};
    retro_vulkan_context ctx{};
    retro_hw_render_interface_vulkan api{};
    const retro_hw_render_context_negotiation_interface_vulkan *neg{};
    bool negotiated = false;
    VkCommandPool pool{};
    VkCommandBuffer cmd{};
    VkBuffer buffer{};
    VkDeviceMemory memory{};
    VkDeviceSize capacity{};
    uint8_t *mapped{};
    std::mutex mutex;
    retro_vulkan_image image{};
    uint32_t source = VK_QUEUE_FAMILY_IGNORED;
    std::vector<VkSemaphore> waits;
    std::vector<VkCommandBuffer> commands;
    VkSemaphore signal{};

    static HwVulkan &get(void *p) { return *static_cast<HwVulkan *>(p); }
    static VkInstance make_instance(void *, const VkInstanceCreateInfo *info) {
        VkInstance result{};
        return vkCreateInstance(info, nullptr, &result) == VK_SUCCESS ? result : VK_NULL_HANDLE;
    }
    static VkDevice make_device(VkPhysicalDevice gpu, void *, const VkDeviceCreateInfo *info) {
        VkDevice result{};
        return vkCreateDevice(gpu, info, nullptr, &result) == VK_SUCCESS ? result : VK_NULL_HANDLE;
    }
    bool init_device(VkPhysicalDevice gpu) {
        if (neg && neg->interface_version >= 2 && neg->create_device2) {
            negotiated = neg->create_device2(&ctx, instance, gpu, VK_NULL_HANDLE,
                vkGetInstanceProcAddr, make_device, nullptr);
            if (!negotiated)
                negotiated = neg->create_device2(&ctx, instance, VK_NULL_HANDLE, VK_NULL_HANDLE,
                    vkGetInstanceProcAddr, make_device, nullptr);
        } else if (neg && neg->create_device) {
            VkPhysicalDeviceFeatures features{};
            negotiated = neg->create_device(&ctx, instance, gpu, VK_NULL_HANDLE,
                vkGetInstanceProcAddr, nullptr, 0, nullptr, 0, &features);
        }
        if (negotiated) return ctx.device && ctx.queue && ctx.gpu;
        uint32_t count = 0;
        vkGetPhysicalDeviceQueueFamilyProperties(gpu, &count, nullptr);
        std::vector<VkQueueFamilyProperties> props(count);
        vkGetPhysicalDeviceQueueFamilyProperties(gpu, &count, props.data());
        for (uint32_t i = 0; i < count; ++i) {
            constexpr auto needed = VK_QUEUE_GRAPHICS_BIT | VK_QUEUE_COMPUTE_BIT;
            if ((props[i].queueFlags & needed) != needed) continue;
            float priority = 1.f;
            VkDeviceQueueCreateInfo q{};
            q.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
            q.queueFamilyIndex = i;
            q.queueCount = 1;
            q.pQueuePriorities = &priority;
            VkPhysicalDeviceFeatures features{};
            vkGetPhysicalDeviceFeatures(gpu, &features);
            VkDeviceCreateInfo info{};
            info.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
            info.pEnabledFeatures = &features;
            info.queueCreateInfoCount = 1;
            info.pQueueCreateInfos = &q;
            ctx.device = make_device(gpu, nullptr, &info);
            if (!ctx.device) return false;
            ctx.gpu = gpu;
            ctx.queue_family_index = i;
            vkGetDeviceQueue(ctx.device, i, 0, &ctx.queue);
            return true;
        }
        return false;
    }
    void free_buffer() {
        if (mapped) vkUnmapMemory(ctx.device, memory);
        if (buffer) vkDestroyBuffer(ctx.device, buffer, nullptr);
        if (memory) vkFreeMemory(ctx.device, memory, nullptr);
        mapped = nullptr;
        memory = VK_NULL_HANDLE;
        buffer = VK_NULL_HANDLE;
        capacity = 0;
    }
    bool reserve(VkDeviceSize bytes) {
        if (bytes <= capacity) return true;
        free_buffer();
        VkBufferCreateInfo info{};
        info.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
        info.size = bytes;
        info.usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT;
        if (vkCreateBuffer(ctx.device, &info, nullptr, &buffer) != VK_SUCCESS) return false;
        VkMemoryRequirements req{};
        vkGetBufferMemoryRequirements(ctx.device, buffer, &req);
        VkPhysicalDeviceMemoryProperties props{};
        vkGetPhysicalDeviceMemoryProperties(ctx.gpu, &props);
        constexpr auto flags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
        for (uint32_t i = 0; i < props.memoryTypeCount; ++i) {
            if (!(req.memoryTypeBits & (1u << i)) ||
                (props.memoryTypes[i].propertyFlags & flags) != flags) continue;
            VkMemoryAllocateInfo alloc{};
            alloc.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
            alloc.allocationSize = req.size;
            alloc.memoryTypeIndex = i;
            void *ptr{};
            if (vkAllocateMemory(ctx.device, &alloc, nullptr, &memory) != VK_SUCCESS ||
                vkBindBufferMemory(ctx.device, buffer, memory, 0) != VK_SUCCESS ||
                vkMapMemory(ctx.device, memory, 0, bytes, 0, &ptr) != VK_SUCCESS) return false;
            mapped = static_cast<uint8_t *>(ptr);
            capacity = bytes;
            return true;
        }
        return false;
    }
public:
    bool negotiate(void *data) {
        auto *n = static_cast<retro_hw_render_context_negotiation_interface_vulkan *>(data);
        if (!n || n->interface_type != RETRO_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_VULKAN ||
            n->interface_version < 1 || n->interface_version > 2) return false;
        neg = n;
        return true;
    }
    bool get_interface(void *data) {
        if (!data || !api.device) return false;
        *static_cast<const retro_hw_render_interface **>(data) =
            reinterpret_cast<const retro_hw_render_interface *>(&api);
        return true;
    }
    bool create() {
        VkApplicationInfo app{};
        app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
        app.apiVersion = VK_API_VERSION_1_1;
        const auto *provided = neg && neg->get_application_info ? neg->get_application_info() : nullptr;
        VkInstanceCreateInfo info{};
        info.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
        info.pApplicationInfo = provided ? provided : &app;
        if (neg && neg->interface_version >= 2 && neg->create_instance)
            instance = neg->create_instance(vkGetInstanceProcAddr, info.pApplicationInfo, make_instance, nullptr);
        else instance = make_instance(nullptr, &info);
        if (!instance) return false;
        uint32_t count = 0;
        if (vkEnumeratePhysicalDevices(instance, &count, nullptr) != VK_SUCCESS || !count) return false;
        std::vector<VkPhysicalDevice> devices(count);
        if (vkEnumeratePhysicalDevices(instance, &count, devices.data()) != VK_SUCCESS) return false;
        auto gpu = devices.front();
        for (auto d : devices) {
            VkPhysicalDeviceProperties p{};
            vkGetPhysicalDeviceProperties(d, &p);
            if (p.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) { gpu = d; break; }
        }
        VkPhysicalDeviceProperties properties{};
        vkGetPhysicalDeviceProperties(gpu, &properties);
        if (properties.apiVersion < VK_API_VERSION_1_1 || !init_device(gpu)) return false;
        VkCommandPoolCreateInfo pi{};
        pi.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
        pi.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
        pi.queueFamilyIndex = ctx.queue_family_index;
        if (vkCreateCommandPool(ctx.device, &pi, nullptr, &pool) != VK_SUCCESS) return false;
        VkCommandBufferAllocateInfo ai{};
        ai.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
        ai.commandPool = pool;
        ai.commandBufferCount = 1;
        if (vkAllocateCommandBuffers(ctx.device, &ai, &cmd) != VK_SUCCESS) return false;
        api.interface_type = RETRO_HW_RENDER_INTERFACE_VULKAN;
        api.interface_version = RETRO_HW_RENDER_INTERFACE_VULKAN_VERSION;
        api.handle = this;
        api.instance = instance;
        api.gpu = ctx.gpu;
        api.device = ctx.device;
        api.queue = ctx.queue;
        api.queue_index = ctx.queue_family_index;
        api.get_instance_proc_addr = vkGetInstanceProcAddr;
        api.get_device_proc_addr = vkGetDeviceProcAddr;
        api.get_sync_index = [](void *) { return 0u; };
        api.get_sync_index_mask = [](void *) { return 1u; };
        api.wait_sync_index = [](void *) {}; // readback finishes before refresh returns
        api.lock_queue = [](void *p) { get(p).mutex.lock(); };
        api.unlock_queue = [](void *p) { get(p).mutex.unlock(); };
        api.set_signal_semaphore = [](void *p, VkSemaphore s) { get(p).signal = s; };
        api.set_image = [](void *p, const retro_vulkan_image *img, uint32_t n,
                           const VkSemaphore *sems, uint32_t family) {
            auto &h = get(p);
            h.image = img ? *img : retro_vulkan_image{};
            h.source = family;
            h.waits.clear();
            if (n) h.waits.assign(sems, sems + n);
        };
        api.set_command_buffers = [](void *p, uint32_t n, const VkCommandBuffer *buffers) {
            if (n) get(p).commands.insert(get(p).commands.end(), buffers, buffers + n);
        };
        return true;
    }
    void destroy() {
        if (ctx.device) vkDeviceWaitIdle(ctx.device);
        if (negotiated && neg->destroy_device) neg->destroy_device();
        free_buffer();
        if (pool) vkDestroyCommandPool(ctx.device, pool, nullptr);
        if (ctx.device) vkDestroyDevice(ctx.device, nullptr);
        if (instance) vkDestroyInstance(instance, nullptr);
        pool = VK_NULL_HANDLE;
        instance = VK_NULL_HANDLE;
        negotiated = false;
        ctx = {};
        api = {};
        neg = nullptr;
    }
    void duplicate() {
        if (!signal) return;
        std::lock_guard<std::mutex> lock(mutex);
        VkSubmitInfo info{};
        info.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
        info.signalSemaphoreCount = 1;
        info.pSignalSemaphores = &signal;
        if (vkQueueSubmit(ctx.queue, 1, &info, VK_NULL_HANDLE) == VK_SUCCESS)
            vkQueueWaitIdle(ctx.queue);
        signal = VK_NULL_HANDLE;
    }
    bool read_frame(unsigned w, unsigned h, const uint8_t **pixels, ptrdiff_t *stride) {
        auto &view = image.create_info;
        bool rgba = view.format == VK_FORMAT_R8G8B8A8_UNORM || view.format == VK_FORMAT_R8G8B8A8_SRGB;
        bool bgra = view.format == VK_FORMAT_B8G8R8A8_UNORM || view.format == VK_FORMAT_B8G8R8A8_SRGB;
        if (!view.image || (!rgba && !bgra) || !w || !h || w > 16384 || h > 16384 ||
            !reserve(VkDeviceSize(w) * h * 4)) return false;
        VkCommandBufferBeginInfo begin{};
        begin.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        if (vkBeginCommandBuffer(cmd, &begin) != VK_SUCCESS) return false;
        VkImageMemoryBarrier b{};
        b.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
        b.image = view.image;
        b.subresourceRange = view.subresourceRange;
        b.subresourceRange.levelCount = b.subresourceRange.layerCount = 1;
        b.srcQueueFamilyIndex = b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        if (commands.empty() && !waits.empty() && source != VK_QUEUE_FAMILY_IGNORED && source != api.queue_index) {
            b.srcQueueFamilyIndex = source;
            b.dstQueueFamilyIndex = api.queue_index;
        }
        b.oldLayout = image.image_layout;
        // general permits simultaneous reads and must keep its layout
        b.newLayout = b.oldLayout == VK_IMAGE_LAYOUT_GENERAL
            ? b.oldLayout : VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
        b.srcAccessMask = VK_ACCESS_MEMORY_WRITE_BIT;
        b.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
        vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                             0, 0, nullptr, 0, nullptr, 1, &b);
        VkBufferImageCopy region{};
        region.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, b.subresourceRange.baseMipLevel,
                                   b.subresourceRange.baseArrayLayer, 1};
        region.imageExtent = {w, h, 1};
        vkCmdCopyImageToBuffer(cmd, view.image, b.newLayout, buffer, 1, &region);
        std::swap(b.oldLayout, b.newLayout);
        std::swap(b.srcQueueFamilyIndex, b.dstQueueFamilyIndex);
        b.srcAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
        b.dstAccessMask = VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT;
        VkMemoryBarrier host{};
        host.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER;
        host.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
        host.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
        vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT,
                             VK_PIPELINE_STAGE_ALL_COMMANDS_BIT | VK_PIPELINE_STAGE_HOST_BIT,
                             0, 1, &host, 0, nullptr, 1, &b);
        if (vkEndCommandBuffer(cmd) != VK_SUCCESS) return false;
        if (!commands.empty()) waits.clear();
        commands.push_back(cmd);
        std::vector<VkPipelineStageFlags> stages(waits.size(), VK_PIPELINE_STAGE_ALL_COMMANDS_BIT);
        VkSubmitInfo submit{};
        submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
        submit.waitSemaphoreCount = waits.size();
        submit.pWaitSemaphores = waits.data();
        submit.pWaitDstStageMask = stages.data();
        submit.commandBufferCount = commands.size();
        submit.pCommandBuffers = commands.data();
        submit.signalSemaphoreCount = signal ? 1 : 0;
        submit.pSignalSemaphores = &signal;
        {
            std::lock_guard<std::mutex> lock(mutex);
            auto result = vkQueueSubmit(ctx.queue, 1, &submit, VK_NULL_HANDLE);
            waits.clear();
            commands.clear();
            signal = VK_NULL_HANDLE;
            if (result != VK_SUCCESS || vkQueueWaitIdle(ctx.queue) != VK_SUCCESS) return false;
        }
        if (rgba) for (size_t i = 0; i < size_t(w) * h * 4; i += 4) std::swap(mapped[i], mapped[i+2]);
        *pixels = mapped;
        *stride = w * 4;
        return true;
    }
};
#endif
