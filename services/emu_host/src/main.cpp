/* SoulSync Native Emulator Host Sidecar (`soulsync-emu-host`).
 *
 * Spawned per session by the Python server (docs/design-games.md §6):
 *   - Dynamically loads a user-downloaded libretro core via dlopen() ONLY.
 *   - Runs real core emulation on a dedicated steady-clock thread.
 *   - RetroArch-style Dynamic Rate Control (±0.5% libswresample audio skew).
 *   - Tier 1 Run-Ahead gated on verified core serialization + multi-slot cap.
 *   - Handoff fencing: monotonic handoff_epoch drop + zero-input transition frame.
 *   - Single-encode H.264 4:2:0 (NVENC -> VAAPI -> QSV -> libx264 fallback,
 *     fixed 2 s IDR, 0 B-frames, integer pixel-art upscale) shared by:
 *       1) WebRTC H.264 + 10 ms Opus RTP + unreliable DataChannel (libdatachannel)
 *       2) fMP4/LL-HLS remux (zero video re-encode; Opus->AAC audio transcode
 *          active ONLY while watcher_count > 0).
 *   - Controlled by Python over NDJSON-RPC on stdin/stdout; raw video/audio
 *     frames NEVER cross into Python.
 */

#include "libretro_min.h"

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
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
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

using json = nlohmann::json;
namespace fs = std::filesystem;

namespace soulsync {

static constexpr int kAudioOutRate = 48000;
static constexpr int kOpusFrameSamples = 480;  // 10 ms @ 48 kHz (§6)

struct SlotInputState {
    uint32_t buttons_mask = 0;
    std::array<int16_t, 4> axes = {0, 0, 0, 0};
    uint64_t last_seq = 0;
    bool bound = false;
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
    std::string video_codec = "h264";
    std::string encoder_name = "none";
    int idr_interval_seconds = 2;
    int b_frames = 0;
    int audio_frame_ms = 10;
    int stream_fps = 60;
    int scale_height = 720;
    int bitrate_kbps = 8000;
    bool hls_aac_transcode_active = false;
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

class WebRtcBridge {
public:
    using InputHandler = std::function<void(int slot, uint32_t buttons,
                                            const std::array<int16_t, 4> &axes,
                                            uint64_t seq, uint64_t epoch)>;

    void set_input_handler(InputHandler fn) {
        std::lock_guard<std::mutex> lk(mu_);
        input_handler_ = std::move(fn);
    }

    bool is_available() const {
#ifdef SOULSYNC_WITH_WEBRTC
        return true;
#else
        return false;
#endif
    }

    json handle_offer(const std::string &sdp, const std::string &type,
                      const json &ice_servers) {
#ifndef SOULSYNC_WITH_WEBRTC
        (void)sdp; (void)type; (void)ice_servers;
        return {{"ok", false}, {"error", "built without libdatachannel WebRTC support"}};
#else
        std::unique_lock<std::mutex> lk(mu_);
        close_locked();

        rtc::Configuration cfg;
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

        pc_->onDataChannel([this](std::shared_ptr<rtc::DataChannel> dc) {
            {
                std::lock_guard<std::mutex> dlk(mu_);
                input_dc_ = dc;
            }
            dc->onMessage([this](auto data) {
                if (!std::holds_alternative<std::string>(data)) return;
                const auto &msg = std::get<std::string>(data);
                try {
                    json parsed = json::parse(msg);
                    int slot = parsed.value("slot", 1);
                    uint32_t buttons = parsed.value("buttons_mask", parsed.value("buttons", 0u));
                    std::array<int16_t, 4> axes = {0, 0, 0, 0};
                    if (parsed.contains("axes") && parsed["axes"].is_array()) {
                        for (size_t i = 0; i < 4 && i < parsed["axes"].size(); ++i) {
                            axes[i] = static_cast<int16_t>(parsed["axes"][i].get<int>());
                        }
                    }
                    uint64_t seq = parsed.value("seq", 0ULL);
                    uint64_t epoch = parsed.value("epoch", 1ULL);
                    InputHandler cb;
                    {
                        std::lock_guard<std::mutex> hlk(mu_);
                        cb = input_handler_;
                    }
                    if (cb) cb(slot, buttons, axes, seq, epoch);
                } catch (...) {
                    // Drop malformed unreliable datagram.
                }
            });
        });

        // Answerer flow: attach H.264 + Opus RTP packetizers onto the browser's
        // negotiated recvonly transceivers via onTrack before setRemoteDescription(offer).
        pc_->onTrack([this](std::shared_ptr<rtc::Track> track) {
            auto desc = track->description();
            if (desc.type() == "video") {
                int pt = 96;
                for (int payload_type : desc.payloadTypes()) {
                    const auto *rm = desc.rtpMap(payload_type);
                    if (rm && (rm->format == "H264" || rm->format == "h264")) {
                        pt = payload_type;
                        break;
                    }
                }
                constexpr uint32_t kVideoSsrc = 4201;
                desc.addSSRC(kVideoSsrc, "soulsync-video");
                track->setDescription(desc);
                auto cfg = std::make_shared<rtc::RtpPacketizationConfig>(
                    kVideoSsrc, "soulsync-video", static_cast<uint8_t>(pt),
                    rtc::H264RtpPacketizer::defaultClockRate);
                auto h264_pkt = std::make_shared<rtc::H264RtpPacketizer>(
                    rtc::NalUnit::Separator::StartSequence, cfg);
                h264_pkt->addToChain(std::make_shared<rtc::RtcpSrReporter>(cfg));
                h264_pkt->addToChain(std::make_shared<rtc::RtcpNackResponder>());
                track->setMediaHandler(h264_pkt);
                std::lock_guard<std::mutex> tlk(mu_);
                video_track_ = track;
                video_rtp_cfg_ = cfg;
            } else if (desc.type() == "audio") {
                int pt = 111;
                for (int payload_type : desc.payloadTypes()) {
                    const auto *rm = desc.rtpMap(payload_type);
                    if (rm && (rm->format == "opus" || rm->format == "OPUS")) {
                        pt = payload_type;
                        break;
                    }
                }
                constexpr uint32_t kAudioSsrc = 4202;
                desc.addSSRC(kAudioSsrc, "soulsync-audio");
                track->setDescription(desc);
                auto cfg = std::make_shared<rtc::RtpPacketizationConfig>(
                    kAudioSsrc, "soulsync-audio", static_cast<uint8_t>(pt),
                    rtc::OpusRtpPacketizer::DefaultClockRate);
                auto opus_pkt = std::make_shared<rtc::OpusRtpPacketizer>(cfg);
                opus_pkt->addToChain(std::make_shared<rtc::RtcpSrReporter>(cfg));
                track->setMediaHandler(opus_pkt);
                std::lock_guard<std::mutex> tlk(mu_);
                audio_track_ = track;
                audio_rtp_cfg_ = cfg;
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
            cv->wait_for(glk, std::chrono::milliseconds(1500), [&]() { return gathered->load(); });
        }
        lk.lock();
        if (!pc_ || !pc_->localDescription().has_value()) {
            return {{"ok", false}, {"error", "failed to generate local SDP answer"}};
        }
        auto local = pc_->localDescription().value();
        return {
            {"ok", true},
            {"sdp", local.generateSdp()},
            {"type", local.typeString()},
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

    void send_h264(const uint8_t *data, size_t size, uint32_t pts_90khz) {
#ifdef SOULSYNC_WITH_WEBRTC
        std::lock_guard<std::mutex> lk(mu_);
        if (!video_track_ || !video_track_->isOpen() || !video_rtp_cfg_) return;
        video_rtp_cfg_->timestamp = pts_90khz;
        try {
            video_track_->send(reinterpret_cast<const std::byte *>(data), size);
            rtp_video_packets_++;
        } catch (...) {
        }
#else
        (void)data; (void)size; (void)pts_90khz;
#endif
    }

    void send_opus(const uint8_t *data, size_t size, uint32_t pts_48khz) {
#ifdef SOULSYNC_WITH_WEBRTC
        std::lock_guard<std::mutex> lk(mu_);
        if (!audio_track_ || !audio_track_->isOpen() || !audio_rtp_cfg_) return;
        audio_rtp_cfg_->timestamp = pts_48khz;
        try {
            audio_track_->send(reinterpret_cast<const std::byte *>(data), size);
            rtp_audio_packets_++;
        } catch (...) {
        }
#else
        (void)data; (void)size; (void)pts_48khz;
#endif
    }

    void send_rumble(int slot, float strong, float weak) {
#ifdef SOULSYNC_WITH_WEBRTC
        std::lock_guard<std::mutex> lk(mu_);
        if (!input_dc_ || !input_dc_->isOpen()) return;
        json msg = {{"type", "rumble"}, {"slot", slot}, {"strong", strong}, {"weak", weak}};
        try {
            input_dc_->send(msg.dump());
        } catch (...) {
        }
#else
        (void)slot; (void)strong; (void)weak;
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

    void close() {
        std::lock_guard<std::mutex> lk(mu_);
        close_locked();
    }

    ~WebRtcBridge() { close(); }

private:
    void close_locked() {
#ifdef SOULSYNC_WITH_WEBRTC
        if (input_dc_) { input_dc_->close(); input_dc_.reset(); }
        if (video_track_) { video_track_->close(); video_track_.reset(); }
        if (audio_track_) { audio_track_->close(); audio_track_.reset(); }
        if (pc_) { pc_->close(); pc_.reset(); }
        video_rtp_cfg_.reset();
        audio_rtp_cfg_.reset();
#endif
    }

    mutable std::mutex mu_;
    InputHandler input_handler_;
    std::atomic<uint64_t> rtp_video_packets_{0};
    std::atomic<uint64_t> rtp_audio_packets_{0};
#ifdef SOULSYNC_WITH_WEBRTC
    std::shared_ptr<rtc::PeerConnection> pc_;
    std::shared_ptr<rtc::Track> video_track_;
    std::shared_ptr<rtc::Track> audio_track_;
    std::shared_ptr<rtc::DataChannel> input_dc_;
    std::shared_ptr<rtc::RtpPacketizationConfig> video_rtp_cfg_;
    std::shared_ptr<rtc::RtpPacketizationConfig> audio_rtp_cfg_;
#endif
};

/* ── Single-Encode FFmpeg + Opus + fMP4/LL-HLS Remux Pipeline ──────────── */

class MediaPipeline {
public:
    MediaPipeline(EncodeProfile &profile, WebRtcBridge &webrtc)
        : profile_(profile), webrtc_(webrtc) {}

    ~MediaPipeline() { shutdown(); }

    void configure(const std::string &hls_dir, double core_audio_rate) {
        std::lock_guard<std::mutex> lk(mu_);
        hls_dir_ = hls_dir;
        core_audio_rate_ = (core_audio_rate > 8000.0) ? core_audio_rate : 48000.0;
    }

    void set_hls_audio_enabled(bool enabled) {
        std::lock_guard<std::mutex> lk(mu_);
        hls_aac_enabled_.store(enabled);
        profile_.hls_aac_transcode_active = enabled;
#ifdef SOULSYNC_WITH_FFMPEG
        if (!enabled && hls_ctx_) {
            close_hls_muxer_locked();
        }
#endif
    }

    void push_video_frame(const void *data, unsigned width, unsigned height,
                          size_t pitch, enum retro_pixel_format pix_fmt) {
#ifndef SOULSYNC_WITH_FFMPEG
        (void)data; (void)width; (void)height; (void)pitch; (void)pix_fmt;
        encoded_frames_++;
        return;
#else
        if (!data || width == 0 || height == 0) return;
        std::lock_guard<std::mutex> lk(mu_);

        AVPixelFormat src_fmt = AV_PIX_FMT_0RGB;
        if (pix_fmt == RETRO_PIXEL_FORMAT_XRGB8888) {
            src_fmt = AV_PIX_FMT_BGR0;  // Little-endian 0x00RRGGBB in memory = B,G,R,0
        } else if (pix_fmt == RETRO_PIXEL_FORMAT_RGB565) {
            src_fmt = AV_PIX_FMT_RGB565LE;
        } else {
            src_fmt = AV_PIX_FMT_RGB555LE;
        }

        if (!ensure_video_encoder_locked(width, height)) return;

        sws_ctx_ = sws_getCachedContext(
            sws_ctx_,
            static_cast<int>(width), static_cast<int>(height), src_fmt,
            out_w_, out_h_, AV_PIX_FMT_YUV420P,
            SWS_POINT,  // Integer nearest-neighbor crisp pixel-art upscale (§6)
            nullptr, nullptr, nullptr);
        if (!sws_ctx_) return;

        av_frame_make_writable(yuv_frame_);
        const uint8_t *src_slices[1] = {static_cast<const uint8_t *>(data)};
        int src_strides[1] = {static_cast<int>(pitch)};
        sws_scale(sws_ctx_, src_slices, src_strides, 0, static_cast<int>(height),
                  yuv_frame_->data, yuv_frame_->linesize);

        const int64_t pts_90k = static_cast<int64_t>(
            (frame_index_ * 90000LL) / std::max(1, profile_.stream_fps));
        yuv_frame_->pts = frame_index_;
        frame_index_++;

        if (avcodec_send_frame(vcodec_ctx_, yuv_frame_) < 0) return;
        while (avcodec_receive_packet(vcodec_ctx_, vpkt_) == 0) {
            encoded_frames_++;
            // Consumer 1: WebRTC RTP H.264 track (Annex-B start codes)
            webrtc_.send_h264(vpkt_->data, static_cast<size_t>(vpkt_->size),
                              static_cast<uint32_t>(pts_90k));

            // Consumer 2: fMP4 / LL-HLS remux (zero video re-encode, active ONLY while watchers > 0!)
            if (hls_aac_enabled_.load() && !hls_dir_.empty()) {
                if (!hls_ctx_ && (vpkt_->flags & AV_PKT_FLAG_KEY)) {
                    init_hls_muxer_locked(vpkt_->data, vpkt_->size);
                    hls_vpts_base_ = vpkt_->pts;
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
                        remux->duration = av_rescale_q(1, vcodec_ctx_->time_base,
                                                       hls_vstream_->time_base);
                        av_interleaved_write_frame(hls_ctx_, remux);
                        av_packet_free(&remux);
                        hls_packets_written_++;
                    }
                }
            }
            av_packet_unref(vpkt_);
        }
#endif
    }

    void push_audio_batch(const int16_t *pcm_stereo, size_t frames, double drc_ratio) {
#ifndef SOULSYNC_WITH_FFMPEG
        (void)pcm_stereo; (void)frames; (void)drc_ratio;
        return;
#else
        if (!pcm_stereo || frames == 0) return;
        std::lock_guard<std::mutex> lk(mu_);
        if (!ensure_audio_pipeline_locked()) return;

        // Apply ±0.5% DRC sample-rate skew via libswresample compensation (§6).
        int sample_delta = static_cast<int>(std::llround((drc_ratio - 1.0) * kAudioOutRate));
        sample_delta = std::clamp(sample_delta, -240, 240);
        if (sample_delta != last_swr_delta_) {
            swr_set_compensation(swr_ctx_, sample_delta, kAudioOutRate);
            last_swr_delta_ = sample_delta;
        }

        int max_out = swr_get_out_samples(swr_ctx_, static_cast<int>(frames)) + 64;
        std::vector<int16_t> resampled(static_cast<size_t>(max_out) * 2);
        const uint8_t *in_data[1] = {reinterpret_cast<const uint8_t *>(pcm_stereo)};
        uint8_t *out_data[1] = {reinterpret_cast<uint8_t *>(resampled.data())};
        int out_samples = swr_convert(swr_ctx_, out_data, max_out,
                                      in_data, static_cast<int>(frames));
        if (out_samples <= 0) return;

        // Append to Opus 10 ms queue (480 samples * 2 channels)
        opus_fifo_.insert(opus_fifo_.end(), resampled.begin(),
                          resampled.begin() + static_cast<size_t>(out_samples) * 2);
        while (opus_fifo_.size() >= static_cast<size_t>(kOpusFrameSamples) * 2) {
            uint8_t opus_out[1024];
            int n = opus_encode(opus_enc_, opus_fifo_.data(), kOpusFrameSamples,
                                opus_out, sizeof(opus_out));
            if (n > 0) {
                webrtc_.send_opus(opus_out, static_cast<size_t>(n),
                                  static_cast<uint32_t>(opus_pts_48k_));
                opus_frames_encoded_++;
            }
            opus_pts_48k_ += kOpusFrameSamples;
            opus_fifo_.erase(opus_fifo_.begin(),
                             opus_fifo_.begin() + static_cast<size_t>(kOpusFrameSamples) * 2);
        }

        // Lazy Opus->AAC audio transcode ONLY while >=1 HLS watcher is attached (§6).
        if (hls_aac_enabled_.load() && aac_ctx_ && hls_ctx_ && hls_astream_) {
            aac_fifo_.insert(aac_fifo_.end(), resampled.begin(),
                             resampled.begin() + static_cast<size_t>(out_samples) * 2);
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
#endif
    }

    void shutdown() {
        std::lock_guard<std::mutex> lk(mu_);
#ifdef SOULSYNC_WITH_FFMPEG
        close_hls_muxer_locked();
        if (sws_ctx_) { sws_freeContext(sws_ctx_); sws_ctx_ = nullptr; }
        if (swr_ctx_) { swr_free(&swr_ctx_); }
        if (yuv_frame_) { av_frame_free(&yuv_frame_); }
        if (aac_frame_) { av_frame_free(&aac_frame_); }
        if (vpkt_) { av_packet_free(&vpkt_); }
        if (apkt_) { av_packet_free(&apkt_); }
        if (vcodec_ctx_) { avcodec_free_context(&vcodec_ctx_); }
        if (aac_ctx_) { avcodec_free_context(&aac_ctx_); }
        if (opus_enc_) { opus_encoder_destroy(opus_enc_); opus_enc_ = nullptr; }
#endif
    }

    uint64_t encoded_frames() const { return encoded_frames_.load(); }
    uint64_t opus_frames_encoded() const { return opus_frames_encoded_.load(); }
    uint64_t aac_frames_encoded() const { return aac_frames_encoded_.load(); }
    uint64_t hls_packets_written() const { return hls_packets_written_.load(); }
    std::string hls_dir() const {
        std::lock_guard<std::mutex> lk(mu_);
        return hls_dir_;
    }

private:
#ifdef SOULSYNC_WITH_FFMPEG
    bool ensure_video_encoder_locked(unsigned src_w, unsigned src_h) {
        if (vcodec_ctx_) return true;

        // Integer pixel-art upscale keeping aspect ratio, even dimensions for YUV420P.
        int factor = std::max(1, profile_.scale_height / std::max(1, static_cast<int>(src_h)));
        out_w_ = (static_cast<int>(src_w) * factor) & ~1;
        out_h_ = (static_cast<int>(src_h) * factor) & ~1;
        if (out_w_ < 64) out_w_ = 640;
        if (out_h_ < 64) out_h_ = 480;

        // Probe hardware H.264 encoders first (NVIDIA, AMD, Intel), then
        // libx264 software fallback (§6). One that won't open on this machine
        // (no such GPU, an old driver) just falls through to the next.
        const char *candidates[] = {"h264_nvenc", "h264_amf", "h264_qsv", "libx264"};
        for (const char *name : candidates) {
            const AVCodec *codec = avcodec_find_encoder_by_name(name);
            if (!codec) continue;
            AVCodecContext *ctx = avcodec_alloc_context3(codec);
            if (!ctx) continue;
            ctx->width = out_w_;
            ctx->height = out_h_;
            ctx->pix_fmt = AV_PIX_FMT_YUV420P;
            ctx->time_base = AVRational{1, std::max(1, profile_.stream_fps)};
            ctx->framerate = AVRational{std::max(1, profile_.stream_fps), 1};
            ctx->bit_rate = static_cast<int64_t>(profile_.bitrate_kbps) * 1000LL;
            ctx->gop_size = std::max(1, profile_.stream_fps * profile_.idr_interval_seconds);
            ctx->max_b_frames = 0;  // Zero B-frames (§6)
            ctx->flags |= AV_CODEC_FLAG_LOW_DELAY;

            AVDictionary *opts = nullptr;
            if (std::strcmp(name, "h264_nvenc") == 0) {
                av_dict_set(&opts, "preset", "p1", 0);
                av_dict_set(&opts, "tune", "ull", 0);
                av_dict_set(&opts, "zerolatency", "1", 0);
                av_dict_set(&opts, "forced-idr", "1", 0);
                // constant bitrate, no lookahead: a live stream's frames never wait
                av_dict_set(&opts, "rc", "cbr", 0);
                av_dict_set(&opts, "rc-lookahead", "0", 0);
                av_dict_set(&opts, "delay", "0", 0);
            } else if (std::strcmp(name, "h264_amf") == 0) {
                av_dict_set(&opts, "usage", "ultralowlatency", 0);
                av_dict_set(&opts, "quality", "speed", 0);
                av_dict_set(&opts, "rc", "cbr", 0);
            } else if (std::strcmp(name, "h264_qsv") == 0) {
                av_dict_set(&opts, "preset", "veryfast", 0);
                av_dict_set(&opts, "look_ahead", "0", 0);
                av_dict_set(&opts, "async_depth", "1", 0);
            } else {
                av_dict_set(&opts, "preset", "ultrafast", 0);
                av_dict_set(&opts, "tune", "zerolatency", 0);
                av_dict_set(&opts, "profile", "baseline", 0);
                av_dict_set(&opts, "x264-params",
                            "repeat-headers=1:aud=1:scenecut=0:bframes=0", 0);
            }

            if (avcodec_open2(ctx, codec, &opts) == 0) {
                av_dict_free(&opts);
                vcodec_ctx_ = ctx;
                profile_.encoder_name = name;
                break;
            }
            av_dict_free(&opts);
            avcodec_free_context(&ctx);
        }
        if (!vcodec_ctx_) {
            std::cerr << "[emu_host] failed to open any H.264 encoder\n";
            return false;
        }

        yuv_frame_ = av_frame_alloc();
        yuv_frame_->format = AV_PIX_FMT_YUV420P;
        yuv_frame_->width = out_w_;
        yuv_frame_->height = out_h_;
        if (av_frame_get_buffer(yuv_frame_, 32) < 0) return false;
        vpkt_ = av_packet_alloc();
        return true;
    }

    bool ensure_audio_pipeline_locked() {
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
        }
        if (!aac_ctx_) {
            const AVCodec *aac = avcodec_find_encoder(AV_CODEC_ID_AAC);
            if (aac) {
                aac_ctx_ = avcodec_alloc_context3(aac);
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
                    apkt_ = av_packet_alloc();
                } else {
                    avcodec_free_context(&aac_ctx_);
                }
            }
        }
        return true;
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
        std::string playlist = (fs::path(hls_dir_) / "index.m3u8").string();
        std::string seg_pattern = (fs::path(hls_dir_) / "seg_%05d.m4s").string();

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

        if (ensure_audio_pipeline_locked() && aac_ctx_) {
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
        av_dict_set(&opts, "hls_flags", "delete_segments+independent_segments+temp_file", 0);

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
    int out_w_ = 640;
    int out_h_ = 480;
    int64_t frame_index_ = 0;
    int64_t hls_vpts_base_ = 0;
    int64_t opus_pts_48k_ = 0;
    int64_t aac_pts_ = 0;
    int last_swr_delta_ = 0;
    std::vector<int16_t> opus_fifo_;
    std::vector<int16_t> aac_fifo_;
#endif

    mutable std::mutex mu_;
    EncodeProfile &profile_;
    WebRtcBridge &webrtc_;
    std::string hls_dir_;
    double core_audio_rate_ = 48000.0;
    std::atomic<bool> hls_aac_enabled_{false};
    std::atomic<uint64_t> encoded_frames_{0};
    std::atomic<uint64_t> opus_frames_encoded_{0};
    std::atomic<uint64_t> aac_frames_encoded_{0};
    std::atomic<uint64_t> hls_packets_written_{0};
};

/* ── Main Emulation Session Host ───────────────────────────────────────── */

class EmuHostSession {
public:
    EmuHostSession() : media_(encode_, webrtc_) {
        slots_[0].bound = true;  // P1 bound on launch
        webrtc_.set_input_handler([this](int slot, uint32_t buttons,
                                         const std::array<int16_t, 4> &axes,
                                         uint64_t seq, uint64_t epoch) {
            apply_input(slot, buttons, axes, seq, epoch);
        });
    }

    ~EmuHostSession() { stop(); }

    void set_directories(const std::string &system_dir, const std::string &save_dir,
                         const std::string &sram_path, const std::string &hls_dir) {
        system_dir_ = system_dir;
        save_dir_ = save_dir;
        sram_path_ = sram_path;
        hls_dir_ = hls_dir;
    }

    void set_stream_config(int stream_fps, int scale_height, int bitrate_kbps) {
        encode_.stream_fps = std::clamp(stream_fps, 25, 120);
        encode_.scale_height = std::clamp(scale_height, 240, 2160);
        encode_.bitrate_kbps = std::clamp(bitrate_kbps, 500, 30000);
        drc_.stream_fps = static_cast<double>(encode_.stream_fps);
    }

    bool load_core_and_rom(const std::string &core_path, const std::string &rom_path) {
        std::lock_guard<std::mutex> lk(emu_mu_);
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

        struct retro_system_info sys_info{};
        if (get_sys_info_fn_) get_sys_info_fn_(&sys_info);

        std::vector<uint8_t> rom_buf;
        struct retro_game_info game_info{};
        game_info.path = rom_path.c_str();
        if (!sys_info.need_fullpath && !rom_path.empty()) {
            std::ifstream rf(rom_path, std::ios::binary);
            if (rf) {
                rom_buf.assign(std::istreambuf_iterator<char>(rf), std::istreambuf_iterator<char>());
                game_info.data = rom_buf.data();
                game_info.size = rom_buf.size();
            }
        }

        if (!load_game_fn_(&game_info)) {
            last_error_ = "retro_load_game returned false";
            if (deinit_fn_) deinit_fn_();
            corelib::close(handle_);
            handle_ = nullptr;
            return false;
        }
        game_loaded_ = true;

        if (get_av_info_fn_) {
            struct retro_system_av_info av{};
            get_av_info_fn_(&av);
            if (av.timing.fps > 10.0) drc_.core_fps = av.timing.fps;
            if (av.timing.sample_rate > 8000.0) core_audio_rate_ = av.timing.sample_rate;
        }
        media_.configure(hls_dir_, core_audio_rate_);

        // Load existing SRAM if present.
        load_sram_locked();

        // Verify clean core serialization once so Run-Ahead gating is truthful (§6).
        if (serialize_size_fn_ && serialize_fn_ && unserialize_fn_) {
            size_t sz = serialize_size_fn_();
            if (sz > 0) {
                std::vector<uint8_t> probe(sz);
                serialization_ok_ = serialize_fn_(probe.data(), sz) && unserialize_fn_(probe.data(), sz);
            }
        }
        return true;
    }

    void start_emulation_thread() {
        if (!game_loaded_ || running_.exchange(true)) return;
        emu_thread_ = std::thread([this]() { emulation_loop(); });
    }

    void stop() {
        running_.store(false);
        if (emu_thread_.joinable()) emu_thread_.join();
        webrtc_.close();
        media_.shutdown();

        std::lock_guard<std::mutex> lk(emu_mu_);
        if (handle_) {
            save_sram_locked();
            if (game_loaded_ && unload_game_fn_) unload_game_fn_();
            if (deinit_fn_) deinit_fn_();
            corelib::close(handle_);
            handle_ = nullptr;
            game_loaded_ = false;
        }
    }

    void set_paused(bool p) {
        paused_.store(p);
        if (p) {
            std::lock_guard<std::mutex> lk(emu_mu_);
            save_sram_locked();
        }
    }

    bool apply_input(int slot, uint32_t buttons, const std::array<int16_t, 4> &axes,
                     uint64_t seq, uint64_t epoch) {
        std::lock_guard<std::mutex> lk(input_mu_);
        if (slot < 1 || slot > 4) return false;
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
        st.buttons_mask = buttons;
        st.axes = axes;
        st.last_seq = seq;
        return true;
    }

    void advance_handoff_epoch(uint64_t explicit_epoch = 0) {
        std::lock_guard<std::mutex> lk(input_mu_);
        uint64_t next = (explicit_epoch > handoff_epoch_.load())
                            ? explicit_epoch
                            : (handoff_epoch_.load() + 1);
        handoff_epoch_.store(next);
        for (auto &st : slots_) {
            st.buttons_mask = 0;
            st.axes = {0, 0, 0, 0};
            st.last_seq = 0;
        }
        pending_zero_frame_.store(true);
        zero_frames_injected_++;
    }

    int effective_run_ahead(int requested_frames) const {
        if (!serialization_ok_ || requested_frames <= 0) return 0;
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
    }

    void set_slot_bound(int slot, bool bound) {
        std::lock_guard<std::mutex> lk(input_mu_);
        if (slot >= 1 && slot <= 4) {
            slots_[slot - 1].bound = bound;
            if (!bound) {
                slots_[slot - 1].buttons_mask = 0;
                slots_[slot - 1].axes = {0, 0, 0, 0};
            }
        }
    }

    bool swap_disc(unsigned disc_index) {
        std::lock_guard<std::mutex> lk(emu_mu_);
        active_disc_index_ = disc_index;
        if (has_disk_cb_ && disk_cb_.set_eject_state && disk_cb_.set_image_index) {
            disk_cb_.set_eject_state(true);
            bool ok = disk_cb_.set_image_index(disc_index);
            disk_cb_.set_eject_state(false);
            return ok;
        }
        return true;
    }

    json save_state_rpc(const std::string &out_path) {
        std::lock_guard<std::mutex> lk(emu_mu_);
        if (!serialize_size_fn_ || !serialize_fn_) {
            return {{"ok", false}, {"error", "core does not support serialization"}};
        }
        size_t sz = serialize_size_fn_();
        if (sz == 0) return {{"ok", false}, {"error", "serialize size is 0"}};
        std::vector<uint8_t> buf(sz);
        if (!serialize_fn_(buf.data(), sz)) {
            return {{"ok", false}, {"error", "retro_serialize failed"}};
        }
        if (!out_path.empty()) {
            std::string tmp = out_path + ".tmp";
            std::ofstream f(tmp, std::ios::binary);
            if (!f) return {{"ok", false}, {"error", "cannot open state output file"}};
            f.write(reinterpret_cast<const char *>(buf.data()), static_cast<std::streamsize>(sz));
            f.close();
            std::error_code ec;
            fs::rename(tmp, out_path, ec);
            if (ec) return {{"ok", false}, {"error", ec.message()}};
            return {{"ok", true}, {"size", sz}};
        }
        return {{"ok", true}, {"size", sz}, {"data_b64", base64_encode(buf.data(), sz)}};
    }

    json load_state_rpc(const std::string &in_path, const std::string &data_b64) {
        std::lock_guard<std::mutex> lk(emu_mu_);
        if (!serialize_size_fn_ || !unserialize_fn_) {
            return {{"ok", false}, {"error", "core does not support unserialize"}};
        }
        std::vector<uint8_t> buf;
        if (!in_path.empty()) {
            std::ifstream f(in_path, std::ios::binary);
            if (!f) return {{"ok", false}, {"error", "state file not found"}};
            buf.assign(std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>());
        } else if (!data_b64.empty()) {
            buf = base64_decode(data_b64);
        }
        size_t expected = serialize_size_fn_();
        if (buf.empty() || (expected > 0 && buf.size() != expected)) {
            return {{"ok", false}, {"error", "state size mismatch"}};
        }
        bool ok = unserialize_fn_(buf.data(), buf.size());
        return {{"ok", ok}};
    }

    json save_sram_rpc() {
        std::lock_guard<std::mutex> lk(emu_mu_);
        size_t bytes = save_sram_locked();
        return {{"ok", true}, {"bytes", bytes}};
    }

    json webrtc_offer_rpc(const std::string &sdp, const std::string &type,
                          const json &ice_servers) {
        return webrtc_.handle_offer(sdp, type, ice_servers);
    }

    json webrtc_ice_rpc(const std::string &candidate, const std::string &mid) {
        return webrtc_.add_ice_candidate(candidate, mid);
    }

    json stats_json() const {
        return {
            {"ok", true},
            {"native", true},
            {"core_loaded", game_loaded_},
            {"video_codec", encode_.video_codec},
            {"encoder", encode_.encoder_name},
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
            {"hls_aac_transcode", encode_.hls_aac_transcode_active},
            {"run_ahead_effective", effective_run_ahead(requested_run_ahead_.load())},
            {"frames_emulated", frames_emulated_.load()},
            {"frames_encoded", media_.encoded_frames()},
            {"opus_frames", media_.opus_frames_encoded()},
            {"aac_frames", media_.aac_frames_encoded()},
            {"hls_packets", media_.hls_packets_written()},
            {"webrtc_available", webrtc_.is_available()},
            {"webrtc_connected", webrtc_.connected()},
            {"rtp_video_packets", webrtc_.rtp_video_packets()},
            {"rtp_audio_packets", webrtc_.rtp_audio_packets()},
            {"rumble_events", rumble_events_.load()},
            {"active_disc_index", active_disc_index_},
            {"paused", paused_.load()},
        };
    }

    std::string last_error() const { return last_error_; }
    void set_requested_run_ahead(int frames) { requested_run_ahead_.store(std::max(0, frames)); }

private:
    void emulation_loop() {
        using clock = std::chrono::steady_clock;
        const auto frame_period = std::chrono::microseconds(
            static_cast<int64_t>(1000000.0 / std::max(1, encode_.stream_fps)));
        auto next_tick = clock::now();

        while (running_.load()) {
            if (!paused_.load()) {
                step_one_frame();
            }
            next_tick += frame_period;
            auto now = clock::now();
            if (next_tick > now) {
                std::this_thread::sleep_until(next_tick);
            } else {
                // Prevent runaway catch-up bursts after stalls.
                next_tick = now;
            }
        }
    }

    void step_one_frame() {
        std::lock_guard<std::mutex> lk(emu_mu_);
        if (!run_fn_ || !game_loaded_) return;

        // Snapshot zero-input frame flag for this tick (§8 Invariant #1).
        tick_force_zero_input_ = pending_zero_frame_.exchange(false);

        int ra = effective_run_ahead(requested_run_ahead_.load());
        if (ra > 0 && serialize_size_fn_ && serialize_fn_ && unserialize_fn_) {
            size_t sz = serialize_size_fn_();
            if (sz > 0) {
                if (ra_buf_.size() != sz) ra_buf_.resize(sz);
                // Advance 1 canonical frame with A/V suppressed, save state, run ahead ra-1 more
                // frames, present the final frame, then restore canonical post-1-frame state.
                suppress_av_ = true;
                run_fn_();
                bool saved = serialize_fn_(ra_buf_.data(), sz);
                for (int i = 1; i < ra; ++i) {
                    run_fn_();
                }
                suppress_av_ = false;
                run_fn_();
                if (saved) {
                    unserialize_fn_(ra_buf_.data(), sz);
                }
                frames_emulated_++;
                tick_force_zero_input_ = false;
                return;
            }
        }

        suppress_av_ = false;
        run_fn_();
        frames_emulated_++;
        tick_force_zero_input_ = false;
    }

    void load_sram_locked() {
        if (sram_path_.empty() || !get_mem_data_fn_ || !get_mem_size_fn_) return;
        size_t sz = get_mem_size_fn_(RETRO_MEMORY_SAVE_RAM);
        void *ptr = get_mem_data_fn_(RETRO_MEMORY_SAVE_RAM);
        if (!ptr || sz == 0) return;
        std::ifstream f(sram_path_, std::ios::binary);
        if (!f) return;
        f.read(reinterpret_cast<char *>(ptr), static_cast<std::streamsize>(sz));
    }

    size_t save_sram_locked() {
        if (sram_path_.empty() || !get_mem_data_fn_ || !get_mem_size_fn_) return 0;
        size_t sz = get_mem_size_fn_(RETRO_MEMORY_SAVE_RAM);
        void *ptr = get_mem_data_fn_(RETRO_MEMORY_SAVE_RAM);
        if (!ptr || sz == 0) return 0;
        std::error_code ec;
        fs::path p(sram_path_);
        if (p.has_parent_path()) fs::create_directories(p.parent_path(), ec);
        std::string tmp = sram_path_ + ".tmp";
        std::ofstream f(tmp, std::ios::binary);
        if (!f) return 0;
        f.write(reinterpret_cast<const char *>(ptr), static_cast<std::streamsize>(sz));
        f.close();
        fs::rename(tmp, sram_path_, ec);
        return sz;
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
        if (!active_instance_) return false;
        float val = static_cast<float>(strength) / 65535.0f;
        float strong = (effect == RETRO_RUMBLE_STRONG) ? val : 0.0f;
        float weak = (effect == RETRO_RUMBLE_WEAK) ? val : 0.0f;
        active_instance_->rumble_events_++;
        active_instance_->webrtc_.send_rumble(static_cast<int>(port) + 1, strong, weak);
        return true;
    }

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
            case RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE:
                if (data) {
                    *reinterpret_cast<int *>(data) = self->suppress_av_ ? 0 : 3;
                    return true;
                }
                return false;
            case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
                if (data) *reinterpret_cast<bool *>(data) = false;
                return true;
            default:
                return false;
        }
    }

    static void s_video_cb(const void *data, unsigned width, unsigned height, size_t pitch) {
        auto *self = active_instance_;
        if (!self || self->suppress_av_ || !data) return;
        self->media_.push_video_frame(data, width, height, pitch, self->pixel_format_);
    }

    static void s_audio_sample_cb(int16_t left, int16_t right) {
        auto *self = active_instance_;
        if (!self || self->suppress_av_) return;
        int16_t pair[2] = {left, right};
        self->media_.push_audio_batch(pair, 1, self->drc_.compute_audio_ratio(0.5));
    }

    static size_t s_audio_batch_cb(const int16_t *data, size_t frames) {
        auto *self = active_instance_;
        if (!self || self->suppress_av_ || !data || frames == 0) return frames;
        self->media_.push_audio_batch(data, frames, self->drc_.compute_audio_ratio(0.5));
        return frames;
    }

    static void s_input_poll_cb(void) {}

    static int16_t s_input_state_cb(unsigned port, unsigned device, unsigned index, unsigned id) {
        auto *self = active_instance_;
        if (!self || port >= 4 || self->tick_force_zero_input_) return 0;
        std::lock_guard<std::mutex> lk(self->input_mu_);
        const auto &st = self->slots_[port];
        if (!st.bound) return 0;
        if (device == RETRO_DEVICE_JOYPAD) {
            if (id < 32) return ((st.buttons_mask >> id) & 1u) ? 1 : 0;
            return 0;
        }
        if (device == RETRO_DEVICE_ANALOG) {
            if (index == RETRO_DEVICE_INDEX_ANALOG_LEFT && id == RETRO_DEVICE_ID_ANALOG_X) return st.axes[0];
            if (index == RETRO_DEVICE_INDEX_ANALOG_LEFT && id == RETRO_DEVICE_ID_ANALOG_Y) return st.axes[1];
            if (index == RETRO_DEVICE_INDEX_ANALOG_RIGHT && id == RETRO_DEVICE_ID_ANALOG_X) return st.axes[2];
            if (index == RETRO_DEVICE_INDEX_ANALOG_RIGHT && id == RETRO_DEVICE_ID_ANALOG_Y) return st.axes[3];
        }
        return 0;
    }

    static inline EmuHostSession *active_instance_ = nullptr;

    void *handle_ = nullptr;
    bool game_loaded_ = false;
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
    retro_load_game_fn load_game_fn_ = nullptr;
    retro_unload_game_fn unload_game_fn_ = nullptr;
    retro_serialize_size_fn serialize_size_fn_ = nullptr;
    retro_serialize_fn serialize_fn_ = nullptr;
    retro_unserialize_fn unserialize_fn_ = nullptr;
    retro_get_system_av_info_fn get_av_info_fn_ = nullptr;
    retro_get_memory_data_fn get_mem_data_fn_ = nullptr;
    retro_get_memory_size_fn get_mem_size_fn_ = nullptr;

    struct retro_disk_control_callback disk_cb_{};
    bool has_disk_cb_ = false;
    unsigned active_disc_index_ = 0;

    std::string system_dir_;
    std::string save_dir_;
    std::string sram_path_;
    std::string hls_dir_;
    enum retro_pixel_format pixel_format_ = RETRO_PIXEL_FORMAT_XRGB8888;
    double core_audio_rate_ = 48000.0;

    mutable std::mutex emu_mu_;
    mutable std::mutex input_mu_;
    std::thread emu_thread_;
    std::atomic<bool> running_{false};
    std::atomic<bool> paused_{false};
    std::atomic<bool> pending_zero_frame_{false};
    bool tick_force_zero_input_ = false;
    bool suppress_av_ = false;
    std::vector<uint8_t> ra_buf_;

    std::array<SlotInputState, 4> slots_{};
    DynamicRateControl drc_{};
    EncodeProfile encode_{};
    WebRtcBridge webrtc_;
    MediaPipeline media_;
    bool serialization_ok_ = false;
    std::atomic<int> requested_run_ahead_{0};
    std::atomic<int> watcher_count_{0};
    std::atomic<uint64_t> handoff_epoch_{1};
    std::atomic<uint64_t> zero_frames_injected_{0};
    std::atomic<uint64_t> dropped_stale_epoch_{0};
    std::atomic<uint64_t> dropped_stale_seq_{0};
    std::atomic<uint64_t> frames_emulated_{0};
    std::atomic<uint64_t> rumble_events_{0};
    std::string last_error_;
};

}  // namespace soulsync

int main(int argc, char **argv) {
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
    bool no_emulate = false;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        auto next_val = [&]() -> std::string {
            return (i + 1 < argc) ? std::string(argv[++i]) : std::string();
        };
        if (arg == "--core") core_path = next_val();
        else if (arg == "--rom") rom_path = next_val();
        else if (arg == "--system-dir") system_dir = next_val();
        else if (arg == "--save-dir") save_dir = next_val();
        else if (arg == "--sram-path") sram_path = next_val();
        else if (arg == "--hls-dir") hls_dir = next_val();
        else if (arg == "--run-ahead") run_ahead = std::stoi(next_val());
        else if (arg == "--stream-fps") stream_fps = std::stoi(next_val());
        else if (arg == "--scale-height") scale_height = std::stoi(next_val());
        else if (arg == "--bitrate-kbps") bitrate_kbps = std::stoi(next_val());
        else if (arg == "--no-emulate") no_emulate = true;
    }

    soulsync::EmuHostSession session;
    session.set_directories(system_dir, save_dir, sram_path, hls_dir);
    session.set_stream_config(stream_fps, scale_height, bitrate_kbps);
    session.set_requested_run_ahead(run_ahead);

    if (!core_path.empty()) {
        if (!session.load_core_and_rom(core_path, rom_path)) {
            std::cout << json({{"ok", false}, {"error", session.last_error()}}).dump() << std::endl;
            return 2;
        }
        if (!no_emulate) {
            session.start_emulation_thread();
        }
    }
#ifdef _WIN32
    // the pipes as bytes: no CRLF rewriting of the NDJSON either way
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    // the first line out says the host is up (the core and game loaded, when
    // given): the server waits for it, so a host that can't start is known at
    // once, with its reason, instead of a black screen
    std::cout << json({{"ok", true}, {"ready", true}}).dump() << std::endl;

    // NDJSON-RPC control loop over stdin/stdout (control plane only; frames stay in-process).
    std::string line;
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
        std::string cmd = req.value("cmd", "");
        if (cmd == "stop") {
            session.stop();
            std::cout << json({{"ok", true}, {"stopped", true}}).dump() << std::endl;
            break;
        } else if (cmd == "stats") {
            std::cout << session.stats_json().dump() << std::endl;
        } else if (cmd == "pause") {
            session.set_paused(true);
            std::cout << json({{"ok", true}, {"paused", true}}).dump() << std::endl;
        } else if (cmd == "resume") {
            session.set_paused(false);
            std::cout << json({{"ok", true}, {"paused", false}}).dump() << std::endl;
        } else if (cmd == "handoff") {
            session.advance_handoff_epoch(req.value("epoch", 0ULL));
            std::cout << session.stats_json().dump() << std::endl;
        } else if (cmd == "bind_slot") {
            session.set_slot_bound(req.value("slot", 1), true);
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
                req.value("buttons_mask", 0u),
                axes,
                req.value("seq", 1ULL),
                req.value("epoch", 1ULL));
            std::cout << json({{"ok", true}, {"accepted", accepted}}).dump() << std::endl;
        } else if (cmd == "save_state") {
            std::cout << session.save_state_rpc(req.value("path", "")).dump() << std::endl;
        } else if (cmd == "load_state") {
            std::cout << session.load_state_rpc(req.value("path", ""), req.value("data_b64", "")).dump() << std::endl;
        } else if (cmd == "save_sram") {
            std::cout << session.save_sram_rpc().dump() << std::endl;
        } else if (cmd == "webrtc_offer") {
            json ice = req.contains("ice_servers") ? req["ice_servers"] : json::array();
            std::cout << session.webrtc_offer_rpc(
                req.value("sdp", ""), req.value("type", "offer"), ice).dump() << std::endl;
        } else if (cmd == "webrtc_ice") {
            std::cout << session.webrtc_ice_rpc(
                req.value("candidate", ""), req.value("mid", "")).dump() << std::endl;
        } else {
            std::cout << json({{"ok", false}, {"error", "unknown command"}}).dump() << std::endl;
        }
    }
    session.stop();
    return 0;
}
