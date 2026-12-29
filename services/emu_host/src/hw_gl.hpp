/* 3D rendering for libretro cores that draw through OpenGL (RETRO_ENVIRONMENT_SET_HW_RENDER).
 *
 * N64, PlayStation 2, Dreamcast, GameCube and PSP cores never hand the host a
 * framebuffer in memory: they draw into an OpenGL framebuffer the frontend owns
 * and say "the frame is ready" (RETRO_HW_FRAME_BUFFER_VALID). Without one the
 * core refuses the game. This gives them one, offscreen (no window shown):
 *
 *   Windows  a hidden window's WGL context (the GPU driver's own OpenGL)
 *   Linux    EGL: the GPU's device platform (headless NVIDIA), else Mesa's
 *            surfaceless platform, else the default display
 *
 * Each frame is read back once (glReadPixels, BGRA: the XRGB8888 layout the
 * encoder already takes) and goes through the same encode as a 2D core's.
 * Every call here must happen on the emulation thread: an OpenGL context is
 * current on one thread, and the core's own GL calls happen in retro_run.
 */
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

#include "libretro.h"

#if defined(_WIN32)
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <GL/gl.h>
#include <GL/glext.h>
#include <GL/wglext.h>
#define SOULSYNC_HAS_GL 1
#elif defined(SOULSYNC_WITH_EGL)
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GL/gl.h>
#include <GL/glext.h>
#define SOULSYNC_HAS_GL 1
#endif

namespace soulsync {

#ifdef SOULSYNC_HAS_GL

class HwGlRenderer {
public:
    ~HwGlRenderer() { destroy(); }

    // the API a core asks for, and whether this host can give it
    static bool supports(enum retro_hw_context_type type) {
        return type == RETRO_HW_CONTEXT_OPENGL || type == RETRO_HW_CONTEXT_OPENGL_CORE ||
               type == RETRO_HW_CONTEXT_OPENGLES2 || type == RETRO_HW_CONTEXT_OPENGLES3 ||
               type == RETRO_HW_CONTEXT_OPENGLES_VERSION;
    }

    // create the context and a framebuffer of max_w x max_h; current on this thread after
    bool create(const struct retro_hw_render_callback &hw, unsigned max_w, unsigned max_h) {
        hw_ = hw;
        if (!create_context()) return false;
        if (!load_functions()) {
            error_ = "the OpenGL driver lacks framebuffer objects";
            return false;
        }
        const char *renderer = reinterpret_cast<const char *>(glGetString(GL_RENDERER));
        const char *version = reinterpret_cast<const char *>(glGetString(GL_VERSION));
        renderer_ = std::string(renderer ? renderer : "?") + " / OpenGL " + (version ? version : "?");
        return resize(max_w, max_h);
    }

    // the framebuffer grows when a core says its picture got bigger (SET_GEOMETRY, SET_SYSTEM_AV_INFO)
    bool resize(unsigned w, unsigned h) {
        w = w ? w : 640;
        h = h ? h : 480;
        if (fbo_ && w <= fb_w_ && h <= fb_h_) return true;
        fb_w_ = std::max(w, fb_w_);
        fb_h_ = std::max(h, fb_h_);
        if (!fbo_) gl_.GenFramebuffers(1, &fbo_);
        if (!tex_) glGenTextures(1, &tex_);
        glBindTexture(GL_TEXTURE_2D, tex_);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, static_cast<GLsizei>(fb_w_), static_cast<GLsizei>(fb_h_), 0,
                     GL_RGBA, GL_UNSIGNED_BYTE, nullptr);
        glBindTexture(GL_TEXTURE_2D, 0);
        gl_.BindFramebuffer(GL_FRAMEBUFFER, fbo_);
        gl_.FramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex_, 0);
        if (hw_.depth) {
            if (!depth_) gl_.GenRenderbuffers(1, &depth_);
            gl_.BindRenderbuffer(GL_RENDERBUFFER, depth_);
            gl_.RenderbufferStorage(GL_RENDERBUFFER, hw_.stencil ? GL_DEPTH24_STENCIL8 : GL_DEPTH_COMPONENT24,
                                    static_cast<GLsizei>(fb_w_), static_cast<GLsizei>(fb_h_));
            gl_.BindRenderbuffer(GL_RENDERBUFFER, 0);
            gl_.FramebufferRenderbuffer(GL_FRAMEBUFFER, hw_.stencil ? GL_DEPTH_STENCIL_ATTACHMENT : GL_DEPTH_ATTACHMENT,
                                        GL_RENDERBUFFER, depth_);
        }
        GLenum status = gl_.CheckFramebufferStatus(GL_FRAMEBUFFER);
        gl_.BindFramebuffer(GL_FRAMEBUFFER, 0);
        if (status != GL_FRAMEBUFFER_COMPLETE) {
            error_ = "the OpenGL framebuffer is incomplete (status " + std::to_string(status) + ")";
            return false;
        }
        // a fresh picture is black, not whatever the driver had in that memory
        gl_.BindFramebuffer(GL_FRAMEBUFFER, fbo_);
        glClearColor(0, 0, 0, 1);
        glClear(GL_COLOR_BUFFER_BIT);
        gl_.BindFramebuffer(GL_FRAMEBUFFER, 0);
        return true;
    }

    uintptr_t framebuffer() const { return fbo_; }
    bool bottom_left_origin() const { return hw_.bottom_left_origin; }
    const std::string &error() const { return error_; }
    const std::string &renderer() const { return renderer_; }
    const struct retro_hw_render_callback &callback() const { return hw_; }

    // the core's frame, w x h, read back as BGRA (data, stride; a negative
    // stride is rows bottom up). given out_w x out_h, the GPU scales it to
    // that size first (a linear blit, rows turned top first on the way): the
    // CPU never scales a 3D picture
    bool read_frame(unsigned w, unsigned h, const uint8_t **data, ptrdiff_t *stride,
                    unsigned out_w = 0, unsigned out_h = 0) {
        if (!fbo_ || w == 0 || h == 0) return false;
        w = std::min(w, fb_w_);
        h = std::min(h, fb_h_);
        bool scale = out_w && out_h && gl_.BlitFramebuffer && ensure_scaler(out_w, out_h);
        unsigned rw = scale ? out_w : w, rh = scale ? out_h : h;
        size_t row = static_cast<size_t>(rw) * 4;
        if (pixels_.size() < row * rh) pixels_.resize(row * rh);
        // a core may leave a pixel-pack buffer, a row length or a scissor set:
        // the read would land in its buffer, skew, or blit a corner
        if (gl_.BindBuffer) gl_.BindBuffer(GL_PIXEL_PACK_BUFFER, 0);
        glPixelStorei(GL_PACK_ALIGNMENT, 4);
        glPixelStorei(GL_PACK_ROW_LENGTH, 0);
        if (scale) {
            GLboolean scissor = glIsEnabled(GL_SCISSOR_TEST);
            if (scissor) glDisable(GL_SCISSOR_TEST);
            gl_.BindFramebuffer(GL_READ_FRAMEBUFFER, fbo_);
            gl_.BindFramebuffer(GL_DRAW_FRAMEBUFFER, scale_fbo_);
            // the core's rows bottom up: the blit turns them over (dst y runs high to low)
            GLint y0 = hw_.bottom_left_origin ? static_cast<GLint>(rh) : 0;
            GLint y1 = hw_.bottom_left_origin ? 0 : static_cast<GLint>(rh);
            gl_.BlitFramebuffer(0, 0, static_cast<GLint>(w), static_cast<GLint>(h), 0, y0, static_cast<GLint>(rw), y1,
                                GL_COLOR_BUFFER_BIT, GL_LINEAR);
            gl_.BindFramebuffer(GL_FRAMEBUFFER, scale_fbo_);
            glReadBuffer(GL_COLOR_ATTACHMENT0);
            glReadPixels(0, 0, static_cast<GLsizei>(rw), static_cast<GLsizei>(rh), GL_BGRA, GL_UNSIGNED_BYTE,
                         pixels_.data());
            gl_.BindFramebuffer(GL_FRAMEBUFFER, 0);
            if (scissor) glEnable(GL_SCISSOR_TEST);
            *data = pixels_.data();
            *stride = static_cast<ptrdiff_t>(row);
            return true;
        }
        gl_.BindFramebuffer(GL_FRAMEBUFFER, fbo_);
        glReadBuffer(GL_COLOR_ATTACHMENT0);
        glReadPixels(0, 0, static_cast<GLsizei>(w), static_cast<GLsizei>(h), GL_BGRA, GL_UNSIGNED_BYTE,
                     pixels_.data());
        gl_.BindFramebuffer(GL_FRAMEBUFFER, 0);
        if (hw_.bottom_left_origin) {
            // OpenGL's rows run bottom up: start at the last, step back
            *data = pixels_.data() + row * (h - 1);
            *stride = -static_cast<ptrdiff_t>(row);
        } else {
            *data = pixels_.data();
            *stride = static_cast<ptrdiff_t>(row);
        }
        return true;
    }

    // True if the scaled blit texture will be (re)allocated for out_w x out_h.
    // Callers with registered GPU interop (CUDA/GL) must unregister before realloc.
    bool will_resize_scaler(unsigned out_w, unsigned out_h) const {
        return !scale_fbo_ || !scale_tex_ || out_w != scale_w_ || out_h != scale_h_;
    }

    // GPU-only scale + vertical flip into scale_tex_ (GL_RGBA8, top-down) with
    // zero CPU readback. Returns the GL_TEXTURE_2D handle for CUDA/GL interop.
    bool blit_to_scale_texture(unsigned w, unsigned h, unsigned out_w, unsigned out_h, GLuint *out_tex) {
        if (!fbo_ || w == 0 || h == 0 || out_w == 0 || out_h == 0 || !gl_.BlitFramebuffer || !out_tex) {
            return false;
        }
        w = std::min(w, fb_w_);
        h = std::min(h, fb_h_);
        if (!ensure_scaler(out_w, out_h)) return false;
        GLboolean scissor = glIsEnabled(GL_SCISSOR_TEST);
        if (scissor) glDisable(GL_SCISSOR_TEST);
        gl_.BindFramebuffer(GL_READ_FRAMEBUFFER, fbo_);
        gl_.BindFramebuffer(GL_DRAW_FRAMEBUFFER, scale_fbo_);
        GLint y0 = hw_.bottom_left_origin ? static_cast<GLint>(out_h) : 0;
        GLint y1 = hw_.bottom_left_origin ? 0 : static_cast<GLint>(out_h);
        gl_.BlitFramebuffer(0, 0, static_cast<GLint>(w), static_cast<GLint>(h), 0, y0,
                            static_cast<GLint>(out_w), y1, GL_COLOR_BUFFER_BIT, GL_LINEAR);
        gl_.BindFramebuffer(GL_FRAMEBUFFER, 0);
        if (scissor) glEnable(GL_SCISSOR_TEST);
        *out_tex = scale_tex_;
        return true;
    }

    // the stream-sized framebuffer the GPU scales each frame into
    bool ensure_scaler(unsigned w, unsigned h) {
        if (scale_fbo_ && w == scale_w_ && h == scale_h_) return true;
        if (!scale_fbo_) gl_.GenFramebuffers(1, &scale_fbo_);
        if (!scale_tex_) glGenTextures(1, &scale_tex_);
        glBindTexture(GL_TEXTURE_2D, scale_tex_);
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, static_cast<GLsizei>(w), static_cast<GLsizei>(h), 0, GL_RGBA,
                     GL_UNSIGNED_BYTE, nullptr);
        glBindTexture(GL_TEXTURE_2D, 0);
        gl_.BindFramebuffer(GL_FRAMEBUFFER, scale_fbo_);
        gl_.FramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, scale_tex_, 0);
        bool ok = gl_.CheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE;
        gl_.BindFramebuffer(GL_FRAMEBUFFER, 0);
        scale_w_ = ok ? w : 0;
        scale_h_ = ok ? h : 0;
        return ok;
    }

    static retro_proc_address_t proc(const char *name) {
#if defined(_WIN32)
        PROC p = wglGetProcAddress(name);
        // some drivers answer 1, 2, 3 or -1 for "no" instead of null
        auto v = reinterpret_cast<intptr_t>(p);
        if (v == 0 || v == 1 || v == 2 || v == 3 || v == -1) {
            static HMODULE gl = LoadLibraryA("opengl32.dll");
            p = gl ? GetProcAddress(gl, name) : nullptr;
        }
        return reinterpret_cast<retro_proc_address_t>(p);
#else
        return reinterpret_cast<retro_proc_address_t>(eglGetProcAddress(name));
#endif
    }

    void make_current() {
#if defined(_WIN32)
        if (dc_ && ctx_) wglMakeCurrent(dc_, ctx_);
#else
        if (dpy_ != EGL_NO_DISPLAY) eglMakeCurrent(dpy_, surf_, surf_, ctx_);
#endif
    }

    void destroy() {
        if (have_context()) {
            make_current();
            if (fbo_ && gl_.DeleteFramebuffers) gl_.DeleteFramebuffers(1, &fbo_);
            if (depth_ && gl_.DeleteRenderbuffers) gl_.DeleteRenderbuffers(1, &depth_);
            if (tex_) glDeleteTextures(1, &tex_);
            if (scale_fbo_ && gl_.DeleteFramebuffers) gl_.DeleteFramebuffers(1, &scale_fbo_);
            if (scale_tex_) glDeleteTextures(1, &scale_tex_);
        }
        fbo_ = depth_ = tex_ = scale_fbo_ = scale_tex_ = 0;
        scale_w_ = scale_h_ = 0;
        fb_w_ = fb_h_ = 0;
#if defined(_WIN32)
        if (ctx_) {
            wglMakeCurrent(nullptr, nullptr);
            wglDeleteContext(ctx_);
            ctx_ = nullptr;
        }
        if (wnd_) {
            if (dc_) ReleaseDC(wnd_, dc_);
            DestroyWindow(wnd_);
            wnd_ = nullptr;
            dc_ = nullptr;
        }
#else
        if (dpy_ != EGL_NO_DISPLAY) {
            eglMakeCurrent(dpy_, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
            if (ctx_ != EGL_NO_CONTEXT) eglDestroyContext(dpy_, ctx_);
            if (surf_ != EGL_NO_SURFACE) eglDestroySurface(dpy_, surf_);
            eglTerminate(dpy_);
            dpy_ = EGL_NO_DISPLAY;
            ctx_ = EGL_NO_CONTEXT;
            surf_ = EGL_NO_SURFACE;
        }
#endif
    }

    // Windows tells every window what goes on (a setting that changed), and
    // some programs wait for each answer: with a 3D game running they waited
    // for this one, for as long as it ran
    void answer_windows() {
#if defined(_WIN32)
        MSG msg;
        while (wnd_ && PeekMessageW(&msg, wnd_, 0, 0, PM_REMOVE)) DispatchMessageW(&msg);
#endif
    }

private:
    bool have_context() const {
#if defined(_WIN32)
        return ctx_ != nullptr;
#else
        return ctx_ != EGL_NO_CONTEXT;
#endif
    }

    bool gles() const {
        return hw_.context_type == RETRO_HW_CONTEXT_OPENGLES2 || hw_.context_type == RETRO_HW_CONTEXT_OPENGLES3 ||
               hw_.context_type == RETRO_HW_CONTEXT_OPENGLES_VERSION;
    }

    // the version a core asks for: its own numbers, else what its API implies
    void wanted_version(int *major, int *minor) const {
        *major = static_cast<int>(hw_.version_major);
        *minor = static_cast<int>(hw_.version_minor);
        if (*major == 0) {
            if (hw_.context_type == RETRO_HW_CONTEXT_OPENGLES2) *major = 2;
            else if (hw_.context_type == RETRO_HW_CONTEXT_OPENGLES3) *major = 3;
            else if (hw_.context_type == RETRO_HW_CONTEXT_OPENGL_CORE) { *major = 3; *minor = 2; }
        }
    }

#if defined(_WIN32)
    // the game ends when the server says so, not with a window nobody sees
    static LRESULT CALLBACK window_proc(HWND w, UINT msg, WPARAM wp, LPARAM lp) {
        return msg == WM_CLOSE ? 0 : DefWindowProcW(w, msg, wp, lp);
    }

    bool create_context() {
        HINSTANCE inst = GetModuleHandleW(nullptr);
        WNDCLASSW wc{};
        wc.style = CS_OWNDC;
        wc.lpfnWndProc = window_proc;
        wc.hInstance = inst;
        wc.lpszClassName = L"SoulSyncEmuHostGL";
        RegisterClassW(&wc);  // already registered is fine
        // never shown: a window only because WGL needs a device context
        wnd_ = CreateWindowExW(0, wc.lpszClassName, L"soulsync-emu-host", WS_OVERLAPPEDWINDOW, 0, 0, 64, 64,
                               nullptr, nullptr, inst, nullptr);
        if (!wnd_) {
            error_ = "couldn't make the hidden window OpenGL needs (error " + std::to_string(GetLastError()) + ")";
            return false;
        }
        dc_ = GetDC(wnd_);
        PIXELFORMATDESCRIPTOR pfd{};
        pfd.nSize = sizeof(pfd);
        pfd.nVersion = 1;
        pfd.dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER;
        pfd.iPixelType = PFD_TYPE_RGBA;
        pfd.cColorBits = 32;
        pfd.cDepthBits = 24;
        pfd.cStencilBits = 8;
        int pf = ChoosePixelFormat(dc_, &pfd);
        if (!pf || !SetPixelFormat(dc_, pf, &pfd)) {
            error_ = "no OpenGL pixel format on this GPU";
            return false;
        }
        HGLRC legacy = wglCreateContext(dc_);
        if (!legacy || !wglMakeCurrent(dc_, legacy)) {
            error_ = "the GPU driver gave no OpenGL context (is a GPU driver installed, and the server not a service?)";
            if (legacy) wglDeleteContext(legacy);
            return false;
        }
        auto create_attribs = reinterpret_cast<PFNWGLCREATECONTEXTATTRIBSARBPROC>(
            wglGetProcAddress("wglCreateContextAttribsARB"));
        int major = 0, minor = 0;
        wanted_version(&major, &minor);
        bool want_modern = gles() || hw_.context_type == RETRO_HW_CONTEXT_OPENGL_CORE || major >= 3;
        if (create_attribs && want_modern) {
            int profile = gles() ? WGL_CONTEXT_ES2_PROFILE_BIT_EXT
                                 : (hw_.context_type == RETRO_HW_CONTEXT_OPENGL_CORE
                                        ? WGL_CONTEXT_CORE_PROFILE_BIT_ARB
                                        : WGL_CONTEXT_COMPATIBILITY_PROFILE_BIT_ARB);
            int attribs[] = {
                WGL_CONTEXT_MAJOR_VERSION_ARB, std::max(major, gles() ? 2 : 3),
                WGL_CONTEXT_MINOR_VERSION_ARB, minor,
                WGL_CONTEXT_PROFILE_MASK_ARB, profile,
                WGL_CONTEXT_FLAGS_ARB, hw_.debug_context ? WGL_CONTEXT_DEBUG_BIT_ARB : 0,
                0,
            };
            ctx_ = create_attribs(dc_, nullptr, attribs);
            if (!ctx_ && hw_.context_type != RETRO_HW_CONTEXT_OPENGL_CORE && !gles()) {
                ctx_ = legacy;  // a compatibility core takes the driver's default
                legacy = nullptr;
            }
        } else {
            ctx_ = legacy;
            legacy = nullptr;
        }
        wglMakeCurrent(nullptr, nullptr);
        if (legacy) wglDeleteContext(legacy);
        if (!ctx_) {
            error_ = "the GPU driver refused OpenGL " + std::to_string(major) + "." + std::to_string(minor) +
                     (gles() ? " ES" : hw_.context_type == RETRO_HW_CONTEXT_OPENGL_CORE ? " core" : "");
            return false;
        }
        wglMakeCurrent(dc_, ctx_);
        return true;
    }
#else
    bool create_context() {
        // the GPU itself first (headless NVIDIA), then Mesa without a display, then the default
        auto get_platform_display = reinterpret_cast<PFNEGLGETPLATFORMDISPLAYEXTPROC>(
            eglGetProcAddress("eglGetPlatformDisplayEXT"));
        auto query_devices = reinterpret_cast<PFNEGLQUERYDEVICESEXTPROC>(eglGetProcAddress("eglQueryDevicesEXT"));
        if (get_platform_display && query_devices) {
            EGLDeviceEXT devices[8];
            EGLint count = 0;
            if (query_devices(8, devices, &count) && count > 0) {
                for (EGLint i = 0; i < count && dpy_ == EGL_NO_DISPLAY; ++i) {
                    EGLDisplay d = get_platform_display(EGL_PLATFORM_DEVICE_EXT, devices[i], nullptr);
                    if (d != EGL_NO_DISPLAY && eglInitialize(d, nullptr, nullptr)) dpy_ = d;
                }
            }
        }
#ifdef EGL_PLATFORM_SURFACELESS_MESA
        if (dpy_ == EGL_NO_DISPLAY && get_platform_display) {
            EGLDisplay d = get_platform_display(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, nullptr);
            if (d != EGL_NO_DISPLAY && eglInitialize(d, nullptr, nullptr)) dpy_ = d;
        }
#endif
        if (dpy_ == EGL_NO_DISPLAY) {
            EGLDisplay d = eglGetDisplay(EGL_DEFAULT_DISPLAY);
            if (d != EGL_NO_DISPLAY && eglInitialize(d, nullptr, nullptr)) dpy_ = d;
        }
        if (dpy_ == EGL_NO_DISPLAY) {
            error_ = "no EGL display (no GPU driver in this container?)";
            return false;
        }
        if (!eglBindAPI(gles() ? EGL_OPENGL_ES_API : EGL_OPENGL_API)) {
            error_ = "EGL has no OpenGL here";
            return false;
        }
        const EGLint cfg_attrs[] = {
            EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
            EGL_RENDERABLE_TYPE, gles() ? EGL_OPENGL_ES2_BIT : EGL_OPENGL_BIT,
            EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8,
            EGL_DEPTH_SIZE, 24, EGL_STENCIL_SIZE, 8,
            EGL_NONE,
        };
        EGLConfig cfg = nullptr;
        EGLint n = 0;
        if (!eglChooseConfig(dpy_, cfg_attrs, &cfg, 1, &n) || n < 1) {
            error_ = "no EGL config for OpenGL";
            return false;
        }
        const EGLint pb_attrs[] = {EGL_WIDTH, 16, EGL_HEIGHT, 16, EGL_NONE};
        surf_ = eglCreatePbufferSurface(dpy_, cfg, pb_attrs);  // NO_SURFACE is fine where surfaceless works
        int major = 0, minor = 0;
        wanted_version(&major, &minor);
        std::vector<EGLint> attrs;
        if (major > 0) {
            attrs.insert(attrs.end(), {EGL_CONTEXT_MAJOR_VERSION, major, EGL_CONTEXT_MINOR_VERSION, minor});
        }
        if (!gles()) {
            attrs.insert(attrs.end(), {EGL_CONTEXT_OPENGL_PROFILE_MASK,
                                       hw_.context_type == RETRO_HW_CONTEXT_OPENGL_CORE
                                           ? EGL_CONTEXT_OPENGL_CORE_PROFILE_BIT
                                           : EGL_CONTEXT_OPENGL_COMPATIBILITY_PROFILE_BIT});
        }
        attrs.push_back(EGL_NONE);
        ctx_ = eglCreateContext(dpy_, cfg, EGL_NO_CONTEXT, attrs.data());
        if (ctx_ == EGL_NO_CONTEXT) {
            error_ = "the GPU driver refused OpenGL " + std::to_string(major) + "." + std::to_string(minor);
            return false;
        }
        if (!eglMakeCurrent(dpy_, surf_, surf_, ctx_)) {
            error_ = "couldn't make the OpenGL context current";
            return false;
        }
        return true;
    }
#endif

    bool load_functions() {
#define SS_GL_LOAD(field, name) gl_.field = reinterpret_cast<decltype(gl_.field)>(proc(name))
        SS_GL_LOAD(GenFramebuffers, "glGenFramebuffers");
        SS_GL_LOAD(BindFramebuffer, "glBindFramebuffer");
        SS_GL_LOAD(FramebufferTexture2D, "glFramebufferTexture2D");
        SS_GL_LOAD(FramebufferRenderbuffer, "glFramebufferRenderbuffer");
        SS_GL_LOAD(CheckFramebufferStatus, "glCheckFramebufferStatus");
        SS_GL_LOAD(DeleteFramebuffers, "glDeleteFramebuffers");
        SS_GL_LOAD(GenRenderbuffers, "glGenRenderbuffers");
        SS_GL_LOAD(BindRenderbuffer, "glBindRenderbuffer");
        SS_GL_LOAD(RenderbufferStorage, "glRenderbufferStorage");
        SS_GL_LOAD(DeleteRenderbuffers, "glDeleteRenderbuffers");
        SS_GL_LOAD(BindBuffer, "glBindBuffer");
        SS_GL_LOAD(BlitFramebuffer, "glBlitFramebuffer");
#undef SS_GL_LOAD
        return gl_.GenFramebuffers && gl_.BindFramebuffer && gl_.FramebufferTexture2D &&
               gl_.FramebufferRenderbuffer && gl_.CheckFramebufferStatus && gl_.GenRenderbuffers &&
               gl_.BindRenderbuffer && gl_.RenderbufferStorage;
    }

    struct {
        PFNGLGENFRAMEBUFFERSPROC GenFramebuffers = nullptr;
        PFNGLBINDFRAMEBUFFERPROC BindFramebuffer = nullptr;
        PFNGLFRAMEBUFFERTEXTURE2DPROC FramebufferTexture2D = nullptr;
        PFNGLFRAMEBUFFERRENDERBUFFERPROC FramebufferRenderbuffer = nullptr;
        PFNGLCHECKFRAMEBUFFERSTATUSPROC CheckFramebufferStatus = nullptr;
        PFNGLDELETEFRAMEBUFFERSPROC DeleteFramebuffers = nullptr;
        PFNGLGENRENDERBUFFERSPROC GenRenderbuffers = nullptr;
        PFNGLBINDRENDERBUFFERPROC BindRenderbuffer = nullptr;
        PFNGLRENDERBUFFERSTORAGEPROC RenderbufferStorage = nullptr;
        PFNGLDELETERENDERBUFFERSPROC DeleteRenderbuffers = nullptr;
        PFNGLBINDBUFFERPROC BindBuffer = nullptr;
        PFNGLBLITFRAMEBUFFERPROC BlitFramebuffer = nullptr;
    } gl_;

    struct retro_hw_render_callback hw_{};
    GLuint fbo_ = 0, tex_ = 0, depth_ = 0;
    GLuint scale_fbo_ = 0, scale_tex_ = 0;
    unsigned scale_w_ = 0, scale_h_ = 0;
    unsigned fb_w_ = 0, fb_h_ = 0;
    std::vector<uint8_t> pixels_;
    std::string error_;
    std::string renderer_;
#if defined(_WIN32)
    HWND wnd_ = nullptr;
    HDC dc_ = nullptr;
    HGLRC ctx_ = nullptr;
#else
    EGLDisplay dpy_ = EGL_NO_DISPLAY;
    EGLContext ctx_ = EGL_NO_CONTEXT;
    EGLSurface surf_ = EGL_NO_SURFACE;
#endif
};

#else  // no OpenGL in this build (a Linux host built without EGL)

class HwGlRenderer {
public:
    static bool supports(enum retro_hw_context_type) { return false; }
    bool create(const struct retro_hw_render_callback &, unsigned, unsigned) { return false; }
    bool resize(unsigned, unsigned) { return false; }
    uintptr_t framebuffer() const { return 0; }
    bool bottom_left_origin() const { return true; }
    const std::string &error() const { return error_; }
    const std::string &renderer() const { return error_; }
    const struct retro_hw_render_callback &callback() const { return hw_; }
    bool read_frame(unsigned, unsigned, const uint8_t **, ptrdiff_t *, unsigned = 0, unsigned = 0) { return false; }
    bool will_resize_scaler(unsigned, unsigned) const { return false; }
    bool blit_to_scale_texture(unsigned, unsigned, unsigned, unsigned, unsigned *) { return false; }
    static retro_proc_address_t proc(const char *) { return nullptr; }
    void answer_windows() {}
    void make_current() {}
    void destroy() {}

private:
    struct retro_hw_render_callback hw_{};
    std::string error_ = "this game host was built without OpenGL";
};

#endif

}  // namespace soulsync
