/* SoulSync Native Emulator Host Sidecar (`soulsync-emu-host`).
 *
 * Spawned per session by the Python server (docs/design-games.md §6):
 *   - Dynamically loads a user-downloaded libretro core via dlopen() ONLY.
 *   - Runs real core emulation on a dedicated steady-clock thread.
 *   - RetroArch-style Dynamic Rate Control (±0.5% libswresample audio skew).
 *   - Tier 1 Run-Ahead gated on verified core serialization + multi-slot cap.
 *   - Handoff fencing: monotonic handoff_epoch drop + zero-input transition frame.
 *   - Single-encode H.264 4:2:0 (NVENC -> AMF -> QSV -> libx264 fallback,
 *     0 B-frames, a one-frame VBV, intra refresh in place of periodic IDRs
 *     where the encoder has it, IDRs on a receiver's PLI/FIR or a new viewer,
 *     integer pixel-art upscale) shared by:
 *       1) WebRTC H.264 + 10 ms Opus RTP + unreliable DataChannel (libdatachannel)
 *       2) fMP4/LL-HLS remux (zero video re-encode; Opus->AAC audio transcode
 *          active ONLY while watcher_count > 0).
 *   - Controlled by Python over NDJSON-RPC on stdin/stdout; raw video/audio
 *     frames NEVER cross into Python.
 *   - Picture and sound timestamped on one wall clock, with RTCP sender
 *     reports on both: a receiver can line them up, and a game running below
 *     full speed leaves gaps instead of sound drifting behind (stream_control.hpp).
 *   - The playout-delay RTP extension (0, 0) on video: every receiver renders
 *     a frame the moment it's decoded.
 *   - Each frame's input sequence echoed on the data channel ({"type":"frame",
 *     "slot","seq","rtp"}): a client times press to screen exactly.
 *   - The bitrate follows the client's loss / round-trip reports ({"type":"net"}),
 *     the configured bitrate the ceiling.
 */

#include "libretro_host.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <filesystem>
#include <fstream>
#include <functional>
#include <future>
#include <iostream>
#include <memory>
#include <map>
#include <mutex>
#include <optional>
#include <sstream>
#include <string>
#include <thread>
#include <tuple>
#include <cstdlib>
#include <utility>
#include <vector>

#include <nlohmann/json.hpp>

// ── the core loader, one shape on every server ─────────────────────────────
// a libretro core is a shared library: .so on Linux (dlopen), .dll on
// Windows (LoadLibraryW, a wide path so a library folder with any
// characters loads). Everything else in the host is portable C++17.
#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <shellapi.h>
#include <timeapi.h>
#include <fcntl.h>
#include <io.h>
namespace corelib {
inline void *open(const std::string &path) {
    int n = MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, nullptr, 0);
    std::wstring w(n > 0 ? static_cast<size_t>(n) : 0, L'\0');
    if (n > 0) MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, w.data(), n);
    // the core's own folder first, so a core's sibling DLLs resolve
    return reinterpret_cast<void *>(
        LoadLibraryExW(w.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS));
}
inline void *sym(void *h, const char *name) {
    return reinterpret_cast<void *>(GetProcAddress(reinterpret_cast<HMODULE>(h), name));
}
inline void close(void *h) { FreeLibrary(reinterpret_cast<HMODULE>(h)); }
inline std::string error() {
    DWORD code = GetLastError();
    if (code == 0) return "LoadLibrary failed";
    char *buf = nullptr;
    DWORD len = FormatMessageA(FORMAT_MESSAGE_ALLOCATE_BUFFER | FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS,
                               nullptr, code, 0, reinterpret_cast<LPSTR>(&buf), 0, nullptr);
    std::string out = len && buf ? std::string(buf, len) : "LoadLibrary failed";
    if (buf) LocalFree(buf);
    while (!out.empty() && (out.back() == '\n' || out.back() == '\r' || out.back() == ' ')) out.pop_back();
    return out + " (error " + std::to_string(code) + ")";
}
}  // namespace corelib
#else
#include <dlfcn.h>
namespace corelib {
inline void *open(const std::string &path) { return dlopen(path.c_str(), RTLD_LAZY); }
inline void *sym(void *h, const char *name) { return dlsym(h, name); }
inline void close(void *h) { dlclose(h); }
inline std::string error() {
    const char *e = dlerror();
    return e ? e : "dlopen failed";
}
}  // namespace corelib
#endif

#ifdef SOULSYNC_WITH_FFMPEG
extern "C" {
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/channel_layout.h>
#include <libavutil/hwcontext.h>
#include <libavutil/imgutils.h>
#include <libavutil/opt.h>
#include <libswresample/swresample.h>
#include <libswscale/swscale.h>
#include <opus/opus.h>
}
#endif

#ifdef SOULSYNC_WITH_WEBRTC
#include <rtc/rtc.hpp>
#endif

#include "core_options.hpp"
#include "controller_ports.hpp"
#include "game_keyboard.hpp"
#include "hw_gl.hpp"
#include "cuda_gl_interop.hpp"
#include "hw_vulkan.hpp"
#include "opus_red.hpp"
#include "viewer_queue.hpp"
#include "pixel_scale.hpp"
#include "save_files.hpp"
#include "stream_control.hpp"

using json = nlohmann::json;
namespace fs = std::filesystem;

namespace soulsync {

static constexpr int kAudioOutRate = 48000;
// the longest hole HLS's sound fills with silence; past it the playlist starts again
static constexpr int kHlsMaxSilenceSeconds = 10;
static constexpr int kOpusFrameSamples = 480;  // 10 ms @ 48 kHz (§6)

// one controller's whole state, as a client sends it
struct PadInput {
    uint32_t buttons = 0;
    std::array<int16_t, 4> axes = {0, 0, 0, 0};
    uint8_t l2 = 0;  // how far each trigger is pulled; 0 from a client that doesn't say
    uint8_t r2 = 0;
};

struct SlotInputState {
    uint32_t buttons_mask = 0;
    std::array<int16_t, 4> axes = {0, 0, 0, 0};
    uint8_t l2 = 0;
    uint8_t r2 = 0;
    uint64_t last_seq = 0;
    ShortTaps taps;
    bool bound = false;

    void let_go() {
        taps = {};
        buttons_mask = 0;
        axes = {0, 0, 0, 0};
        l2 = r2 = 0;
    }
};

struct DynamicRateControl {
    double core_fps = 60.0;
    double stream_fps = 60.0;
    double max_skew = 0.005;  // ±0.5% imperceptible pitch skew

    double compute_audio_ratio(double buffer_fill_ratio) const {
        double base = (core_fps > 1.0) ? (stream_fps / core_fps) : 1.0;
        double delta = 0.5 - std::clamp(buffer_fill_ratio, 0.0, 1.0);
        double skew = std::clamp((base - 1.0) + delta * max_skew, -max_skew, max_skew);
        return 1.0 + skew;
    }
};

struct EncodeProfile {
    // The encoder thread selects string literals, telemetry reads them concurrently.
    std::atomic<const char *> video_codec{"h264"};
    std::atomic<const char *> encoder_name{"none"};
    int idr_interval_seconds = 2;
    int b_frames = 0;
    int audio_frame_ms = 10;
    int stream_fps = 60;
    // the console's exact frame rate (59.94, 50): the video clock runs on it
    double frame_rate = 0.0;
    int scale_height = 720;
    int bitrate_kbps = 8000;
    bool high_quality = false;
};

/* ── Base64 helpers for RPC save-state transfer ────────────────────────── */

static std::string base64_encode(const uint8_t *data, size_t len) {
    static const char kTbl[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    out.reserve(((len + 2) / 3) * 4);
    for (size_t i = 0; i < len; i += 3) {
        uint32_t v = static_cast<uint32_t>(data[i]) << 16;
        if (i + 1 < len) v |= static_cast<uint32_t>(data[i + 1]) << 8;
        if (i + 2 < len) v |= static_cast<uint32_t>(data[i + 2]);
        out.push_back(kTbl[(v >> 18) & 0x3F]);
        out.push_back(kTbl[(v >> 12) & 0x3F]);
        out.push_back((i + 1 < len) ? kTbl[(v >> 6) & 0x3F] : '=');
        out.push_back((i + 2 < len) ? kTbl[v & 0x3F] : '=');
    }
    return out;
}

static std::vector<uint8_t> base64_decode(const std::string &in) {
    static const int8_t kDec[256] = {
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,62,-1,-1,-1,63,
        52,53,54,55,56,57,58,59,60,61,-1,-1,-1,-1,-1,-1,
        -1, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9,10,11,12,13,14,
        15,16,17,18,19,20,21,22,23,24,25,-1,-1,-1,-1,-1,
        -1,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,
        41,42,43,44,45,46,47,48,49,50,51,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1
    };
    std::vector<uint8_t> out;
    out.reserve((in.size() * 3) / 4);
    uint32_t buf = 0;
    int bits = 0;
    for (unsigned char c : in) {
        if (c == '=') break;
        int8_t d = kDec[c];
        if (d < 0) continue;
        buf = (buf << 6) | static_cast<uint32_t>(d);
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            out.push_back(static_cast<uint8_t>((buf >> bits) & 0xFF));
        }
    }
    return out;
}

/* ── WebRTC Bridge (libdatachannel) ────────────────────────────────────── */

// the RTCP CNAME and stream id both tracks carry (see the track setup)
// an offer's "port_range": [first, last], the published UDP ports (#2852); {0, 0} when absent or odd
static std::pair<uint16_t, uint16_t> port_range_of(const json &req) {
    const auto it = req.find("port_range");
    if (it == req.end() || !it->is_array() || it->size() != 2) return {0, 0};
    if (!(*it)[0].is_number_integer() || !(*it)[1].is_number_integer()) return {0, 0};
    const auto first = (*it)[0].get<long long>(), last = (*it)[1].get<long long>();
    if (first < 1024 || last > 65535 || last < first) return {0, 0};
    return {static_cast<uint16_t>(first), static_cast<uint16_t>(last)};
}

static constexpr const char *kStreamCname = "soulsync";
static constexpr const char *kStreamId = "soulsync-game";

// the playout-delay header extension (min = max = 0: render on decode)
static constexpr const char *kPlayoutDelayUri = "http://www.webrtc.org/experiments/rtp-hdrext/playout-delay";

#ifdef SOULSYNC_WITH_WEBRTC
// test hook only (SOULSYNC_EMU_HOST_TEST_HOOKS=1, the "test_network" command):
// drops a share of the outgoing video packets, as a lossy network would, so
// the keyframe and bitrate answers can be watched end to end
class LossInjector final : public rtc::MediaHandler {
public:
    std::atomic<int> drop_pct{0};
    void outgoing(rtc::message_vector &messages, const rtc::message_callback &) override {
        int pct = drop_pct.load();
        if (pct <= 0) return;
        messages.erase(std::remove_if(messages.begin(), messages.end(),
                                      [&](const rtc::message_ptr &m) {
                                          if (m->type == rtc::Message::Control) return false;
                                          rng_ = rng_ * 1664525u + 1013904223u;
                                          return static_cast<int>((rng_ >> 8) % 100u) < pct;
                                      }),
                       messages.end());
    }

private:
    uint32_t rng_ = 0x9e3779b9u;
};

// test hook only: a link after the NACK responder (its loss NACK repairs, as
// wifi's), with an optional bandwidth (a 400 kbps mobile link): packets wait
// their turn on the wire and are dropped past `queue_ms_max` of queue. the
// held ones go out from a worker thread at their time
class LinkEmulator final : public rtc::MediaHandler {
public:
    std::atomic<int> loss_pct{0};
    std::atomic<int> rate_kbps{0};
    std::atomic<int> queue_ms_max{300};

    ~LinkEmulator() override {
        {
            std::lock_guard<std::mutex> lk(mu_);
            stop_ = true;
        }
        cv_.notify_all();
        if (worker_.joinable()) worker_.join();
    }

    void outgoing(rtc::message_vector &messages, const rtc::message_callback &send) override {
        const int pct = loss_pct.load();
        const int kbps = rate_kbps.load();
        std::lock_guard<std::mutex> lk(mu_);
        if (pct <= 0 && kbps <= 0 && q_.empty()) return;
        auto now = std::chrono::steady_clock::now();
        rtc::message_vector keep;
        for (auto &m : messages) {
            if (m->type == rtc::Message::Control) {
                keep.push_back(m);
                continue;
            }
            rng_ = rng_ * 1664525u + 1013904223u;
            if (pct > 0 && static_cast<int>((rng_ >> 8) % 100u) < pct) continue;
            if (kbps <= 0 && q_.empty()) {
                keep.push_back(m);
                continue;
            }
            auto start = std::max(now, free_at_);
            if (start - now > std::chrono::milliseconds(queue_ms_max.load())) {
                dropped_++;
                continue;
            }
            auto tx = std::chrono::microseconds(kbps > 0 ? static_cast<int64_t>(m->size()) * 8 * 1000 / kbps : 0);
            free_at_ = start + tx;
            q_.push_back({free_at_, m, send});
        }
        messages.swap(keep);
        if (!q_.empty() && !worker_.joinable()) worker_ = std::thread([this]() { run(); });
        cv_.notify_one();
    }

    // how long a packet sent now would wait on the link (ms)
    double queue_ms() const {
        std::lock_guard<std::mutex> lk(mu_);
        auto wait = free_at_ - std::chrono::steady_clock::now();
        return std::max(0.0, std::chrono::duration<double, std::milli>(wait).count());
    }
    uint64_t dropped() const { return dropped_.load(); }

private:
    struct Held {
        std::chrono::steady_clock::time_point at;
        rtc::message_ptr message;
        rtc::message_callback send;
    };

    void run() {
        std::unique_lock<std::mutex> lk(mu_);
        while (!stop_) {
            if (q_.empty()) {
                cv_.wait(lk);
                continue;
            }
            auto at = q_.front().at;
            if (std::chrono::steady_clock::now() < at) {
                cv_.wait_until(lk, at);
                continue;
            }
            Held h = std::move(q_.front());
            q_.pop_front();
            lk.unlock();
            if (h.send) h.send(h.message);
            lk.lock();
        }
    }

    mutable std::mutex mu_;
    std::condition_variable cv_;
    std::deque<Held> q_;
    std::thread worker_;
    bool stop_ = false;
    std::chrono::steady_clock::time_point free_at_{};
    std::atomic<uint64_t> dropped_{0};
    uint32_t rng_ = 0x2545f491u;
};
#endif

class WebRtcBridge {
public:
    using InputHandler = std::function<void(int slot, const PadInput &pad, uint64_t seq, uint64_t epoch)>;
    // a receiver report off the data channel ({"type":"net",...})
    using NetHandler = std::function<void(double loss_pct, double rtt_ms, double recv_kbps, double jitter_ms, Delivery delivery)>;
    // a key ({"type":"key","vk":..,"down":..,"mods":..}), or vk 0: the player
    // opened a keyboard, or closed it ({"type":"keyboard","open":..})
    using KeyHandler = std::function<void(int vk, bool down, int mods)>;
    void set_allow_hevc(bool allow) { allow_hevc_.store(allow); }
    bool allow_hevc() const { return allow_hevc_.load(); }
    bool offers_hevc() const { return offers_hevc_.load(); }
    bool pixel_scale() const { return pixel_scale_.load(); }

    void set_input_handler(InputHandler fn) {
        std::lock_guard<std::mutex> lk(mu_);
        input_handler_ = std::move(fn);
    }
    void set_net_handler(NetHandler fn) {
        std::lock_guard<std::mutex> lk(mu_);
        net_handler_ = std::move(fn);
    }
    void set_key_handler(KeyHandler fn) {
        std::lock_guard<std::mutex> lk(mu_);
        key_handler_ = std::move(fn);
    }
    // a receiver's PLI / FIR, or a new viewer: the encoder's next frame a keyframe
    void request_viewer_refresh() {
        std::function<void()> fn;
        {
            std::lock_guard<std::mutex> lk(mu_);
            fn = keyframe_handler_;
        }
        if (fn) fn();
    }
    void set_keyframe_handler(std::function<void()> fn) {
        std::lock_guard<std::mutex> lk(mu_);
        keyframe_handler_ = std::move(fn);
    }
    // a new peer's video track opened: what the host knew of the last link is stale
    void set_open_handler(std::function<void()> fn) {
        std::lock_guard<std::mutex> lk(mu_);
        open_handler_ = std::move(fn);
    }
    void set_test_drop_pct(int pct) {
#ifdef SOULSYNC_WITH_WEBRTC
        test_drop_pct_.store(std::clamp(pct, 0, 100));
        std::lock_guard<std::mutex> lk(mu_);
        if (loss_) loss_->drop_pct.store(test_drop_pct_.load());
#else
        (void)pct;
#endif
    }
    void set_test_audio_drop_pct(int pct) {
#ifdef SOULSYNC_WITH_WEBRTC
        test_audio_drop_pct_.store(std::clamp(pct, 0, 100));
        std::lock_guard<std::mutex> lk(mu_);
        if (audio_loss_) audio_loss_->drop_pct.store(test_audio_drop_pct_.load());
#else
        (void)pct;
#endif
    }
    // every sound packet with the one before it (opus_red.hpp), to every
    // connection that takes it: off while the link is too slow for it
    static void set_sound_twice(bool on) { sound_twice_.store(on, std::memory_order_relaxed); }
    // test hook: the link after the NACK responder (repairable loss, a bandwidth)
    void set_test_link(int loss_pct, int rate_kbps) {
#ifdef SOULSYNC_WITH_WEBRTC
        test_link_loss_.store(std::clamp(loss_pct, 0, 100));
        test_link_kbps_.store(std::max(0, rate_kbps));
        std::lock_guard<std::mutex> lk(mu_);
        if (link_) link_->loss_pct.store(test_link_loss_.load());
        if (shaper_) shaper_->rate_kbps.store(test_link_kbps_.load());
#else
        (void)loss_pct; (void)rate_kbps;
#endif
    }
    // test hook: the emulated link's queue, which a real link's round trip would show
    double test_link_queue_ms() const {
#ifdef SOULSYNC_WITH_WEBRTC
        std::lock_guard<std::mutex> lk(mu_);
        return shaper_ ? shaper_->queue_ms() : 0.0;
#else
        return 0.0;
#endif
    }

    bool is_available() const {
#ifdef SOULSYNC_WITH_WEBRTC
        return true;
#else
        return false;
#endif
    }

    // audio_sync false: the sound in a stream of its own (its own msid), so a
    // receiver never holds the picture back to line the sound up (the Android
    // app: its audio layer reports a fixed 75 ms guess to WebRTC's sync)
    // port_range: the published UDP ports to stream from ({0, 0}: any), so a
    // container in Docker's bridge network can map them (#2852)
    json handle_offer(const std::string &sdp, const std::string &type,
                      const json &ice_servers, bool audio_sync = true, bool native_sync = false,
                      std::pair<uint16_t, uint16_t> port_range = {0, 0}, bool pixel_scale = false,
                      std::shared_ptr<soulsync_stream::RefreshGate> gate = {}) {
#ifndef SOULSYNC_WITH_WEBRTC
        (void)sdp; (void)type; (void)ice_servers; (void)audio_sync; (void)native_sync; (void)port_range; (void)pixel_scale; (void)gate;
        return {{"ok", false}, {"error", "built without libdatachannel WebRTC support"}};
#else
        std::unique_lock<std::mutex> lk(mu_);
        close_locked();
        pixel_scale_.store(pixel_scale);
        // Native sync keeps packet pacing but lets WebRTC align video to audio.
        pace_audio_ = !audio_sync || native_sync;
        audio_stream_id_ = audio_sync ? std::string(kStreamId) : std::string(kStreamId) + "-audio";

        rtc::Configuration cfg;
        if (port_range.first >= 1024 && port_range.second >= port_range.first) {
            cfg.portRangeBegin = port_range.first;
            cfg.portRangeEnd = port_range.second;
        }
        bool has_turn = false;
        if (ice_servers.is_array()) {
            for (const auto &entry : ice_servers) {
                if (!entry.is_object()) continue;
                std::vector<std::string> urls;
                if (entry.contains("urls")) {
                    if (entry["urls"].is_string()) {
                        urls.push_back(entry["urls"].get<std::string>());
                    } else if (entry["urls"].is_array()) {
                        for (const auto &u : entry["urls"]) {
                            if (u.is_string()) urls.push_back(u.get<std::string>());
                        }
                    }
                }
                std::string user = entry.value("username", "");
                std::string cred = entry.value("credential", "");
                for (const auto &u : urls) {
                    if (u.rfind("turn:", 0) == 0 || u.rfind("turns:", 0) == 0) has_turn = true;
                    try {
                        rtc::IceServer srv(u);
                        if (!user.empty()) srv.username = user;
                        if (!cred.empty()) srv.password = cred;
                        cfg.iceServers.push_back(srv);
                    } catch (const std::exception &ex) {
                        std::cerr << "[emu_host] ignoring ICE server " << u << ": " << ex.what() << "\n";
                    }
                }
            }
        }

        auto gathered = std::make_shared<std::atomic<bool>>(false);
        auto cv = std::make_shared<std::condition_variable>();
        auto gmu = std::make_shared<std::mutex>();

        pc_ = std::make_shared<rtc::PeerConnection>(cfg);
        pc_->onGatheringStateChange([gathered, cv, gmu](rtc::PeerConnection::GatheringState st) {
            if (st == rtc::PeerConnection::GatheringState::Complete) {
                std::lock_guard<std::mutex> glk(*gmu);
                gathered->store(true);
                cv->notify_all();
            }
        });

        // A watch peer never receives an input or rate-control callback.
        // The handlers are set once, before any peer: a peer keeps copies, so
        // an input neither copies one nor waits for the bridge's lock (a frame
        // being sent held it, and the press waited for the picture)
        if (input_handler_) pc_->onDataChannel([this, owner = std::weak_ptr<rtc::PeerConnection>(pc_),
                                                input = input_handler_, keys = key_handler_,
                                                net = net_handler_](std::shared_ptr<rtc::DataChannel> dc) {
            uint64_t mine = 0;
            {
                std::lock_guard<std::mutex> dlk(mu_);
                if (!pc_ || owner.lock() != pc_) return;
                input_dc_ = dc;
                mine = ++input_channels_;
                input_live_.store(mine);
            }
            auto last_press = std::make_shared<uint64_t>(0);
            auto history = std::make_shared<PadHistory>();
            auto rate = std::make_shared<VideoRate>();
            dc->onMessage([this, mine, input, keys, net, last_press, rate, history](auto data) {
                // a channel that was replaced, or whose peer is closed, has no say
                if (input_live_.load(std::memory_order_acquire) != mine) return;
                // Fast path: the compact binary input snapshot (no JSON parsing)
                if (std::holds_alternative<rtc::binary>(data)) {
                    const auto &bin = std::get<rtc::binary>(data);
                    history->receive(reinterpret_cast<const uint8_t *>(bin.data()), bin.size(), [&](const BinaryInputPacket &pkt) {
                        input(pkt.slot, PadInput{pkt.buttons, pkt.axes, pkt.l2, pkt.r2}, pkt.seq, pkt.epoch);
                    });
                    return;
                }
                if (!std::holds_alternative<std::string>(data)) return;
                const auto &msg = std::get<std::string>(data);
                try {
                    json parsed = json::parse(msg);
                    const std::string kind = parsed.value("type", "");
                    if (kind == "video_refresh") {
                        request_viewer_refresh();
                        return;
                    }
                    if (kind == "net") {
                        if (parsed.value("probe_video", false))
                            tell_client(json{{"type", "video_progress"}, {"frames", rtp_video_packets_.load()}}.dump().c_str());
                        if (net) {
                            const double now = std::chrono::duration<double>(
                                std::chrono::steady_clock::now().time_since_epoch()).count();
                            const auto sent = rate->sample(video_payload_bytes_.load(std::memory_order_relaxed), now);
                            net(parsed.value("loss_pct", 0.0), parsed.value("rtt_ms", 0.0),
                                parsed.value("recv_kbps", 0.0), parsed.value("jitter_ms", 0.0),
                                {sent, parsed.value("video_buffer_ms", 0.0)});
                        }
                        return;
                    }
                    const auto press = [&](const json &p) {
                        if (!keys) return;
                        const std::string what = p.value("type", "");
                        if (what == "keyboard") keys(0, p.value("open", true), 0);
                        else if (const int vk = p.value("vk", 0); what == "key" && vk > 0)
                            keys(vk, p.value("down", false), p.value("mods", 0));
                    };
                    if (kind == "presses") {
                        // the last few, oldest first, numbered from 1: one that was
                        // lost comes with the next, and none counts twice
                        for (const json &p : parsed.at("log")) {
                            const uint64_t n = p.at("n").get<uint64_t>();
                            if (n <= *last_press) continue;
                            *last_press = n;
                            press(p);
                        }
                        return;
                    }
                    if (kind == "key" || kind == "keyboard") return press(parsed);
                    if (!kind.empty()) return;  // something newer than this host: not a controller at rest
                    PadInput pad;
                    pad.buttons = parsed.value("buttons_mask", parsed.value("buttons", 0u));
                    if (parsed.contains("axes") && parsed["axes"].is_array()) {
                        for (size_t i = 0; i < 4 && i < parsed["axes"].size(); ++i) {
                            pad.axes[i] = static_cast<int16_t>(std::clamp(parsed["axes"][i].get<int>(), -32767, 32767));
                        }
                    }
                    input(parsed.value("slot", 1), pad, parsed.value("seq", 0ULL), parsed.value("epoch", 1ULL));
                } catch (...) {
                    // Drop malformed unreliable datagram.
                }
            });
        });

        // Answerer flow: attach H.264 + Opus RTP packetizers onto the browser's
        // negotiated recvonly transceivers via onTrack before setRemoteDescription(offer).
        pc_->onTrack([this, gate, native_sync, owner = std::weak_ptr<rtc::PeerConnection>(pc_), audio_id = audio_stream_id_](std::shared_ptr<rtc::Track> track) {
            auto desc = track->description();
            if (desc.type() == "video") {
                int h264_pt = -1;
                int h265_pt = -1;
                for (int payload_type : desc.payloadTypes()) {
                    const auto *rm = desc.rtpMap(payload_type);
                    if (!rm) continue;
                    if (h265_pt < 0 && (rm->format == "H265" || rm->format == "h265" || rm->format == "HEVC" || rm->format == "hevc")) {
                        h265_pt = payload_type;
                    } else if (h264_pt < 0 && (rm->format == "H264" || rm->format == "h264")) {
                        h264_pt = payload_type;
                    }
                }
                if (h264_pt < 0) h264_pt = 96;
                constexpr uint32_t kVideoSsrc = 4201;
                // one CNAME and one stream for picture and sound: a browser only
                // lines up tracks that share both (with the sender reports below);
                // two names played them apart, the sound behind the picture
                desc.addSSRC(kVideoSsrc, std::string(kStreamCname), std::string(kStreamId), "video");
                track->setDescription(desc);

                std::shared_ptr<LossInjector> loss;
                std::shared_ptr<LinkEmulator> shaper;
                std::shared_ptr<LinkEmulator> link;
                const auto on_pli = [this, owner, gate]() {
                    std::function<void()> kf;
                    {
                        std::lock_guard<std::mutex> hlk(mu_);
                        if (!pc_ || owner.lock() != pc_) return;
                        pli_received_++;
                        if (gate && !gate->allow()) return;
                        kf = keyframe_handler_;
                    }
                    if (kf) kf();
                };
                auto make_chain = [&](int pt, bool is_hevc, bool attach_hooks)
                    -> std::tuple<std::shared_ptr<rtc::MediaHandler>,
                                  std::shared_ptr<rtc::RtpPacketizationConfig>,
                                  std::shared_ptr<rtc::RtcpSrReporter>> {
                    auto cfg = std::make_shared<rtc::RtpPacketizationConfig>(
                        kVideoSsrc, kStreamCname, static_cast<uint8_t>(pt),
                        rtc::H264RtpPacketizer::defaultClockRate);
                    for (int id : desc.extIds()) {
                        const auto *ext = desc.extMap(id);
                        if (!native_sync && ext && ext->uri == kPlayoutDelayUri && id > 0 && id < 15) {
                            cfg->playoutDelayId = static_cast<uint8_t>(id);
                            cfg->playoutDelayMin = 0;
                            cfg->playoutDelayMax = 0;
                        }
                    }
                    std::shared_ptr<rtc::MediaHandler> pkt;
                    if (is_hevc) {
                        pkt = std::make_shared<rtc::H265RtpPacketizer>(
                            rtc::NalUnit::Separator::StartSequence, cfg);
                    } else {
                        pkt = std::make_shared<rtc::H264RtpPacketizer>(
                            rtc::NalUnit::Separator::StartSequence, cfg);
                    }
                    auto sr = std::make_shared<rtc::RtcpSrReporter>(cfg);
                    pkt->addToChain(sr);
                    if (attach_hooks && test_hooks()) {
                        loss = std::make_shared<LossInjector>();
                        loss->drop_pct.store(test_drop_pct_.load());
                        pkt->addToChain(loss);
                        shaper = std::make_shared<LinkEmulator>();
                        shaper->rate_kbps.store(test_link_kbps_.load());
                        pkt->addToChain(shaper);
                    }
                    // the packets of the last third of a second at 25 Mbps, to
                    // send again: the default 512 were gone before an ask came
                    // back over a slow link
                    pkt->addToChain(std::make_shared<rtc::RtcpNackResponder>(1024));
                    pkt->addToChain(std::make_shared<rtc::PliHandler>(on_pli));
                    if (attach_hooks && test_hooks()) {
                        link = std::make_shared<LinkEmulator>();
                        link->loss_pct.store(test_link_loss_.load());
                        pkt->addToChain(link);
                    }
                    return {pkt, cfg, sr};
                };

                // Always build H.264 handler; also build H.265 handler when peer
                // offered H.265 and HEVC is allowed, so mixed-codec sessions can
                // switch seamlessly between H.265 and H.264 on the same open track.
                auto [h264_pkt, h264_cfg, h264_sr] = make_chain(h264_pt, false, true);
                std::shared_ptr<rtc::MediaHandler> h265_pkt;
                std::shared_ptr<rtc::RtpPacketizationConfig> h265_cfg;
                std::shared_ptr<rtc::RtcpSrReporter> h265_sr;
                const bool start_hevc = allow_hevc_.load() && h265_pt >= 0;
                if (start_hevc) {
                    std::tie(h265_pkt, h265_cfg, h265_sr) = make_chain(h265_pt, true, false);
                    if (h264_cfg && h265_cfg) {
                        h265_cfg->sequenceNumber = h264_cfg->sequenceNumber;
                        h265_cfg->startTimestamp = h264_cfg->startTimestamp;
                        h265_cfg->timestamp = h264_cfg->timestamp;
                    }
                }
                track->setMediaHandler(start_hevc ? h265_pkt : h264_pkt);
                // a new viewer starts on a keyframe, not the next refresh wave
                track->onOpen([this, owner]() {
                    std::function<void()> kf, opened;
                    {
                        std::lock_guard<std::mutex> olk(mu_);
                        if (!pc_ || owner.lock() != pc_) return;
                        opened_at_ = std::chrono::steady_clock::now();
                        last_video_sr_ = last_audio_sr_ = {};
                        kf = keyframe_handler_;
                        opened = open_handler_;
                    }
                    if (opened) opened();
                    if (kf) kf();
                });
                std::lock_guard<std::mutex> tlk(mu_);
                if (!pc_ || owner.lock() != pc_) return;
                offers_hevc_.store(h265_pt >= 0);
                video_track_ = track;
                h264_pkt_ = h264_pkt;
                h264_cfg_ = h264_cfg;
                h264_sr_ = h264_sr;
                h265_pkt_ = h265_pkt;
                h265_cfg_ = h265_cfg;
                h265_sr_ = h265_sr;
                active_hevc_ = start_hevc;
                video_rtp_cfg_ = start_hevc ? h265_cfg : h264_cfg;
                video_sr_ = start_hevc ? h265_sr : h264_sr;
                loss_ = loss;
                link_ = link;
                shaper_ = shaper;
                playout_delay_ext_ = video_rtp_cfg_->playoutDelayId != 0;
            } else if (desc.type() == "audio") {
                int pt = -1;
                int red_pt = -1;
                for (int payload_type : desc.payloadTypes()) {
                    const auto *rm = desc.rtpMap(payload_type);
                    if (!rm) continue;
                    if (pt < 0 && (rm->format == "opus" || rm->format == "OPUS")) pt = payload_type;
                    if (red_pt < 0 && rm->format == "red" && rm->clockRate == 48000) red_pt = payload_type;
                }
                if (pt < 0) {
                    pt = 111;
                    red_pt = -1;
                }
                constexpr uint32_t kAudioSsrc = 4202;
                desc.addSSRC(kAudioSsrc, std::string(kStreamCname), audio_id, "audio");
                track->setDescription(desc);
                auto cfg = std::make_shared<rtc::RtpPacketizationConfig>(
                    kAudioSsrc, kStreamCname, static_cast<uint8_t>(red_pt >= 0 ? red_pt : pt),
                    rtc::OpusRtpPacketizer::DefaultClockRate);
                auto opus_pkt = std::make_shared<rtc::OpusRtpPacketizer>(cfg);
                auto sr = std::make_shared<rtc::RtcpSrReporter>(cfg);
                opus_pkt->addToChain(sr);
                auto audio_loss = std::make_shared<LossInjector>();
                audio_loss->drop_pct.store(test_audio_drop_pct_.load());
                opus_pkt->addToChain(audio_loss);
                track->setMediaHandler(opus_pkt);
                std::lock_guard<std::mutex> tlk(mu_);
                if (!pc_ || owner.lock() != pc_) return;
                audio_track_ = track;
                audio_rtp_cfg_ = cfg;
                audio_sr_ = sr;
                audio_loss_ = audio_loss;
                audio_red_ = red_pt >= 0;
                opus_pt_ = static_cast<uint8_t>(pt);
                red_.reset();
            }
        });

        auto pc_local = pc_;
        lk.unlock();

        try {
            pc_local->setRemoteDescription(rtc::Description(sdp, type));
        } catch (const std::exception &ex) {
            lk.lock();
            close_locked();
            return {{"ok", false}, {"error", std::string("invalid offer SDP: ") + ex.what()}};
        }

        {
            std::unique_lock<std::mutex> glk(*gmu);
            const auto wait_ms = has_turn ? std::chrono::milliseconds(3500) : std::chrono::milliseconds(1500);
            cv->wait_for(glk, wait_ms, [&]() { return gathered->load(); });
        }
        lk.lock();
        if (pc_ != pc_local || !pc_->localDescription().has_value()) {
            return {{"ok", false}, {"error", "failed to generate local SDP answer"}};
        }
        auto local = pc_->localDescription().value();
        return {
            {"ok", true},
            {"sdp", local.generateSdp()},
            {"type", local.typeString()},
            // the newest input this host reads (2: how far each trigger is
            // pulled, 3: numbered presses, 4: pad history). a player's page sends the
            // first kind without it
            {"input_version", 4},
        };
#endif
    }

    json add_ice_candidate(const std::string &candidate, const std::string &mid) {
#ifndef SOULSYNC_WITH_WEBRTC
        (void)candidate; (void)mid;
        return {{"ok", false}, {"error", "built without libdatachannel WebRTC support"}};
#else
        std::lock_guard<std::mutex> lk(mu_);
        if (!pc_) return {{"ok", false}, {"error", "no active peer connection"}};
        try {
            if (!candidate.empty()) {
                pc_->addRemoteCandidate(rtc::Candidate(candidate, mid));
            }
            return {{"ok", true}};
        } catch (const std::exception &ex) {
            return {{"ok", false}, {"error", ex.what()}};
        }
#endif
    }

    // The bridge's lock is held to look things up, never while a frame's
    // packets go out: a 1080p frame is a hundred of them, and the sound, the
    // rumble and the emulation thread waited behind each one
    bool send_h264(const uint8_t *data, size_t size, uint32_t pts_90khz, bool is_hevc = false) {
#ifdef SOULSYNC_WITH_WEBRTC
        std::lock_guard<std::mutex> one_at_a_time(video_send_mu_);
        std::unique_lock<std::mutex> lk(mu_);
        if (!video_track_ || !video_track_->isOpen()) return false;
        if (is_hevc != active_hevc_) {
            std::shared_ptr<rtc::MediaHandler> next_pkt;
            std::shared_ptr<rtc::RtpPacketizationConfig> next_cfg;
            std::shared_ptr<rtc::RtcpSrReporter> next_sr;
            if (is_hevc && h265_pkt_ && h265_cfg_) {
                next_pkt = h265_pkt_;
                next_cfg = h265_cfg_;
                next_sr = h265_sr_;
            } else if (!is_hevc && h264_pkt_ && h264_cfg_) {
                next_pkt = h264_pkt_;
                next_cfg = h264_cfg_;
                next_sr = h264_sr_;
            } else {
                return false;
            }
            if (video_rtp_cfg_) {
                // Keep RTP sequence number and timestamp base continuous across
                // H.264 <-> H.265 swaps on the shared SSRC so decoders don't
                // mistake the swap for packet loss.
                next_cfg->sequenceNumber = video_rtp_cfg_->sequenceNumber;
                next_cfg->startTimestamp = video_rtp_cfg_->startTimestamp;
                next_cfg->timestamp = video_rtp_cfg_->timestamp;
            }
            video_track_->setMediaHandler(next_pkt);
            video_rtp_cfg_ = next_cfg;
            video_sr_ = next_sr;
            active_hevc_ = is_hevc;
        }
        if (!video_rtp_cfg_) return false;
        video_rtp_cfg_->timestamp = pts_90khz;
        maybe_report_locked(video_sr_, last_video_sr_);
        const auto track = video_track_;
        lk.unlock();
        try {
            track->send(reinterpret_cast<const std::byte *>(data), size);
            video_payload_bytes_.fetch_add(size, std::memory_order_relaxed);
            rtp_video_packets_++;
            return true;
        } catch (...) {
            // closed while it was being sent
        }
#else
        (void)data; (void)size; (void)pts_90khz; (void)is_hevc;
#endif
        return false;
    }

    void send_opus(const uint8_t *data, size_t size, uint32_t pts_48khz) {
#ifdef SOULSYNC_WITH_WEBRTC
        std::unique_lock<std::mutex> lk(mu_);
        if (!audio_track_ || !audio_track_->isOpen() || !audio_rtp_cfg_) return;
        if (!pace_audio_) {
            transmit_opus(lk, data, size, pts_48khz);
            return;
        }
        if (!audio_worker_.joinable()) audio_worker_ = std::thread([this] { audio_loop(); });
        const auto now = OpusPacer::Clock::now();
        // Bound both memory and work after a stalled sender.
        if (pending_audio_.size() >= 6) {
            pending_audio_.pop_front();
            ++expired_audio_;
        }
        pending_audio_.push_back({pacer_.schedule(pts_48khz, now), pts_48khz, {data, data + size}});
        audio_cv_.notify_one();
#else
        (void)data; (void)size; (void)pts_48khz;
#endif
    }

    void send_rumble(int slot, float strong, float weak) {
#ifdef SOULSYNC_WITH_WEBRTC
        char msg[96];
        std::snprintf(msg, sizeof(msg), "{\"type\":\"rumble\",\"slot\":%d,\"strong\":%.4f,\"weak\":%.4f}", slot,
                      static_cast<double>(strong), static_cast<double>(weak));
        tell_client(msg);
#else
        (void)slot; (void)strong; (void)weak;
#endif
    }

    // the frame carrying a slot's input seq went out with this RTP timestamp:
    // the client times its press from sending seq to showing that frame
    void send_frame_ack(int slot, uint64_t seq, uint32_t rtp_ts) {
#ifdef SOULSYNC_WITH_WEBRTC
        char msg[96];
        std::snprintf(msg, sizeof(msg), "{\"type\":\"frame\",\"slot\":%d,\"seq\":%llu,\"rtp\":%u}", slot,
                      static_cast<unsigned long long>(seq), rtp_ts);
        if (tell_client(msg)) frame_acks_++;
#else
        (void)slot; (void)seq; (void)rtp_ts;
#endif
    }

    bool connected() const {
#ifdef SOULSYNC_WITH_WEBRTC
        std::lock_guard<std::mutex> lk(mu_);
        return video_track_ && video_track_->isOpen();
#else
        return false;
#endif
    }

    uint64_t rtp_video_packets() const { return rtp_video_packets_.load(); }
    uint64_t rtp_audio_packets() const { return rtp_audio_packets_.load(); }
    uint64_t sender_reports() const { return sender_reports_.load(); }
    uint64_t pli_received() const { return pli_received_.load(); }
    uint64_t frame_acks() const { return frame_acks_.load(); }
    bool playout_delay_ext() const {
        std::lock_guard<std::mutex> lk(mu_);
        return playout_delay_ext_;
    }

    static bool test_hooks() {
        const char *v = std::getenv("SOULSYNC_EMU_HOST_TEST_HOOKS");
        return v && v[0] == '1';
    }

    void close() {
        std::lock_guard<std::mutex> lk(mu_);
        close_locked();
    }

    uint64_t expired_audio() const { return expired_audio_.load(); }

    ~WebRtcBridge() {
#ifdef SOULSYNC_WITH_WEBRTC
        {
            std::lock_guard<std::mutex> lk(mu_);
            stopping_audio_ = true;
        }
        audio_cv_.notify_one();
        if (audio_worker_.joinable()) audio_worker_.join();
#endif
        close();
    }

private:
#ifdef SOULSYNC_WITH_WEBRTC
    // a line to the client on its input channel. false: nobody's there
    bool tell_client(const char *msg) {
        std::shared_ptr<rtc::DataChannel> dc;
        {
            std::lock_guard<std::mutex> lk(mu_);
            dc = input_dc_;
        }
        try {
            return dc && dc->isOpen() && dc->send(std::string(msg));
        } catch (...) {
            return false;  // closed meanwhile
        }
    }

    // an RTCP sender report on each track, from the one wall clock (libdatachannel
    // stamps NTP now against the RTP timestamp being sent). without them a
    // receiver can't line the sound up with the picture at all: libdatachannel
    // 0.22 sends one only when asked, and nothing ever asked. every 250 ms for
    // the first 3 s (a receiver needs two to start), then once a second
    void maybe_report_locked(const std::shared_ptr<rtc::RtcpSrReporter> &sr,
                             std::chrono::steady_clock::time_point &last) {
        if (!sr) return;
        auto now = std::chrono::steady_clock::now();
        auto every = now - opened_at_ < std::chrono::seconds(3) ? std::chrono::milliseconds(250)
                                                                : std::chrono::milliseconds(1000);
        if (last.time_since_epoch().count() != 0 && now - last < every) return;
        last = now;
        sr->setNeedsToReport();
        sender_reports_++;
    }
#endif

    std::atomic<uint64_t> expired_audio_{0};
#ifdef SOULSYNC_WITH_WEBRTC
    struct PendingAudio {
        OpusPacer::Time due;
        uint32_t stamp;
        std::vector<uint8_t> bytes;
    };
    std::deque<PendingAudio> pending_audio_;
    OpusPacer pacer_;
    std::condition_variable audio_cv_;
    std::thread audio_worker_;
    bool stopping_audio_ = false;
    bool pace_audio_ = false;

    // lets go of `lk` (mu_) while the packet goes out, and leaves it unlocked
    void transmit_opus(std::unique_lock<std::mutex> &lk, const uint8_t *data, size_t size, uint32_t stamp) {
        audio_rtp_cfg_->timestamp = stamp;
        maybe_report_locked(audio_sr_, last_audio_sr_);
        const auto track = audio_track_;
        std::vector<uint8_t> pair;
        if (audio_red_) {
            pair = red_.pack(data, size, stamp, opus_pt_, sound_twice_.load(std::memory_order_relaxed));
            data = pair.data();
            size = pair.size();
        }
        lk.unlock();
        try {
            track->send(reinterpret_cast<const std::byte *>(data), size);
            rtp_audio_packets_++;
        } catch (...) {
            // closed while it was being sent
        }
    }

    void audio_loop() {
        std::unique_lock<std::mutex> lk(mu_);
        while (!stopping_audio_) {
            if (pending_audio_.empty()) {
                audio_cv_.wait(lk);
                continue;
            }
            const auto due = pending_audio_.front().due;
            const auto now = OpusPacer::Clock::now();
            if (now < due) {
                audio_cv_.wait_until(lk, due);
                continue;
            }
            auto packet = std::move(pending_audio_.front());
            pending_audio_.pop_front();
            if (now - due > std::chrono::milliseconds(40)) {
                ++expired_audio_;
                continue;
            }
            if (audio_track_ && audio_track_->isOpen() && audio_rtp_cfg_) {
                transmit_opus(lk, packet.bytes.data(), packet.bytes.size(), packet.stamp);
                lk.lock();
            }
        }
    }
#endif

    void close_locked() {
#ifdef SOULSYNC_WITH_WEBRTC
        input_live_.store(0);  // nothing the old channel still delivers counts
        pending_audio_.clear();
        pacer_ = OpusPacer{};
        audio_cv_.notify_one();
        if (input_dc_) { input_dc_->close(); input_dc_.reset(); }
        if (video_track_) { video_track_->close(); video_track_.reset(); }
        if (audio_track_) { audio_track_->close(); audio_track_.reset(); }
        if (pc_) { pc_->close(); pc_.reset(); }
        video_rtp_cfg_.reset();
        audio_rtp_cfg_.reset();
        video_sr_.reset();
        audio_sr_.reset();
        h264_pkt_.reset();
        h264_cfg_.reset();
        h264_sr_.reset();
        h265_pkt_.reset();
        h265_cfg_.reset();
        h265_sr_.reset();
        loss_.reset();
        audio_loss_.reset();
        link_.reset();
        shaper_.reset();
        active_hevc_ = false;
        playout_delay_ext_ = false;
        offers_hevc_.store(false);
        pixel_scale_.store(false);
#endif
    }

    mutable std::mutex mu_;
    std::mutex video_send_mu_;  // before mu_: one frame's packets at a time
    uint64_t input_channels_ = 0;
    std::atomic<uint64_t> input_live_{0};  // which input channel counts; 0: none
    InputHandler input_handler_;
    KeyHandler key_handler_;
    NetHandler net_handler_;
    std::function<void()> keyframe_handler_;
    std::function<void()> open_handler_;
    std::atomic<uint64_t> video_payload_bytes_{0};
    std::atomic<uint64_t> rtp_video_packets_{0};
    std::atomic<uint64_t> rtp_audio_packets_{0};
    std::atomic<uint64_t> sender_reports_{0};
    std::atomic<uint64_t> pli_received_{0};
    std::atomic<uint64_t> frame_acks_{0};
    std::atomic<int> test_drop_pct_{0};
    std::atomic<int> test_audio_drop_pct_{0};
    static inline std::atomic<bool> sound_twice_{true};
    std::atomic<int> test_link_loss_{0};
    std::atomic<int> test_link_kbps_{0};
    std::atomic<bool> allow_hevc_{false};
    std::atomic<bool> offers_hevc_{false};
    std::atomic<bool> pixel_scale_{false};
    bool active_hevc_ = false;
    bool playout_delay_ext_ = false;
    std::string audio_stream_id_ = kStreamId;
#ifdef SOULSYNC_WITH_WEBRTC
    std::shared_ptr<rtc::RtcpSrReporter> video_sr_;
    std::shared_ptr<rtc::RtcpSrReporter> audio_sr_;
    std::shared_ptr<rtc::MediaHandler> h264_pkt_;
    std::shared_ptr<rtc::RtpPacketizationConfig> h264_cfg_;
    std::shared_ptr<rtc::RtcpSrReporter> h264_sr_;
    std::shared_ptr<rtc::MediaHandler> h265_pkt_;
    std::shared_ptr<rtc::RtpPacketizationConfig> h265_cfg_;
    std::shared_ptr<rtc::RtcpSrReporter> h265_sr_;
    std::shared_ptr<LossInjector> loss_;
    std::shared_ptr<LossInjector> audio_loss_;
    OpusRed red_;
    bool audio_red_ = false;
    uint8_t opus_pt_ = 111;
    std::shared_ptr<LinkEmulator> link_;
    std::shared_ptr<LinkEmulator> shaper_;
    std::chrono::steady_clock::time_point opened_at_{};
    std::chrono::steady_clock::time_point last_video_sr_{};
    std::chrono::steady_clock::time_point last_audio_sr_{};
    std::shared_ptr<rtc::PeerConnection> pc_;
    std::shared_ptr<rtc::Track> video_track_;
    std::shared_ptr<rtc::Track> audio_track_;
    std::shared_ptr<rtc::DataChannel> input_dc_;
    std::shared_ptr<rtc::RtpPacketizationConfig> video_rtp_cfg_;
    std::shared_ptr<rtc::RtpPacketizationConfig> audio_rtp_cfg_;
#endif
};

/* ── Single-Encode FFmpeg + Opus + fMP4/LL-HLS Remux Pipeline ──────────── */

// RPCs run on the command thread. Keep bridge addresses stable while the
// encoder sends packets and libdatachannel dispatches track callbacks.
class GamePeers : public WebRtcBridge {
    struct Viewer {
        WebRtcBridge bridge;
        std::string id;
        std::atomic<int64_t> until{0};
        soulsync_stream::ViewerQueue video;
        soulsync_stream::ViewerAudio audio;
        void stop() {
            until = 0;
            video.stop();
            audio.stop();
            bridge.close();
            id.clear();
        }
    };
    std::array<Viewer, 8> viewers_;
    // The original bridge stays with the host. P1's guest and P2-P4
    // each have a separate connection, assigned by the server.
    std::array<WebRtcBridge, 4> players_;
    // Workers exist only for remote players, never for a local pad.
    // The control thread stops both before replacing a peer.
    struct Guest {
        soulsync_stream::ViewerQueue video;
        soulsync_stream::ViewerAudio audio;
        std::atomic<bool> live{false};
        void stop() {
            live.store(false);
            video.stop();
            audio.stop();
        }
    };
    std::array<Guest, 4> guests_;
    std::array<uint64_t, 4> acked_{};
    std::array<std::atomic<int>, 4> owners_{};
    static int64_t now() {
        return std::chrono::duration_cast<std::chrono::seconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
    }
public:
    WebRtcBridge *player(int slot, int profile) {
        if (slot == 0) return this;
        if (slot < 1 || slot > 4 || profile <= 0 || owners_[slot-1].load() != profile) return nullptr;
        return &players_[slot-1];
    }
    void assign(int slot, int profile) {
        owners_[slot-1].store(0);
        guests_[slot-1].stop();
        players_[slot-1].close();
        owners_[slot-1].store(profile);
    }
    void set_player_handler(int slot, InputHandler fn) {
        players_[slot-1].set_input_handler(std::move(fn));
    }
    void set_player_key_handler(int slot, KeyHandler fn) {
        players_[slot-1].set_key_handler(std::move(fn));
    }
    // whoever holds this controller is connected (the host's own page, or the guest in the seat)
    bool seat_connected(int slot) const {
        if (slot < 1 || slot > 4) return false;
        return owners_[slot-1].load() ? players_[slot-1].connected() : connected();
    }
    // somebody who plays is connected
    bool any_player_connected() const {
        if (connected()) return true;
        for (const auto &p : players_) if (p.connected()) return true;
        return false;
    }
    void set_player_net_handler(int slot, NetHandler fn) {
        players_[slot-1].set_net_handler(std::move(fn));
    }
    void set_player_open_handler(int slot, std::function<void()> fn) {
        players_[slot-1].set_open_handler(std::move(fn));
    }
    bool player_connected(int slot) const { return players_[slot-1].connected(); }
    void stop_guest(int slot) {
        if (slot > 0 && slot <= 4) guests_[slot - 1].stop();
    }

    bool start_guest(int slot) {
        if (slot == 0) return true;
        const size_t i = static_cast<size_t>(slot - 1);
        if (i >= guests_.size()) return false;
        auto &guest = guests_[i];
        auto *peer = &players_[i];
        if (!guest.video.start([peer, i, last = uint64_t{0}](const soulsync_stream::Frame &f) mutable {
                if (!peer->send_h264(f.data.data(), f.data.size(), f.pts, f.hevc)) return;
                const auto seq = f.seqs[i];
                if (seq && seq != last) {
                    peer->send_frame_ack(static_cast<int>(i + 1), seq, f.pts);
                    last = seq;
                }
            }, [peer] { peer->request_viewer_refresh(); },
            std::make_shared<soulsync_stream::RefreshGate>(std::chrono::milliseconds(300))) ||
            !guest.audio.start([peer](const soulsync_stream::ViewerAudio::Packet &p) {
                peer->send_opus(p.data.data(), p.data.size(), p.pts);
            })) {
            guest.stop();
            peer->close();
            return false;
        }
        guest.live.store(true);
        return true;
    }
    void send_rumble(int slot, float strong, float weak) {
        if (slot < 1 || slot > 4) return;
        if (owners_[slot-1].load()) players_[slot-1].send_rumble(slot, strong, weak);
        else WebRtcBridge::send_rumble(slot, strong, weak);
    }
    void set_allow_hevc(bool allow) {
        WebRtcBridge::set_allow_hevc(allow);
        for (auto &p : players_) p.set_allow_hevc(allow);
        for (auto &v : viewers_) v.bridge.set_allow_hevc(allow);
    }
    void set_keyframe_handler(std::function<void()> fn) {
        WebRtcBridge::set_keyframe_handler(fn);
        for (auto &p : players_) p.set_keyframe_handler(fn);
        for (auto &v : viewers_) v.bridge.set_keyframe_handler(fn);
    }
    json watch(const json &req) {
        const auto id = req.value("viewer", "");
        const auto action = req.value("action", "");
        if (id.empty()) return {{"ok", false}};
        Viewer *free = nullptr;
        for (auto &v : viewers_) {
            if (v.until.load() <= now()) {
                if (!v.id.empty()) {
                    v.stop();
                }
                if (!free) free = &v;
            } else if (v.id == id) {
                if (action == "renew") {
                    v.until = now() + 30;
                    return {{"ok", true}};
                }
                if (action == "ice") {
                    v.until = now() + 30;
                    return v.bridge.add_ice_candidate(req.value("candidate", ""), req.value("mid", ""));
                }
                if (action != "close" && action != "offer") return {{"ok", false}};
                v.stop();
                if (action == "close") return {{"ok", true}};
                free = &v;
            }
        }
        if (!free || action != "offer") return {{"ok", false}};
        auto gate = std::make_shared<soulsync_stream::RefreshGate>();
        auto result = free->bridge.handle_offer(req.value("sdp", ""), "offer",
                                                req.value("ice_servers", json::array()), true, false,
                                                port_range_of(req), false, gate);
        if (result.value("ok", false)) {
            if (!free->video.start([free](const soulsync_stream::Frame &f) {
                    free->bridge.send_h264(f.data.data(), f.data.size(), f.pts, f.hevc);
                }, [free] { free->bridge.request_viewer_refresh(); }, gate) ||
                !free->audio.start([free](const soulsync_stream::ViewerAudio::Packet &p) {
                    free->bridge.send_opus(p.data.data(), p.data.size(), p.pts);
                })) {
                free->stop();
                return {{"ok", false}};
            }
            free->id = id;
            free->until = now() + 30;
        } else free->bridge.close();
        return result;
    }
    bool all_peers_support_hevc() const {
        bool any = false;
        if (WebRtcBridge::connected()) {
            any = true;
            if (!WebRtcBridge::offers_hevc()) return false;
        }
        for (size_t i = 0; i < players_.size(); ++i) {
            if (owners_[i].load() && players_[i].connected()) {
                any = true;
                if (!players_[i].offers_hevc()) return false;
            }
        }
        const auto t = now();
        for (const auto &v : viewers_) {
            if (v.until.load() > t && v.bridge.connected()) {
                any = true;
                if (!v.bridge.offers_hevc()) return false;
            }
        }
        return any;
    }
    bool all_peers_pixel_scale() const {
        bool any = false;
        if (WebRtcBridge::connected()) {
            any = true;
            if (!WebRtcBridge::pixel_scale()) return false;
        }
        for (size_t i = 0; i < players_.size(); ++i) {
            if (owners_[i].load() && players_[i].connected()) {
                any = true;
                if (!players_[i].pixel_scale()) return false;
            }
        }
        const auto t = now();
        for (const auto &v : viewers_) {
            if (v.until.load() > t && v.bridge.connected()) {
                any = true;
                if (!v.bridge.pixel_scale()) return false;
            }
        }
        return any;
    }
    void send_h264(const uint8_t *data, size_t size, uint32_t pts, bool is_hevc, bool whole,
                   const std::array<uint64_t, 4> &seqs) {
        const bool sent = WebRtcBridge::send_h264(data, size, pts, is_hevc);
        const auto t = now();
        soulsync_stream::ViewerQueue::Item frame;
        bool refresh = false;
        auto queue = [&](soulsync_stream::ViewerQueue &video) {
            if (!frame) frame = std::make_shared<soulsync_stream::Frame>(
                soulsync_stream::Frame{0, pts, is_hevc, whole, {data, data + size},
                                       std::chrono::steady_clock::now(), seqs});
            if (video.push(frame)) refresh = true;
        };
        for (size_t i = 0; i < guests_.size(); ++i) {
            if (owners_[i].load()) {
                if (guests_[i].live.load()) queue(guests_[i].video);
                acked_[i] = 0;
            } else if (sent && seqs[i] && acked_[i] != seqs[i]) {
                WebRtcBridge::send_frame_ack(static_cast<int>(i + 1), seqs[i], pts);
                acked_[i] = seqs[i];
            }
        }
        for (auto &v : viewers_) if (v.until.load() > t) queue(v.video);
        if (refresh) request_viewer_refresh();
    }
    void send_opus(const uint8_t *data, size_t size, uint32_t pts) {
        WebRtcBridge::send_opus(data, size, pts);
        const auto t = now();
        soulsync_stream::ViewerAudio::Item packet;
        for (auto &g : guests_) if (g.live.load()) g.audio.push(packet, data, size, pts);
        for (auto &v : viewers_) if (v.until.load() > t) v.audio.push(packet, data, size, pts);
    }
    void close() {
        for (auto &g : guests_) g.stop();
        for (auto &p : players_) p.close();
        for (auto &v : viewers_) v.stop();
        WebRtcBridge::close();
    }
};

class MediaPipeline {
public:
    MediaPipeline(EncodeProfile &profile, GamePeers &webrtc)
        : profile_(profile), webrtc_(webrtc) {}

    ~MediaPipeline() { shutdown(); }

    void configure(const std::string &hls_dir, double core_audio_rate) {
        std::scoped_lock lk(mu_, audio_mu_);
        hls_dir_ = hls_dir;
        core_audio_rate_ = (core_audio_rate > 8000.0) ? core_audio_rate : 48000.0;
    }

    // the size a 3D picture streams at (the GPU scales to it before readback):
    // the open encoder's, else the stream height at the core's display aspect
    std::pair<unsigned, unsigned> smooth_output_size(unsigned src_w, unsigned src_h) {
#ifdef SOULSYNC_WITH_FFMPEG
        // Never stall the emulation thread behind a frame being encoded.
        // Publish both dimensions together across quality changes.
        const auto size = encoder_size_.load();
        if (size) return {unsigned(size >> 32), unsigned(size)};
        std::unique_lock<std::mutex> lk(video_mu_, std::try_to_lock);
        if (!lk) return {src_w, src_h};
        double aspect = display_aspect_ > 0.1 ? display_aspect_
                                               : static_cast<double>(src_w) / std::max(1u, src_h);
        int h = stream_height_locked() & ~1;
        int w = static_cast<int>(std::lround(h * aspect)) & ~1;
        return {static_cast<unsigned>(std::max(64, w)), static_cast<unsigned>(std::max(64, h))};
#else
        return {src_w, src_h};
#endif
    }

    double encode_ms() const { return encode_ms_.load(); }
    double scale_ms() const { return scale_ms_.load(); }
    double emu_to_send_ms() const { return emu_to_send_ms_.load(); }
    int stream_width() const { return stream_w_.load(); }
    int stream_height_out() const { return stream_h_.load(); }
    bool is_2d() const { return is_2d_.load(); }
    bool zero_copy_requested() const { return zero_copy_requested_.load(); }
    bool zero_copy_active() const { return zero_copy_active_.load(); }
    uint64_t zero_copy_frames() const { return zero_copy_frames_.load(); }

    void configure_zero_copy(bool enabled, int cuda_device_index) {
        zero_copy_requested_.store(enabled);
        cuda_device_index_.store(std::max(0, cuda_device_index));
        zero_copy_failed_.store(false);
    }

    void mark_zero_copy_failed() {
        zero_copy_failed_.store(true);
        zero_copy_active_.store(false);
    }

#ifdef SOULSYNC_WITH_FFMPEG
    // Thread-safe reference to the active NVENC AV_PIX_FMT_CUDA frames pool
    // for the emulation thread's CUDA/GL interop copy. Returns nullptr until
    // the CUDA encoder has opened or after zero-copy fallback.
    AVBufferRef *acquire_cuda_frames_ref(unsigned *out_w, unsigned *out_h) {
        if (!zero_copy_requested_.load() || zero_copy_failed_.load()) return nullptr;
        std::lock_guard<std::mutex> lk(cuda_pool_mu_);
        if (!cuda_frames_ctx_ || cuda_frames_w_ == 0 || cuda_frames_h_ == 0) return nullptr;
        if (out_w) *out_w = cuda_frames_w_;
        if (out_h) *out_h = cuda_frames_h_;
        return av_buffer_ref(cuda_frames_ctx_);
    }

    // Takes ownership of a pooled AV_PIX_FMT_CUDA AVFrame populated in VRAM on
    // the emulation thread and places it in the strictly-1-frame mailbox.
    void push_cuda_video_frame(AVFrame *cuda_frame, unsigned width, unsigned height,
                               const std::array<uint64_t, 4> &seqs = {}) {
        if (!cuda_frame || width == 0 || height == 0) {
            if (cuda_frame) av_frame_free(&cuda_frame);
            return;
        }
        const auto enqueued = std::chrono::steady_clock::now();
        const double at = media_seconds(enqueued);
        {
            std::lock_guard<std::mutex> lk(box_mu_);
            if (box_pending_) box_dropped_++;
            if (box_cuda_frame_) av_frame_free(&box_cuda_frame_);
            box_cuda_frame_ = cuda_frame;
            box_w_ = width;
            box_h_ = height;
            box_fmt_ = RETRO_PIXEL_FORMAT_XRGB8888;
            box_smooth_ = true;
            box_index_ = push_index_++;
            box_time_ = at;
            box_enqueued_at_ = enqueued;
            box_seqs_ = seqs;
            box_pending_ = true;
            if (!encoder_thread_.joinable()) {
                encoder_run_.store(true);
                encoder_thread_ = std::thread([this]() { encoder_loop(); });
            }
        }
        box_cv_.notify_one();
    }
#endif
    static bool has_hevc_hw_encoder() {
#ifdef SOULSYNC_WITH_FFMPEG
        static std::once_flag once;
        static bool available = false;
        std::call_once(once, []() {
            const char *names[] = {
                "hevc_nvenc",
#ifdef __APPLE__
                "hevc_videotoolbox",
#endif
                "hevc_amf",
                "hevc_qsv",
            };
            for (const char *name : names) {
                const AVCodec *codec = avcodec_find_encoder_by_name(name);
                if (!codec) continue;
                AVCodecContext *ctx = avcodec_alloc_context3(codec);
                if (!ctx) continue;
                ctx->width = 256;
                ctx->height = 256;
                ctx->pix_fmt = (std::strcmp(name, "hevc_videotoolbox") == 0) ? AV_PIX_FMT_NV12 : AV_PIX_FMT_YUV420P;
                ctx->time_base = AVRational{1, 60};
                ctx->framerate = AVRational{60, 1};
                ctx->bit_rate = 1000000;
                ctx->max_b_frames = 0;
                ctx->flags |= AV_CODEC_FLAG_LOW_DELAY;
                AVDictionary *opts = nullptr;
                if (std::strcmp(name, "hevc_nvenc") == 0) {
                    av_dict_set(&opts, "preset", "p1", 0);
                    av_dict_set(&opts, "tune", "ull", 0);
                    av_dict_set(&opts, "zerolatency", "1", 0);
                    av_dict_set(&opts, "forced-idr", "1", 0);
                    av_dict_set(&opts, "rc", "cbr", 0);
                    av_dict_set(&opts, "rc-lookahead", "0", 0);
                    av_dict_set(&opts, "delay", "0", 0);
                } else if (std::strcmp(name, "hevc_videotoolbox") == 0) {
                    av_dict_set(&opts, "realtime", "1", 0);
                    av_dict_set(&opts, "allow_sw", "0", 0);
                } else if (std::strcmp(name, "hevc_amf") == 0) {
                    av_dict_set(&opts, "usage", "ultralowlatency", 0);
                    av_dict_set(&opts, "quality", "speed", 0);
                    av_dict_set(&opts, "rc", "cbr", 0);
                    av_dict_set(&opts, "forced_idr", "1", 0);
                } else if (std::strcmp(name, "hevc_qsv") == 0) {
                    av_dict_set(&opts, "preset", "veryfast", 0);
                    av_dict_set(&opts, "look_ahead", "0", 0);
                    av_dict_set(&opts, "async_depth", "1", 0);
                }
                const bool ok = avcodec_open2(ctx, codec, &opts) == 0;
                av_dict_free(&opts);
                avcodec_free_context(&ctx);
                if (ok) {
                    available = true;
                    return;
                }
            }
        });
        return available;
#else
        return false;
#endif
    }

    // the core's display aspect (geometry.aspect_ratio), for a 3D picture's size
    void set_display_aspect(double aspect) {
        std::lock_guard<std::mutex> lk(video_mu_);
        display_aspect_ = aspect;
    }

    // seconds on the media clock: the one wall clock picture and sound are
    // timestamped on (the emulation thread's; it starts at the first frame or sound)
    double media_seconds(std::chrono::steady_clock::time_point t) {
        if (!epoch_set_) {
            epoch_ = t;
            epoch_set_ = true;
        }
        return std::chrono::duration<double>(t - epoch_).count();
    }

    // the next frame a keyframe: a receiver's PLI / FIR, a new viewer. at most
    // one per 300 ms (a receiver repeats its ask while the answer is on the way);
    // an ask inside that waits and is answered when it opens (encode_video
    // polls), and any keyframe out answers it. `always` skips the limit (a
    // spectator's first segment needs one)
    void request_keyframe(bool always = false) {
        {
            std::lock_guard<std::mutex> lk(key_mu_);
            double now = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
            if (!key_gate_.request(now) && !always) return;
        }
        force_key_.store(true);
    }
    // somebody is waiting for a keyframe (`now` in seconds); an ask inside the
    // gate's window counts once its window opens, as it does in encode_video
    bool key_wanted(double now) {
        {
            std::lock_guard<std::mutex> lk(key_mu_);
            if (key_gate_.poll(now)) force_key_.store(true);
        }
        return force_key_.load();
    }
    uint64_t keyframe_requests() const {
        std::lock_guard<std::mutex> lk(key_mu_);
        return key_gate_.requests();
    }

    // the bitrate the rate controller wants (kbps); the encoder takes it in
    // steps (BitratePlan) on a coming frame, either in place (NVENC, x264, and
    // QSV since FFmpeg 6.0) or by opening it again (AMF, VAAPI, VideoToolbox)
    void set_target_bitrate(int kbps) { target_kbps_.store(kbps); }
    // a link with a full queue in front of it: no picture until that is gone,
    // and then a whole one. a keyframe sent into it lost its tail like
    // everything else, and the player looked at a still picture for seconds
    void let_link_drain(double ms) {
        if (ms <= 0) return;
        const double now = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
        hold_until_.store(now + ms / 1000.0);
        draining_.store(true);
    }
    void set_audio_loss_pct(int pct) { opus_loss_pct_.store(std::clamp(pct, 0, 100), std::memory_order_relaxed); }
    int bitrate_kbps() const { return applied_kbps_.load(); }
    bool bitrate_fixed() const { return !bitrate_dynamic_.load(); }
    int quality_level() const { return quality_level_.load(); }

    // how far the emulation loop is behind its schedule (s), catching up: the
    // sound is placed at the frame's scheduled time, not the wall clock
    void set_owed_seconds(double owed) { owed_s_.store(std::max(0.0, owed)); }

    void set_hls_audio_enabled(bool enabled) {
        std::lock_guard<std::mutex> lk(mu_);
        // a spectator's first segment starts on a keyframe: one now, not at the
        // next refresh wave (with intra refresh there are no periodic IDRs)
        if (enabled && !hls_aac_enabled_.load()) force_key_.store(true);
        hls_aac_enabled_.store(enabled);
#ifdef SOULSYNC_WITH_FFMPEG
        if (enabled) {
            std::lock_guard<std::mutex> qlk(hls_q_mu_);
            if (!hls_audio_thread_.joinable()) {
                hls_audio_run_.store(true);
                hls_audio_thread_ = std::thread([this]() { hls_audio_loop(); });
            }
        } else {
            {
                std::lock_guard<std::mutex> qlk(hls_q_mu_);
                hls_q_.clear();
            }
            if (hls_ctx_) {
                close_hls_muxer_locked();
            }
        }
#endif
    }

    // a 3D core's frame (smooth): scaled to the stream height at the core's
    // display aspect with a smooth filter. a 2D core's: integer upscaled,
    // nearest neighbour, crisp pixels. a negative pitch is rows bottom up
    //
    // the emulation thread only copies the frame into a one-frame mailbox and
    // goes on: the encoder thread converts, encodes and sends it. a 3D frame's
    // encode (7 ms on NVENC at 1080p) inside the frame's own time dropped FF X
    // to 52 fps. a frame the encoder hasn't taken yet is replaced by the newer
    // one, never queued: the stream stays at the newest picture
    //
    // the frame's time is when it was emulated, on the media clock: a skipped
    // or duplicated frame leaves a gap, and the picture's clock and the
    // sound's are the same clock. `seqs` is each slot's input seq this frame read
    void push_video_frame(const void *data, unsigned width, unsigned height,
                          ptrdiff_t pitch, enum retro_pixel_format pix_fmt, bool smooth = false,
                          const std::array<uint64_t, 4> &seqs = {}) {
#ifndef SOULSYNC_WITH_FFMPEG
        (void)data; (void)width; (void)height; (void)pitch; (void)pix_fmt; (void)smooth; (void)seqs;
        encoded_frames_++;
        return;
#else
        if (!data || width == 0 || height == 0) return;
        const auto enqueued = std::chrono::steady_clock::now();
        const double at = media_seconds(enqueued);
        size_t bpp = pix_fmt == RETRO_PIXEL_FORMAT_XRGB8888 ? 4 : 2;
        size_t row = static_cast<size_t>(width) * bpp;
        {
            std::lock_guard<std::mutex> lk(box_mu_);
            // Single-frame drop-oldest mailbox invariant: never queues >1 frame.
            if (box_pending_) box_dropped_++;
            if (box_cuda_frame_) av_frame_free(&box_cuda_frame_);
            box_.resize(row * height);
            const auto *src = static_cast<const uint8_t *>(data);
            if (pitch == static_cast<ptrdiff_t>(row)) {
                std::memcpy(box_.data(), src, row * height);
            } else {
                for (unsigned y = 0; y < height; ++y)
                    std::memcpy(box_.data() + row * y, src + static_cast<ptrdiff_t>(y) * pitch, row);
            }
            box_w_ = width;
            box_h_ = height;
            box_fmt_ = pix_fmt;
            box_smooth_ = smooth;
            box_index_ = push_index_++;
            box_time_ = at;
            box_enqueued_at_ = enqueued;
            box_seqs_ = seqs;
            box_pending_ = true;
            if (!encoder_thread_.joinable()) {
                encoder_run_.store(true);
                encoder_thread_ = std::thread([this]() { encoder_loop(); });
            }
        }
        box_cv_.notify_one();
#endif
    }

    uint64_t frames_dropped() const { return box_dropped_.load(); }
    uint64_t stills_sent() const { return stills_sent_.load(); }

#ifdef SOULSYNC_WITH_FFMPEG
private:
    void encoder_loop() {
        using clock = std::chrono::steady_clock;
        std::vector<uint8_t> frame;
        // the last picture stays here (its size and its time too): one that
        // stopped changing is sent again when somebody needs it (StillPicture)
        unsigned w = 0, h = 0;
        enum retro_pixel_format fmt = RETRO_PIXEL_FORMAT_XRGB8888;
        bool smooth = false;
        int64_t index = 0;
        double at = 0.0;
        clock::time_point enqueued_at{};
        std::array<uint64_t, 4> seqs{};
        struct Kept {
            AVFrame *f = nullptr;
            ~Kept() { av_frame_free(&f); }
        } kept;
        StillPicture still;
        auto seconds = [](clock::time_point t) { return std::chrono::duration<double>(t.time_since_epoch()).count(); };
        while (true) {
            AVFrame *cuda_frame = nullptr;
            {
                std::unique_lock<std::mutex> lk(box_mu_);
                const bool fresh = box_cv_.wait_for(lk, std::chrono::duration<double>(still.wait_s()),
                                                    [this]() { return box_pending_ || !encoder_run_.load(); });
                if (!encoder_run_.load()) return;
                if (!fresh) {
                    lk.unlock();
                    const auto now = clock::now();
                    if ((!kept.f && frame.empty()) || !still.due(seconds(now), key_wanted(seconds(now)))) continue;
                    // the same picture at its new time on the media clock
                    const double then = at + std::chrono::duration<double>(now - enqueued_at).count();
                    if (kept.f) {
                        encode_cuda_video(kept.f, w, h, index, then, {}, seqs);
                    } else {
                        const size_t px = fmt == RETRO_PIXEL_FORMAT_XRGB8888 ? 4 : 2;
                        encode_video(frame.data(), w, h, static_cast<ptrdiff_t>(w * px), fmt, smooth, index, then, {}, seqs);
                    }
                    stills_sent_++;
                    continue;
                }
                cuda_frame = box_cuda_frame_;
                box_cuda_frame_ = nullptr;
                if (!cuda_frame) frame.swap(box_);
                w = box_w_;
                h = box_h_;
                fmt = box_fmt_;
                smooth = box_smooth_;
                index = box_index_;
                at = box_time_;
                enqueued_at = box_enqueued_at_;
                seqs = box_seqs_;
                box_pending_ = false;
            }
            still.frame(seconds(clock::now()));
            av_frame_free(&kept.f);
            if (cuda_frame) {
                frame.clear();
                // The mailbox transferred ownership. Keep that reference for
                // still-picture refresh instead of cloning it on every frame.
                kept.f = cuda_frame;
                encode_cuda_video(kept.f, w, h, index, at, enqueued_at, seqs);
            } else {
                size_t bpp = fmt == RETRO_PIXEL_FORMAT_XRGB8888 ? 4 : 2;
                encode_video(frame.data(), w, h, static_cast<ptrdiff_t>(w * bpp), fmt, smooth, index, at, enqueued_at, seqs);
            }
        }
    }

    // true while the link drains (let_link_drain); the first frame after is a keyframe.
    // a spectator's recording goes on
    bool draining_locked(double now_s) {
        if (!draining_.load()) return false;
        if (now_s < hold_until_.load() && !hls_aac_enabled_.load()) return true;
        draining_.store(false);
        force_key_.store(true);
        return false;
    }

    void encode_video(const void *data, unsigned width, unsigned height,
                      ptrdiff_t pitch, enum retro_pixel_format pix_fmt, bool smooth, int64_t index,
                      double at, std::chrono::steady_clock::time_point enqueued_at,
                      const std::array<uint64_t, 4> &seqs) {
        std::lock_guard<std::mutex> lk(video_mu_);

        AVPixelFormat src_fmt = AV_PIX_FMT_0RGB;
        if (pix_fmt == RETRO_PIXEL_FORMAT_XRGB8888) {
            src_fmt = AV_PIX_FMT_BGR0;  // Little-endian 0x00RRGGBB in memory = B,G,R,0
        } else if (pix_fmt == RETRO_PIXEL_FORMAT_RGB565) {
            src_fmt = AV_PIX_FMT_RGB565LE;
        } else {
            src_fmt = AV_PIX_FMT_RGB555LE;
        }

        auto t0 = std::chrono::steady_clock::now();
        const double now_s = std::chrono::duration<double>(t0.time_since_epoch()).count();
        if (draining_locked(now_s)) return;
        smooth_ = smooth;
        is_2d_.store(!smooth);
        const bool want_hevc =
            webrtc_.allow_hevc() && webrtc_.all_peers_support_hevc() && !hls_aac_enabled_.load();
        const bool cap_2d_3x = !smooth && !hls_aac_enabled_.load() && webrtc_.all_peers_pixel_scale();
        if (vcodec_ctx_ && (want_hevc != using_hevc_ || (!smooth && cap_2d_3x != using_2d_3x_) ||
            (vcodec_ctx_->pix_fmt == AV_PIX_FMT_CUDA && zero_copy_failed_.load() && !hls_aac_enabled_.load()))) {
            close_video_encoder_locked();
        }
        // a link too thin for the stream's height: a step down in height (a new
        // encoder, which starts on a keyframe), and back up when it recovers.
        // not while a spectator's HLS is cut (its segments are one size)
        {
            int level = quality_.update(applied_kbps_.load(), now_s);
            if (level != quality_level_.load() && !hls_aac_enabled_.load()) {
                const int old_h = stream_height_locked() & ~1, old_fps = stream_fps_locked();
                quality_level_.store(level);
                // a new encoder only when the picture changes (a 360-line
                // stream's steps can clamp to the same height)
                if ((stream_height_locked() & ~1) != old_h || stream_fps_locked() != old_fps)
                    close_video_encoder_locked();
            }
            // an encoder that can't change its bitrate while it runs (AMF,
            // VAAPI, VideoToolbox) is opened again, in big steps and seldom
            const int want_kbps = target_kbps_.load();
            if (vcodec_ctx_ && !bitrate_in_place_ && want_kbps > 0 && bitrate_dynamic_.load() && plan_ &&
                !hls_aac_enabled_.load()) {
                int next = plan_->update(want_kbps, now_s);
                if (next > 0) {
                    applied_kbps_.store(next);
                    close_video_encoder_locked();
                }
            }
        }
        if (!ensure_video_encoder_locked(width, height, want_hevc, cap_2d_3x)) return;
        // half rate at the lowest step: every other frame, by the frame's own time
        if (quality_level_.load() >= 2 && last_pts_90k_ >= 0 &&
            static_cast<int64_t>(std::llround(at * 90000.0)) - last_pts_90k_ < 90000 / stream_fps_locked() - 750)
            return;

        if (av_frame_make_writable(yuv_frame_) < 0) return;
        auto t_scale0 = std::chrono::steady_clock::now();
        if (enc_pix_fmt_ == src_fmt && static_cast<int>(width) == out_w_ && static_cast<int>(height) == out_h_ &&
            pitch > 0) {
            // already the encoder's size and layout (a GPU-scaled 3D frame into
            // NVENC, which turns RGB into YUV on the GPU): one copy, no swscale
            av_image_copy_plane(yuv_frame_->data[0], yuv_frame_->linesize[0],
                                static_cast<const uint8_t *>(data), static_cast<int>(pitch),
                                static_cast<int>(width) * 4, static_cast<int>(height));
        } else if (!smooth && enc_pix_fmt_ == AV_PIX_FMT_BGR0) {
            // 2D into NVENC: whole blocks of pixels (§6), without swscale
            const SourcePixels px = src_fmt == AV_PIX_FMT_BGR0 ? SourcePixels::xrgb8888
                                    : src_fmt == AV_PIX_FMT_RGB565LE ? SourcePixels::rgb565 : SourcePixels::rgb1555;
            if (!pixels_.scale(data, static_cast<int>(width), static_cast<int>(height), pitch, px,
                               yuv_frame_->data[0], out_w_, out_h_, yuv_frame_->linesize[0])) return;
        } else {
            sws_ctx_ = sws_getCachedContext(
                sws_ctx_,
                static_cast<int>(width), static_cast<int>(height), src_fmt,
                out_w_, out_h_, enc_pix_fmt_,
                // 3D: bicubic (a 1344-line render to 1080 stays sharp, no shimmer);
                // 2D: integer nearest-neighbor crisp pixel-art upscale (§6)
                smooth ? SWS_BICUBIC : SWS_POINT,
                nullptr, nullptr, nullptr);
            if (!sws_ctx_) return;
            const uint8_t *src_slices[4] = {static_cast<const uint8_t *>(data)};
            int src_strides[4] = {static_cast<int>(pitch)};
            if (sws_scale(sws_ctx_, src_slices, src_strides, 0, static_cast<int>(height),
                          yuv_frame_->data, yuv_frame_->linesize) != out_h_) return;
        }
        {
            double sms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t_scale0).count();
            scale_ms_.store(scale_ms_.load() * 0.95 + sms * 0.05);
        }

        // the frame's time is when it was emulated, on the media clock the
        // sound uses too. it was the count of frames that reached the encoder:
        // a core's duplicate frames (a 30 fps game) never reached it, so the
        // picture's clock ran at half speed against the sound's, and a game
        // below full speed ran both clocks slow against real time
        // the encoder's time base is the same 1/90000: the frame's own time, so
        // HLS (which takes the encoder's timestamps) can't creep off the wall
        // clock (a 1/fps count collided on a 60.0988 Hz core and was bumped +1,
        // 1.6 ms a second). the encoder's rate control keeps `framerate`
        int64_t pts_90k = static_cast<int64_t>(std::llround(at * 90000.0));
        if (pts_90k <= last_pts_90k_) pts_90k = last_pts_90k_ + 1;
        last_pts_90k_ = pts_90k;
        yuv_frame_->pts = pts_90k;
        (void)index;

        // a keyframe when asked for (PLI, a new viewer), and every
        // idr_interval while a spectator's HLS is being cut (segments start on
        // one); with intra refresh there are none otherwise
        const int kbps = target_kbps_.load();
        if (kbps > 0 && bitrate_dynamic_.load() && bitrate_in_place_ && plan_) {
            int next = plan_->update(kbps, now_s);
            if (next > 0) apply_bitrate_locked(next);  // NVENC: this frame is an IDR
        }
        {
            std::lock_guard<std::mutex> klk(key_mu_);
            if (key_gate_.poll(now_s)) force_key_.store(true);  // an ask that waited for its window
        }
        bool key = force_key_.exchange(false);
        if (intra_refresh_ && hls_aac_enabled_.load() && at - last_key_at_ >= profile_.idr_interval_seconds) key = true;
        yuv_frame_->pict_type = key ? AV_PICTURE_TYPE_I : AV_PICTURE_TYPE_NONE;

        struct EncodeTimer {
            std::chrono::steady_clock::time_point t0;
            std::atomic<double> *out;
            ~EncodeTimer() {
                double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
                out->store(out->load() * 0.95 + ms * 0.05);
            }
        } timer{t0, &encode_ms_};
        AVFrame *send_frame = yuv_frame_;
        if (vcodec_ctx_->pix_fmt == AV_PIX_FMT_VAAPI || vcodec_ctx_->pix_fmt == AV_PIX_FMT_CUDA) {
            if (!hw_frame_) hw_frame_ = av_frame_alloc();
            if (!hw_frame_) return;
            av_frame_unref(hw_frame_);
            if (av_hwframe_get_buffer(vcodec_ctx_->hw_frames_ctx, hw_frame_, 0) < 0 ||
                av_hwframe_transfer_data(hw_frame_, yuv_frame_, 0) < 0) {
                return;
            }
            hw_frame_->pts = yuv_frame_->pts;
            hw_frame_->pict_type = yuv_frame_->pict_type;
            send_frame = hw_frame_;
        }
        if (avcodec_send_frame(vcodec_ctx_, send_frame) < 0) return;
        timeline_.submit({pts_90k, enqueued_at, seqs});
        drain_video_packets_locked(pts_90k, now_s);
    }

    void encode_cuda_video(AVFrame *cuda_frame, unsigned width, unsigned height, int64_t index,
                           double at, std::chrono::steady_clock::time_point enqueued_at,
                           const std::array<uint64_t, 4> &seqs) {
        // Borrowed from the encoder loop. No other thread mutates this
        // AVFrame and the pixels stay referenced until the next submission.
        (void)width;
        (void)height;
        (void)index;

        std::lock_guard<std::mutex> lk(video_mu_);
        auto t0 = std::chrono::steady_clock::now();
        const double now_s = std::chrono::duration<double>(t0.time_since_epoch()).count();
        if (draining_locked(now_s)) return;
        smooth_ = true;
        is_2d_.store(false);
        const bool want_hevc =
            webrtc_.allow_hevc() && webrtc_.all_peers_support_hevc() && !hls_aac_enabled_.load();
        if (vcodec_ctx_ && want_hevc != using_hevc_) {
            close_video_encoder_locked();
            return;
        }
        {
            int level = quality_.update(applied_kbps_.load(), now_s);
            if (level != quality_level_.load() && !hls_aac_enabled_.load()) {
                const int old_h = stream_height_locked() & ~1, old_fps = stream_fps_locked();
                quality_level_.store(level);
                if ((stream_height_locked() & ~1) != old_h || stream_fps_locked() != old_fps) {
                    close_video_encoder_locked();
                    return;
                }
            }
        }
        if (!vcodec_ctx_ || vcodec_ctx_->pix_fmt != AV_PIX_FMT_CUDA ||
            !cuda_frame->hw_frames_ctx || !vcodec_ctx_->hw_frames_ctx ||
            cuda_frame->hw_frames_ctx->data != vcodec_ctx_->hw_frames_ctx->data ||
            cuda_frame->width != out_w_ || cuda_frame->height != out_h_) {
            return;
        }
        if (quality_level_.load() >= 2 && last_pts_90k_ >= 0 &&
            static_cast<int64_t>(std::llround(at * 90000.0)) - last_pts_90k_ < 90000 / stream_fps_locked() - 750) {
            return;
        }

        // Zero-copy GPU frame bypasses CPU sws_scale / memcpy entirely.
        scale_ms_.store(scale_ms_.load() * 0.95);

        int64_t pts_90k = static_cast<int64_t>(std::llround(at * 90000.0));
        if (pts_90k <= last_pts_90k_) pts_90k = last_pts_90k_ + 1;
        last_pts_90k_ = pts_90k;
        cuda_frame->pts = pts_90k;

        const int kbps = target_kbps_.load();
        if (kbps > 0 && bitrate_dynamic_.load() && bitrate_in_place_ && plan_) {
            int next = plan_->update(kbps, now_s);
            if (next > 0) apply_bitrate_locked(next);
        }
        {
            std::lock_guard<std::mutex> klk(key_mu_);
            if (key_gate_.poll(now_s)) force_key_.store(true);
        }
        bool key = force_key_.exchange(false);
        if (intra_refresh_ && hls_aac_enabled_.load() && at - last_key_at_ >= profile_.idr_interval_seconds) key = true;
        cuda_frame->pict_type = key ? AV_PICTURE_TYPE_I : AV_PICTURE_TYPE_NONE;

        struct EncodeTimer {
            std::chrono::steady_clock::time_point t0;
            std::atomic<double> *out;
            ~EncodeTimer() {
                double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
                out->store(out->load() * 0.95 + ms * 0.05);
            }
        } timer{t0, &encode_ms_};

        const int send_rc = avcodec_send_frame(vcodec_ctx_, cuda_frame);
        if (send_rc < 0) {
            std::cerr << "[emu_host] zero-copy CUDA encode failed (err " << send_rc
                      << "), falling back to glReadPixels\n";
            zero_copy_failed_.store(true);
            zero_copy_active_.store(false);
            close_video_encoder_locked();
            return;
        }
        zero_copy_active_.store(true);
        zero_copy_frames_++;
        timeline_.submit({pts_90k, enqueued_at, seqs});
        drain_video_packets_locked(pts_90k, now_s);
    }

    void drain_video_packets_locked(int64_t submitted_pts, double now_s) {
        while (avcodec_receive_packet(vcodec_ctx_, vpkt_) == 0) {
            const bool stamped = vpkt_->pts != AV_NOPTS_VALUE;
            const auto timing = timeline_.output(stamped ? vpkt_->pts : submitted_pts, stamped);
            const int64_t pts_90k = timing.pts;
            const auto enqueued_at = timing.queued;
            if (!stamped) vpkt_->pts = pts_90k;
            encoded_frames_++;
            if (vpkt_->flags & AV_PKT_FLAG_KEY) {
                keyframes_sent_++;
                last_key_at_ = pts_90k / 90000.0;
                // any keyframe (a bitrate change's, HLS's) answers a waiting
                // PLI and starts the gate's window: no second IDR right behind it
                std::lock_guard<std::mutex> klk(key_mu_);
                key_gate_.on_key(now_s);
            }
            note_frame_size(vpkt_->size, (vpkt_->flags & AV_PKT_FLAG_KEY) != 0);
            // Consumer 1: WebRTC RTP video track (Annex-B H.264 or H.265)
            webrtc_.send_h264(vpkt_->data, static_cast<size_t>(vpkt_->size),
                              static_cast<uint32_t>(pts_90k), using_hevc_, (vpkt_->flags & AV_PKT_FLAG_KEY) != 0, timing.seqs);
            if (enqueued_at.time_since_epoch().count() > 0) {
                double pms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - enqueued_at).count();
                emu_to_send_ms_.store(emu_to_send_ms_.load() * 0.95 + pms * 0.05);
            }
            // Consumer 2: fMP4 / LL-HLS remux (zero video re-encode, active ONLY while watchers > 0!)
            // the muxer is shared with the audio path: its lock, after video's
            std::lock_guard<std::mutex> hls_lk(mu_);
            if (hls_aac_enabled_.load() && !hls_dir_.empty()) {
                if (!hls_ctx_ && (vpkt_->flags & AV_PKT_FLAG_KEY)) {
                    // a new AAC encoder with each playlist: the last one still
                    // holds a frame stamped on the old timeline (after a
                    // restart its late packet sat 3.5 s off the new picture)
                    if (aac_ctx_) avcodec_free_context(&aac_ctx_);
                    if (aac_frame_) av_frame_free(&aac_frame_);
                    init_hls_muxer_locked(vpkt_->data, vpkt_->size);
                    hls_vpts_base_ = vpkt_->pts;
                    // the sound's timeline from here: the same instant as the
                    // picture's first frame, on the clock both are stamped on
                    // (silence pads up to the first real sound)
                    aac_base_ = av_rescale_q(hls_vpts_base_, vcodec_ctx_->time_base, AVRational{1, kAudioOutRate});
                    aac_pts_ = 0;
                    aac_fifo_.clear();
                }
                if (hls_ctx_ && hls_vstream_) {
                    AVPacket *remux = av_packet_clone(vpkt_);
                    if (remux) {
                        int64_t rel_pts = std::max<int64_t>(0, vpkt_->pts - hls_vpts_base_);
                        remux->stream_index = hls_vstream_->index;
                        remux->pts = av_rescale_q(rel_pts, vcodec_ctx_->time_base,
                                                  hls_vstream_->time_base);
                        remux->dts = remux->pts;
                        remux->duration = av_rescale_q(1, AVRational{1, std::max(1, profile_.stream_fps)},
                                                       hls_vstream_->time_base);
                        av_interleaved_write_frame(hls_ctx_, remux);
                        av_packet_free(&remux);
                        hls_packets_written_++;
                    }
                }
            }
            av_packet_unref(vpkt_);
        }
    }

public:
#endif

    void push_audio_batch(const int16_t *pcm_stereo, size_t frames, double drc_ratio) {
#ifndef SOULSYNC_WITH_FFMPEG
        (void)pcm_stereo; (void)frames; (void)drc_ratio;
        return;
#else
        if (!pcm_stereo || frames == 0) return;
        std::lock_guard<std::mutex> lk(audio_mu_);
        if (!ensure_opus_pipeline_locked()) return;

        // Apply ±0.5% DRC sample-rate skew via libswresample compensation (§6).
        int sample_delta = static_cast<int>(std::llround((drc_ratio - 1.0) * kAudioOutRate));
        sample_delta = std::clamp(sample_delta, -240, 240);
        // and the audio clock's servo (+-0.5%): the sound steered onto the
        // wall clock a little at a time, instead of a gap or a dropped block
        sample_delta = std::clamp(sample_delta + audio_clock_.servo_delta(), -480, 480);
        if (sample_delta != last_swr_delta_) {
            swr_set_compensation(swr_ctx_, sample_delta, kAudioOutRate);
            last_swr_delta_ = sample_delta;
        }

        int max_out = swr_get_out_samples(swr_ctx_, static_cast<int>(frames)) + 64;
        if (max_out <= 0) return;
        auto &resampled = resampled_;
        const auto required = static_cast<size_t>(max_out) * 2;
        if (resampled.size() < required) resampled.resize(required);
        const uint8_t *in_data[1] = {reinterpret_cast<const uint8_t *>(pcm_stereo)};
        uint8_t *out_data[1] = {reinterpret_cast<uint8_t *>(resampled.data())};
        int out_samples = swr_convert(swr_ctx_, out_data, max_out,
                                      in_data, static_cast<int>(frames));
        if (out_samples <= 0) return;

        // the block's place on the wall clock (stream_control.hpp AudioClock):
        // continuous at full speed; a jump forward (a short gap) when the game
        // fell behind real time or was paused, instead of every packet after
        // arriving later than its timestamp and the receiver's buffer growing
        // to hide it; dropped when a core makes sound faster than real time
        // at the frame's scheduled time: while the loop catches up a late frame,
        // the wall clock runs ahead of the sound by what it still owes
        auto place = audio_clock_.place(out_samples,
                                        media_seconds(std::chrono::steady_clock::now()) - owed_s_.load());
        if (place.drop) return;
        if (place.gap > 0 || opus_fifo_.empty()) {
            opus_fifo_.clear();  // a part-packet before a gap: under 10 ms, let go
            opus_pts_48k_ = place.position;
        }
        audio_next_pos_ = place.position + out_samples;

        // Dynamically tune Opus in-band FEC to match live peer packet loss.
        int want_loss = opus_loss_pct_.load(std::memory_order_relaxed);
        if (want_loss != applied_opus_loss_pct_) {
            opus_encoder_ctl(opus_enc_, OPUS_SET_PACKET_LOSS_PERC(want_loss));
            applied_opus_loss_pct_ = want_loss;
        }

        opus_fifo_.push(resampled.data(), static_cast<size_t>(out_samples), [&](const int16_t *pcm) {
            uint8_t opus_out[1024];
            int n = opus_encode(opus_enc_, pcm, kOpusFrameSamples,
                                opus_out, sizeof(opus_out));
            if (n > 0) {
                webrtc_.send_opus(opus_out, static_cast<size_t>(n),
                                  static_cast<uint32_t>(opus_pts_48k_));
                opus_frames_encoded_++;
            }
            opus_pts_48k_ += kOpusFrameSamples;
        });

        // Lazy Opus->AAC audio transcode ONLY while >=1 HLS watcher is attached (§6).
        // Hand off PCM to the dedicated HLS audio thread so retro_run() never
        // blocks on AAC encoding, disk I/O, or video muxer lock contention.
        if (hls_aac_enabled_.load(std::memory_order_relaxed)) {
            HlsAudioChunk chunk;
            chunk.position = place.position;
            chunk.pcm.assign(resampled.begin(), resampled.begin() + static_cast<size_t>(out_samples) * 2);
            {
                std::lock_guard<std::mutex> qlk(hls_q_mu_);
                if (hls_q_.size() >= 64) hls_q_.pop_front();
                hls_q_.push_back(std::move(chunk));
            }
            hls_q_cv_.notify_one();
        }
#endif
    }

    void shutdown() {
#ifdef SOULSYNC_WITH_FFMPEG
        {
            std::lock_guard<std::mutex> lk(box_mu_);
            encoder_run_.store(false);
        }
        box_cv_.notify_all();
        if (encoder_thread_.joinable()) encoder_thread_.join();
        {
            std::lock_guard<std::mutex> lk(box_mu_);
            if (box_cuda_frame_) av_frame_free(&box_cuda_frame_);
        }
        {
            std::lock_guard<std::mutex> plk(cuda_pool_mu_);
            if (cuda_frames_ctx_) av_buffer_unref(&cuda_frames_ctx_);
            cuda_frames_w_ = 0;
            cuda_frames_h_ = 0;
        }
        {
            std::lock_guard<std::mutex> qlk(hls_q_mu_);
            hls_audio_run_.store(false);
            hls_q_.clear();
        }
        hls_q_cv_.notify_all();
        if (hls_audio_thread_.joinable()) hls_audio_thread_.join();
        std::lock_guard<std::mutex> vlk(video_mu_);
#endif
        std::scoped_lock lk(mu_, audio_mu_);
#ifdef SOULSYNC_WITH_FFMPEG
        close_hls_muxer_locked();
        if (sws_ctx_) { sws_freeContext(sws_ctx_); sws_ctx_ = nullptr; }
        if (swr_ctx_) { swr_free(&swr_ctx_); }
        if (yuv_frame_) { av_frame_free(&yuv_frame_); }
        if (hw_frame_) { av_frame_free(&hw_frame_); }
        if (aac_frame_) { av_frame_free(&aac_frame_); }
        if (vpkt_) { av_packet_free(&vpkt_); }
        if (apkt_) { av_packet_free(&apkt_); }
        timeline_.clear();
        if (vcodec_ctx_) { avcodec_free_context(&vcodec_ctx_); }
        if (hw_device_ctx_) { av_buffer_unref(&hw_device_ctx_); }
        if (aac_ctx_) { avcodec_free_context(&aac_ctx_); }
        if (opus_enc_) { opus_encoder_destroy(opus_enc_); opus_enc_ = nullptr; }
#endif
    }

    uint64_t encoded_frames() const { return encoded_frames_.load(); }
    uint64_t keyframes_sent() const { return keyframes_sent_.load(); }
    // the biggest frame of the last few seconds, and the typical one (bytes)
    std::pair<int, int> frame_bytes() const {
        std::lock_guard<std::mutex> lk(size_mu_);
        return {recent_max_bytes_, avg_bytes_};
    }
    int recent_key_bytes() const {
        std::lock_guard<std::mutex> lk(size_mu_);
        return last_key_bytes_;
    }
    bool intra_refresh() const { return intra_refresh_; }
    bool hls_audio_enabled() const { return hls_aac_enabled_.load(); }
    json audio_clock_json() const {
        std::lock_guard<std::mutex> lk(audio_mu_);
        return {{"lag_ms", std::round(audio_clock_.lag_ms() * 10) / 10},
                {"gaps", audio_clock_.gaps()},
                {"drops", audio_clock_.drops()}, {"expired_packets", webrtc_.expired_audio()}};
    }
    uint64_t opus_frames_encoded() const { return opus_frames_encoded_.load(); }
    uint64_t aac_frames_encoded() const { return aac_frames_encoded_.load(); }
    uint64_t hls_packets_written() const { return hls_packets_written_.load(); }
    // silence HLS's sound got in place of a stall's gap (ms), and playlist restarts
    double hls_silence_ms() const {
        std::lock_guard<std::mutex> lk(mu_);
        return hls_silence_samples_ * 1000.0 / kAudioOutRate;
    }
    uint64_t hls_restarts() const {
        std::lock_guard<std::mutex> lk(mu_);
        return hls_restarts_;
    }
    std::string hls_dir() const {
        std::lock_guard<std::mutex> lk(mu_);
        return hls_dir_;
    }

private:
#ifdef SOULSYNC_WITH_FFMPEG
    bool ensure_video_encoder_locked(unsigned src_w, unsigned src_h, bool want_hevc = false, bool cap_2d_3x = false) {
        if (vcodec_ctx_) return true;

        if (smooth_) {
            // a 3D picture: the stream's height, the core's display aspect
            // (a PS2's 640x448 is 4:3 on a TV, not 10:7)
            double aspect = display_aspect_ > 0.1 ? display_aspect_
                                                   : static_cast<double>(src_w) / std::max(1u, src_h);
            out_h_ = stream_height_locked() & ~1;
            out_w_ = static_cast<int>(std::lround(out_h_ * aspect)) & ~1;
        } else {
            // Integer pixel-art upscale keeping aspect ratio, even dimensions for YUV420P.
            // Cap at 3x (e.g. SNES 256x224 -> 768x672) ONLY when every active client
            // declared nearest-neighbor scaling (pixel_scale=true, e.g. web player);
            // Android TV SurfaceViewRenderer, Roku, and HLS keep the full integer scale.
            int factor = std::max(1, stream_height_locked() / std::max(1, static_cast<int>(src_h)));
            if (cap_2d_3x && factor > 3) factor = 3;
            out_w_ = (static_cast<int>(src_w) * factor) & ~1;
            out_h_ = (static_cast<int>(src_h) * factor) & ~1;
        }
        using_2d_3x_ = cap_2d_3x;
        if (out_w_ < 64) out_w_ = 640;
        if (out_h_ < 64) out_h_ = 480;
        stream_w_.store(out_w_);
        stream_h_.store(out_h_);

        // Probe hardware encoders first (HEVC when negotiated & offered, then
        // H.264 NVENC -> VideoToolbox -> AMF -> VAAPI -> QSV -> libx264).
        struct Attempt {
            const char *name;
            bool intra_refresh;
            bool hevc;
        };
        std::vector<Attempt> candidates;
        if (want_hevc) {
            candidates.push_back({"hevc_nvenc", true, true});
            candidates.push_back({"hevc_nvenc", false, true});
#ifdef __APPLE__
            candidates.push_back({"hevc_videotoolbox", false, true});
#endif
            candidates.push_back({"hevc_amf", false, true});
#ifdef __linux__
            candidates.push_back({"hevc_vaapi", false, true});  // Intel's own way in on Linux
#endif
            candidates.push_back({"hevc_qsv", false, true});
        }
        candidates.push_back({"h264_nvenc", true, false});
        candidates.push_back({"h264_nvenc", false, false});
#ifdef __APPLE__
        candidates.push_back({"h264_videotoolbox", false, false});
#endif
        candidates.push_back({"h264_amf", false, false});
#ifdef __linux__
        candidates.push_back({"h264_vaapi", false, false});
#endif
        candidates.push_back({"h264_qsv", false, false});
        candidates.push_back({"libx264", true, false});
        candidates.push_back({"libx264", false, false});

        const int fps = stream_fps_locked();
        const int kbps = applied_kbps_.load() > 0 ? applied_kbps_.load() : profile_.bitrate_kbps;
        const auto now = std::chrono::steady_clock::now();
        for (const auto &attempt : candidates) {
            const char *name = attempt.name;
            const AVCodec *codec = avcodec_find_encoder_by_name(name);
            if (!codec) continue;
            // one that wouldn't open a moment ago isn't asked again (looking for
            // a card that isn't there takes a tenth of a second, and the game's
            // picture waits). a minute later it is: a full card may have room
            const std::string attempt_key = std::string(name) + (attempt.intra_refresh ? "+refresh" : "");
            const auto refused = refused_.find(attempt_key);
            if (refused != refused_.end() && now - refused->second < std::chrono::seconds(60) &&
                std::strcmp(name, "libx264") != 0) continue;
            refused_[attempt_key] = now;  // until it opens
            AVCodecContext *ctx = avcodec_alloc_context3(codec);
            if (!ctx) continue;
            ctx->width = out_w_;
            ctx->height = out_h_;
            // NVENC takes BGR0 as it is and makes the YUV on the GPU: a 3D frame's
            // own layout, and what PixelScaler makes of every 2D core's picture
            // (the 16-bit ones, a SNES's or a Mega Drive's, went through swscale)
            bool is_nvenc = std::strcmp(name, "h264_nvenc") == 0 || std::strcmp(name, "hevc_nvenc") == 0;
            bool rgb_in = is_nvenc;
            bool is_vaapi = std::strcmp(name, "h264_vaapi") == 0 || std::strcmp(name, "hevc_vaapi") == 0;
            bool is_vt = std::strcmp(name, "h264_videotoolbox") == 0 || std::strcmp(name, "hevc_videotoolbox") == 0;
            bool is_amf = std::strcmp(name, "h264_amf") == 0 || std::strcmp(name, "hevc_amf") == 0;
            bool is_qsv = std::strcmp(name, "h264_qsv") == 0 || std::strcmp(name, "hevc_qsv") == 0;
            const bool try_cuda_zc =
                is_nvenc && smooth_ && zero_copy_requested_.load() && !zero_copy_failed_.load();
            if (try_cuda_zc) {
                AVBufferRef *cuda_dev = nullptr;
                AVBufferRef *cuda_frames = nullptr;
                AVDictionary *dev_opts = nullptr;
                av_dict_set(&dev_opts, "primary_ctx", "1", 0);
                const std::string dev_idx = std::to_string(cuda_device_index_.load());
                // flags = 1 == AV_CUDA_USE_PRIMARY_CONTEXT (libavutil/hwcontext_cuda.h)
                int dev_rc = av_hwdevice_ctx_create(&cuda_dev, AV_HWDEVICE_TYPE_CUDA, dev_idx.c_str(), dev_opts, 1);
                av_dict_free(&dev_opts);
                if (dev_rc == 0 && cuda_dev) {
                    cuda_frames = av_hwframe_ctx_alloc(cuda_dev);
                    if (cuda_frames) {
                        auto *fc = reinterpret_cast<AVHWFramesContext *>(cuda_frames->data);
                        fc->format = AV_PIX_FMT_CUDA;
                        fc->sw_format = AV_PIX_FMT_RGB0;  // Matches OpenGL GL_RGBA8 byte order (R,G,B,A)
                        fc->width = out_w_;
                        fc->height = out_h_;
                        fc->initial_pool_size = 6;
                        if (av_hwframe_ctx_init(cuda_frames) == 0) {
                            ctx->pix_fmt = AV_PIX_FMT_CUDA;
                            ctx->hw_frames_ctx = av_buffer_ref(cuda_frames);
                            ctx->time_base = AVRational{1, 90000};
                            ctx->framerate = AVRational{fps, 1};
                            ctx->bit_rate = static_cast<int64_t>(kbps) * 1000LL;
                            ctx->rc_max_rate = ctx->bit_rate;
                            ctx->rc_buffer_size = static_cast<int>(vbv_bits(kbps, fps));
                            ctx->gop_size = attempt.intra_refresh ? fps : std::max(1, fps * profile_.idr_interval_seconds);
                            ctx->max_b_frames = 0;
                            ctx->flags |= AV_CODEC_FLAG_LOW_DELAY;

                            AVDictionary *zc_opts = nullptr;
                            av_dict_set(&zc_opts, "preset", profile_.high_quality ? "p3" : "p1", 0);
                            av_dict_set(&zc_opts, "tune", "ull", 0);
                            av_dict_set(&zc_opts, "zerolatency", "1", 0);
                            av_dict_set(&zc_opts, "forced-idr", "1", 0);
                            av_dict_set(&zc_opts, "rc", "cbr", 0);
                            av_dict_set(&zc_opts, "rc-lookahead", "0", 0);
                            av_dict_set(&zc_opts, "delay", "0", 0);
                            if (attempt.intra_refresh) av_dict_set(&zc_opts, "intra-refresh", "1", 0);

                            if (avcodec_open2(ctx, codec, &zc_opts) == 0) {
                                av_dict_free(&zc_opts);
                                refused_.erase(attempt_key);
                                hw_device_ctx_ = cuda_dev;
                                vcodec_ctx_ = ctx;
                                enc_pix_fmt_ = AV_PIX_FMT_RGB0;
                                using_hevc_ = attempt.hevc;
                                profile_.video_codec = attempt.hevc ? "hevc" : "h264";
                                profile_.encoder_name = name;
                                intra_refresh_ = attempt.intra_refresh;
                                applied_kbps_.store(kbps);
                                bitrate_in_place_ = true;
                                bitrate_dynamic_.store(true);
                                if (!plan_) plan_.emplace(profile_.bitrate_kbps, RateController::kFloorKbps, 2.0);
                                {
                                    std::lock_guard<std::mutex> plk(cuda_pool_mu_);
                                    if (cuda_frames_ctx_) av_buffer_unref(&cuda_frames_ctx_);
                                    cuda_frames_ctx_ = cuda_frames;  // takes ownership
                                    cuda_frames_w_ = static_cast<unsigned>(out_w_);
                                    cuda_frames_h_ = static_cast<unsigned>(out_h_);
                                }
                                std::cerr << "[emu_host] opened " << name
                                          << " with zero-copy AV_PIX_FMT_CUDA (" << out_w_ << "x" << out_h_ << ")\n";
                                break;
                            }
                            av_dict_free(&zc_opts);
                        }
                        av_buffer_unref(&cuda_frames);
                    }
                    av_buffer_unref(&cuda_dev);
                }
                // Zero-copy CUDA open failed: fall back transparently to normal BGR0 NVENC.
                std::cerr << "[emu_host] zero-copy CUDA NVENC open failed for " << name
                          << "; falling back to standard readback path\n";
                zero_copy_failed_.store(true);
                zero_copy_active_.store(false);
                avcodec_free_context(&ctx);
                ctx = avcodec_alloc_context3(codec);
                if (!ctx) continue;
                ctx->width = out_w_;
                ctx->height = out_h_;
            }
            AVBufferRef *vaapi_dev = nullptr;
            AVBufferRef *vaapi_frames = nullptr;
            if (is_vaapi) {
                const char *dev = std::getenv("SOULSYNC_VAAPI_DEVICE");
                const char *try_dev = (dev && *dev) ? dev : "/dev/dri/renderD128";
                if (av_hwdevice_ctx_create(&vaapi_dev, AV_HWDEVICE_TYPE_VAAPI, try_dev, nullptr, 0) < 0 &&
                    av_hwdevice_ctx_create(&vaapi_dev, AV_HWDEVICE_TYPE_VAAPI, nullptr, nullptr, 0) < 0) {
                    avcodec_free_context(&ctx);
                    continue;
                }
                vaapi_frames = av_hwframe_ctx_alloc(vaapi_dev);
                if (!vaapi_frames) {
                    av_buffer_unref(&vaapi_dev);
                    avcodec_free_context(&ctx);
                    continue;
                }
                auto *fc = reinterpret_cast<AVHWFramesContext *>(vaapi_frames->data);
                fc->format = AV_PIX_FMT_VAAPI;
                fc->sw_format = AV_PIX_FMT_NV12;
                fc->width = out_w_;
                fc->height = out_h_;
                fc->initial_pool_size = 8;
                if (av_hwframe_ctx_init(vaapi_frames) < 0) {
                    av_buffer_unref(&vaapi_frames);
                    av_buffer_unref(&vaapi_dev);
                    avcodec_free_context(&ctx);
                    continue;
                }
                ctx->pix_fmt = AV_PIX_FMT_VAAPI;
                ctx->hw_frames_ctx = av_buffer_ref(vaapi_frames);
            } else if (is_vt || is_qsv) {
                // the one plain layout QSV takes: with YUV420P it never opened,
                // and a server with Intel graphics encoded on its processor
                ctx->pix_fmt = AV_PIX_FMT_NV12;
            } else {
                ctx->pix_fmt = rgb_in ? AV_PIX_FMT_BGR0 : AV_PIX_FMT_YUV420P;
            }
            ctx->time_base = AVRational{1, 90000};  // pts are the frame's own time
            ctx->framerate = AVRational{fps, 1};
            ctx->bit_rate = static_cast<int64_t>(kbps) * 1000LL;
            ctx->rc_max_rate = ctx->bit_rate;
            ctx->rc_buffer_size = static_cast<int>(vbv_bits(kbps, fps));
            ctx->gop_size = attempt.intra_refresh ? fps : std::max(1, fps * profile_.idr_interval_seconds);
            if (!rgb_in) {
                // what swscale makes of RGB. unsaid, a receiver guesses by the
                // picture's height, and HD colors came out a little wrong
                ctx->colorspace = AVCOL_SPC_SMPTE170M;
                ctx->color_range = AVCOL_RANGE_MPEG;
            }
            ctx->max_b_frames = 0;  // Zero B-frames (§6)
            ctx->flags |= AV_CODEC_FLAG_LOW_DELAY;

            AVDictionary *opts = nullptr;
            if (is_nvenc) {
                av_dict_set(&opts, "preset", profile_.high_quality ? "p3" : "p1", 0);
                av_dict_set(&opts, "tune", "ull", 0);
                av_dict_set(&opts, "zerolatency", "1", 0);
                av_dict_set(&opts, "forced-idr", "1", 0);
                av_dict_set(&opts, "rc", "cbr", 0);
                av_dict_set(&opts, "rc-lookahead", "0", 0);
                av_dict_set(&opts, "delay", "0", 0);
                if (attempt.intra_refresh) av_dict_set(&opts, "intra-refresh", "1", 0);
            } else if (is_vt) {
                av_dict_set(&opts, "realtime", "1", 0);
                av_dict_set(&opts, "allow_sw", "0", 0);
            } else if (is_amf) {
                av_dict_set(&opts, "usage", "ultralowlatency", 0);
                av_dict_set(&opts, "quality", "speed", 0);
                av_dict_set(&opts, "rc", "cbr", 0);
                av_dict_set(&opts, "forced_idr", "1", 0);
            } else if (is_qsv) {
                av_dict_set(&opts, "preset", "veryfast", 0);
                av_dict_set(&opts, "look_ahead", "0", 0);
                av_dict_set(&opts, "async_depth", "1", 0);
                av_dict_set(&opts, "forced_idr", "1", 0);
            } else if (is_vaapi) {
                av_dict_set(&opts, "rc_mode", "CBR", 0);
            } else {
                av_dict_set(&opts, "preset", "ultrafast", 0);
                av_dict_set(&opts, "tune", "zerolatency", 0);
                av_dict_set(&opts, "profile", "baseline", 0);
                av_dict_set(&opts, "forced-idr", "1", 0);
                av_dict_set(&opts, "x264-params",
                            attempt.intra_refresh ? "repeat-headers=1:aud=1:scenecut=0:bframes=0:intra-refresh=1"
                                                  : "repeat-headers=1:aud=1:scenecut=0:bframes=0", 0);
            }

            if (avcodec_open2(ctx, codec, &opts) == 0) {
                av_dict_free(&opts);
                refused_.erase(attempt_key);
                if (vaapi_frames) av_buffer_unref(&vaapi_frames);
                hw_device_ctx_ = vaapi_dev;
                vcodec_ctx_ = ctx;
                enc_pix_fmt_ = is_vaapi ? AV_PIX_FMT_NV12 : ctx->pix_fmt;
                using_hevc_ = attempt.hevc;
                profile_.video_codec = attempt.hevc ? "hevc" : "h264";
                profile_.encoder_name = name;
                intra_refresh_ = attempt.intra_refresh;
                applied_kbps_.store(kbps);
                const bool x264 = std::strcmp(name, "libx264") == 0;
                bitrate_in_place_ = is_nvenc || x264 || (is_qsv && LIBAVCODEC_VERSION_MAJOR >= 60);
                if (WebRtcBridge::test_hooks() && std::getenv("SOULSYNC_EMU_TEST_REOPEN")) bitrate_in_place_ = false;
                const char *reopen_env = std::getenv("SOULSYNC_EMU_DYNAMIC_HW_REOPEN");  // "0": never
                bitrate_dynamic_.store(bitrate_in_place_ || !reopen_env || std::strcmp(reopen_env, "0") != 0);
                if (!plan_) {
                    const int top = profile_.bitrate_kbps, floor = RateController::kFloorKbps;
                    // each change opens the encoder again, a keyframe with it:
                    // fewer and bigger ones than where a change is nearly free
                    if (!bitrate_in_place_) plan_.emplace(top, floor, 6.0, 0.6, 2.0);
                    else plan_.emplace(top, floor, x264 ? 0.0 : 2.0);
                }
                break;
            }
            av_dict_free(&opts);
            if (vaapi_frames) av_buffer_unref(&vaapi_frames);
            if (vaapi_dev) av_buffer_unref(&vaapi_dev);
            avcodec_free_context(&ctx);
        }
        if (!vcodec_ctx_) {
            std::cerr << "[emu_host] failed to open any H.264 encoder\n";
            return false;
        }

        yuv_frame_ = av_frame_alloc();
        if (!yuv_frame_) {
            close_video_encoder_locked();
            return false;
        }
        yuv_frame_->format = enc_pix_fmt_;
        yuv_frame_->width = out_w_;
        yuv_frame_->height = out_h_;
        vpkt_ = av_packet_alloc();
        if (!vpkt_ || av_frame_get_buffer(yuv_frame_, 32) < 0) {
            close_video_encoder_locked();
            return false;
        }
        if (smooth_) encoder_size_.store((uint64_t(out_w_) << 32) | uint32_t(out_h_));
        return true;
    }

    // the stream's height now: a step down while the link is thin (QualityStep)
    int stream_height_locked() const {
        int level = quality_level_.load();
        if (level == 0) return profile_.scale_height;
        if (level == 1) return std::max(240, (profile_.scale_height * 2 / 3) & ~1);
        return std::max(240, (profile_.scale_height / 2) & ~1);
    }

    // the encoder's frame rate now: half at the lowest quality step
    int stream_fps_locked() const {
        int fps = std::max(1, profile_.stream_fps);
        return quality_level_.load() >= 2 ? std::max(1, fps / 2) : fps;
    }

    // the encoder closed, to open again at a new size or bitrate on the next frame
    void close_video_encoder_locked() {
        encoder_size_.store(0);
        zero_copy_active_.store(false);
        {
            std::lock_guard<std::mutex> plk(cuda_pool_mu_);
            if (cuda_frames_ctx_) av_buffer_unref(&cuda_frames_ctx_);
            cuda_frames_w_ = 0;
            cuda_frames_h_ = 0;
        }
        timeline_.clear();
        if (vcodec_ctx_) avcodec_free_context(&vcodec_ctx_);
        if (hw_frame_) av_frame_free(&hw_frame_);
        if (hw_device_ctx_) av_buffer_unref(&hw_device_ctx_);
        if (yuv_frame_) av_frame_free(&yuv_frame_);
        if (vpkt_) av_packet_free(&vpkt_);
    }

    // a new bitrate from the rate controller, on the open encoder: NVENC and
    // x264 take it on the next frame (NVENC with an IDR), QSV too. the others
    // are opened again instead
    void apply_bitrate_locked(int kbps) {
        applied_kbps_.store(kbps);
        if (!vcodec_ctx_) return;
        const int fps = stream_fps_locked();
        vcodec_ctx_->bit_rate = static_cast<int64_t>(kbps) * 1000LL;
        vcodec_ctx_->rc_max_rate = vcodec_ctx_->bit_rate;
        vcodec_ctx_->rc_buffer_size = static_cast<int>(vbv_bits(kbps, fps));
    }

    void note_frame_size(int bytes, bool key) {
        std::lock_guard<std::mutex> lk(size_mu_);
        auto now = std::chrono::steady_clock::now();
        if (now - size_window_ > std::chrono::seconds(5)) {
            recent_max_bytes_ = window_max_bytes_;
            window_max_bytes_ = 0;
            size_window_ = now;
        }
        window_max_bytes_ = std::max(window_max_bytes_, bytes);
        recent_max_bytes_ = std::max(recent_max_bytes_, bytes);
        avg_bytes_ = avg_bytes_ == 0 ? bytes : (avg_bytes_ * 31 + bytes) / 32;
        if (key) last_key_bytes_ = bytes;
    }

    bool ensure_opus_pipeline_locked() {
        if (!swr_ctx_) {
            AVChannelLayout stereo = AV_CHANNEL_LAYOUT_STEREO;
            int in_rate = std::max(8000, static_cast<int>(std::llround(core_audio_rate_)));
            if (swr_alloc_set_opts2(&swr_ctx_, &stereo, AV_SAMPLE_FMT_S16, kAudioOutRate,
                                    &stereo, AV_SAMPLE_FMT_S16, in_rate, 0, nullptr) < 0 ||
                swr_init(swr_ctx_) < 0) {
                swr_free(&swr_ctx_);
                return false;
            }
        }
        if (!opus_enc_) {
            int err = 0;
            opus_enc_ = opus_encoder_create(kAudioOutRate, 2, OPUS_APPLICATION_RESTRICTED_LOWDELAY, &err);
            if (!opus_enc_ || err != OPUS_OK) return false;
            opus_encoder_ctl(opus_enc_, OPUS_SET_BITRATE(96000));
            opus_encoder_ctl(opus_enc_, OPUS_SET_INBAND_FEC(1));
            applied_opus_loss_pct_ = opus_loss_pct_.load(std::memory_order_relaxed);
            opus_encoder_ctl(opus_enc_, OPUS_SET_PACKET_LOSS_PERC(applied_opus_loss_pct_));
        }
        return true;
    }

    bool ensure_aac_pipeline_locked() {
        if (aac_ctx_) return true;
        const AVCodec *aac = avcodec_find_encoder(AV_CODEC_ID_AAC);
        if (!aac) return false;
        aac_ctx_ = avcodec_alloc_context3(aac);
        if (!aac_ctx_) return false;
        aac_ctx_->sample_rate = kAudioOutRate;
        av_channel_layout_default(&aac_ctx_->ch_layout, 2);
        aac_ctx_->sample_fmt = AV_SAMPLE_FMT_FLTP;
        aac_ctx_->bit_rate = 128000;
        aac_ctx_->time_base = AVRational{1, kAudioOutRate};
        aac_ctx_->flags |= AV_CODEC_FLAG_GLOBAL_HEADER;
        if (avcodec_open2(aac_ctx_, aac, nullptr) == 0) {
            aac_frame_ = av_frame_alloc();
            aac_frame_->format = aac_ctx_->sample_fmt;
            av_channel_layout_copy(&aac_frame_->ch_layout, &aac_ctx_->ch_layout);
            aac_frame_->sample_rate = aac_ctx_->sample_rate;
            aac_frame_->nb_samples = aac_ctx_->frame_size;
            av_frame_get_buffer(aac_frame_, 0);
            if (!apkt_) apkt_ = av_packet_alloc();
            return true;
        }
        avcodec_free_context(&aac_ctx_);
        return false;
    }

    void hls_audio_loop() {
        while (true) {
            HlsAudioChunk chunk;
            {
                std::unique_lock<std::mutex> qlk(hls_q_mu_);
                hls_q_cv_.wait(qlk, [this]() { return !hls_q_.empty() || !hls_audio_run_.load(); });
                if (!hls_audio_run_.load()) return;
                chunk = std::move(hls_q_.front());
                hls_q_.pop_front();
            }
            if (chunk.pcm.empty()) continue;
            std::lock_guard<std::mutex> lk(mu_);
            if (!hls_aac_enabled_.load() || !hls_ctx_ || !hls_astream_) continue;
            if (!ensure_aac_pipeline_locked() || !aac_ctx_ || !aac_frame_ || !apkt_) continue;

            const int64_t out_samples = static_cast<int64_t>(chunk.pcm.size() / 2);
            const int64_t want = chunk.position - aac_base_;
            const int64_t have = aac_pts_ + static_cast<int64_t>(aac_fifo_.size() / 2);
            const int64_t hole = want - have;
            int64_t skip = 0;
            if (hole > static_cast<int64_t>(kAudioOutRate) * kHlsMaxSilenceSeconds) {
                std::cerr << "[emu_host] hls: a " << hole * 1000 / kAudioOutRate
                          << " ms hole in the sound, the playlist starts again" << std::endl;
                close_hls_muxer_locked();
                hls_reopen_ = true;
                hls_restarts_++;
                force_key_.store(true);  // the new playlist starts on a keyframe
                continue;
            }
            if (hole > 0) {
                aac_fifo_.insert(aac_fifo_.end(), static_cast<size_t>(hole) * 2, int16_t{0});
                hls_silence_samples_ += static_cast<uint64_t>(hole);
            } else if (hole < 0) {
                skip = std::min<int64_t>(-hole, out_samples);
            }
            aac_fifo_.insert(aac_fifo_.end(), chunk.pcm.begin() + static_cast<size_t>(skip) * 2,
                             chunk.pcm.end());
            const size_t frame_sz = static_cast<size_t>(aac_ctx_->frame_size);
            while (aac_fifo_.size() >= frame_sz * 2) {
                av_frame_make_writable(aac_frame_);
                float *ch0 = reinterpret_cast<float *>(aac_frame_->data[0]);
                float *ch1 = reinterpret_cast<float *>(aac_frame_->data[1]);
                for (size_t i = 0; i < frame_sz; ++i) {
                    ch0[i] = static_cast<float>(aac_fifo_[i * 2]) / 32768.0f;
                    ch1[i] = static_cast<float>(aac_fifo_[i * 2 + 1]) / 32768.0f;
                }
                aac_frame_->pts = aac_pts_;
                aac_pts_ += static_cast<int64_t>(frame_sz);
                aac_fifo_.erase(aac_fifo_.begin(), aac_fifo_.begin() + frame_sz * 2);

                if (avcodec_send_frame(aac_ctx_, aac_frame_) == 0) {
                    while (avcodec_receive_packet(aac_ctx_, apkt_) == 0) {
                        apkt_->stream_index = hls_astream_->index;
                        av_packet_rescale_ts(apkt_, aac_ctx_->time_base, hls_astream_->time_base);
                        av_interleaved_write_frame(hls_ctx_, apkt_);
                        av_packet_unref(apkt_);
                        aac_frames_encoded_++;
                    }
                }
            }
        }
    }

    void close_hls_muxer_locked() {
        if (!hls_ctx_) return;
        av_write_trailer(hls_ctx_);
        if (hls_ctx_->pb && !(hls_ctx_->oformat->flags & AVFMT_NOFILE)) {
            avio_closep(&hls_ctx_->pb);
        }
        avformat_free_context(hls_ctx_);
        hls_ctx_ = nullptr;
        hls_vstream_ = nullptr;
        hls_astream_ = nullptr;
    }

    static std::vector<uint8_t> extract_sps_pps_annexb(const uint8_t *data, int size) {
        std::vector<uint8_t> out;
        if (!data || size < 5) return out;
        auto find_sc = [&](int from) -> int {
            for (int i = from; i + 3 < size; ++i) {
                if (data[i] == 0 && data[i + 1] == 0 &&
                    (data[i + 2] == 1 || (data[i + 2] == 0 && data[i + 3] == 1))) {
                    return i;
                }
            }
            return -1;
        };
        int pos = find_sc(0);
        while (pos >= 0 && pos < size) {
            int sc_len = (data[pos + 2] == 1) ? 3 : 4;
            int nal_start = pos + sc_len;
            int next = find_sc(nal_start);
            int nal_end = (next >= 0) ? next : size;
            if (nal_start < nal_end) {
                uint8_t nal_type = data[nal_start] & 0x1Fu;
                if (nal_type == 7 || nal_type == 8) {  // SPS (7) or PPS (8)
                    out.insert(out.end(), data + pos, data + nal_end);
                }
            }
            pos = next;
        }
        return out;
    }

    void init_hls_muxer_locked(const uint8_t *idr_data, int idr_size) {
        if (hls_dir_.empty() || !vcodec_ctx_) return;
        std::error_code ec;
        fs::create_directories(hls_dir_, ec);
        // forward slashes: on Windows fs::path joins with a backslash, and the
        // HLS muxer puts init.mp4 in the playlist's dirname by the last '/':
        // the folder above, where the server never looks (a spectator got 404)
        std::string playlist = (fs::path(hls_dir_) / "index.m3u8").generic_string();
        std::string seg_pattern = (fs::path(hls_dir_) / "seg_%05d.m4s").generic_string();

        if (avformat_alloc_output_context2(&hls_ctx_, nullptr, "hls", playlist.c_str()) < 0 || !hls_ctx_) {
            return;
        }
        hls_vstream_ = avformat_new_stream(hls_ctx_, nullptr);
        if (!hls_vstream_) {
            avformat_free_context(hls_ctx_);
            hls_ctx_ = nullptr;
            return;
        }
        avcodec_parameters_from_context(hls_vstream_->codecpar, vcodec_ctx_);
        if (hls_vstream_->codecpar->extradata_size == 0) {
            auto sps_pps = extract_sps_pps_annexb(idr_data, idr_size);
            if (!sps_pps.empty()) {
                hls_vstream_->codecpar->extradata = static_cast<uint8_t *>(
                    av_mallocz(sps_pps.size() + AV_INPUT_BUFFER_PADDING_SIZE));
                if (hls_vstream_->codecpar->extradata) {
                    std::memcpy(hls_vstream_->codecpar->extradata, sps_pps.data(), sps_pps.size());
                    hls_vstream_->codecpar->extradata_size = static_cast<int>(sps_pps.size());
                }
            }
        }
        hls_vstream_->time_base = AVRational{1, 90000};

        if (ensure_aac_pipeline_locked() && aac_ctx_) {
            hls_astream_ = avformat_new_stream(hls_ctx_, nullptr);
            if (hls_astream_) {
                avcodec_parameters_from_context(hls_astream_->codecpar, aac_ctx_);
                hls_astream_->time_base = aac_ctx_->time_base;
            }
        }

        AVDictionary *opts = nullptr;
        av_dict_set(&opts, "hls_time", std::to_string(profile_.idr_interval_seconds).c_str(), 0);
        av_dict_set(&opts, "hls_list_size", "6", 0);
        av_dict_set(&opts, "hls_segment_type", "fmp4", 0);
        av_dict_set(&opts, "hls_fmp4_init_filename", "init.mp4", 0);
        av_dict_set(&opts, "hls_segment_filename", seg_pattern.c_str(), 0);
        // started again after a long stall: the same playlist goes on, with a
        // discontinuity (the old segments' clock doesn't run into the new one's)
        av_dict_set(&opts, "hls_flags",
                    hls_reopen_ ? "delete_segments+independent_segments+temp_file+append_list+discont_start"
                                : "delete_segments+independent_segments+temp_file",
                    0);
        hls_reopen_ = false;

        if (avformat_write_header(hls_ctx_, &opts) < 0) {
            av_dict_free(&opts);
            avformat_free_context(hls_ctx_);
            hls_ctx_ = nullptr;
            hls_vstream_ = nullptr;
            hls_astream_ = nullptr;
            return;
        }
        av_dict_free(&opts);
    }

    AVCodecContext *vcodec_ctx_ = nullptr;
    AVBufferRef *hw_device_ctx_ = nullptr;
    std::mutex cuda_pool_mu_;
    AVBufferRef *cuda_frames_ctx_ = nullptr;
    unsigned cuda_frames_w_ = 0;
    unsigned cuda_frames_h_ = 0;
    AVFrame *hw_frame_ = nullptr;
    AVFrame *box_cuda_frame_ = nullptr;
    bool bitrate_in_place_ = true;
    std::map<std::string, std::chrono::steady_clock::time_point> refused_;  // encoders that wouldn't open
    AVCodecContext *aac_ctx_ = nullptr;
    AVFormatContext *hls_ctx_ = nullptr;
    AVStream *hls_vstream_ = nullptr;
    AVStream *hls_astream_ = nullptr;
    SwsContext *sws_ctx_ = nullptr;
    SwrContext *swr_ctx_ = nullptr;
    AVFrame *yuv_frame_ = nullptr;
    AVFrame *aac_frame_ = nullptr;
    AVPacket *vpkt_ = nullptr;
    AVPacket *apkt_ = nullptr;
    OpusEncoder *opus_enc_ = nullptr;
    int applied_opus_loss_pct_ = 0;
    struct HlsAudioChunk {
        int64_t position = 0;
        std::vector<int16_t> pcm;
    };
    std::mutex hls_q_mu_;
    std::condition_variable hls_q_cv_;
    std::deque<HlsAudioChunk> hls_q_;
    std::atomic<bool> hls_audio_run_{false};
    std::thread hls_audio_thread_;
    int out_w_ = 640;
    int out_h_ = 480;
    bool smooth_ = false;
    std::atomic<uint64_t> encoder_size_{0};
    AVPixelFormat enc_pix_fmt_ = AV_PIX_FMT_YUV420P;
    std::mutex box_mu_;
    std::condition_variable box_cv_;
    std::vector<uint8_t> box_;
    unsigned box_w_ = 0, box_h_ = 0;
    enum retro_pixel_format box_fmt_ = RETRO_PIXEL_FORMAT_XRGB8888;
    bool box_smooth_ = false;
    bool box_pending_ = false;
    int64_t box_index_ = 0;
    int64_t push_index_ = 0;
    std::atomic<bool> encoder_run_{false};
    std::thread encoder_thread_;
    int64_t last_pts_90k_ = -1;
    double box_time_ = 0.0;
    std::chrono::steady_clock::time_point box_enqueued_at_{};
    bool using_hevc_ = false;
    bool using_2d_3x_ = false;
    std::array<uint64_t, 4> box_seqs_{};
    FrameTimeline timeline_;
    int64_t audio_next_pos_ = 0;
    int64_t aac_base_ = 0;
    bool hls_reopen_ = false;
    int64_t hls_vpts_base_ = 0;
    int64_t opus_pts_48k_ = 0;
    int64_t aac_pts_ = 0;
    int last_swr_delta_ = 0;
    StereoPackets<kOpusFrameSamples> opus_fifo_;
    std::vector<int16_t> resampled_;
    std::vector<int16_t> aac_fifo_;
#endif

    // Public telemetry and display configuration also exist in minimal builds.
    mutable std::mutex video_mu_;
    double display_aspect_ = 0.0;
    std::atomic<double> encode_ms_{0.0};
    std::atomic<double> scale_ms_{0.0};
    std::atomic<double> emu_to_send_ms_{0.0};
    std::atomic<int> stream_w_{0};
    std::atomic<int> stream_h_{0};
    std::atomic<bool> is_2d_{false};
    std::atomic<bool> zero_copy_requested_{false};
    std::atomic<bool> zero_copy_failed_{false};
    std::atomic<bool> zero_copy_active_{false};
    std::atomic<int> cuda_device_index_{0};
    std::atomic<uint64_t> zero_copy_frames_{0};
    std::atomic<uint64_t> box_dropped_{0};
    uint64_t hls_silence_samples_ = 0;
    uint64_t hls_restarts_ = 0;
    mutable std::mutex mu_;
    mutable std::mutex audio_mu_;
    std::atomic<int> opus_loss_pct_{0};
    EncodeProfile &profile_;
    GamePeers &webrtc_;
    std::string hls_dir_;
    double core_audio_rate_ = 48000.0;
    std::atomic<bool> hls_aac_enabled_{false};
    std::atomic<uint64_t> encoded_frames_{0};
    std::atomic<uint64_t> stills_sent_{0};
    PixelScaler pixels_;  // the encoder thread's
    std::atomic<uint64_t> opus_frames_encoded_{0};
    std::atomic<uint64_t> aac_frames_encoded_{0};
    std::atomic<uint64_t> hls_packets_written_{0};
    double last_key_at_ = 0.0;
    std::atomic<bool> intra_refresh_{false};
    std::atomic<bool> force_key_{false};
    mutable std::mutex key_mu_;
    KeyframeGate key_gate_{0.3};
    std::atomic<int> target_kbps_{0};
    std::atomic<int> applied_kbps_{0};
    std::atomic<double> hold_until_{0.0};
    std::atomic<bool> draining_{false};
    std::atomic<bool> bitrate_dynamic_{true};
    std::optional<BitratePlan> plan_;
    QualityStep quality_;
    std::atomic<int> quality_level_{0};
    std::atomic<double> owed_s_{0.0};
    std::atomic<uint64_t> keyframes_sent_{0};
    mutable std::mutex size_mu_;
    std::chrono::steady_clock::time_point size_window_{};
    int window_max_bytes_ = 0;
    int recent_max_bytes_ = 0;
    int avg_bytes_ = 0;
    int last_key_bytes_ = 0;
    // the media clock (the emulation thread's), and the sound's place on it
    std::chrono::steady_clock::time_point epoch_{};
    bool epoch_set_ = false;
    AudioClock audio_clock_;
};

/* ── Leaving ───────────────────────────────────────────────────────────── */

[[noreturn]] static void end_now(int code) {
#ifdef _WIN32
    // not _Exit: on Windows that runs every DLL's detach, and Dolphin's hangs there
    TerminateProcess(GetCurrentProcess(), static_cast<UINT>(code));
#endif
    std::_Exit(code);
}

// a core that never finishes unloading (Dolphin: its threads don't stop) kept
// the host alive for good. the game's save is written before the unload, so
// past 8 s the host just ends
static void end_in_8s(int code = 0) {
    std::thread([code]() {
        std::this_thread::sleep_for(std::chrono::seconds(8));
        std::cerr << "[emu-host] the core didn't finish unloading in 8 s: ending" << std::endl;
        if (!code) std::cout << json({{"ok", true}, {"stopped", true}, {"forced", true}}).dump() << std::endl;
        end_now(code);
    }).detach();
}

/* ── Main Emulation Session Host ───────────────────────────────────────── */

class EmuHostSession {
    static constexpr std::chrono::microseconds kFrameSpin{
#ifdef _WIN32
        1500  // a 1 ms timer wakes up to 1 ms late, and now and then a bit more
#else
        300
#endif
    };

public:
    EmuHostSession() : media_(encode_, webrtc_) {
        slots_[0].bound = true;  // P1 bound on launch
        webrtc_.set_input_handler([this](int slot, const PadInput &pad, uint64_t seq, uint64_t epoch) {
            apply_input(slot, pad, seq, epoch, 0);
        });
        webrtc_.set_key_handler([this](int vk, bool down, int mods) { apply_key(vk, down, mods, 0); });
        for (int seat = 1; seat <= 4; ++seat) {
            webrtc_.set_player_handler(seat, [this, seat](int slot, const PadInput &pad, uint64_t seq, uint64_t epoch) {
                if (slot == seat) apply_input(slot, pad, seq, epoch, seat);
            });
            webrtc_.set_player_key_handler(seat, [this, seat](int vk, bool down, int mods) { apply_key(vk, down, mods, seat); });
            webrtc_.set_player_net_handler(seat, [this, seat](double loss_pct, double rtt_ms, double recv_kbps, double jitter_ms, Delivery delivery) {
                on_net_report(loss_pct, rtt_ms, recv_kbps, static_cast<size_t>(seat), jitter_ms, delivery);
            });
            webrtc_.set_player_open_handler(seat, [this, seat]() {
                new_player(seat);
                std::lock_guard<std::mutex> lk(rate_mu_);
                rate_.reset_peer(static_cast<size_t>(seat));
            });
        }
        webrtc_.set_keyframe_handler([this]() { media_.request_keyframe(); });
        webrtc_.set_net_handler([this](double loss_pct, double rtt_ms, double recv_kbps, double jitter_ms, Delivery delivery) {
            on_net_report(loss_pct, rtt_ms, recv_kbps, 0, jitter_ms, delivery);
        });
        webrtc_.set_open_handler([this]() {
            new_player(0);
            std::lock_guard<std::mutex> lk(rate_mu_);
            rate_.reset_peer(0);
        });
        const char *hevc_env = std::getenv("SOULSYNC_EMU_PREFER_HEVC");
        if (hevc_env && std::strcmp(hevc_env, "1") == 0 && MediaPipeline::has_hevc_hw_encoder()) {
            webrtc_.set_allow_hevc(true);
        }
    }

    // the client's once-a-second report: the bitrate follows the conservative
    // minimum across active peers (host + remote drivers/co-op), under ceiling
    void on_net_report(double loss_pct, double rtt_ms, double recv_kbps = 0.0, size_t peer_idx = 0,
                       double jitter_ms = 0.0, Delivery delivery = {}) {
        // a client's numbers: anything not a finite number is unknown (0)
        auto finite_or_0 = [](double v) { return std::isfinite(v) ? v : 0.0; };
        loss_pct = std::clamp(finite_or_0(loss_pct), 0.0, 100.0);
        rtt_ms = std::clamp(finite_or_0(rtt_ms), 0.0, 60000.0);
        recv_kbps = std::clamp(finite_or_0(recv_kbps), 0.0, 100000.0);
        jitter_ms = std::clamp(finite_or_0(jitter_ms), 0.0, 60000.0);
        std::lock_guard<std::mutex> lk(rate_mu_);
        double now = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
        if (WebRtcBridge::test_hooks()) {
            // the emulated link's queue shows in a real link's round trip; and
            // wifi's spikes: one report in six 150 ms up
            // and a real path's own 20 ms (localhost's ICE round trip reads 0: unknown)
            rtt_ms += 20.0 + webrtc_.test_link_queue_ms();
            if (test_rtt_spikes_.load() && (++test_reports_ % 6) == 0) rtt_ms += 150.0;
        }
        net_loss_pct_ = loss_pct;
        net_rtt_ms_ = rtt_ms;
        int next = rate_.on_report(peer_idx, loss_pct, rtt_ms, now, recv_kbps, media_.bitrate_kbps(), jitter_ms, delivery);
        if (next > 0) media_.set_target_bitrate(next);
        media_.let_link_drain(rate_.drain_ms(peer_idx, now));
        media_.set_audio_loss_pct(rate_.opus_fec_loss_pct(now));
        WebRtcBridge::set_sound_twice(media_.bitrate_kbps() >= 1500);
    }

    void on_wan_offer(size_t peer_idx) {
        std::lock_guard<std::mutex> lk(rate_mu_);
        double now = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
        int target = rate_.start_wan_peer(peer_idx, now);
        if (target > 0) media_.set_target_bitrate(target);
    }

    ~EmuHostSession() { stop(); }

    void set_directories(const std::string &system_dir, const std::string &save_dir,
                         const std::string &sram_path, const std::string &hls_dir) {
        system_dir_ = system_dir;
        save_dir_ = save_dir;
        sram_path_ = sram_path;
        hls_dir_ = hls_dir;
    }

    void set_stream_config(int stream_fps, int scale_height, int bitrate_kbps, bool high_quality) {
        encode_.high_quality = high_quality;
        encode_.stream_fps = std::clamp(stream_fps, 25, 120);
        encode_.scale_height = std::clamp(scale_height, 240, 2160);
        encode_.bitrate_kbps = std::clamp(bitrate_kbps, 500, high_quality ? 55000 : 30000);
        drc_.stream_fps = static_cast<double>(encode_.stream_fps);
        std::lock_guard<std::mutex> lk(rate_mu_);
        rate_.set_ceiling(encode_.bitrate_kbps);
    }

    // test hook: drop_pct is lost for good (before the NACK responder);
    // link_loss_pct NACK repairs (wifi); link_kbps a bandwidth with a queue
    // (a mobile link); rtt_spikes adds wifi's one-report round-trip spikes
    void set_test_network(int drop_pct, int link_loss_pct, int link_kbps, bool rtt_spikes, int audio_drop_pct = 0) {
        webrtc_.set_test_drop_pct(drop_pct);
        webrtc_.set_test_audio_drop_pct(audio_drop_pct);
        webrtc_.set_test_link(link_loss_pct, link_kbps);
        test_rtt_spikes_.store(rtt_spikes);
    }

    void set_test_stall(int ms) { test_stall_ms_.store(ms); }

    void set_option_overrides(const json &overrides) { options_.set_overrides(overrides); }

    // hold the game at its first frame until someone is watching (the default):
    // a console's boot intro played out while the browser was still connecting
    void set_wait_for_viewer(bool wait) { awaiting_viewer_.store(wait); }
    void set_emulate(bool emulate) { emulate_ = emulate; }

    // the core and game load on the emulation thread, which then owns every
    // call into the core: an OpenGL context is current on one thread, and a
    // 3D core's save states and its frames touch it. this waits for the load
    bool start(const std::string &core_path, const std::string &rom_path, bool list_only = false) {
        std::promise<bool> loaded;
        auto ready = loaded.get_future();
        running_.store(true);
        emu_thread_ = std::thread([this, core_path, rom_path, list_only, &loaded]() {
            bool ok = list_only ? load_core_only(core_path) : load_core_and_rom(core_path, rom_path);
            loaded.set_value(ok);
            if (!ok || list_only) {
                unload();
                running_.store(false);
                return;
            }
            emulation_loop();
            const bool closed = closed_itself_ && !stopped_.load();
            if (closed) end_in_8s(kClosedItself);
            unload();  // its save is on the disk now
            if (closed) {
                webrtc_.close();
#ifdef SOULSYNC_WITH_WEBRTC
                rtc::Cleanup().wait_for(std::chrono::seconds(1));  // the players hear it's over, not nothing
#endif
                // the server reads why from here, and from how it ended
                const bool said = core_said_[0] && std::chrono::steady_clock::now() - core_said_at_ < std::chrono::seconds(5);
                std::cerr << "the game closed itself: " << (said ? core_said_ : "") << std::endl;
                end_now(kClosedItself);
            }
        });
        bool ok = ready.get();
        if (!ok || list_only) {
            if (emu_thread_.joinable()) emu_thread_.join();
        }
        return ok;
    }

    void stop() {
        if (stopped_.exchange(true)) return;
        running_.store(false);
        tasks_cv_.notify_all();
        if (emu_thread_.joinable()) emu_thread_.join();
        webrtc_.close();
        media_.shutdown();
    }

    void set_paused(bool p) {
        {
            std::lock_guard<std::mutex> lk(input_mu_);
            paused_.store(p);
            if (p) for (auto &st : slots_) st.taps = {};
        }
        tasks_cv_.notify_all();
        if (p) on_emu<bool>([this]() { save_sram_now(); return true; });
    }

    // the viewer is here (or the server says go): let the game run
    void release_hold() {
        awaiting_viewer_.store(false);
        tasks_cv_.notify_all();
    }

    bool apply_input(int slot, const PadInput &pad, uint64_t seq, uint64_t epoch, int source = -1) {
        std::lock_guard<std::mutex> lk(input_mu_);
        if (slot < 1 || slot > 4) return false;
        if (source == 0 && slot == 1 && remote_[0]) {
            const auto now = std::chrono::steady_clock::now();
            const bool moved = std::any_of(pad.axes.begin(), pad.axes.end(), [](int a) { return std::abs(a) > 16384; });
            if (!moved || !axis_since_.time_since_epoch().count()) axis_since_ = now;
            if (pad.buttons || (moved && now - axis_since_ > std::chrono::milliseconds(120))) {
                reclaim_.store(true);
                slots_[0].let_go();
            }
            return false;
        }
        if (source >= 0 && ((source != 0) != remote_[slot-1] || (slot == 1 && reclaim_.load())))
            return false;
        if (epoch != handoff_epoch_.load()) {
            dropped_stale_epoch_++;
            return false;
        }
        auto &st = slots_[slot - 1];
        if (!st.bound) return false;
        if (seq <= st.last_seq && st.last_seq != 0) {
            dropped_stale_seq_++;
            return false;
        }
        if (!paused_.load() && !awaiting_viewer_.load())
            st.taps.change(st.buttons_mask, pad.buttons);
        st.buttons_mask = pad.buttons;
        st.axes = pad.axes;
        st.l2 = pad.l2;
        st.r2 = pad.r2;
        st.last_seq = seq;
        return true;
    }

    // a player's new connection counts its input from 1 again: against the old
    // one's count everything it sent was "late" and dropped. 0: the host's own
    // page, which plays every seat nobody else was given
    void new_player(int source) {
        std::lock_guard<std::mutex> lk(input_mu_);
        for (int i = 0; i < 4; ++i) {
            if (source == 0 ? remote_[i] : i != source - 1) continue;
            slots_[i].let_go();
            slots_[i].last_seq = 0;
        }
    }

    // a typed key, from whoever sits in a seat: the host's own player while the
    // first one is theirs (source 0), a guest in the seat they were given
    void apply_key(int vk, bool down, int mods, int source) {
        {
            std::lock_guard<std::mutex> lk(input_mu_);
            if (source == 0 ? remote_[0] : !(remote_[source-1] && slots_[source-1].bound)) return;
        }
        if (vk > 0) keyboard_.key(vk, down, mods);
        else if (down) keyboard_.open();
        else keyboard_.let_go();
    }

    void advance_handoff_epoch(uint64_t explicit_epoch = 0, int guest = 0) {
        keyboard_.let_go();
        webrtc_.assign(1, guest);
        if (guest <= 0) {
            std::lock_guard<std::mutex> rlk(rate_mu_);
            rate_.clear_peer(1);
        }
        std::lock_guard<std::mutex> lk(input_mu_);
        remote_[0] = guest > 0;
        axis_since_ = {};
        reclaim_.store(false);
        uint64_t next = (explicit_epoch > handoff_epoch_.load())
                            ? explicit_epoch
                            : (handoff_epoch_.load() + 1);
        handoff_epoch_.store(next);
        for (auto &st : slots_) {
            st.let_go();
            st.last_seq = 0;
        }
        pending_zero_frame_.store(true);
        zero_frames_injected_++;
    }

    int effective_run_ahead(int requested_frames) const {
        // a 3D core's state save reads the GPU: run-ahead would do it every frame
        if (requested_frames <= 0 || hw_active_ || keyboard_.used()) return 0;
        if (!serialization_ok_ && !own_run_ahead_) return 0;
        std::lock_guard<std::mutex> lk(input_mu_);
        int bound_slots = 0;
        for (const auto &st : slots_) {
            if (st.bound) bound_slots++;
        }
        if (bound_slots > 1) return 0;
        return std::min(4, requested_frames);
    }

    void set_watcher_count(int watchers) {
        watcher_count_.store(std::max(0, watchers));
        media_.set_hls_audio_enabled(watcher_count_.load() > 0);
        if (watchers > 0) release_hold();
    }

    void set_slot_bound(int slot, bool bound, int profile = 0) {
        if (slot < 2 || slot > 4) return;
        webrtc_.assign(slot, bound ? profile : 0);
        if (!bound || profile <= 0) {
            std::lock_guard<std::mutex> rlk(rate_mu_);
            rate_.clear_peer(static_cast<size_t>(slot));
        }
        std::lock_guard<std::mutex> lk(input_mu_);
        remote_[slot-1] = bound && profile > 0;
        slots_[slot-1].last_seq = 0;
        if (slot >= 1 && slot <= 4) {
            slots_[slot - 1].bound = bound;
            if (!bound) slots_[slot - 1].let_go();
        }
    }

    bool swap_disc(unsigned disc_index) {
        return on_emu<bool>([this, disc_index]() {
            active_disc_index_ = disc_index;
            if (has_disk_cb_ && disk_cb_.set_eject_state && disk_cb_.set_image_index) {
                disk_cb_.set_eject_state(true);
                bool ok = disk_cb_.set_image_index(disc_index);
                disk_cb_.set_eject_state(false);
                return ok;
            }
            return true;
        });
    }

    // the core's state taken on the emulation thread, written on this one: a
    // PS2's is 40 MB and more, and the game stood still for the disk as well
    json save_state_rpc(const std::string &out_path) {
        std::vector<uint8_t> buf;
        const json took = on_emu<json>([this, &buf]() -> json {
            if (!serialize_size_fn_ || !serialize_fn_) {
                return {{"ok", false}, {"error", "core does not support serialization"}};
            }
            size_t sz = serialize_size_fn_();
            if (sz == 0) return {{"ok", false}, {"error", "serialize size is 0"}};
            buf.resize(sz);
            if (!serialize_fn_(buf.data(), sz)) {
                return {{"ok", false}, {"error", "retro_serialize failed"}};
            }
            return {{"ok", true}, {"size", sz}};
        });
        if (!took.value("ok", false)) return took;
        if (out_path.empty())
            return {{"ok", true}, {"size", buf.size()}, {"data_b64", base64_encode(buf.data(), buf.size())}};
        std::string why;
        if (!write_file_whole(out_path, buf.data(), buf.size(), &why)) return {{"ok", false}, {"error", why}};
        return {{"ok", true}, {"size", buf.size()}};
    }

    json load_state_rpc(const std::string &in_path, const std::string &data_b64) {
        return on_emu<json>([this, in_path, data_b64]() -> json {
            if (!serialize_size_fn_ || !unserialize_fn_) {
                return {{"ok", false}, {"error", "core does not support unserialize"}};
            }
            std::vector<uint8_t> buf;
            if (!in_path.empty()) {
                std::ifstream f(fs::u8path(in_path), std::ios::binary);
                if (!f) return {{"ok", false}, {"error", "state file not found"}};
                buf.assign(std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>());
            } else if (!data_b64.empty()) {
                buf = base64_decode(data_b64);
            }
            if (buf.empty()) return {{"ok", false}, {"error", "empty state"}};
            size_t expected = serialize_size_fn_();
            bool ok = !(expected > 0 && buf.size() != expected) && unserialize_fn_(buf.data(), buf.size());
            if (ok) keyboard_.unplugged();
            if (!ok && frames_emulated_ == 0) {
                // some cores start their emulator inside the first retro_run
                // (mupen64plus_next): until then a state is refused, or its
                // size reads wrong. Instant Resume loads before the first
                // frame, so keep it and try again after each frame
                pending_state_ = std::move(buf);
                pending_state_frames_ = 0;
                return {{"ok", true}, {"deferred", true}};
            }
            if (!ok && expected > 0 && buf.size() != expected) {
                return {{"ok", false}, {"error", "state size mismatch"}};
            }
            return {{"ok", ok}};
        });
    }

    json save_sram_rpc() {
        size_t bytes = on_emu<size_t>([this]() { return save_sram_now(); });
        const std::string why = save_writer_.error();
        if (!why.empty()) return {{"ok", false}, {"bytes", 0}, {"error", why}};
        return {{"ok", true}, {"bytes", bytes}};
    }

    // the next frame as a picture (a binary PPM): to see what a core draws, and
    // for a paused game's thumbnail. waits up to 3 s for a frame to come
    json snapshot_rpc(const std::string &path) {
        if (path.empty()) return {{"ok", false}, {"error", "no path"}};
        auto done = std::make_shared<std::promise<bool>>();
        auto answer = done->get_future();
        {
            std::lock_guard<std::mutex> lk(snap_mu_);
            snap_path_ = path;
            snap_done_ = done;
        }
        if (answer.wait_for(std::chrono::seconds(3)) != std::future_status::ready) {
            std::lock_guard<std::mutex> lk(snap_mu_);
            snap_path_.clear();
            snap_done_.reset();
            return {{"ok", false}, {"error", "no frame within 3 s (paused, or waiting for a viewer?)"}};
        }
        return {{"ok", answer.get()}, {"path", path}};
    }

    json core_options_rpc() {
        return on_emu<json>([this]() -> json { return {{"ok", true}, {"options", options_.describe()}}; });
    }

    json player_rpc(const json &req) {
        const int slot = req.value("peer_slot", 0);
        auto *peer = webrtc_.player(slot, req.value("peer_profile", 0));
        if (!peer) return {{"ok", false}, {"error", "Controller slot is no longer assigned"}};
        if (req.value("cmd", "") == "webrtc_ice")
            return peer->add_ice_candidate(req.value("candidate", ""), req.value("mid", ""));
        if (req.value("wan", false) && slot >= 0 && slot <= 4) {
            on_wan_offer(static_cast<size_t>(slot));
        }
        webrtc_.stop_guest(slot);
        auto result = peer->handle_offer(req.value("sdp", ""), req.value("type", "offer"),
                                  req.value("ice_servers", json::array()),
                                  req.value("audio_sync", true), req.value("native_sync", false),
                                  port_range_of(req), req.value("pixel_scale", false));
        if (result.value("ok", false) && !webrtc_.start_guest(slot))
            return {{"ok", false}, {"error", "Cannot start player media workers"}};
        return result;
    }
    json player_status() const {
        auto connected = json::array();
        for (int i = 1; i <= 4; ++i) if (webrtc_.player_connected(i)) connected.push_back(i);
        return {{"ok", true}, {"connected", connected}, {"reclaim", reclaim_.load()},
                {"epoch", handoff_epoch_.load()}};
    }

    // what this build can give a core, for the server (a 3D core on a host without 3D)
    json watch_rpc(const json &req) { return webrtc_.watch(req); }
    static json caps() {
        auto apis = json::array();
#ifdef SOULSYNC_HAS_GL
        apis.push_back("opengl");
#endif
#ifdef SOULSYNC_VK
        apis.push_back("vulkan");
#endif
        json result = {{"hw_render", apis}};
#ifdef SOULSYNC_WITH_WEBRTC
        result["watch_rtc"] = true;
        result["player_rtc"] = true;
#endif
#ifdef SOULSYNC_HAS_CUDA_GL_INTEROP
        result["cuda_zero_copy"] = true;
#endif
        return result;
    }

    json stats_json() const {
        auto sizes = media_.frame_bytes();
        json rate;
        {
            std::lock_guard<std::mutex> lk(rate_mu_);
            double now = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
            rate = {{"target_kbps", media_.bitrate_kbps()}, {"ceiling_kbps", rate_.ceiling()},
                    {"controller_kbps", rate_.effective_target(now)}, {"last_good_kbps", rate_.primary().last_good()},
                    {"fixed", media_.bitrate_fixed()}, {"quality_level", media_.quality_level()},
                    {"cuts", rate_.total_cuts()}, {"raises", rate_.total_raises()},
                    {"client_loss_pct", net_loss_pct_}, {"client_rtt_ms", net_rtt_ms_}};
        }
        return {
            // the latency work: keyframes only when asked, a one-frame VBV, sender
            // reports, render-on-decode, the input echo, the bitrate under loss
            {"intra_refresh", media_.intra_refresh()},
            // the game can be typed in: a player's menu offers a keyboard
            {"keyboard", keyboard_.wanted()},
            {"keyframes_sent", media_.keyframes_sent()},
            {"keyframe_requests", media_.keyframe_requests()},
            {"pli_received", webrtc_.pli_received()},
            {"frame_kb_max", std::round(sizes.first / 102.4) / 10},
            {"frame_kb_avg", std::round(sizes.second / 102.4) / 10},
            {"keyframe_kb", std::round(media_.recent_key_bytes() / 102.4) / 10},
            {"sender_reports", webrtc_.sender_reports()},
            {"playout_delay_ext", webrtc_.playout_delay_ext()},
            {"input_acks", webrtc_.frame_acks()},
            {"rate", rate},
            {"audio_clock", media_.audio_clock_json()},
            {"ok", true},
            {"native", true},
            {"core_loaded", game_loaded_.load()},
            {"video_codec", encode_.video_codec.load()},
            {"encoder", encode_.encoder_name.load()},
            {"renderer", hw_active_ ? renderer_name_ : std::string("software")},
            {"idr_interval_s", encode_.idr_interval_seconds},
            {"b_frames", encode_.b_frames},
            {"audio_frame_ms", encode_.audio_frame_ms},
            {"drc_core_fps", drc_.core_fps},
            {"drc_stream_fps", drc_.stream_fps},
            {"drc_ratio", drc_.compute_audio_ratio(0.5)},
            {"handoff_epoch", handoff_epoch_.load()},
            {"zero_frames_injected", zero_frames_injected_.load()},
            {"dropped_stale_epoch", dropped_stale_epoch_.load()},
            {"dropped_stale_seq", dropped_stale_seq_.load()},
            {"watchers", watcher_count_.load()},
            {"hls_aac_transcode", media_.hls_audio_enabled()},
            {"run_ahead_effective", std::min(run_ahead_now_.load(), effective_run_ahead(requested_run_ahead_.load()))},
            {"frames_emulated", frames_emulated_.load()},
            {"frames_encoded", media_.encoded_frames()},
            // frames the encoder skipped to stay on the newest (it fell behind)
            {"frames_skipped", media_.frames_dropped()},
            {"opus_frames", media_.opus_frames_encoded()},
            {"aac_frames", media_.aac_frames_encoded()},
            {"hls_packets", media_.hls_packets_written()},
            {"hls_silence_ms", media_.hls_silence_ms()}, {"hls_restarts", media_.hls_restarts()},
            {"webrtc_available", webrtc_.is_available()},
            {"webrtc_connected", webrtc_.connected()},
            {"rtp_video_packets", webrtc_.rtp_video_packets()},
            {"rtp_audio_packets", webrtc_.rtp_audio_packets()},
            {"rumble_events", rumble_events_.load()},
            // the battery save: how often it went to the disk, and why it couldn't
            {"saves_written", save_writer_.written()},
            {"save_error", save_writer_.error()},
            // a picture that stopped, sent again for somebody who needs it
            {"stills_sent", media_.stills_sent()},
            {"active_disc_index", active_disc_index_.load()},
            {"paused", paused_.load()},
            {"waiting_for_viewer", awaiting_viewer_.load()},
            // Readback is inside the frame. Encoding runs on another thread
            // and can overlap the next frame.
            {"audio_work_ms", std::round(audio_work_ms_.load() * 100) / 100},
            {"frame_ms", std::round(frame_ms_.load() * 100) / 100},
            {"frame_late_ms", std::round(late_ms_.load() * 100) / 100},
            {"frame_late_max_ms", std::round(late_max_ms_.load() * 100) / 100},
            {"readback_ms", std::round(readback_ms_.load() * 100) / 100},
            {"scale_ms", std::round(media_.scale_ms() * 100) / 100},
            {"encode_ms", std::round(media_.encode_ms() * 100) / 100},
            {"emu_to_send_ms", std::round(media_.emu_to_send_ms() * 100) / 100},
            {"stream_width", media_.stream_width()},
            {"stream_height", media_.stream_height_out()},
            {"is_2d", media_.is_2d()},
            {"zero_copy_requested", media_.zero_copy_requested()},
            {"zero_copy_active", media_.zero_copy_active()},
            {"zero_copy_frames", media_.zero_copy_frames()},
            {"frame_budget_ms", std::round(frame_period_ns_.load() / 10000.0) / 100},
        };
    }

    std::string last_error() const { return last_error_; }
    json options_json() const { return options_.describe(); }
    std::string renderer_name() const { return hw_active_ ? renderer_name_ : std::string("software"); }
    void set_requested_run_ahead(int frames) { requested_run_ahead_.store(std::max(0, frames)); }

private:
    // run fn on the emulation thread, between frames, and wait for its answer
    template <class R>
    R on_emu(std::function<R()> fn) {
        if (!running_.load() || std::this_thread::get_id() == emu_thread_.get_id()) {
            return fn();  // the thread is gone (or this is it): nothing else touches the core
        }
        auto task = std::make_shared<std::packaged_task<R()>>(std::move(fn));
        auto answer = task->get_future();
        {
            std::lock_guard<std::mutex> lk(tasks_mu_);
            tasks_.push_back([task]() { (*task)(); });
        }
        tasks_cv_.notify_all();
        return answer.get();
    }

    // how far from its time each frame started: the usual, and the worst of
    // the last few seconds
    void note_late(double ms) {
        ms = std::max(0.0, ms);
        late_ms_.store(late_ms_.load() * 0.98 + ms * 0.02);
        const auto now = std::chrono::steady_clock::now();
        if (now - late_window_ > std::chrono::seconds(5)) {
            late_max_ms_.store(late_window_max_);
            late_window_max_ = 0.0;
            late_window_ = now;
        }
        late_window_max_ = std::max(late_window_max_, ms);
        if (late_window_max_ > late_max_ms_.load()) late_max_ms_.store(late_window_max_);
    }

    void run_tasks() {
        std::deque<std::function<void()>> todo;
        {
            std::lock_guard<std::mutex> lk(tasks_mu_);
            todo.swap(tasks_);
        }
        for (auto &t : todo) t();
    }

    bool open_core(const std::string &core_path) {
        active_instance_ = this;
        handle_ = corelib::open(core_path);
        if (!handle_) {
            last_error_ = corelib::error();
            return false;
        }
        init_fn_ = reinterpret_cast<retro_init_fn>(corelib::sym(handle_, "retro_init"));
        deinit_fn_ = reinterpret_cast<retro_deinit_fn>(corelib::sym(handle_, "retro_deinit"));
        get_sys_info_fn_ = reinterpret_cast<retro_get_system_info_fn>(corelib::sym(handle_, "retro_get_system_info"));
        set_env_fn_ = reinterpret_cast<retro_set_environment_fn>(corelib::sym(handle_, "retro_set_environment"));
        set_video_fn_ = reinterpret_cast<retro_set_video_refresh_fn>(corelib::sym(handle_, "retro_set_video_refresh"));
        set_audio_fn_ = reinterpret_cast<retro_set_audio_sample_fn>(corelib::sym(handle_, "retro_set_audio_sample"));
        set_audio_batch_fn_ = reinterpret_cast<retro_set_audio_sample_batch_fn>(corelib::sym(handle_, "retro_set_audio_sample_batch"));
        set_input_poll_fn_ = reinterpret_cast<retro_set_input_poll_fn>(corelib::sym(handle_, "retro_set_input_poll"));
        set_input_state_fn_ = reinterpret_cast<retro_set_input_state_fn>(corelib::sym(handle_, "retro_set_input_state"));
        run_fn_ = reinterpret_cast<retro_run_fn>(corelib::sym(handle_, "retro_run"));
        load_game_fn_ = reinterpret_cast<retro_load_game_fn>(corelib::sym(handle_, "retro_load_game"));
        unload_game_fn_ = reinterpret_cast<retro_unload_game_fn>(corelib::sym(handle_, "retro_unload_game"));
        set_port_device_fn_ = reinterpret_cast<retro_set_controller_port_device_fn>(
            corelib::sym(handle_, "retro_set_controller_port_device"));
        serialize_size_fn_ = reinterpret_cast<retro_serialize_size_fn>(corelib::sym(handle_, "retro_serialize_size"));
        serialize_fn_ = reinterpret_cast<retro_serialize_fn>(corelib::sym(handle_, "retro_serialize"));
        unserialize_fn_ = reinterpret_cast<retro_unserialize_fn>(corelib::sym(handle_, "retro_unserialize"));
        get_av_info_fn_ = reinterpret_cast<retro_get_system_av_info_fn>(corelib::sym(handle_, "retro_get_system_av_info"));
        get_mem_data_fn_ = reinterpret_cast<retro_get_memory_data_fn>(corelib::sym(handle_, "retro_get_memory_data"));
        get_mem_size_fn_ = reinterpret_cast<retro_get_memory_size_fn>(corelib::sym(handle_, "retro_get_memory_size"));

        if (!init_fn_ || !run_fn_ || !load_game_fn_) {
            last_error_ = "missing required libretro symbols";
            corelib::close(handle_);
            handle_ = nullptr;
            return false;
        }

        if (set_env_fn_) set_env_fn_(&EmuHostSession::s_env_cb);
        if (set_video_fn_) set_video_fn_(&EmuHostSession::s_video_cb);
        if (set_audio_fn_) set_audio_fn_(&EmuHostSession::s_audio_sample_cb);
        if (set_audio_batch_fn_) set_audio_batch_fn_(&EmuHostSession::s_audio_batch_cb);
        if (set_input_poll_fn_) set_input_poll_fn_(&EmuHostSession::s_input_poll_cb);
        if (set_input_state_fn_) set_input_state_fn_(&EmuHostSession::s_input_state_cb);

        init_fn_();
        inited_ = true;
        return true;
    }

    // --list-options: the core's declared settings, without a game
    bool load_core_only(const std::string &core_path) { return open_core(core_path); }

    bool load_core_and_rom(const std::string &core_path, const std::string &rom_path) {
        if (!open_core(core_path)) return false;

        struct retro_system_info sys_info{};
        if (get_sys_info_fn_) get_sys_info_fn_(&sys_info);

        std::vector<uint8_t> rom_buf;
        struct retro_game_info game_info{};
        game_info.path = rom_path.c_str();
        if (!sys_info.need_fullpath && !rom_path.empty()) {
            std::ifstream rf(fs::u8path(rom_path), std::ios::binary);
            if (rf) {
                rom_buf.assign(std::istreambuf_iterator<char>(rf), std::istreambuf_iterator<char>());
                game_info.data = rom_buf.data();
                game_info.size = rom_buf.size();
            }
        }

        if (!load_game_fn_(&game_info)) {
            last_error_ = "retro_load_game returned false";
            if (!hw_wanted_api_.empty()) {
                last_error_ += " (the core asked for " + hw_wanted_api_ + " rendering, which this game host can't give)";
            }
            return false;
        }
        game_loaded_.store(true);
        // a controller in every port, as a frontend says after loading:
        // Dolphin reads a port only once it's told what's plugged into it,
        // and Zelda ignored every button without this
        if (set_port_device_fn_) ports_.plug_all(set_port_device_fn_);

        struct retro_system_av_info av{};
        if (get_av_info_fn_) get_av_info_fn_(&av);
        apply_av_info(av);

        // create the graphics context before the core resets its resources
        if (hw_requested_) {
#ifdef SOULSYNC_VK
            if (vulkan_) {
                if (!vk_.create()) {
                    last_error_ = "Vulkan initialization failed. Check GPU drivers and container device access.";
                    return false;
                }
                renderer_name_ = "Vulkan";
            } else
#endif
            {
                if (!hw_.create(hw_cb_, std::max(av.geometry.max_width, av.geometry.base_width),
                                std::max(av.geometry.max_height, av.geometry.base_height))) {
                    last_error_ = "3D rendering couldn't start: " + hw_.error();
                    return false;
                }
                renderer_name_ = hw_.renderer();
                if (zero_copy_env_enabled()) {
                    if (cuda_gl_.init_for_current_gl()) {
                        media_.configure_zero_copy(true, cuda_gl_.device_ordinal());
                    } else {
                        std::fprintf(stderr, "emu-host: SOULSYNC_EMU_ZERO_COPY unavailable (%s); using glReadPixels\n",
                                     cuda_gl_.last_error().c_str());
                    }
                }
            }
            hw_active_ = true;
            std::fprintf(stderr, "emu-host: 3D rendering on %s\n", renderer_name_.c_str());
            if (hw_cb_.context_reset) hw_cb_.context_reset();
        }

        media_.configure(hls_dir_, core_audio_rate_);

        // Load existing SRAM if present.
        load_sram_now();

        // nothing asked for: what the core's own setting says
        own_run_ahead_ = options_.runs_ahead_itself();
        if (own_run_ahead_ && requested_run_ahead_.load() <= 0) set_requested_run_ahead(options_.own_run_ahead());

        // Verify clean core serialization once so Run-Ahead gating is truthful (§6).
        // not for a 3D core: its state save reads the GPU, and run-ahead is off for it
        if (!hw_active_ && serialize_size_fn_ && serialize_fn_ && unserialize_fn_) {
            size_t sz = serialize_size_fn_();
            if (sz > 0) {
                std::vector<uint8_t> probe(sz);
                serialization_ok_ = serialize_fn_(probe.data(), sz) && unserialize_fn_(probe.data(), sz);
            }
        }
        return true;
    }

    // the console's own timing: frames paced at its rate (a PAL game's 50,
    // not the stream's 60), the picture's aspect and size, its audio rate
    void apply_av_info(const struct retro_system_av_info &av) {
        if (av.timing.fps > 10.0 && av.timing.fps < 240.0) {
            drc_.core_fps = av.timing.fps;
            drc_.stream_fps = av.timing.fps;  // paced at the core's rate: no audio skew to make up
            encode_.stream_fps = std::clamp(static_cast<int>(std::lround(av.timing.fps)), 25, 120);
            encode_.frame_rate = av.timing.fps;
            frame_period_ns_.store(frame_period_ns(av.timing.fps));
        }
        if (av.timing.sample_rate > 8000.0) core_audio_rate_ = av.timing.sample_rate;
        apply_geometry(av.geometry);
    }

    void apply_geometry(const struct retro_game_geometry &g) {
        double aspect = g.aspect_ratio > 0.0f
                            ? static_cast<double>(g.aspect_ratio)
                            : (g.base_height ? static_cast<double>(g.base_width) / g.base_height : 0.0);
        if (aspect > 0.1) media_.set_display_aspect(aspect);
        if (hw_active_ && !vulkan_) {
            hw_.make_current();
            hw_.resize(std::max(g.max_width, g.base_width), std::max(g.max_height, g.base_height));
        }
    }

    void unload() {
        if (!handle_) return;
        if (game_loaded_.load()) save_sram_now();
        if (hw_active_) {
            if (!vulkan_) hw_.make_current();
            if (hw_cb_.context_destroy) hw_cb_.context_destroy();
        }
        if (game_loaded_.load() && unload_game_fn_) unload_game_fn_();
        if (inited_ && deinit_fn_) deinit_fn_();
#ifdef SOULSYNC_VK
        vk_.destroy();
#endif
        if (hw_active_ && !vulkan_) hw_.make_current();
        cuda_gl_.shutdown();
        hw_.destroy();
        hw_active_ = false;
        corelib::close(handle_);
        handle_ = nullptr;
        // nothing may call into a library that's gone (a late save request)
        init_fn_ = nullptr; deinit_fn_ = nullptr; run_fn_ = nullptr; load_game_fn_ = nullptr;
        unload_game_fn_ = nullptr; set_port_device_fn_ = nullptr; serialize_size_fn_ = nullptr; serialize_fn_ = nullptr;
        unserialize_fn_ = nullptr; get_mem_data_fn_ = nullptr; get_mem_size_fn_ = nullptr;
        has_disk_cb_ = false;
        game_loaded_.store(false);
        inited_ = false;
    }

    void emulation_loop() {
        using clock = std::chrono::steady_clock;
        auto next_tick = clock::now();
        bool was_holding = false;

        while (running_.load()) {
            run_tasks();
            if (hw_active_ && !vulkan_) hw_.answer_windows();
            // the first viewer lets it go: the boot intro is theirs to see
            if (awaiting_viewer_.load() && webrtc_.connected()) awaiting_viewer_.store(false);
            bool holding = awaiting_viewer_.load() || paused_.load() || !emulate_;
            if (int stall = test_stall_ms_.exchange(0); stall > 0)
                std::this_thread::sleep_for(std::chrono::milliseconds(stall));
            if (!holding) {
                // behind schedule (catching up a late frame): the sound goes at
                // the frame's own time, so the catch-up never jumps or clicks
                media_.set_owed_seconds(std::chrono::duration<double>(clock::now() - next_tick).count());
                step_one_frame();
                if (closed_itself_) return;
                send_rumble();
                watch_save();
            } else if (!was_holding) {
                // paused: no pad keeps buzzing through it
                std::unique_lock<std::mutex> rlk(rumble_mu_);
                rumble_.stop();
                rlk.unlock();
                send_rumble();
            }
            // Audio runs on the emulation thread too. Count its actual
            // cost in the next run-ahead budget, excluding autosaves.
            const auto sound_start = clock::now();
            flush_samples();  // held too: a threaded core's last sound isn't kept for later
            if (!holding) {
                const double ms = std::chrono::duration<double, std::milli>(clock::now() - sound_start).count();
                last_tick_ms_ += ms;
                note_ms(audio_work_ms_, sound_start);
            }
            was_holding = holding;

            if (holding) {
                std::unique_lock<std::mutex> lk(tasks_mu_);
                tasks_cv_.wait_for(lk, std::chrono::milliseconds(20), [this] {
                    return !tasks_.empty() || !running_.load() ||
                           (!paused_.load() && !awaiting_viewer_.load() && emulate_);
                });
                // Time spent paused creates no frame debt on resume.
                next_tick = clock::now();
                continue;
            }
            next_tick += std::chrono::duration_cast<clock::duration>(
                std::chrono::nanoseconds(frame_period_ns_.load()));
            auto now = clock::now();
            // a sleep that ran a little long is made up on the next frames (FF X
            // ran 57.5 fps of 59.94 dropping that time); only a real stall (a
            // save, a disc swap: 100 ms behind) starts the clock again, no burst
            if (now - next_tick > std::chrono::milliseconds(100)) next_tick = now;
            // A control task can wake the thread early. Service it without
            // advancing the game clock or submitting a premature frame.
            while (running_.load() && !paused_.load() && clock::now() < next_tick - kFrameSpin) {
                std::unique_lock<std::mutex> lk(tasks_mu_);
                if (!tasks_cv_.wait_until(lk, next_tick - kFrameSpin, [this]() {
                        return !tasks_.empty() || !running_.load() || paused_.load();
                    })) break;
                lk.unlock();
                run_tasks();
            }
            if (paused_.load()) continue;
            // the last moment is watched, not slept: a sleep ends when the
            // system gets round to it, and each frame then left a bit early or
            // late. a tenth of a core at most, and only while a game runs
            while (running_.load() && clock::now() < next_tick) std::this_thread::yield();
            note_late(std::chrono::duration<double, std::milli>(clock::now() - next_tick).count());
        }
        run_tasks();  // anything still waiting gets its answer
    }

    // a player whose connection dropped is holding nothing: a guest's phone
    // that lost its wifi mid-jump left the button down until it came back.
    // and the next connection counts its input from the start again
    void step_players() {
        for (int seat = 0; seat < 4; ++seat) {
            const bool here = webrtc_.seat_connected(seat + 1);
            if (here == seat_here_[seat]) continue;
            seat_here_[seat] = here;
            if (here) continue;
            std::lock_guard<std::mutex> lk(input_mu_);
            slots_[seat].let_go();
            slots_[seat].last_seq = 0;
        }
    }

    std::array<bool, 4> seats_taken() {
        std::array<bool, 4> seated{};
        std::lock_guard<std::mutex> lk(input_mu_);
        for (size_t i = 0; i < 4; ++i) seated[i] = slots_[i].bound;
        return seated;
    }

    void step_keyboard() {
        if (!keyboard_.used()) return;
        // the player's connection is gone, the release with it
        const bool here = webrtc_.any_player_connected();
        if (keyboard_here_ && !here) keyboard_.let_go();
        keyboard_here_ = here;
        keyboard_.step(seats_taken(), [this](unsigned port, unsigned device) {
            if (!set_port_device_fn_) return;
            set_port_device_fn_(port, device == RETRO_DEVICE_JOYPAD ? ports_.pad(port) : device);
        });
    }

    void step_one_frame() {
        if (!run_fn_ || !game_loaded_.load()) return;
        step_players();
        if (set_port_device_fn_) ports_.step(seats_taken(), set_port_device_fn_);
        snapshot_input(true);

        // Snapshot zero-input frame flag for this tick (§8 Invariant #1).
        tick_force_zero_input_ = pending_zero_frame_.exchange(false);
        step_keyboard();

        const auto t0 = std::chrono::steady_clock::now();
        int ra = effective_run_ahead(requested_run_ahead_.load());
        if (ra > 0) {
            ra = run_ahead_budget_.allow(ra, last_tick_ms_, frame_period_ns_.load() / 1e6,
                                         std::chrono::duration<double>(t0.time_since_epoch()).count());
        }
        run_ahead_now_.store(ra);
        if (own_run_ahead_) {
            options_.set_own_run_ahead(ra);
            run_fn_();
        } else if (ra > 0 && serialize_size_fn_ && serialize_fn_ && unserialize_fn_) {
            fast_states_ = true;  // these states never leave this process
            size_t sz = serialize_size_fn_();
            if (sz > 0) {
                if (ra_buf_.size() != sz) ra_buf_.resize(sz);
                const bool ok = run_ahead_tick(ra, suppress_av_, run_fn_,
                    [&] { return serialize_fn_(ra_buf_.data(), sz); },
                    [&] { return unserialize_fn_(ra_buf_.data(), sz); });
                if (!ok) {
                    serialization_ok_.store(false);
                    run_ahead_now_.store(0);
                    std::cerr << "[emu-host] run-ahead disabled after core checkpoint failure\n";
                }
            } else {
                // Some cores temporarily cannot save during a mode change.
                run_ahead_now_.store(0);
                fast_states_ = false;
                run_fn_();
            }
            fast_states_ = false;
        } else {
            suppress_av_ = false;
            run_fn_();
        }
        last_tick_ms_ = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
        note_ms(frame_ms_, t0);
        frames_emulated_++;
        tick_force_zero_input_ = false;
        apply_pending_state();
    }

    // what a core tells the player ("GBA mode isn't supported"): some may
    // call from a small stack of their own, so it's only copied here
    void core_says(const char *words) {
        if (!words) return;
        std::fprintf(stderr, "core: %s\n", words);
        std::snprintf(core_said_, sizeof(core_said_), "%s", words);
        core_said_at_ = std::chrono::steady_clock::now();
    }

    // a state the core refused before its first frame (load_state_rpc):
    // tried after each frame until it takes, for up to ~10 s of frames
    void apply_pending_state() {
        if (pending_state_.empty() || !unserialize_fn_ || !serialize_size_fn_) return;
        size_t expected = serialize_size_fn_();
        if ((expected == 0 || pending_state_.size() == expected) &&
            unserialize_fn_(pending_state_.data(), pending_state_.size())) {
            std::cerr << "[emu-host] resume state loaded after " << (pending_state_frames_ + 1)
                      << " frame(s)" << std::endl;
            pending_state_.clear();
            pending_state_.shrink_to_fit();
            return;
        }
        if (++pending_state_frames_ >= 600) {
            std::cerr << "[emu-host] resume state refused by the core (size " << pending_state_.size()
                      << ", core wants " << expected << "): starting fresh" << std::endl;
            pending_state_.clear();
            pending_state_.shrink_to_fit();
        }
    }

    // what a cartridge keeps with its battery: the save, and the clock some
    // have beside it (Pokemon Gold's day and night), each in its own file
    struct Battery {
        unsigned id;
        const char *suffix;
    };
    static constexpr Battery kBatteries[2] = {{RETRO_MEMORY_SAVE_RAM, ""}, {RETRO_MEMORY_RTC, ".rtc"}};

    std::pair<uint8_t *, size_t> battery(const Battery &b) const {
        if (sram_path_.empty() || !get_mem_data_fn_ || !get_mem_size_fn_ || !game_loaded_.load()) return {nullptr, 0};
        const size_t sz = get_mem_size_fn_(b.id);
        auto *ptr = static_cast<uint8_t *>(sz ? get_mem_data_fn_(b.id) : nullptr);
        return {ptr, ptr ? sz : 0};
    }

    void load_sram_now() {
        for (size_t i = 0; i < 2; ++i) {
            auto [ptr, sz] = battery(kBatteries[i]);
            if (!ptr) continue;
            std::ifstream f(fs::u8path(sram_path_ + kBatteries[i].suffix), std::ios::binary);
            if (f) f.read(reinterpret_cast<char *>(ptr), static_cast<std::streamsize>(sz));
            save_watch_[i].saved(ptr, sz);
        }
    }

    // the save on the disk now, whatever the watch thinks: a pause, the end, a
    // server that asks. returns its size once it's really written, 0 when there
    // is none (or the disk wouldn't take it: save_error says so)
    size_t save_sram_now() {
        size_t saved = 0;
        for (size_t i = 0; i < 2; ++i) {
            auto [ptr, sz] = battery(kBatteries[i]);
            if (!ptr) continue;
            save_writer_.write(sram_path_ + kBatteries[i].suffix, std::vector<uint8_t>(ptr, ptr + sz));
            save_watch_[i].saved(ptr, sz);
            if (i == 0) saved = sz;
        }
        save_writer_.flush();
        return save_writer_.error().empty() ? saved : 0;
    }

    // twice a second: a save the game made goes to the disk now, not when the
    // session ends (which a crash or a power cut never lets it do)
    void watch_save() {
        const auto t = std::chrono::steady_clock::now();
        if (t - save_checked_ < std::chrono::milliseconds(500)) return;
        save_checked_ = t;
        const double now = std::chrono::duration<double>(t.time_since_epoch()).count();
        // the clock ticks all the time: it goes out with the save, never by itself
        auto [ptr, sz] = battery(kBatteries[0]);
        if (!ptr || !save_watch_[0].due(ptr, sz, now)) return;
        save_writer_.write(sram_path_, std::vector<uint8_t>(ptr, ptr + sz));
        save_watch_[0].saved(ptr, sz);
        if (auto [clock, n] = battery(kBatteries[1]); clock)
            save_writer_.write(sram_path_ + kBatteries[1].suffix, std::vector<uint8_t>(clock, clock + n));
    }

    static const char *api_name(enum retro_hw_context_type t) {
        switch (t) {
            case RETRO_HW_CONTEXT_OPENGL: return "OpenGL";
            case RETRO_HW_CONTEXT_OPENGL_CORE: return "OpenGL core";
            case RETRO_HW_CONTEXT_OPENGLES2: return "OpenGL ES 2";
            case RETRO_HW_CONTEXT_OPENGLES3: return "OpenGL ES 3";
            case RETRO_HW_CONTEXT_OPENGLES_VERSION: return "OpenGL ES";
            case RETRO_HW_CONTEXT_VULKAN: return "Vulkan";
            case RETRO_HW_CONTEXT_D3D11: return "Direct3D 11";
            case RETRO_HW_CONTEXT_D3D12: return "Direct3D 12";
            default: return "3D";
        }
    }

    /* ── Static libretro callbacks bound to active_instance_ ───────────── */
    static void s_log_cb(enum retro_log_level level, const char *fmt, ...) {
        (void)level;
        va_list ap;
        va_start(ap, fmt);
        std::vfprintf(stderr, fmt, ap);
        va_end(ap);
    }

    static bool s_rumble_cb(unsigned port, enum retro_rumble_effect effect, uint16_t strength) {
        auto *self = active_instance_;
        if (!self || port >= PadRumble::kPorts) return false;
        // a threaded core asks from its own thread; it goes out after the frame (send_rumble)
        std::lock_guard<std::mutex> lk(self->rumble_mu_);
        self->rumble_.set(static_cast<int>(port), effect == RETRO_RUMBLE_STRONG, static_cast<float>(strength) / 65535.0f);
        return true;
    }

    void send_rumble() {
        const double now = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
        for (int port = 0; port < PadRumble::kPorts; ++port) {
            PadRumble::Motors m;
            {
                std::lock_guard<std::mutex> lk(rumble_mu_);
                if (!rumble_.due(port, now, m)) continue;
            }
            rumble_events_++;
            webrtc_.send_rumble(port + 1, m.strong, m.weak);
        }
    }

    // what the processor can do, as RetroArch tells a core: without an answer
    // some fall back to their plain C code
    static uint64_t cpu_features() {
        uint64_t f = 0;
#if defined(__x86_64__) || defined(__i386__)
        __builtin_cpu_init();
        if (__builtin_cpu_supports("cmov")) f |= RETRO_SIMD_CMOV;
        if (__builtin_cpu_supports("mmx")) f |= RETRO_SIMD_MMX;
        if (__builtin_cpu_supports("sse")) f |= RETRO_SIMD_SSE | RETRO_SIMD_MMXEXT;
        if (__builtin_cpu_supports("sse2")) f |= RETRO_SIMD_SSE2;
        if (__builtin_cpu_supports("sse3")) f |= RETRO_SIMD_SSE3;
        if (__builtin_cpu_supports("ssse3")) f |= RETRO_SIMD_SSSE3;
        if (__builtin_cpu_supports("sse4.1")) f |= RETRO_SIMD_SSE4;
        if (__builtin_cpu_supports("sse4.2")) f |= RETRO_SIMD_SSE42;
        if (__builtin_cpu_supports("popcnt")) f |= RETRO_SIMD_POPCNT;
        if (__builtin_cpu_supports("aes")) f |= RETRO_SIMD_AES;
        if (__builtin_cpu_supports("avx")) f |= RETRO_SIMD_AVX;
        if (__builtin_cpu_supports("avx2")) f |= RETRO_SIMD_AVX2;
#elif defined(__aarch64__)
        f |= RETRO_SIMD_NEON | RETRO_SIMD_ASIMD;
#endif
        return f;
    }

    static struct retro_perf_callback perf_interface() {
        struct retro_perf_callback cb{};
        cb.get_time_usec = []() -> retro_time_t {
            return std::chrono::duration_cast<std::chrono::microseconds>(
                std::chrono::steady_clock::now().time_since_epoch()).count();
        };
        cb.get_cpu_features = []() -> uint64_t { return cpu_features(); };
        cb.get_perf_counter = []() -> retro_perf_tick_t {
            return static_cast<retro_perf_tick_t>(std::chrono::steady_clock::now().time_since_epoch().count());
        };
        cb.perf_register = [](struct retro_perf_counter *c) { if (c) c->registered = true; };
        cb.perf_start = [](struct retro_perf_counter *) {};
        cb.perf_stop = [](struct retro_perf_counter *) {};
        cb.perf_log = []() {};
        return cb;
    }

    static uintptr_t s_get_framebuffer() {
        auto *self = active_instance_;
        return self ? self->hw_.framebuffer() : 0;
    }

    static retro_proc_address_t s_get_proc_address(const char *sym) { return HwGlRenderer::proc(sym); }

    static bool s_env_cb(unsigned cmd, void *data) {
        auto *self = active_instance_;
        if (!self) return false;
        switch (cmd) {
            case RETRO_ENVIRONMENT_GET_CAN_DUPE:
                if (data) *reinterpret_cast<bool *>(data) = true;
                return true;
            case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
                if (data) *reinterpret_cast<const char **>(data) = self->system_dir_.c_str();
                return true;
            case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
                if (data) *reinterpret_cast<const char **>(data) = self->save_dir_.c_str();
                return true;
            case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
                if (data) {
                    self->pixel_format_ = *reinterpret_cast<enum retro_pixel_format *>(data);
                    return true;
                }
                return false;
            case RETRO_ENVIRONMENT_GET_RUMBLE_INTERFACE:
                if (data) {
                    auto *iface = reinterpret_cast<struct retro_rumble_interface *>(data);
                    iface->set_rumble_state = &EmuHostSession::s_rumble_cb;
                    return true;
                }
                return false;
            case RETRO_ENVIRONMENT_GET_LOG_INTERFACE:
                if (data) {
                    auto *cb = reinterpret_cast<struct retro_log_callback *>(data);
                    cb->log = &EmuHostSession::s_log_cb;
                    return true;
                }
                return false;
            case RETRO_ENVIRONMENT_SET_DISK_CONTROL_INTERFACE:
                if (data) {
                    self->disk_cb_ = *reinterpret_cast<struct retro_disk_control_callback *>(data);
                    self->has_disk_cb_ = true;
                    return true;
                }
                return false;
            case RETRO_ENVIRONMENT_GET_PERF_INTERFACE:
                if (!data) return false;
                *reinterpret_cast<struct retro_perf_callback *>(data) = perf_interface();
                return true;
            case RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE:
                if (data) {
                    // 1 video, 2 audio, 4 a state only this run will load
                    *reinterpret_cast<int *>(data) = (self->suppress_av_ ? 0 : 3) | (self->fast_states_ ? 4 : 0);
                    return true;
                }
                return false;

            // ── core options: declared, then read back ──
            case RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION:
                if (data) *reinterpret_cast<unsigned *>(data) = 2;
                return true;
            case RETRO_ENVIRONMENT_SET_VARIABLES:
                self->options_.declare_variables(reinterpret_cast<const struct retro_variable *>(data));
                return true;
            case RETRO_ENVIRONMENT_SET_CORE_OPTIONS:
                self->options_.declare_v1(reinterpret_cast<const struct retro_core_option_definition *>(data));
                return true;
            case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_INTL:
                if (data) self->options_.declare_v1(reinterpret_cast<const struct retro_core_options_intl *>(data)->us);
                return true;
            case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2:
                self->options_.declare_v2(reinterpret_cast<const struct retro_core_options_v2 *>(data));
                return true;
            case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL:
                if (data) self->options_.declare_v2(reinterpret_cast<const struct retro_core_options_v2_intl *>(data)->us);
                return true;
            case RETRO_ENVIRONMENT_GET_VARIABLE:
                if (data) {
                    auto *var = reinterpret_cast<struct retro_variable *>(data);
                    var->value = self->options_.get(var->key);
                    return var->value != nullptr;
                }
                return false;
            case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
                if (data) *reinterpret_cast<bool *>(data) = self->options_.take_changed();
                return true;
            case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_DISPLAY:
            case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_UPDATE_DISPLAY_CALLBACK:
                return true;  // no options menu to show or hide

            // ── 3D rendering ──
            case RETRO_ENVIRONMENT_GET_PREFERRED_HW_RENDER:
#ifdef SOULSYNC_VK
                for (auto key : {"xenia_graphics_api", "rpcs3_renderer", "xemu_renderer", "pcsx2_renderer"}) {
                    auto value = self->options_.get(key);
                    if (!value || (std::string(value) != "Vulkan" && std::string(value) != "vulkan")) continue;
                    if (data) *reinterpret_cast<unsigned *>(data) = RETRO_HW_CONTEXT_VULKAN;
                    return true;
                }
#endif
#ifdef SOULSYNC_HAS_GL
                if (data) *reinterpret_cast<unsigned *>(data) = RETRO_HW_CONTEXT_OPENGL_CORE;
                return true;
#elif defined(SOULSYNC_VK)
                if (data) *reinterpret_cast<unsigned *>(data) = RETRO_HW_CONTEXT_VULKAN;
                return true;
#else
                return false;
#endif
#ifdef SOULSYNC_VK
            case RETRO_ENVIRONMENT_GET_HW_RENDER_INTERFACE:
                return self->vk_.get_interface(data);
            case RETRO_ENVIRONMENT_SET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE:
                return self->vk_.negotiate(data);
            case RETRO_ENVIRONMENT_GET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_SUPPORT: {
                auto *n = static_cast<retro_hw_render_context_negotiation_interface *>(data);
                if (!n || n->interface_type != RETRO_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_VULKAN) return false;
                n->interface_version = RETRO_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_VULKAN_VERSION;
                return true;
            }
#endif
            case RETRO_ENVIRONMENT_SET_HW_RENDER: {
                if (!data) return false;
                auto *cb = reinterpret_cast<struct retro_hw_render_callback *>(data);
#ifdef SOULSYNC_VK
                self->vulkan_ = cb->context_type == RETRO_HW_CONTEXT_VULKAN;
#endif
                if (!self->vulkan_ && !HwGlRenderer::supports(cb->context_type)) {
                    // remembered for the error: the core may still try another API
                    self->hw_wanted_api_ = api_name(cb->context_type);
                    return false;
                }
                cb->get_current_framebuffer = &EmuHostSession::s_get_framebuffer;
                cb->get_proc_address = &EmuHostSession::s_get_proc_address;
                self->hw_cb_ = *cb;
                self->hw_requested_ = true;
                self->hw_wanted_api_.clear();
                return true;
            }
            case RETRO_ENVIRONMENT_SET_HW_SHARED_CONTEXT:
                return true;  // one context, on the one thread that runs the core
            case RETRO_ENVIRONMENT_SET_GEOMETRY:
                if (data) self->apply_geometry(*reinterpret_cast<const struct retro_game_geometry *>(data));
                return true;
            case RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO:
                if (data) self->apply_av_info(*reinterpret_cast<const struct retro_system_av_info *>(data));
                return true;

            // ── small answers cores ask before they'll run ──
            case RETRO_ENVIRONMENT_GET_LANGUAGE:
                if (data) *reinterpret_cast<unsigned *>(data) = RETRO_LANGUAGE_ENGLISH;
                return true;
            case RETRO_ENVIRONMENT_GET_INPUT_BITMASKS:
                return true;  // RETRO_DEVICE_ID_JOYPAD_MASK answers every button at once
            case RETRO_ENVIRONMENT_SET_KEYBOARD_CALLBACK:
                if (!data) return false;
                self->keyboard_.set_callback(reinterpret_cast<const struct retro_keyboard_callback *>(data)->callback);
                return true;
            case RETRO_ENVIRONMENT_SET_CONTROLLER_INFO:
                if (data) {
                    const auto *info = reinterpret_cast<const struct retro_controller_info *>(data);
                    self->ports_.set_info(info);
                    self->keyboard_.set_controller_info(info);
                }
                return true;
            case RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS:
            case RETRO_ENVIRONMENT_SET_PERFORMANCE_LEVEL:
            case RETRO_ENVIRONMENT_SET_SUPPORT_ACHIEVEMENTS:
            case RETRO_ENVIRONMENT_SET_SUBSYSTEM_INFO:
                return true;
            case RETRO_ENVIRONMENT_SET_MESSAGE:
                if (data) self->core_says(reinterpret_cast<const struct retro_message *>(data)->msg);
                return true;
            case RETRO_ENVIRONMENT_SET_MESSAGE_EXT:
                if (data) self->core_says(reinterpret_cast<const struct retro_message_ext *>(data)->msg);
                return true;
            case RETRO_ENVIRONMENT_SHUTDOWN:
                // a PSP game's "Quit", a DS that turns itself off: the picture
                // stood still from here on, and the game went on running
                self->closed_itself_ = true;
                return true;
            default:
                return false;
        }
    }

    static void s_video_cb(const void *data, unsigned width, unsigned height, size_t pitch) {
        auto *self = active_instance_;
        if (!self || self->suppress_av_) return;
#ifdef SOULSYNC_VK
        if (!data && self->vulkan_ && self->hw_active_) self->vk_.duplicate();
#endif
        if (!data) return;
        if (data == RETRO_HW_FRAME_BUFFER_VALID) {
            // a 3D core's frame sits in our framebuffer: read it back once
            // at the stream's size: the GPU scales it, the CPU never does
            const uint8_t *pixels = nullptr;
            ptrdiff_t stride = 0;
            auto size = self->media_.smooth_output_size(width, height);
            auto t0 = std::chrono::steady_clock::now();
            if (!self->hw_active_) return;
#ifdef SOULSYNC_HAS_CUDA_GL_INTEROP
            // Opt-in zero-copy OpenGL -> CUDA -> NVENC path (SOULSYNC_EMU_ZERO_COPY=1).
            // Snapshots fall through for that single frame so PPM readback stays intact.
            const bool eligible = !self->vulkan_ && self->cuda_gl_.ready() && !self->has_pending_snapshot();
            auto &probe = self->transfer_;
            const bool measure = eligible && zero_copy_auto() && !probe.done();
            if (measure && (self->transfer_w_ != size.first || self->transfer_h_ != size.second)) {
                self->transfer_w_ = size.first;
                self->transfer_h_ = size.second;
                probe = TransferProbe{};
            }
            if (eligible && !(measure && probe.baseline())) {
                unsigned zc_w = 0, zc_h = 0;
                AVBufferRef *frames_ref = self->media_.acquire_cuda_frames_ref(&zc_w, &zc_h);
                if (frames_ref) {
                    AVFrame *gpu_frame = av_frame_alloc();
                    if (gpu_frame && av_hwframe_get_buffer(frames_ref, gpu_frame, 0) == 0) {
                        if (self->hw_.will_resize_scaler(zc_w, zc_h)) {
                            self->cuda_gl_.unregister_texture();
                        }
                        GLuint gl_tex = 0;
                        const bool copied =
                            self->hw_.blit_to_scale_texture(width, height, zc_w, zc_h, &gl_tex) &&
                            self->cuda_gl_.copy_gl_texture_to_cuda_frame(
                                gl_tex, zc_w, zc_h, gpu_frame->data[0], gpu_frame->linesize[0]);
                        av_buffer_unref(&frames_ref);
                        if (copied) {
                            self->note_ms(self->readback_ms_, t0);
                            const bool fallback = measure && probe.slower(std::chrono::duration<double, std::milli>(
                                std::chrono::steady_clock::now() - t0).count());
                            if (measure && probe.done()) {
                                std::fprintf(stderr, "emu-host: median readback %.3f ms, CUDA %.3f ms, using %s\n",
                                             probe.cpu_ms(), probe.gpu_ms(), fallback ? "readback" : "CUDA");
                            }
                            self->media_.push_cuda_video_frame(gpu_frame, zc_w, zc_h, self->frame_seqs_);
                            if (fallback) {
                                self->cuda_gl_.shutdown();
                                self->media_.mark_zero_copy_failed();
                            }
                            return;
                        }
                        av_frame_free(&gpu_frame);
                        std::fprintf(stderr, "emu-host: zero-copy CUDA/GL copy failed (%s); falling back to glReadPixels\n",
                                     self->cuda_gl_.last_error().c_str());
                        self->cuda_gl_.shutdown();
                        self->media_.mark_zero_copy_failed();
                    } else {
                        if (gpu_frame) av_frame_free(&gpu_frame);
                        av_buffer_unref(&frames_ref);
                    }
                }
            }
#endif
            bool read;
#ifdef SOULSYNC_VK
            if (self->vulkan_) {
                read = self->vk_.read_frame(width, height, &pixels, &stride, &size);
            } else
#endif
            {
                // A snapshot or fallback can resize the scaler on the CPU
                // readback path too. Release the registered texture first.
                if (self->cuda_gl_.ready() && self->hw_.will_resize_scaler(size.first, size.second))
                    self->cuda_gl_.unregister_texture();
                read = self->hw_.read_frame(width, height, &pixels, &stride, size.first, size.second);
            }
            if (read) {
                self->note_ms(self->readback_ms_, t0);
#ifdef SOULSYNC_HAS_CUDA_GL_INTEROP
                if (measure && probe.baseline()) {
                    probe.readback(std::chrono::duration<double, std::milli>(
                        std::chrono::steady_clock::now() - t0).count());
                }
#endif
                unsigned w = stride > 0 && size.first ? size.first : width;
                unsigned h = stride > 0 && size.second ? size.second : height;
                self->maybe_snapshot(pixels, w, h, stride, RETRO_PIXEL_FORMAT_XRGB8888);
                self->media_.push_video_frame(pixels, w, h, stride, RETRO_PIXEL_FORMAT_XRGB8888, true,
                                              self->frame_seqs_);
            }
            return;
        }
        self->maybe_snapshot(static_cast<const uint8_t *>(data), width, height, static_cast<ptrdiff_t>(pitch),
                             self->pixel_format_);
        self->media_.push_video_frame(data, width, height, static_cast<ptrdiff_t>(pitch), self->pixel_format_,
                                      false, self->frame_seqs_);
    }

    // a running average of how long a step takes, in ms
    static void note_ms(std::atomic<double> &avg, std::chrono::steady_clock::time_point since) {
        double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - since).count();
        double prev = avg.load();
        avg.store(prev <= 0.0 ? ms : prev * 0.95 + ms * 0.05);
    }

    bool has_pending_snapshot() const {
        std::lock_guard<std::mutex> lk(snap_mu_);
        return !snap_path_.empty();
    }

    void maybe_snapshot(const uint8_t *data, unsigned w, unsigned h, ptrdiff_t stride, enum retro_pixel_format fmt) {
        std::string path;
        std::shared_ptr<std::promise<bool>> done;
        {
            std::lock_guard<std::mutex> lk(snap_mu_);
            if (snap_path_.empty()) return;
            path.swap(snap_path_);
            done.swap(snap_done_);
        }
        std::ofstream f(fs::u8path(path), std::ios::binary);
        bool ok = static_cast<bool>(f);
        if (ok) {
            f << "P6\n" << w << " " << h << "\n255\n";
            std::vector<uint8_t> row(static_cast<size_t>(w) * 3);
            for (unsigned y = 0; y < h; ++y) {
                const uint8_t *src = data + static_cast<ptrdiff_t>(y) * stride;
                for (unsigned x = 0; x < w; ++x) {
                    uint8_t *o = &row[static_cast<size_t>(x) * 3];
                    if (fmt == RETRO_PIXEL_FORMAT_XRGB8888) {
                        o[0] = src[x * 4 + 2]; o[1] = src[x * 4 + 1]; o[2] = src[x * 4];
                    } else {
                        uint16_t px = static_cast<uint16_t>(src[x * 2] | (src[x * 2 + 1] << 8));
                        if (fmt == RETRO_PIXEL_FORMAT_RGB565) {
                            o[0] = static_cast<uint8_t>(((px >> 11) & 0x1F) * 255 / 31);
                            o[1] = static_cast<uint8_t>(((px >> 5) & 0x3F) * 255 / 63);
                        } else {
                            o[0] = static_cast<uint8_t>(((px >> 10) & 0x1F) * 255 / 31);
                            o[1] = static_cast<uint8_t>(((px >> 5) & 0x1F) * 255 / 31);
                        }
                        o[2] = static_cast<uint8_t>((px & 0x1F) * 255 / 31);
                    }
                }
                f.write(reinterpret_cast<const char *>(row.data()), static_cast<std::streamsize>(row.size()));
            }
            ok = static_cast<bool>(f);
        }
        if (done) done->set_value(ok);
    }

    static void s_audio_sample_cb(int16_t left, int16_t right) {
        auto *self = active_instance_;
        if (!self || self->suppress_av_) return;
        const int16_t pair[2] = {left, right};
        self->keep_sound(pair, 1);
    }

    // the sound a core makes is only copied here, and encoded once its frame is
    // done. the call can come from a stack of the core's own: bsnes gives each
    // chip a small one, the sound encoder needs more than that, and every
    // Super Nintendo game crashed on its first sound
    void keep_sound(const int16_t *data, size_t frames) {
        std::lock_guard<std::mutex> lk(samples_mu_);
        if (samples_.size() > 2 * 48000) return;  // a second nobody took: a core still loading
        samples_.insert(samples_.end(), data, data + frames * 2);
    }

    // the emulation thread, between two frames
    void flush_samples() {
        {
            std::lock_guard<std::mutex> lk(samples_mu_);
            samples_out_.swap(samples_);
        }
        if (samples_out_.empty()) return;
        media_.push_audio_batch(samples_out_.data(), samples_out_.size() / 2, drc_.compute_audio_ratio(0.5));
        samples_out_.clear();
    }

    static size_t s_audio_batch_cb(const int16_t *data, size_t frames) {
        auto *self = active_instance_;
        if (!self || self->suppress_av_ || !data || frames == 0) return frames;
        self->keep_sound(data, frames);
        return frames;
    }

    // the input a frame reads, taken once when the core polls (and before each
    // frame, for a core that never polls): every read in the frame sees the
    // same buttons, and the frame knows which input seq it carries (the echo
    // the clients time press-to-screen with)
    void snapshot_input(bool new_frame = false) {
        std::lock_guard<std::mutex> lk(input_mu_);
        FrameInput now{slots_};
        for (size_t i = 0; i < slots_.size(); ++i)
            now.slots[i].buttons_mask = slots_[i].taps.sample(slots_[i].buttons_mask, new_frame);
        // the game has no stick: the left one is its d-pad
        if (!reads_sticks_.load(std::memory_order_relaxed))
            for (auto &st : now.slots) st.buttons_mask |= stick_as_dpad(st.axes[0], st.axes[1]);
        frame_input_.store(now);
        for (size_t i = 0; i < 4; ++i) frame_seqs_[i] = slots_[i].bound ? slots_[i].last_seq : 0;
    }

    static void s_input_poll_cb(void) {
        if (active_instance_) active_instance_->snapshot_input();
    }

    static int16_t s_input_state_cb(unsigned port, unsigned device, unsigned index, unsigned id) {
        auto *self = active_instance_;
        if (!self || port >= 4 || self->tick_force_zero_input_.load(std::memory_order_relaxed)) return 0;
        if (device == RETRO_DEVICE_KEYBOARD) return self->keyboard_.state(id);
        // a threaded core reads from its own thread: a whole snapshot, never half of one
        const FrameInput snap = self->frame_input_.load();
        const auto &st = snap.slots[port];
        if (!st.bound) return 0;
        if (device == RETRO_DEVICE_JOYPAD) {
            if (id == RETRO_DEVICE_ID_JOYPAD_MASK) return static_cast<int16_t>(st.buttons_mask & 0xFFFFu);
            if (id < 32) return ((st.buttons_mask >> id) & 1u) ? 1 : 0;
            return 0;
        }
        if (device == RETRO_DEVICE_ANALOG) {
            if (index == RETRO_DEVICE_INDEX_ANALOG_LEFT) self->reads_sticks_.store(true, std::memory_order_relaxed);
            if (index == RETRO_DEVICE_INDEX_ANALOG_LEFT && id == RETRO_DEVICE_ID_ANALOG_X) return st.axes[0];
            if (index == RETRO_DEVICE_INDEX_ANALOG_LEFT && id == RETRO_DEVICE_ID_ANALOG_Y) return st.axes[1];
            if (index == RETRO_DEVICE_INDEX_ANALOG_RIGHT && id == RETRO_DEVICE_ID_ANALOG_X) return st.axes[2];
            if (index == RETRO_DEVICE_INDEX_ANALOG_RIGHT && id == RETRO_DEVICE_ID_ANALOG_Y) return st.axes[3];
            // a GameCube's, a Dreamcast's or an Xbox's triggers, and a PS2's
            // buttons: half a pull is half the throttle. a button that isn't
            // a trigger is all or nothing, as RetroArch answers
            if (index == RETRO_DEVICE_INDEX_ANALOG_BUTTON && id <= RETRO_DEVICE_ID_JOYPAD_R3) {
                const bool pressed = (st.buttons_mask >> id) & 1u;
                if (id == RETRO_DEVICE_ID_JOYPAD_L2) return trigger_axis(st.l2, pressed);
                if (id == RETRO_DEVICE_ID_JOYPAD_R2) return trigger_axis(st.r2, pressed);
                return trigger_axis(0, pressed);
            }
        }
        return 0;
    }

    static inline EmuHostSession *active_instance_ = nullptr;

    void *handle_ = nullptr;
    bool inited_ = false;
    std::atomic<bool> game_loaded_{false};
    retro_init_fn init_fn_ = nullptr;
    retro_deinit_fn deinit_fn_ = nullptr;
    retro_get_system_info_fn get_sys_info_fn_ = nullptr;
    retro_set_environment_fn set_env_fn_ = nullptr;
    retro_set_video_refresh_fn set_video_fn_ = nullptr;
    retro_set_audio_sample_fn set_audio_fn_ = nullptr;
    retro_set_audio_sample_batch_fn set_audio_batch_fn_ = nullptr;
    retro_set_input_poll_fn set_input_poll_fn_ = nullptr;
    retro_set_input_state_fn set_input_state_fn_ = nullptr;
    retro_run_fn run_fn_ = nullptr;
    std::vector<uint8_t> pending_state_;   // a resume state waiting for the core's first frame
    int pending_state_frames_ = 0;
    retro_load_game_fn load_game_fn_ = nullptr;
    retro_unload_game_fn unload_game_fn_ = nullptr;
    retro_set_controller_port_device_fn set_port_device_fn_ = nullptr;
    retro_serialize_size_fn serialize_size_fn_ = nullptr;
    retro_serialize_fn serialize_fn_ = nullptr;
    retro_unserialize_fn unserialize_fn_ = nullptr;
    retro_get_system_av_info_fn get_av_info_fn_ = nullptr;
    retro_get_memory_data_fn get_mem_data_fn_ = nullptr;
    retro_get_memory_size_fn get_mem_size_fn_ = nullptr;

    struct retro_disk_control_callback disk_cb_{};
    bool has_disk_cb_ = false;
    std::atomic<unsigned> active_disc_index_{0};

    CoreOptions options_;
    HwGlRenderer hw_;
    CudaGlInterop cuda_gl_;
    TransferProbe transfer_;
    unsigned transfer_w_ = 0, transfer_h_ = 0;
#ifdef SOULSYNC_VK
    HwVulkan vk_;
#endif
    bool vulkan_ = false;
    struct retro_hw_render_callback hw_cb_{};
    bool hw_requested_ = false;
    bool hw_active_ = false;
    std::string hw_wanted_api_;
    std::string renderer_name_;

    std::string system_dir_;
    std::string save_dir_;
    std::string sram_path_;
    std::string hls_dir_;
    enum retro_pixel_format pixel_format_ = RETRO_PIXEL_FORMAT_0RGB1555;  // libretro's default until a core says
    double core_audio_rate_ = 48000.0;

    mutable std::mutex input_mu_;
    std::thread emu_thread_;
    std::mutex tasks_mu_;
    std::condition_variable tasks_cv_;
    std::deque<std::function<void()>> tasks_;
    mutable std::mutex snap_mu_;
    std::string snap_path_;
    std::shared_ptr<std::promise<bool>> snap_done_;
    std::atomic<bool> running_{false};
    std::atomic<bool> stopped_{false};
    std::atomic<bool> paused_{false};
    std::atomic<bool> awaiting_viewer_{true};
    bool emulate_ = true;
    std::atomic<int64_t> frame_period_ns_{16666667};
    std::atomic<bool> pending_zero_frame_{false};
    ControllerPorts ports_;
    std::atomic<bool> reads_sticks_{false};  // the core asked for the left stick
    GameKeyboard keyboard_;
    bool keyboard_here_ = false;  // the emulation thread's
    std::array<bool, 4> seat_here_{};  // the emulation thread's
    std::atomic<bool> tick_force_zero_input_{false};
    bool suppress_av_ = false;
    bool fast_states_ = false;
    std::vector<uint8_t> ra_buf_;
    RunAheadBudget run_ahead_budget_;
    std::atomic<int> run_ahead_now_{8};  // until the first frame says
    double last_tick_ms_ = 0.0;

    std::array<SlotInputState, 4> slots_{};
    // the emulation thread's copy for this frame, read from any thread
    struct FrameInput {
        std::array<SlotInputState, 4> slots{};
    };
    SeqLock<FrameInput> frame_input_;
    std::array<uint64_t, 4> frame_seqs_{};
    mutable std::mutex rate_mu_;
    PeerRatePool rate_{8000};
    double net_loss_pct_ = 0.0;
    double net_rtt_ms_ = 0.0;
    std::atomic<bool> test_rtt_spikes_{false};
    std::atomic<int> test_stall_ms_{0};
    uint64_t test_reports_ = 0;
    DynamicRateControl drc_{};
    EncodeProfile encode_{};
    GamePeers webrtc_;
    MediaPipeline media_;
    std::atomic<bool> serialization_ok_{false};
    bool own_run_ahead_ = false;  // bsnes: core_options.hpp
    std::atomic<int> requested_run_ahead_{0};
    std::atomic<int> watcher_count_{0};
    std::atomic<uint64_t> handoff_epoch_{1};
    std::array<bool, 4> remote_{};
    std::chrono::steady_clock::time_point axis_since_{};
    std::atomic<bool> reclaim_{false};
    std::atomic<uint64_t> zero_frames_injected_{0};
    std::atomic<uint64_t> dropped_stale_epoch_{0};
    std::atomic<uint64_t> dropped_stale_seq_{0};
    std::atomic<uint64_t> frames_emulated_{0};
    std::atomic<uint64_t> rumble_events_{0};
    std::mutex rumble_mu_;
    PadRumble rumble_;
    std::mutex samples_mu_;
    std::vector<int16_t> samples_;      // the core's sound, until its frame is done
    std::vector<int16_t> samples_out_;  // the same memory, taking turns
    // the game was closed from inside, and what its core said last
    static constexpr int kClosedItself = 40;  // CLOSED_ITSELF in core/games/emu_host.py
    std::atomic<bool> closed_itself_{false};
    char core_said_[200]{};
    std::chrono::steady_clock::time_point core_said_at_{};
    std::array<SaveWatch, 2> save_watch_;
    std::chrono::steady_clock::time_point save_checked_{};
    SaveWriter save_writer_;
    std::atomic<double> audio_work_ms_{0.0};
    std::atomic<double> frame_ms_{0.0};
    std::atomic<double> readback_ms_{0.0};
    std::atomic<double> late_ms_{0.0};
    std::atomic<double> late_max_ms_{0.0};
    double late_window_max_ = 0.0;
    std::chrono::steady_clock::time_point late_window_{};
    std::string last_error_;
};

}  // namespace soulsync

// the arguments as UTF-8. Windows gives main() the system's own code page: a
// game in a folder called "Pokémon" was handed to its core as a name that
// isn't there, and one with a Japanese title as question marks
static std::vector<std::string> utf8_args(int argc, char **argv) {
#ifdef _WIN32
    int n = 0;
    if (LPWSTR *wide = CommandLineToArgvW(GetCommandLineW(), &n)) {
        std::vector<std::string> out;
        for (int i = 0; i < n; ++i) {
            const int len = WideCharToMultiByte(CP_UTF8, 0, wide[i], -1, nullptr, 0, nullptr, nullptr);
            std::string s(len > 0 ? static_cast<size_t>(len) : 1, '\0');
            if (len > 0) WideCharToMultiByte(CP_UTF8, 0, wide[i], -1, s.data(), len, nullptr, nullptr);
            s.resize(s.size() - 1);  // its terminating zero
            out.push_back(std::move(s));
        }
        LocalFree(wide);
        return out;
    }
#endif
    return {argv, argv + argc};
}

int main(int raw_argc, char **raw_argv) {
    const std::vector<std::string> argv = utf8_args(raw_argc, raw_argv);
    const int argc = static_cast<int>(argv.size());
    std::string core_path;
    std::string rom_path;
    std::string system_dir = "/tmp";
    std::string save_dir = "/tmp";
    std::string sram_path;
    std::string hls_dir;
    int run_ahead = 0;
    int stream_fps = 60;
    int scale_height = 720;
    int bitrate_kbps = 8000;
    bool high_quality = false;
    bool no_emulate = false;
    bool list_options = false;
    bool wait_for_viewer = true;
    std::string options_path;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        auto next_val = [&]() -> std::string {
            return (i + 1 < argc) ? argv[++i] : std::string();
        };
        if (arg == "--caps") {
            auto caps = soulsync::EmuHostSession::caps();
#ifdef SOULSYNC_VK
            HwVulkan probe;
            if (!probe.create()) caps["hw_render"].erase(caps["hw_render"].end() - 1);
            probe.destroy();
#endif
            std::cout << json({{"caps", caps}}).dump() << std::endl;
            return 0;
        }
        if (arg == "--core") core_path = next_val();
        else if (arg == "--rom") rom_path = next_val();
        else if (arg == "--system-dir") system_dir = next_val();
        else if (arg == "--save-dir") save_dir = next_val();
        else if (arg == "--sram-path") sram_path = next_val();
        else if (arg == "--hls-dir") hls_dir = next_val();
        // --own-run-ahead: for a core that runs ahead by itself. a host from
        // before that ignores it, and leaves such a core alone
        else if (arg == "--run-ahead" || arg == "--own-run-ahead") run_ahead = std::stoi(next_val());
        else if (arg == "--stream-fps") stream_fps = std::stoi(next_val());
        else if (arg == "--scale-height") scale_height = std::stoi(next_val());
        else if (arg == "--high-quality") high_quality = true;
        else if (arg == "--bitrate-kbps") bitrate_kbps = std::stoi(next_val());
        else if (arg == "--no-emulate") no_emulate = true;
        else if (arg == "--options") options_path = next_val();
        else if (arg == "--list-options") list_options = true;
        else if (arg == "--no-wait") wait_for_viewer = false;
    }

    soulsync::EmuHostSession session;
    session.set_directories(system_dir, save_dir, sram_path, hls_dir);
    session.set_stream_config(stream_fps, scale_height, bitrate_kbps, high_quality);
    session.set_requested_run_ahead(run_ahead);
    session.set_emulate(!no_emulate);
    session.set_wait_for_viewer(wait_for_viewer);
    if (!options_path.empty()) {
        // the server's settings for this core ({"key": "value"}); a bad file is no settings
        std::ifstream of(fs::u8path(options_path));
        if (of) {
            try {
                session.set_option_overrides(json::parse(of));
            } catch (...) {
                std::fprintf(stderr, "emu-host: couldn't read the options file %s\n", options_path.c_str());
            }
        }
    }
#ifdef _WIN32
    // the pipes as bytes: no CRLF rewriting of the NDJSON either way
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    // 1 ms timers while a game runs: Windows' default 15.6 ms tick made each
    // frame's sleep overshoot (games run a little slow, frames arrive uneven)
    timeBeginPeriod(1);
#endif

    if (list_options) {
        // the settings a core declares, for the server to set real keys
        bool ok = !core_path.empty() && session.start(core_path, "", true);
        std::cout << json({{"ok", ok}, {"options", session.options_json()},
                           {"error", ok ? "" : session.last_error()}}).dump() << std::endl;
        return ok ? 0 : 2;
    }

    if (!core_path.empty()) {
        if (!session.start(core_path, rom_path)) {
            std::cout << json({{"ok", false}, {"error", session.last_error()},
                               {"caps", soulsync::EmuHostSession::caps()}}).dump() << std::endl;
            return 2;
        }
    }
    // the first line out says the host is up (the core and game loaded, when
    // given): the server waits for it, so a host that can't start is known at
    // once, with its reason, instead of a black screen. it says what it can
    // render too (3D), and on what
    std::cout << json({{"ok", true}, {"ready", true}, {"caps", soulsync::EmuHostSession::caps()},
                       {"renderer", session.renderer_name()}}).dump() << std::endl;

    // NDJSON-RPC control loop over stdin/stdout (control plane only; frames stay in-process).
    std::string line;
    bool stopped = false;
    while (std::getline(std::cin, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.empty()) continue;
        json req;
        try {
            req = json::parse(line);
        } catch (...) {
            std::cout << json({{"ok", false}, {"error", "invalid json"}}).dump() << std::endl;
            continue;
        }
        // a request with a word where a number belongs threw straight out of
        // main(): the game being played ended with it
        try {
        std::string cmd = req.value("cmd", "");
        if (cmd == "stop") {
            soulsync::end_in_8s();
            session.stop();
            stopped = true;
            std::cout << json({{"ok", true}, {"stopped", true}}).dump() << std::endl;
            break;
        } else if (cmd == "stats") {
            std::cout << session.stats_json().dump() << std::endl;
        } else if (cmd == "go") {
            session.release_hold();
            std::cout << json({{"ok", true}, {"waiting_for_viewer", false}}).dump() << std::endl;
        } else if (cmd == "snapshot") {
            std::cout << session.snapshot_rpc(req.value("path", "")).dump() << std::endl;
        } else if (cmd == "core_options") {
            std::cout << session.core_options_rpc().dump() << std::endl;
        } else if (cmd == "pause") {
            session.set_paused(true);
            std::cout << json({{"ok", true}, {"paused", true}}).dump() << std::endl;
        } else if (cmd == "resume") {
            session.set_paused(false);
            std::cout << json({{"ok", true}, {"paused", false}}).dump() << std::endl;
        } else if (cmd == "handoff") {
            session.advance_handoff_epoch(req.value("epoch", 0ULL), req.value("guest", 0));
            std::cout << session.stats_json().dump() << std::endl;
        } else if (cmd == "bind_slot") {
            session.set_slot_bound(req.value("slot", 1), true, req.value("profile", 0));
            std::cout << session.stats_json().dump() << std::endl;
        } else if (cmd == "unbind_slot") {
            session.set_slot_bound(req.value("slot", 2), false);
            std::cout << session.stats_json().dump() << std::endl;
        } else if (cmd == "set_watchers") {
            session.set_watcher_count(req.value("watchers", 0));
            std::cout << session.stats_json().dump() << std::endl;
        } else if (cmd == "set_run_ahead") {
            session.set_requested_run_ahead(req.value("frames", 0));
            std::cout << session.stats_json().dump() << std::endl;
        } else if (cmd == "test_network" && soulsync::WebRtcBridge::test_hooks()) {
            // test hook only: a share of the video packets dropped, as a lossy network would
            session.set_test_network(req.value("drop_pct", 0), req.value("link_loss_pct", 0),
                                     req.value("link_kbps", 0), req.value("rtt_spikes", false),
                                     req.value("audio_drop_pct", 0));
            std::cout << json({{"ok", true}, {"drop_pct", req.value("drop_pct", 0)}}).dump() << std::endl;
        } else if (cmd == "test_stall" && soulsync::WebRtcBridge::test_hooks()) {
            // test hook only: the emulation thread stops this long (a save, a
            // disc read, a machine that stalled)
            session.set_test_stall(std::clamp(req.value("ms", 0), 0, 60000));
            std::cout << json({{"ok", true}}).dump() << std::endl;
        } else if (cmd == "swap_disc") {
            bool ok = session.swap_disc(req.value("disc_index", 0u));
            std::cout << json({{"ok", ok}, {"active_disc_index", req.value("disc_index", 0u)}}).dump() << std::endl;
        } else if (cmd == "input") {
            std::array<int16_t, 4> axes = {0, 0, 0, 0};
            if (req.contains("axes") && req["axes"].is_array()) {
                for (size_t i = 0; i < 4 && i < req["axes"].size(); ++i) {
                    axes[i] = static_cast<int16_t>(req["axes"][i].get<int>());
                }
            }
            bool accepted = session.apply_input(
                req.value("slot", 1),
                soulsync::PadInput{req.value("buttons_mask", 0u), axes,
                                   static_cast<uint8_t>(std::clamp(req.value("l2", 0), 0, 255)),
                                   static_cast<uint8_t>(std::clamp(req.value("r2", 0), 0, 255))},
                req.value("seq", 1ULL),
                req.value("epoch", 1ULL));
            std::cout << json({{"ok", true}, {"accepted", accepted}}).dump() << std::endl;
        } else if (cmd == "save_state") {
            std::cout << session.save_state_rpc(req.value("path", "")).dump() << std::endl;
        } else if (cmd == "load_state") {
            std::cout << session.load_state_rpc(req.value("path", ""), req.value("data_b64", "")).dump() << std::endl;
        } else if (cmd == "save_sram") {
            std::cout << session.save_sram_rpc().dump() << std::endl;
        } else if (cmd == "watch_rtc") {
            std::cout << session.watch_rpc(req).dump() << std::endl;
        } else if (cmd == "webrtc_offer" || cmd == "webrtc_ice") {
            std::cout << session.player_rpc(req).dump() << std::endl;
        } else if (cmd == "player_status") {
            std::cout << session.player_status().dump() << std::endl;
        } else {
            std::cout << json({{"ok", false}, {"error", "unknown command"}}).dump() << std::endl;
        }
        } catch (const std::exception &ex) {
            std::cout << json({{"ok", false}, {"error", std::string("bad request: ") + ex.what()}}).dump() << std::endl;
        }
    }
    // told to stop, or the server is gone (stdin ended)
    if (!stopped) soulsync::end_in_8s();
    session.stop();
    return 0;
}
