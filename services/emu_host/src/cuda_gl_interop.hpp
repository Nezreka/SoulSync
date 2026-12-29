/* Runtime-loaded OpenGL -> CUDA interop for opt-in zero-copy NVENC capture.
 *
 * Dynamically loads nvcuda.dll (Windows) or libcuda.so.1 (Linux) at runtime so
 * soulsync-emu-host builds with zero compile-time CUDA Toolkit dependency and
 * runs identically on non-NVIDIA machines.
 *
 * Gated behind SOULSYNC_EMU_ZERO_COPY=1. Every CUDA/GL call runs on the
 * emulation thread while the core's OpenGL context is current. On any driver
 * or interop failure, callers fall back seamlessly to glReadPixels.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

#include "hw_gl.hpp"

#if defined(SOULSYNC_HAS_GL) && defined(SOULSYNC_WITH_FFMPEG) && \
    (defined(__x86_64__) || defined(_M_X64) || defined(__aarch64__) || defined(_M_ARM64))
#define SOULSYNC_HAS_CUDA_GL_INTEROP 1
#endif

namespace soulsync {

inline bool zero_copy_auto() {
    static const bool automatic = []() {
        const char *v = std::getenv("SOULSYNC_EMU_ZERO_COPY");
        return v && std::strcmp(v, "auto") == 0;
    }();
    return automatic;
}

inline bool zero_copy_env_enabled() {
    static const bool enabled = []() {
        const char *v = std::getenv("SOULSYNC_EMU_ZERO_COPY");
        if (!v || !*v) return false;
        return zero_copy_auto() || std::strcmp(v, "1") == 0 || std::strcmp(v, "true") == 0 ||
               std::strcmp(v, "TRUE") == 0 || std::strcmp(v, "yes") == 0;
    }();
    return enabled;
}

#ifdef SOULSYNC_HAS_CUDA_GL_INTEROP

#if defined(_WIN32)
#define SS_CUDAAPI __stdcall
#else
#include <dlfcn.h>
#define SS_CUDAAPI
#endif

class CudaGlInterop {
public:
    using CUresult = int;
    using CUdevice = int;
    using CUcontext = void *;
    using CUarray = void *;
    using CUstream = void *;
    using CUgraphicsResource = void *;
    using CUdeviceptr = uintptr_t;

    static constexpr CUresult kCudaSuccess = 0;
    static constexpr unsigned int kCuMemoryTypeDevice = 2;
    static constexpr unsigned int kCuMemoryTypeArray = 3;
    static constexpr unsigned int kCuGraphicsRegisterFlagsReadOnly = 1;
    static constexpr unsigned int kCuGlDeviceListAll = 1;
    static constexpr unsigned int kCuGlDeviceListCurrentFrame = 2;

    // Matches CUDA Driver API CUDA_MEMCPY2D_v2 (64-bit size_t fields).
    struct CudaMemcpy2Dv2 {
        size_t srcXInBytes;
        size_t srcY;
        unsigned int srcMemoryType;
        const void *srcHost;
        CUdeviceptr srcDevice;
        CUarray srcArray;
        size_t srcPitch;

        size_t dstXInBytes;
        size_t dstY;
        unsigned int dstMemoryType;
        void *dstHost;
        CUdeviceptr dstDevice;
        CUarray dstArray;
        size_t dstPitch;

        size_t WidthInBytes;
        size_t Height;
    };

    CudaGlInterop() = default;
    ~CudaGlInterop() { shutdown(); }

    CudaGlInterop(const CudaGlInterop &) = delete;
    CudaGlInterop &operator=(const CudaGlInterop &) = delete;

    // Initialize against the currently-bound OpenGL context on the emulation thread.
    // Returns true only when the current GL context is backed by an NVIDIA CUDA device.
    bool init_for_current_gl() {
        if (ready_) return true;
        if (attempted_) return false;
        attempted_ = true;

        if (!load_driver()) return false;
        if (cuInit_(0) != kCudaSuccess) {
            last_error_ = "cuInit failed";
            return false;
        }

        // Verify the active OpenGL context belongs to an NVIDIA CUDA device and get its ordinal.
        unsigned int gl_count = 0;
        CUdevice gl_devs[4]{};
        CUresult rc = cuGLGetDevices_(&gl_count, gl_devs, 4, kCuGlDeviceListCurrentFrame);
        if (rc != kCudaSuccess || gl_count == 0) {
            rc = cuGLGetDevices_(&gl_count, gl_devs, 4, kCuGlDeviceListAll);
        }
        if (rc != kCudaSuccess || gl_count == 0) {
            last_error_ = "cuGLGetDevices found no NVIDIA CUDA device for current OpenGL context";
            return false;
        }
        cu_dev_ = gl_devs[0];

        // Resolve the ordinal index FFmpeg's av_hwdevice_ctx_create(..., "0", ...) expects.
        device_ordinal_ = 0;
        int dev_count = 0;
        if (cuDeviceGetCount_ && cuDeviceGet_ && cuDeviceGetCount_(&dev_count) == kCudaSuccess) {
            for (int i = 0; i < dev_count; ++i) {
                CUdevice d = 0;
                if (cuDeviceGet_(&d, i) == kCudaSuccess && d == cu_dev_) {
                    device_ordinal_ = i;
                    break;
                }
            }
        }

        // Retain the device's primary CUDA context so it matches FFmpeg's AV_CUDA_USE_PRIMARY_CONTEXT.
        rc = cuDevicePrimaryCtxRetain_(&cu_ctx_, cu_dev_);
        if (rc != kCudaSuccess || !cu_ctx_) {
            last_error_ = "cuDevicePrimaryCtxRetain failed (" + std::to_string(rc) + ")";
            cu_ctx_ = nullptr;
            return false;
        }
        ready_ = true;
        std::fprintf(stderr, "emu-host: CUDA/GL zero-copy interop ready on CUDA device %d\n", device_ordinal_);
        return true;
    }

    bool ready() const { return ready_; }
    int device_ordinal() const { return device_ordinal_; }
    const std::string &last_error() const { return last_error_; }

    // Must be called on the emulation thread with the GL context current BEFORE
    // scale_tex_ is reallocated (glTexImage2D) or deleted.
    void unregister_texture() {
        if (!ready_ || !registered_res_) return;
        if (cuCtxPushCurrent_(cu_ctx_) == kCudaSuccess) {
            cuGraphicsUnregisterResource_(registered_res_);
            CUcontext popped = nullptr;
            cuCtxPopCurrent_(&popped);
        }
        registered_res_ = nullptr;
        registered_tex_ = 0;
    }

    // Copy an already-scaled, top-down GL_RGBA8 texture (GL_TEXTURE_2D) directly
    // in VRAM into a linear AV_PIX_FMT_CUDA (AV_PIX_FMT_RGB0) frame buffer.
    bool copy_gl_texture_to_cuda_frame(GLuint tex_id, unsigned width, unsigned height,
                                       uint8_t *dst_cuda_ptr, int dst_linesize) {
        if (!ready_ || !tex_id || !dst_cuda_ptr || dst_linesize <= 0 || width == 0 || height == 0 ||
            width > static_cast<unsigned>(dst_linesize) / 4u) {
            last_error_ = "invalid CUDA capture destination";
            return false;
        }
        if (cuCtxPushCurrent_(cu_ctx_) != kCudaSuccess) {
            last_error_ = "cuCtxPushCurrent failed";
            return false;
        }
        struct PopGuard {
            decltype(cuCtxPopCurrent_) pop;
            ~PopGuard() {
                CUcontext prev = nullptr;
                if (pop) pop(&prev);
            }
        } guard{cuCtxPopCurrent_};

        if (registered_tex_ != tex_id || !registered_res_) {
            if (registered_res_) {
                cuGraphicsUnregisterResource_(registered_res_);
                registered_res_ = nullptr;
                registered_tex_ = 0;
            }
            CUresult r = cuGraphicsGLRegisterImage_(&registered_res_, tex_id, GL_TEXTURE_2D,
                                                    kCuGraphicsRegisterFlagsReadOnly);
            if (r != kCudaSuccess || !registered_res_) {
                last_error_ = "cuGraphicsGLRegisterImage failed (" + std::to_string(r) + ")";
                registered_res_ = nullptr;
                return false;
            }
            registered_tex_ = tex_id;
        }

        CUresult rc = cuGraphicsMapResources_(1, &registered_res_, nullptr);
        if (rc != kCudaSuccess) {
            last_error_ = "cuGraphicsMapResources failed (" + std::to_string(rc) + ")";
            return false;
        }

        CUarray arr = nullptr;
        rc = cuGraphicsSubResourceGetMappedArray_(&arr, registered_res_, 0, 0);
        if (rc == kCudaSuccess && arr) {
            CudaMemcpy2Dv2 cp{};
            cp.srcXInBytes = 0;
            cp.srcY = 0;
            cp.srcMemoryType = kCuMemoryTypeArray;
            cp.srcArray = arr;

            cp.dstXInBytes = 0;
            cp.dstY = 0;
            cp.dstMemoryType = kCuMemoryTypeDevice;
            cp.dstDevice = reinterpret_cast<CUdeviceptr>(dst_cuda_ptr);
            cp.dstPitch = static_cast<size_t>(dst_linesize);

            cp.WidthInBytes = static_cast<size_t>(width) * 4u;
            cp.Height = static_cast<size_t>(height);
            rc = cuMemcpy2D_(&cp);
            if (rc != kCudaSuccess) {
                last_error_ = "cuMemcpy2D_v2 failed (" + std::to_string(rc) + ")";
            }
        } else {
            last_error_ = "cuGraphicsSubResourceGetMappedArray failed (" + std::to_string(rc) + ")";
            if (rc == kCudaSuccess) rc = 1; // null array cannot produce a valid frame
        }

        CUresult unmap_rc = cuGraphicsUnmapResources_(1, &registered_res_, nullptr);
        if (rc == kCudaSuccess && unmap_rc != kCudaSuccess) {
            last_error_ = "cuGraphicsUnmapResources failed (" + std::to_string(unmap_rc) + ")";
            rc = unmap_rc;
        }
        // Wait for the ~25 us VRAM copy to complete before handing the AVFrame to the
        // encoder thread (safe regardless of which CUDA stream FFmpeg NVENC uses).
        if (rc == kCudaSuccess && cuStreamSynchronize_) {
            CUresult sync_rc = cuStreamSynchronize_(nullptr);
            if (sync_rc != kCudaSuccess) {
                last_error_ = "cuStreamSynchronize failed (" + std::to_string(sync_rc) + ")";
                rc = sync_rc;
            }
        }
        return rc == kCudaSuccess;
    }

    // Must run on the emulation thread BEFORE HwGlRenderer::destroy().
    void shutdown() {
        unregister_texture();
        if (cu_ctx_ && cuDevicePrimaryCtxRelease_) {
            cuDevicePrimaryCtxRelease_(cu_dev_);
        }
        cu_ctx_ = nullptr;
        ready_ = false;
        attempted_ = false;
        if (lib_) {
#if defined(_WIN32)
            FreeLibrary(reinterpret_cast<HMODULE>(lib_));
#else
            dlclose(lib_);
#endif
            lib_ = nullptr;
        }
    }

private:
    void *sym(const char *name) {
        if (!lib_) return nullptr;
#if defined(_WIN32)
        return reinterpret_cast<void *>(GetProcAddress(reinterpret_cast<HMODULE>(lib_), name));
#else
        return dlsym(lib_, name);
#endif
    }

    bool load_driver() {
#if defined(_WIN32)
        lib_ = reinterpret_cast<void *>(LoadLibraryA("nvcuda.dll"));
#else
        lib_ = dlopen("libcuda.so.1", RTLD_LAZY);
        if (!lib_) lib_ = dlopen("libcuda.so", RTLD_LAZY);
#endif
        if (!lib_) {
            last_error_ = "NVIDIA CUDA driver library not available";
            return false;
        }
        cuInit_ = reinterpret_cast<decltype(cuInit_)>(sym("cuInit"));
        cuDeviceGetCount_ = reinterpret_cast<decltype(cuDeviceGetCount_)>(sym("cuDeviceGetCount"));
        cuDeviceGet_ = reinterpret_cast<decltype(cuDeviceGet_)>(sym("cuDeviceGet"));
        cuDevicePrimaryCtxRetain_ =
            reinterpret_cast<decltype(cuDevicePrimaryCtxRetain_)>(sym("cuDevicePrimaryCtxRetain"));
        cuDevicePrimaryCtxRelease_ =
            reinterpret_cast<decltype(cuDevicePrimaryCtxRelease_)>(sym("cuDevicePrimaryCtxRelease_v2"));
        if (!cuDevicePrimaryCtxRelease_) {
            cuDevicePrimaryCtxRelease_ =
                reinterpret_cast<decltype(cuDevicePrimaryCtxRelease_)>(sym("cuDevicePrimaryCtxRelease"));
        }
        cuCtxPushCurrent_ = reinterpret_cast<decltype(cuCtxPushCurrent_)>(sym("cuCtxPushCurrent_v2"));
        if (!cuCtxPushCurrent_) {
            cuCtxPushCurrent_ = reinterpret_cast<decltype(cuCtxPushCurrent_)>(sym("cuCtxPushCurrent"));
        }
        cuCtxPopCurrent_ = reinterpret_cast<decltype(cuCtxPopCurrent_)>(sym("cuCtxPopCurrent_v2"));
        if (!cuCtxPopCurrent_) {
            cuCtxPopCurrent_ = reinterpret_cast<decltype(cuCtxPopCurrent_)>(sym("cuCtxPopCurrent"));
        }
        cuGLGetDevices_ = reinterpret_cast<decltype(cuGLGetDevices_)>(sym("cuGLGetDevices_v2"));
        if (!cuGLGetDevices_) {
            cuGLGetDevices_ = reinterpret_cast<decltype(cuGLGetDevices_)>(sym("cuGLGetDevices"));
        }
        cuGraphicsGLRegisterImage_ =
            reinterpret_cast<decltype(cuGraphicsGLRegisterImage_)>(sym("cuGraphicsGLRegisterImage"));
        cuGraphicsUnregisterResource_ =
            reinterpret_cast<decltype(cuGraphicsUnregisterResource_)>(sym("cuGraphicsUnregisterResource"));
        cuGraphicsMapResources_ =
            reinterpret_cast<decltype(cuGraphicsMapResources_)>(sym("cuGraphicsMapResources"));
        cuGraphicsUnmapResources_ =
            reinterpret_cast<decltype(cuGraphicsUnmapResources_)>(sym("cuGraphicsUnmapResources"));
        cuGraphicsSubResourceGetMappedArray_ =
            reinterpret_cast<decltype(cuGraphicsSubResourceGetMappedArray_)>(
                sym("cuGraphicsSubResourceGetMappedArray"));
        cuMemcpy2D_ = reinterpret_cast<decltype(cuMemcpy2D_)>(sym("cuMemcpy2D_v2"));
        cuStreamSynchronize_ = reinterpret_cast<decltype(cuStreamSynchronize_)>(sym("cuStreamSynchronize"));

        if (!cuInit_ || !cuDevicePrimaryCtxRetain_ || !cuCtxPushCurrent_ || !cuCtxPopCurrent_ ||
            !cuGLGetDevices_ || !cuGraphicsGLRegisterImage_ || !cuGraphicsUnregisterResource_ ||
            !cuGraphicsMapResources_ || !cuGraphicsUnmapResources_ ||
            !cuGraphicsSubResourceGetMappedArray_ || !cuMemcpy2D_ || !cuStreamSynchronize_) {
            last_error_ = "CUDA driver missing required GL interop symbols";
            return false;
        }
        return true;
    }

    void *lib_ = nullptr;
    bool attempted_ = false;
    bool ready_ = false;
    CUdevice cu_dev_ = 0;
    int device_ordinal_ = 0;
    CUcontext cu_ctx_ = nullptr;
    CUgraphicsResource registered_res_ = nullptr;
    GLuint registered_tex_ = 0;
    std::string last_error_;

    CUresult(SS_CUDAAPI *cuInit_)(unsigned int) = nullptr;
    CUresult(SS_CUDAAPI *cuDeviceGetCount_)(int *) = nullptr;
    CUresult(SS_CUDAAPI *cuDeviceGet_)(CUdevice *, int) = nullptr;
    CUresult(SS_CUDAAPI *cuDevicePrimaryCtxRetain_)(CUcontext *, CUdevice) = nullptr;
    CUresult(SS_CUDAAPI *cuDevicePrimaryCtxRelease_)(CUdevice) = nullptr;
    CUresult(SS_CUDAAPI *cuCtxPushCurrent_)(CUcontext) = nullptr;
    CUresult(SS_CUDAAPI *cuCtxPopCurrent_)(CUcontext *) = nullptr;
    CUresult(SS_CUDAAPI *cuGLGetDevices_)(unsigned int *, CUdevice *, unsigned int, unsigned int) = nullptr;
    CUresult(SS_CUDAAPI *cuGraphicsGLRegisterImage_)(CUgraphicsResource *, unsigned int, unsigned int,
                                                     unsigned int) = nullptr;
    CUresult(SS_CUDAAPI *cuGraphicsUnregisterResource_)(CUgraphicsResource) = nullptr;
    CUresult(SS_CUDAAPI *cuGraphicsMapResources_)(unsigned int, CUgraphicsResource *, CUstream) = nullptr;
    CUresult(SS_CUDAAPI *cuGraphicsUnmapResources_)(unsigned int, CUgraphicsResource *, CUstream) = nullptr;
    CUresult(SS_CUDAAPI *cuGraphicsSubResourceGetMappedArray_)(CUarray *, CUgraphicsResource, unsigned int,
                                                               unsigned int) = nullptr;
    CUresult(SS_CUDAAPI *cuMemcpy2D_)(const CudaMemcpy2Dv2 *) = nullptr;
    CUresult(SS_CUDAAPI *cuStreamSynchronize_)(CUstream) = nullptr;
};

#else

class CudaGlInterop {
public:
    bool init_for_current_gl() { return false; }
    bool ready() const { return false; }
    int device_ordinal() const { return 0; }
    const std::string &last_error() const { return last_error_; }
    void unregister_texture() {}
    bool copy_gl_texture_to_cuda_frame(unsigned, unsigned, unsigned, uint8_t *, int) { return false; }
    void shutdown() {}

private:
    std::string last_error_ = "CUDA/GL interop unavailable in this build";
};

#endif

}  // namespace soulsync
