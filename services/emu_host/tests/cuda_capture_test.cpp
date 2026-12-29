// Optional Windows hardware test. Uses the host's hidden GL context and
// runtime CUDA loader. Compares transfer cost and actual pixels before encode.
#define SOULSYNC_WITH_FFMPEG 1
#include "../src/cuda_gl_interop.hpp"
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <vector>

using namespace soulsync;
using Clock = std::chrono::steady_clock;
using DevicePtr = CudaGlInterop::CUdeviceptr;
using Context = CudaGlInterop::CUcontext;

static double percentile(std::vector<double> samples, size_t pct) {
    std::sort(samples.begin(), samples.end());
    return samples[(samples.size() * pct + 99) / 100 - 1];
}

int main() {
    HwGlRenderer gl;
    retro_hw_render_callback cb{};
    cb.context_type = RETRO_HW_CONTEXT_OPENGL;
    cb.bottom_left_origin = true;
    if (!gl.create(cb, 1920, 1080)) {
        std::fprintf(stderr, "GL unavailable: %s\n", gl.error().c_str());
        return 77;
    }
    std::printf("%s\n", gl.renderer().c_str());
    CudaGlInterop cuda;
    if (!cuda.init_for_current_gl()) {
        std::fprintf(stderr, "CUDA unavailable: %s\n", cuda.last_error().c_str());
        return 77;
    }
    auto bind = reinterpret_cast<PFNGLBINDFRAMEBUFFERPROC>(wglGetProcAddress("glBindFramebuffer"));
    auto dll = GetModuleHandleA("nvcuda.dll");
    auto retain = reinterpret_cast<int(WINAPI *)(Context *, int)>(GetProcAddress(dll, "cuDevicePrimaryCtxRetain"));
    auto release = reinterpret_cast<int(WINAPI *)(int)>(GetProcAddress(dll, "cuDevicePrimaryCtxRelease_v2"));
    auto push = reinterpret_cast<int(WINAPI *)(Context)>(GetProcAddress(dll, "cuCtxPushCurrent_v2"));
    auto pop = reinterpret_cast<int(WINAPI *)(Context *)>(GetProcAddress(dll, "cuCtxPopCurrent_v2"));
    auto alloc = reinterpret_cast<int(WINAPI *)(DevicePtr *, size_t)>(GetProcAddress(dll, "cuMemAlloc_v2"));
    auto free_mem = reinterpret_cast<int(WINAPI *)(DevicePtr)>(GetProcAddress(dll, "cuMemFree_v2"));
    auto download = reinterpret_cast<int(WINAPI *)(void *, DevicePtr, size_t)>(GetProcAddress(dll, "cuMemcpyDtoH_v2"));
    if (!bind || !retain || !release || !push || !pop || !alloc || !free_mem || !download) return 2;
    Context context = nullptr;
    const int device = cuda.device_ordinal();
    if (retain(&context, device) || push(context)) return 3;
    DevicePtr buffer = 0;
    if (alloc(&buffer, 1920u * 1080 * 4)) return 4;
    auto draw = [&](int i) {
        bind(GL_FRAMEBUFFER, static_cast<GLuint>(gl.framebuffer()));
        glDisable(GL_SCISSOR_TEST);
        glClearColor(0.1f, 0.4f, 0.9f, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT);
        glEnable(GL_SCISSOR_TEST);
        glScissor(10 + i, 600, 640, 260);
        glClearColor(1.0f, 0.2f, 0.1f, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT);
    };
    for (unsigned h : {1080u, 720u, 1080u}) {
        unsigned w = h * 16 / 9;
        if (gl.will_resize_scaler(w, h)) cuda.unregister_texture();
        std::vector<double> times[2];
        std::vector<uint8_t> pixels(w * h * 4);
        for (int i = 0; i < 108; ++i) {
            const uint8_t *host = nullptr;
            ptrdiff_t stride = 0;
            for (int j = 0; j < 2; ++j) {
                const int gpu = (j + i) % 2;
                draw(i);
                const auto begin = Clock::now();
                if (gpu) {
                    GLuint tex = 0;
                    if (!gl.blit_to_scale_texture(1920, 1080, w, h, &tex) ||
                        !cuda.copy_gl_texture_to_cuda_frame(tex, w, h, reinterpret_cast<uint8_t *>(buffer), w * 4)) {
                        std::fprintf(stderr, "Transfer failed: %s\n", cuda.last_error().c_str());
                        return 5;
                    }
                } else if (!gl.read_frame(1920, 1080, &host, &stride, w, h) || stride != w * 4) return 6;
                const auto ms = std::chrono::duration<double, std::milli>(Clock::now() - begin).count();
                if (i >= 8) times[gpu].push_back(ms);
            }
            if (i == 8 || i == 57 || i == 107) {
                if (download(pixels.data(), buffer, pixels.size())) return 7;
                if (pixels[2] <= pixels[0] || pixels[(h / 3 * w + w / 4) * 4] < 200) return 8;
                for (size_t p = 0; p < pixels.size(); p += 4) {
                    if (pixels[p] != host[p + 2] || pixels[p + 1] != host[p + 1] ||
                        pixels[p + 2] != host[p] || pixels[p + 3] != host[p + 3]) {
                        std::fprintf(stderr, "Mismatch at %zu, height %u, frame %d\n", p / 4, h, i);
                        return 9;
                    }
                }
            }
        }
        std::printf("%up n=100 readback p50 %.3f p95 %.3f ms, GPU p50 %.3f p95 %.3f ms, 3 frames identical\n",
                    h, percentile(times[0], 50), percentile(times[0], 95),
                    percentile(times[1], 50), percentile(times[1], 95));
    }
    cuda.unregister_texture();
    if (free_mem(buffer) || pop(&context) || release(device)) return 10;
    return 0;
}
