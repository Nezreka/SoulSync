// run with a hardware driver or mesa lavapipe
#include "../src/hw_vulkan.hpp"
#include <cassert>
#include <chrono>
#include <cstdio>
#include <cstdlib>

static void check_format(VkFormat format, bool benchmark) {
    using vk_readback::preference;
    constexpr auto visible = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT;
    constexpr auto cached = visible | VK_MEMORY_PROPERTY_HOST_CACHED_BIT;
    constexpr auto coherent = visible | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
    assert(preference(VK_MEMORY_PROPERTY_HOST_CACHED_BIT) < 0);
    assert(preference(cached | coherent) > preference(cached));
    assert(preference(cached) > preference(coherent));
    assert(preference(coherent) > preference(visible));
    const unsigned w = benchmark ? 1280 : 2, h = benchmark ? 720 : 2;
    HwVulkan host;
    retro_hw_render_context_negotiation_interface_vulkan n{};
    n.interface_type = RETRO_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_VULKAN;
    n.interface_version = 3;
    assert(!host.negotiate(&n));
    n.interface_version = 2;
    n.create_instance = [](PFN_vkGetInstanceProcAddr, const VkApplicationInfo *app,
                           retro_vulkan_create_instance_wrapper_t create, void *p) {
        VkInstanceCreateInfo info{};
        info.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
        info.pApplicationInfo = app;
        return create(p, &info);
    };
    assert(host.negotiate(&n));
    const retro_hw_render_interface *base{};
    assert(!host.get_interface(&base));
    assert(host.create() && host.get_interface(&base));
    auto &v = *reinterpret_cast<const retro_hw_render_interface_vulkan *>(base);
    assert(v.interface_version == 5 && v.get_sync_index_mask(v.handle) == 1);
    VkImageCreateInfo ci{};
    ci.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO;
    ci.imageType = VK_IMAGE_TYPE_2D;
    ci.format = format;
    ci.extent = {w, h, 1};
    ci.mipLevels = ci.arrayLayers = 1;
    ci.samples = VK_SAMPLE_COUNT_1_BIT;
    ci.usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT;
    retro_vulkan_image image{};
    auto &view = image.create_info;
    view.format = ci.format;
    view.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
    image.image_layout = VK_IMAGE_LAYOUT_GENERAL;
    assert(vkCreateImage(v.device, &ci, nullptr, &view.image) == VK_SUCCESS);
    VkMemoryRequirements req{};
    vkGetImageMemoryRequirements(v.device, view.image, &req);
    VkMemoryAllocateInfo mi{};
    mi.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
    mi.allocationSize = req.size;
    while (!(req.memoryTypeBits & (1u << mi.memoryTypeIndex))) ++mi.memoryTypeIndex;
    VkDeviceMemory mem{};
    assert(vkAllocateMemory(v.device, &mi, nullptr, &mem) == VK_SUCCESS);
    assert(vkBindImageMemory(v.device, view.image, mem, 0) == VK_SUCCESS);
    VkCommandPoolCreateInfo pi{};
    pi.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
    pi.queueFamilyIndex = v.queue_index;
    VkCommandPool pool{};
    assert(vkCreateCommandPool(v.device, &pi, nullptr, &pool) == VK_SUCCESS);
    VkCommandBufferAllocateInfo ai{};
    ai.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
    ai.commandPool = pool;
    ai.commandBufferCount = 1;
    VkCommandBuffer cmd{};
    assert(vkAllocateCommandBuffers(v.device, &ai, &cmd) == VK_SUCCESS);
    VkCommandBufferBeginInfo begin{};
    begin.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
    assert(vkBeginCommandBuffer(cmd, &begin) == VK_SUCCESS);
    VkImageMemoryBarrier b{};
    b.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
    b.image = view.image;
    b.newLayout = image.image_layout;
    b.subresourceRange = view.subresourceRange;
    b.srcQueueFamilyIndex = b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
    vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                         0, 0, nullptr, 0, nullptr, 1, &b);
    VkClearColorValue red{{1.f, 0.5f, 0.f, 1.f}};
    vkCmdClearColorImage(cmd, view.image, b.newLayout, &red, 1, &b.subresourceRange);
    assert(vkEndCommandBuffer(cmd) == VK_SUCCESS);
    v.set_image(v.handle, &image, 0, nullptr, VK_QUEUE_FAMILY_IGNORED);
    v.set_command_buffers(v.handle, 1, &cmd);
    const uint8_t *pixels{};
    ptrdiff_t stride{};
    assert(!host.read_frame(0, h, &pixels, &stride));
    for (auto target : {std::make_pair(w, h), std::make_pair(w + w / 2, h + h / 2),
                        std::make_pair(w / 2, h / 2), std::make_pair(w, h)}) {
        std::vector<double> samples;
        for (int i = 0; i < (benchmark ? 61 : 3); ++i) {
            auto size = target;
            auto start = std::chrono::steady_clock::now();
            assert(host.read_frame(w, h, &pixels, &stride, &size));
            if (i) samples.push_back(std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - start).count());
            assert(size == target);
            assert(stride == ptrdiff_t(size.first * 4));
            for (auto offset : {ptrdiff_t(0), stride * size.second - 4}) {
                assert(pixels[offset] == 0);
                // Midtones catch accidental gamma conversion during scaling.
                const bool srgb = format == VK_FORMAT_R8G8B8A8_SRGB || format == VK_FORMAT_B8G8R8A8_SRGB;
                const int green = srgb ? 188 : 128;
                assert(std::abs(int(pixels[offset + 1]) - green) <= 1);
                assert(pixels[offset + 2] == 255 && pixels[offset + 3] == 255);
            }
        }
        if (benchmark) {
            std::sort(samples.begin(), samples.end());
            std::printf("%ux%u -> %ux%u median %.3f ms, p95 %.3f ms\n",
                        w, h, target.first, target.second, samples[30], samples[56]);
        }
    }
    std::pair<unsigned, unsigned> invalid{0, 100};
    assert(host.read_frame(w, h, &pixels, &stride, &invalid));
    assert(invalid == std::make_pair(w, h));
    VkSemaphoreCreateInfo si{};
    si.sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO;
    VkSemaphore done{};
    assert(vkCreateSemaphore(v.device, &si, nullptr, &done) == VK_SUCCESS);
    v.set_signal_semaphore(v.handle, done);
    host.duplicate();
    v.set_image(v.handle, &image, 1, &done, v.queue_index);
    assert(host.read_frame(w, h, &pixels, &stride));
    assert(host.read_frame(w, h, &pixels, &stride));
    vkDestroySemaphore(v.device, done, nullptr);
    vkDestroyCommandPool(v.device, pool, nullptr);
    vkDestroyImage(v.device, view.image, nullptr);
    vkFreeMemory(v.device, mem, nullptr);
    host.destroy();
}

int main() {
    check_format(VK_FORMAT_R8G8B8A8_UNORM, std::getenv("SOULSYNC_VK_BENCH") != nullptr);
    check_format(VK_FORMAT_B8G8R8A8_UNORM, false);
    check_format(VK_FORMAT_R8G8B8A8_SRGB, false);
    check_format(VK_FORMAT_B8G8R8A8_SRGB, false);
}
