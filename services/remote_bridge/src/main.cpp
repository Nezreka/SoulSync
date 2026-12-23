/* SoulSync Remote Game Streaming Bridge (`soulsync-remote-bridge`).
 *
 * SPDX-License-Identifier: LicenseRef-AGPL-3.0-only-OpenSSL
 *
 * Translates PC/Steam (Sunshine/Apollo via moonlight-common-c) and PlayStation
 * 5/4 (via chiaki-ng / libchiaki) streams directly into SoulSync's WebRTC
 * pipeline (libdatachannel H.264/H.265 Annex-B RTP + 48 kHz Opus RTP +
 * unreliable "soulsync-input" DataChannel) with ZERO server-side video
 * re-encoding.
 *
 * Speaks the NDJSON-RPC stdin/stdout protocol:
 *   --caps
 *   {"cmd":"webrtc_offer","sdp":...,"ice_servers":[...],"port_range":[a,b]}
 *   {"cmd":"webrtc_ice","candidate":...,"mid":...}
 *   {"cmd":"watch_rtc","viewer":...,"action":"offer|ice|renew|close",...}
 *   {"cmd":"stats"}
 *   {"cmd":"stop"}
 */

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#endif

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <functional>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <utility>
#include <vector>

#include <nlohmann/json.hpp>

#ifdef SOULSYNC_WITH_WEBRTC
#include <rtc/rtc.hpp>
#endif

#ifdef SOULSYNC_WITH_MOONLIGHT
#include <Limelight.h>
#endif

#ifdef SOULSYNC_WITH_CHIAKI
#include <chiaki/session.h>
#endif

using json = nlohmann::json;

namespace soulsync_bridge {

inline constexpr uint32_t kVideoSsrc = 0x53535201u;
inline constexpr uint32_t kAudioSsrc = 0x53535202u;
inline constexpr const char *kStreamCname = "soulsync-remote";
inline constexpr const char *kStreamId = "soulsync-remote-av";
inline constexpr const char *kPlayoutDelayUri =
    "http://www.webrtc.org/experiments/rtp-hdrext/playout-delay";

// Bit layout matches webui/src/routes/games/-ui/use-games-webrtc.ts (libretro joypad)
enum RetroBit : uint32_t {
    BIT_B      = 1u << 0,
    BIT_Y      = 1u << 1,
    BIT_SELECT = 1u << 2,
    BIT_START  = 1u << 3,
    BIT_UP     = 1u << 4,
    BIT_DOWN   = 1u << 5,
    BIT_LEFT   = 1u << 6,
    BIT_RIGHT  = 1u << 7,
    BIT_A      = 1u << 8,
    BIT_X      = 1u << 9,
    BIT_L      = 1u << 10,
    BIT_R      = 1u << 11,
    BIT_L2     = 1u << 12,
    BIT_R2     = 1u << 13,
    BIT_L3     = 1u << 14,
    BIT_R3     = 1u << 15,
    BIT_PS     = 1u << 16,
    BIT_TOUCHPAD = 1u << 17,
};

// Decode standard Base64 (RFC 4648) into raw bytes; returns false on invalid chars.
inline bool decode_base64(const std::string &in, std::vector<uint8_t> &out) {
    out.clear();
    int val = 0;
    int valb = -8;
    for (unsigned char c : in) {
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n') continue;
        if (c == '=') break;
        int d = -1;
        if (c >= 'A' && c <= 'Z') d = c - 'A';
        else if (c >= 'a' && c <= 'z') d = c - 'a' + 26;
        else if (c >= '0' && c <= '9') d = c - '0' + 52;
        else if (c == '+' || c == '-') d = 62;
        else if (c == '/' || c == '_') d = 63;
        else return false;
        val = (val << 6) | d;
        valb += 6;
        if (valb >= 0) {
            out.push_back(static_cast<uint8_t>((val >> valb) & 0xFF));
            valb -= 8;
        }
    }
    return true;
}

// Decode fixed-length hex string (e.g. 32 hex chars -> 16 bytes).
inline bool decode_hex_fixed(const std::string &hex, uint8_t *dst, size_t dst_len) {
    if (hex.size() != dst_len * 2) return false;
    auto nib = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        return -1;
    };
    for (size_t i = 0; i < dst_len; ++i) {
        int hi = nib(hex[i * 2]);
        int lo = nib(hex[i * 2 + 1]);
        if (hi < 0 || lo < 0) return false;
        dst[i] = static_cast<uint8_t>((hi << 4) | lo);
    }
    return true;
}

// Inspect Annex-B NAL units in a buffer to distinguish parameter-set-only headers
// (SPS/PPS/VPS from chiaki's profile switch) from VCL frames and IDR/IRAP keyframes.
struct AnnexBScan {
    bool has_param_sets = false;
    bool has_vcl = false;
    bool is_idr = false;
};

inline AnnexBScan scan_annexb(const uint8_t *buf, size_t size, bool is_hevc) {
    AnnexBScan out;
    size_t i = 0;
    while (i + 3 < size) {
        size_t start_len = 0;
        if (buf[i] == 0x00 && buf[i + 1] == 0x00) {
            if (buf[i + 2] == 0x01) start_len = 3;
            else if (i + 4 < size && buf[i + 2] == 0x00 && buf[i + 3] == 0x01) start_len = 4;
        }
        if (start_len == 0) {
            ++i;
            continue;
        }
        const size_t nal_pos = i + start_len;
        if (nal_pos >= size) break;
        if (is_hevc) {
            const uint8_t ntype = (buf[nal_pos] >> 1) & 0x3Fu;
            if (ntype == 32 || ntype == 33 || ntype == 34) out.has_param_sets = true;
            else if (ntype <= 31) {
                out.has_vcl = true;
                if (ntype >= 16 && ntype <= 21) out.is_idr = true;
            }
        } else {
            const uint8_t ntype = buf[nal_pos] & 0x1Fu;
            if (ntype == 7 || ntype == 8) out.has_param_sets = true;
            else if (ntype >= 1 && ntype <= 5) {
                out.has_vcl = true;
                if (ntype == 5) out.is_idr = true;
            }
        }
        i = nal_pos + 1;
    }
    return out;
}

// RFC 6716 §3.1: compute exact 48 kHz sample count of an Opus packet from its
// TOC byte so 5 ms (240), 10 ms (480), 20 ms (960) and multi-frame packets
// never drift A/V sync against WebRTC RTP timestamps.
inline uint32_t opus_packet_samples_48k(const uint8_t *data, size_t len, uint32_t fallback) {
    if (!data || len == 0) return fallback > 0 ? fallback : 240u;
    const uint8_t toc = data[0];
    const uint8_t config = (toc >> 3) & 0x1Fu;
    const uint8_t code = toc & 0x03u;
    uint32_t frame_samples = 480u;
    if (config < 12u) {
        static constexpr uint32_t kSilk[4] = {480u, 960u, 1920u, 2880u};
        frame_samples = kSilk[config & 0x03u];
    } else if (config < 16u) {
        frame_samples = (config & 0x01u) ? 960u : 480u;
    } else {
        static constexpr uint32_t kCelt[4] = {120u, 240u, 480u, 960u};
        frame_samples = kCelt[config & 0x03u];
    }
    uint32_t frames = 1u;
    if (code == 1u || code == 2u) {
        frames = 2u;
    } else if (code == 3u) {
        if (len < 2) return fallback > 0 ? fallback : frame_samples;
        frames = static_cast<uint32_t>(data[1] & 0x3Fu);
        if (frames == 0u || frames > 48u) return fallback > 0 ? fallback : frame_samples;
    }
    return frame_samples * frames;
}

// Matches compact binary input packets from use-games-webrtc.ts:
//   v1 (24 bytes): [0x53, 0x01, slot, 0, buttons:u32, axes[4]:i16, seq:u32, epoch:u32]
//   v2 (26 bytes): same + [l2:u8, r2:u8] for full 0..255 analog triggers
inline bool parse_binary_input(const uint8_t *data, size_t size, uint32_t &buttons,
                               std::array<int16_t, 4> &axes, uint8_t &l2, uint8_t &r2) {
    if (!data || size < 24 || data[0] != 0x53u || (data[1] != 0x01u && data[1] != 0x02u)) return false;
    auto u16 = [&](size_t off) -> uint16_t {
        return static_cast<uint16_t>(data[off]) | (static_cast<uint16_t>(data[off + 1]) << 8);
    };
    auto u32 = [&](size_t off) -> uint32_t {
        return static_cast<uint32_t>(data[off]) | (static_cast<uint32_t>(data[off + 1]) << 8) |
               (static_cast<uint32_t>(data[off + 2]) << 16) | (static_cast<uint32_t>(data[off + 3]) << 24);
    };
    buttons = u32(4);
    for (size_t i = 0; i < 4; ++i) axes[i] = static_cast<int16_t>(u16(8 + i * 2));
    if (data[1] == 0x02u && size >= 26) {
        l2 = data[24];
        r2 = data[25];
    } else {
        l2 = (buttons & BIT_L2) ? 255u : 0u;
        r2 = (buttons & BIT_R2) ? 255u : 0u;
    }
    return true;
}

// the seq of an input snapshot (0: it carries none), for InputOrder
inline uint32_t binary_input_seq(const uint8_t *data, size_t size) {
    if (!data || size < 24) return 0;
    return static_cast<uint32_t>(data[16]) | (static_cast<uint32_t>(data[17]) << 8) |
           (static_cast<uint32_t>(data[18]) << 16) | (static_cast<uint32_t>(data[19]) << 24);
}

// The input channel is unordered and says things twice. A "pressed" that
// arrives after its "released" was a second press: only a snapshot newer than
// the last one counts (the emulator host's own rule). One per channel, so a
// new connection starts over; the comparison survives the seq wrapping.
struct InputOrder {
    uint32_t last = 0;
    bool any = false;
    bool fresh(uint32_t seq) {
        if (seq == 0) return true;
        if (any && static_cast<int32_t>(seq - last) <= 0) return false;
        any = true;
        last = seq;
        return true;
    }
};

struct BridgeStats {
    std::atomic<uint64_t> stale_inputs{0};
    std::atomic<uint64_t> video_frames{0};
    std::atomic<uint64_t> audio_packets{0};
    std::atomic<uint64_t> input_events{0};
    std::atomic<uint64_t> mouse_events{0};
    std::atomic<uint64_t> keyboard_events{0};
    std::atomic<uint64_t> touchpad_events{0};
    std::atomic<uint64_t> motion_events{0};
    std::atomic<uint64_t> rumble_events{0};
    std::atomic<uint64_t> trigger_effect_events{0};
    std::atomic<uint64_t> idr_requests{0};
    std::atomic<bool> upstream_connected{false};
    std::atomic<bool> webrtc_connected{false};
};

class WebRtcOut {
public:
    using InputCb =
        std::function<void(uint32_t buttons, const std::array<int16_t, 4> &axes, uint8_t l2, uint8_t r2)>;
    using MouseCb =
        std::function<void(const std::string &kind, int a, int b, int c, int d, bool down)>;
    using KeyboardCb = std::function<void(uint16_t vk, bool down, uint8_t mods)>;
    using TouchpadCb =
        std::function<void(const std::string &action, int pointer_id, uint16_t x, uint16_t y, bool pressed)>;
    using MotionCb = std::function<void(const std::array<float, 3> &gyro, const std::array<float, 3> &accel,
                                        const std::array<float, 4> &orient)>;
    using KeyframeCb = std::function<void()>;

    explicit WebRtcOut(BridgeStats &stats, bool track_driver_state = true)
        : stats_(stats), track_driver_state_(track_driver_state) {}
    ~WebRtcOut() { close(); }

    void set_input_cb(InputCb cb) {
        std::lock_guard<std::mutex> lk(mu_);
        input_cb_ = std::move(cb);
    }

    void set_mouse_cb(MouseCb cb) {
        std::lock_guard<std::mutex> lk(mu_);
        mouse_cb_ = std::move(cb);
    }

    void set_keyboard_cb(KeyboardCb cb) {
        std::lock_guard<std::mutex> lk(mu_);
        keyboard_cb_ = std::move(cb);
    }

    void set_touchpad_cb(TouchpadCb cb) {
        std::lock_guard<std::mutex> lk(mu_);
        touchpad_cb_ = std::move(cb);
    }

    void set_motion_cb(MotionCb cb) {
        std::lock_guard<std::mutex> lk(mu_);
        motion_cb_ = std::move(cb);
    }

    void set_keyframe_cb(KeyframeCb cb) {
        std::lock_guard<std::mutex> lk(mu_);
        keyframe_cb_ = std::move(cb);
    }

    void send_data_json(const json &msg) {
#ifdef SOULSYNC_WITH_WEBRTC
        std::shared_ptr<rtc::DataChannel> dc;
        {
            std::lock_guard<std::mutex> lk(mu_);
            dc = input_dc_;
        }
        if (!dc || !dc->isOpen()) return;
        try {
            dc->send(msg.dump());
        } catch (...) {}
#else
        (void)msg;
#endif
    }

    bool negotiated_hevc() const { return negotiated_hevc_.load(); }

    json handle_offer(const std::string &sdp, const std::string &type,
                      const json &ice_servers, std::pair<uint16_t, uint16_t> port_range,
                      bool allow_input = true, bool stream_is_hevc = false) {
#ifndef SOULSYNC_WITH_WEBRTC
        (void)sdp; (void)type; (void)ice_servers; (void)port_range; (void)allow_input; (void)stream_is_hevc;
        return {{"ok", false}, {"error", "built without libdatachannel WebRTC support"}};
#else
        std::unique_lock<std::mutex> lk(mu_);
        close_locked();

        rtc::Configuration cfg;
        if (port_range.first >= 1024 && port_range.second >= port_range.first) {
            cfg.portRangeBegin = port_range.first;
            cfg.portRangeEnd = port_range.second;
        }
        bool has_turn = false;
        if (ice_servers.is_array()) {
            for (const auto &entry : ice_servers) {
                if (!entry.is_object() || !entry.contains("urls")) continue;
                std::vector<std::string> urls;
                if (entry["urls"].is_string()) urls.push_back(entry["urls"].get<std::string>());
                else if (entry["urls"].is_array()) {
                    for (const auto &u : entry["urls"]) if (u.is_string()) urls.push_back(u.get<std::string>());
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
                    } catch (...) {}
                }
            }
        }

        auto gathered = std::make_shared<std::atomic<bool>>(false);
        auto gmu = std::make_shared<std::mutex>();
        auto gcv = std::make_shared<std::condition_variable>();

        pc_ = std::make_shared<rtc::PeerConnection>(cfg);
        pc_->onGatheringStateChange([gathered, gmu, gcv](rtc::PeerConnection::GatheringState st) {
            if (st == rtc::PeerConnection::GatheringState::Complete) {
                std::lock_guard<std::mutex> glk(*gmu);
                gathered->store(true);
                gcv->notify_all();
            }
        });
        pc_->onStateChange([this](rtc::PeerConnection::State st) {
            if (track_driver_state_) {
                stats_.webrtc_connected.store(st == rtc::PeerConnection::State::Connected);
            }
        });
        if (allow_input) pc_->onDataChannel([this](std::shared_ptr<rtc::DataChannel> dc) {
            {
                std::lock_guard<std::mutex> dlk(mu_);
                input_dc_ = dc;
            }
            auto order = std::make_shared<InputOrder>();
            dc->onMessage([this, order](auto data) {
                uint32_t buttons = 0;
                std::array<int16_t, 4> axes{0, 0, 0, 0};
                uint8_t l2 = 0;
                uint8_t r2 = 0;
                if (std::holds_alternative<rtc::binary>(data)) {
                    const auto &bin = std::get<rtc::binary>(data);
                    if (!parse_binary_input(reinterpret_cast<const uint8_t *>(bin.data()), bin.size(), buttons, axes,
                                            l2, r2)) {
                        return;
                    }
                    if (!order->fresh(binary_input_seq(reinterpret_cast<const uint8_t *>(bin.data()), bin.size()))) {
                        stats_.stale_inputs++;
                        return;
                    }
                } else if (std::holds_alternative<std::string>(data)) {
                    try {
                        json msg = json::parse(std::get<std::string>(data));
                        const std::string mtype = msg.value("type", "");
                        if (mtype == "net") return;
                        if (mtype == "mouse_move" || mtype == "mouse_pos" || mtype == "mouse_btn" ||
                            mtype == "mouse_wheel") {
                            MouseCb mcb;
                            {
                                std::lock_guard<std::mutex> clk(mu_);
                                mcb = mouse_cb_;
                            }
                            if (mcb) {
                                stats_.mouse_events++;
                                if (mtype == "mouse_move") {
                                    mcb(mtype, msg.value("dx", 0), msg.value("dy", 0), 0, 0, false);
                                } else if (mtype == "mouse_pos") {
                                    mcb(mtype, msg.value("x", 0), msg.value("y", 0),
                                        msg.value("ref_w", 1920), msg.value("ref_h", 1080), false);
                                } else if (mtype == "mouse_btn") {
                                    mcb(mtype, msg.value("button", 1), 0, 0, 0, msg.value("down", false));
                                } else {
                                    mcb(mtype, msg.value("dx", 0), msg.value("dy", 0), 0, 0, false);
                                }
                            }
                            return;
                        }
                        if (mtype == "key") {
                            const int vk = msg.value("vk", 0);
                            const bool down = msg.value("down", false);
                            const int mods = msg.value("mods", 0);
                            KeyboardCb kcb;
                            {
                                std::lock_guard<std::mutex> clk(mu_);
                                kcb = keyboard_cb_;
                            }
                            if (kcb && vk > 0 && vk <= 0xFF) {
                                stats_.keyboard_events++;
                                kcb(static_cast<uint16_t>(vk), down, static_cast<uint8_t>(mods & 0x1F));
                            }
                            return;
                        }
                        if (mtype == "touchpad") {
                            const std::string action = msg.value("action", "");
                            const int ptr_id = msg.value("pointer_id", 0);
                            const uint16_t tx = static_cast<uint16_t>(std::clamp<int>(msg.value("x", 0), 0, 1920));
                            const uint16_t ty = static_cast<uint16_t>(std::clamp<int>(msg.value("y", 0), 0, 942));
                            const bool pressed = msg.value("pressed", false);
                            TouchpadCb tcb;
                            {
                                std::lock_guard<std::mutex> clk(mu_);
                                tcb = touchpad_cb_;
                            }
                            if (tcb) {
                                stats_.touchpad_events++;
                                tcb(action, ptr_id, tx, ty, pressed);
                            }
                            return;
                        }
                        if (mtype == "motion") {
                            std::array<float, 3> gyro{0.0f, 0.0f, 0.0f};
                            std::array<float, 3> accel{0.0f, 1.0f, 0.0f};
                            std::array<float, 4> orient{0.0f, 0.0f, 0.0f, 1.0f};
                            if (msg.contains("gyro") && msg["gyro"].is_array()) {
                                for (size_t i = 0; i < 3 && i < msg["gyro"].size(); ++i)
                                    gyro[i] = msg["gyro"][i].get<float>();
                            }
                            if (msg.contains("accel") && msg["accel"].is_array()) {
                                for (size_t i = 0; i < 3 && i < msg["accel"].size(); ++i)
                                    accel[i] = msg["accel"][i].get<float>();
                            }
                            if (msg.contains("orient") && msg["orient"].is_array()) {
                                for (size_t i = 0; i < 4 && i < msg["orient"].size(); ++i)
                                    orient[i] = msg["orient"][i].get<float>();
                            }
                            MotionCb mcb;
                            {
                                std::lock_guard<std::mutex> clk(mu_);
                                mcb = motion_cb_;
                            }
                            if (mcb) {
                                stats_.motion_events++;
                                mcb(gyro, accel, orient);
                            }
                            return;
                        }
                        if (!order->fresh(static_cast<uint32_t>(msg.value("seq", uint64_t{0})))) {
                            stats_.stale_inputs++;
                            return;
                        }
                        buttons = msg.value("buttons_mask", 0u);
                        if (msg.contains("axes") && msg["axes"].is_array()) {
                            for (size_t i = 0; i < 4 && i < msg["axes"].size(); ++i)
                                axes[i] = static_cast<int16_t>(std::clamp<int>(msg["axes"][i].get<int>(), -32767, 32767));
                        }
                        if (msg.contains("l2") && msg["l2"].is_number()) {
                            l2 = static_cast<uint8_t>(std::clamp<int>(msg["l2"].get<int>(), 0, 255));
                        } else {
                            l2 = (buttons & BIT_L2) ? 255u : 0u;
                        }
                        if (msg.contains("r2") && msg["r2"].is_number()) {
                            r2 = static_cast<uint8_t>(std::clamp<int>(msg["r2"].get<int>(), 0, 255));
                        } else {
                            r2 = (buttons & BIT_R2) ? 255u : 0u;
                        }
                    } catch (...) {
                        return;
                    }
                } else {
                    return;
                }
                InputCb cb;
                {
                    std::lock_guard<std::mutex> clk(mu_);
                    cb = input_cb_;
                }
                if (cb) {
                    stats_.input_events++;
                    cb(buttons, axes, l2, r2);
                }
            });
        });

        // Answerer flow (matching emu_host): attach packetizers + RTCP SR +
        // NACK + PLI directly onto the browser's offered recvonly transceivers
        // so payload types, playout-delay, A/V lip-sync, and IDR recovery work.
        pc_->onTrack([this, stream_is_hevc](std::shared_ptr<rtc::Track> track) {
            auto desc = track->description();
            if (desc.type() == "video") {
                int h264_pt = -1;
                int h265_pt = -1;
                for (int payload_type : desc.payloadTypes()) {
                    const auto *rm = desc.rtpMap(payload_type);
                    if (!rm) continue;
                    if (h265_pt < 0 && (rm->format == "H265" || rm->format == "h265" ||
                                        rm->format == "HEVC" || rm->format == "hevc")) {
                        h265_pt = payload_type;
                    } else if (h264_pt < 0 && (rm->format == "H264" || rm->format == "h264")) {
                        h264_pt = payload_type;
                    }
                }
                if (h264_pt < 0) h264_pt = 96;
                const bool use_hevc = stream_is_hevc && h265_pt >= 0;
                negotiated_hevc_.store(use_hevc);
                const int pt = use_hevc ? h265_pt : h264_pt;

                desc.addSSRC(kVideoSsrc, std::string(kStreamCname), std::string(kStreamId), "video");
                track->setDescription(desc);
                auto vcfg = std::make_shared<rtc::RtpPacketizationConfig>(
                    kVideoSsrc, kStreamCname, static_cast<uint8_t>(pt), 90000);
                for (int id : desc.extIds()) {
                    const auto *ext = desc.extMap(id);
                    if (ext && ext->uri == kPlayoutDelayUri && id > 0 && id < 15) {
                        vcfg->playoutDelayId = static_cast<uint8_t>(id);
                        vcfg->playoutDelayMin = 0;
                        vcfg->playoutDelayMax = 0;
                    }
                }
                std::shared_ptr<rtc::MediaHandler> vpkt;
                if (use_hevc) {
                    vpkt = std::make_shared<rtc::H265RtpPacketizer>(
                        rtc::NalUnit::Separator::StartSequence, vcfg);
                } else {
                    vpkt = std::make_shared<rtc::H264RtpPacketizer>(
                        rtc::NalUnit::Separator::StartSequence, vcfg);
                }
                auto sr = std::make_shared<rtc::RtcpSrReporter>(vcfg);
                vpkt->addToChain(sr);
                vpkt->addToChain(std::make_shared<rtc::RtcpNackResponder>());
                auto pli = std::make_shared<rtc::PliHandler>([this]() {
                    KeyframeCb kf;
                    {
                        std::lock_guard<std::mutex> hlk(mu_);
                        kf = keyframe_cb_;
                    }
                    if (kf) kf();
                });
                vpkt->addToChain(pli);
                track->setMediaHandler(vpkt);

                // Request an immediate IDR whenever the driver or a new spectator joins.
                track->onOpen([this]() {
                    KeyframeCb kf;
                    {
                        std::lock_guard<std::mutex> olk(mu_);
                        opened_at_ = std::chrono::steady_clock::now();
                        last_video_sr_ = {};
                        last_audio_sr_ = {};
                        kf = keyframe_cb_;
                    }
                    if (kf) kf();
                });

                std::lock_guard<std::mutex> tlk(mu_);
                video_track_ = track;
                video_cfg_ = vcfg;
                video_sr_ = sr;
            } else if (desc.type() == "audio") {
                int pt = 111;
                for (int payload_type : desc.payloadTypes()) {
                    const auto *rm = desc.rtpMap(payload_type);
                    if (rm && (rm->format == "opus" || rm->format == "OPUS")) {
                        pt = payload_type;
                        break;
                    }
                }
                desc.addSSRC(kAudioSsrc, std::string(kStreamCname), std::string(kStreamId), "audio");
                track->setDescription(desc);
                auto acfg = std::make_shared<rtc::RtpPacketizationConfig>(
                    kAudioSsrc, kStreamCname, static_cast<uint8_t>(pt), 48000);
                auto apkt = std::make_shared<rtc::OpusRtpPacketizer>(acfg);
                auto sr = std::make_shared<rtc::RtcpSrReporter>(acfg);
                apkt->addToChain(sr);
                track->setMediaHandler(apkt);

                std::lock_guard<std::mutex> tlk(mu_);
                audio_track_ = track;
                audio_cfg_ = acfg;
                audio_sr_ = sr;
            }
        });

        auto pc_local = pc_;
        lk.unlock();
        try {
            pc_local->setRemoteDescription(rtc::Description(sdp, type));
        } catch (const std::exception &ex) {
            lk.lock();
            close_locked();
            return {{"ok", false}, {"error", std::string("invalid SDP offer: ") + ex.what()}};
        }
        {
            std::unique_lock<std::mutex> glk(*gmu);
            const auto wait_ms = has_turn ? std::chrono::milliseconds(3500) : std::chrono::milliseconds(1500);
            gcv->wait_for(glk, wait_ms, [&]() { return gathered->load(); });
        }
        lk.lock();
        if (!pc_ || !pc_->localDescription().has_value()) {
            return {{"ok", false}, {"error", "failed to generate SDP answer"}};
        }
        auto local = pc_->localDescription().value();
        return {
            {"ok", true},
            {"sdp", local.generateSdp()},
            {"type", local.typeString()},
            {"video_codec", negotiated_hevc_.load() ? "hevc" : "h264"},
        };
#endif
    }

    json add_ice(const std::string &candidate, const std::string &mid) {
#ifndef SOULSYNC_WITH_WEBRTC
        (void)candidate; (void)mid;
        return {{"ok", false}, {"error", "built without WebRTC support"}};
#else
        std::lock_guard<std::mutex> lk(mu_);
        if (!pc_) return {{"ok", false}, {"error", "no active peer connection"}};
        try {
            if (!candidate.empty()) pc_->addRemoteCandidate(rtc::Candidate(candidate, mid));
            return {{"ok", true}};
        } catch (const std::exception &ex) {
            return {{"ok", false}, {"error", ex.what()}};
        }
#endif
    }

    void send_video(const uint8_t *data, size_t size, uint32_t pts_90k, bool is_hevc) {
#ifdef SOULSYNC_WITH_WEBRTC
        if (negotiated_hevc_.load() != is_hevc) return;
        std::lock_guard<std::mutex> lk(mu_);
        if (!video_track_ || !video_track_->isOpen() || !video_cfg_) return;
        video_cfg_->timestamp = pts_90k;
        maybe_report_locked(video_sr_, last_video_sr_);
        try {
            video_track_->send(reinterpret_cast<const std::byte *>(data), size);
            if (track_driver_state_) stats_.video_frames++;
        } catch (...) {}
#else
        (void)data; (void)size; (void)pts_90k; (void)is_hevc;
#endif
    }

    void send_opus(const uint8_t *data, size_t size, uint32_t pts_48k) {
#ifdef SOULSYNC_WITH_WEBRTC
        std::lock_guard<std::mutex> lk(mu_);
        if (!audio_track_ || !audio_track_->isOpen() || !audio_cfg_) return;
        audio_cfg_->timestamp = pts_48k;
        maybe_report_locked(audio_sr_, last_audio_sr_);
        try {
            audio_track_->send(reinterpret_cast<const std::byte *>(data), size);
            if (track_driver_state_) stats_.audio_packets++;
        } catch (...) {}
#else
        (void)data; (void)size; (void)pts_48k;
#endif
    }

    void close() {
        std::lock_guard<std::mutex> lk(mu_);
        close_locked();
    }

private:
#ifdef SOULSYNC_WITH_WEBRTC
    void maybe_report_locked(const std::shared_ptr<rtc::RtcpSrReporter> &sr,
                             std::chrono::steady_clock::time_point &last) {
        if (!sr) return;
        const auto now = std::chrono::steady_clock::now();
        const auto every = (now - opened_at_ < std::chrono::seconds(3))
                               ? std::chrono::milliseconds(250)
                               : std::chrono::milliseconds(1000);
        if (last.time_since_epoch().count() != 0 && now - last < every) return;
        last = now;
        sr->setNeedsToReport();
    }
#endif

    void close_locked() {
#ifdef SOULSYNC_WITH_WEBRTC
        if (input_dc_) { input_dc_->close(); input_dc_.reset(); }
        if (video_track_) { video_track_->close(); video_track_.reset(); }
        if (audio_track_) { audio_track_->close(); audio_track_.reset(); }
        if (pc_) { pc_->close(); pc_.reset(); }
        video_cfg_.reset();
        audio_cfg_.reset();
        video_sr_.reset();
        audio_sr_.reset();
#endif
        negotiated_hevc_.store(false);
        if (track_driver_state_) stats_.webrtc_connected.store(false);
    }

    BridgeStats &stats_;
    bool track_driver_state_;
    std::mutex mu_;
    InputCb input_cb_;
    MouseCb mouse_cb_;
    KeyboardCb keyboard_cb_;
    TouchpadCb touchpad_cb_;
    MotionCb motion_cb_;
    KeyframeCb keyframe_cb_;
    std::atomic<bool> negotiated_hevc_{false};
#ifdef SOULSYNC_WITH_WEBRTC
    std::shared_ptr<rtc::PeerConnection> pc_;
    std::shared_ptr<rtc::Track> video_track_;
    std::shared_ptr<rtc::Track> audio_track_;
    std::shared_ptr<rtc::DataChannel> input_dc_;
    std::shared_ptr<rtc::RtpPacketizationConfig> video_cfg_;
    std::shared_ptr<rtc::RtpPacketizationConfig> audio_cfg_;
    std::shared_ptr<rtc::RtcpSrReporter> video_sr_;
    std::shared_ptr<rtc::RtcpSrReporter> audio_sr_;
    std::chrono::steady_clock::time_point opened_at_{};
    std::chrono::steady_clock::time_point last_video_sr_{};
    std::chrono::steady_clock::time_point last_audio_sr_{};
#endif
};

// Media-only spectator pool (no DataChannel, no co-op, no handoff) fanning out
// the same passthrough H.264/HEVC + Opus frames from UpstreamSession to viewers.
class BridgePeers {
    struct Viewer {
        std::unique_ptr<WebRtcOut> rtc;
        std::string id;
        std::atomic<int64_t> until{0};
    };
    static int64_t now_s() {
        return std::chrono::duration_cast<std::chrono::seconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
    }
public:
    explicit BridgePeers(BridgeStats &stats) : driver_(stats, true), stats_(stats) {
        for (auto &v : viewers_) v.rtc = std::make_unique<WebRtcOut>(stats_, false);
    }
    WebRtcOut &driver() { return driver_; }
    void set_input_cb(WebRtcOut::InputCb cb) { driver_.set_input_cb(std::move(cb)); }
    void set_mouse_cb(WebRtcOut::MouseCb cb) { driver_.set_mouse_cb(std::move(cb)); }
    void set_keyboard_cb(WebRtcOut::KeyboardCb cb) { driver_.set_keyboard_cb(std::move(cb)); }
    void set_touchpad_cb(WebRtcOut::TouchpadCb cb) { driver_.set_touchpad_cb(std::move(cb)); }
    void set_motion_cb(WebRtcOut::MotionCb cb) { driver_.set_motion_cb(std::move(cb)); }
    void send_driver_json(const json &msg) { driver_.send_data_json(msg); }
    void set_keyframe_cb(WebRtcOut::KeyframeCb cb) {
        driver_.set_keyframe_cb(cb);
        for (auto &v : viewers_) v.rtc->set_keyframe_cb(cb);
    }
    void set_stream_is_hevc(bool hevc) { stream_is_hevc_.store(hevc); }
    bool stream_is_hevc() const { return stream_is_hevc_.load(); }

    void send_video(const uint8_t *data, size_t size, uint32_t pts_90k, bool is_hevc) {
        driver_.send_video(data, size, pts_90k, is_hevc);
        const auto t = now_s();
        for (auto &v : viewers_) if (v.until.load() > t) v.rtc->send_video(data, size, pts_90k, is_hevc);
    }

    void send_opus(const uint8_t *data, size_t size, uint32_t pts_48k) {
        driver_.send_opus(data, size, pts_48k);
        const auto t = now_s();
        for (auto &v : viewers_) if (v.until.load() > t) v.rtc->send_opus(data, size, pts_48k);
    }

    json watch_rpc(const json &req) {
        const auto id = req.value("viewer", "");
        const auto action = req.value("action", "");
        if (id.empty()) return {{"ok", false}};
        Viewer *free_slot = nullptr;
        for (auto &v : viewers_) {
            if (v.until.load() <= now_s()) {
                if (!v.id.empty()) { v.rtc->close(); v.id.clear(); }
                if (!free_slot) free_slot = &v;
            } else if (v.id == id) {
                if (action == "renew") { v.until = now_s() + 30; return {{"ok", true}}; }
                if (action == "ice") {
                    v.until = now_s() + 30;
                    return v.rtc->add_ice(req.value("candidate", ""), req.value("mid", ""));
                }
                if (action != "close" && action != "offer") return {{"ok", false}};
                v.until = 0; v.rtc->close(); v.id.clear();
                if (action == "close") return {{"ok", true}};
                free_slot = &v;
            }
        }
        if (!free_slot || action != "offer") return {{"ok", false}};
        std::pair<uint16_t, uint16_t> pr{0, 0};
        if (req.contains("port_range") && req["port_range"].is_array() && req["port_range"].size() == 2) {
            pr = {static_cast<uint16_t>(req["port_range"][0].get<int>()),
                  static_cast<uint16_t>(req["port_range"][1].get<int>())};
        }
        auto res = free_slot->rtc->handle_offer(req.value("sdp", ""), "offer",
                                                req.value("ice_servers", json::array()), pr, false,
                                                stream_is_hevc_.load());
        if (res.value("ok", false)) { free_slot->id = id; free_slot->until = now_s() + 30; }
        else free_slot->rtc->close();
        return res;
    }

    void close() {
        for (auto &v : viewers_) { v.until = 0; v.rtc->close(); v.id.clear(); }
        driver_.close();
    }

private:
    WebRtcOut driver_;
    BridgeStats &stats_;
    std::atomic<bool> stream_is_hevc_{false};
    std::array<Viewer, 8> viewers_;
};

// ── Upstream bridge backend (Moonlight/Sunshine) ──────────────────────────

struct MoonlightOptions {
    std::string host;
    std::string rikey_hex;
    uint32_t rikeyid = 0;
    std::string app_version = "7.1.431.0";
    std::string gfe_version = "3.23.0.74";
    std::string rtsp_url;
    int server_codec_support = 0;
    int width = 1920;
    int height = 1080;
    int fps = 60;
    int bitrate_kbps = 15000;
    int packet_size = 1392;
    bool is_remote = false;
    bool prefer_hevc = false;
};

struct ChiakiOptions {
    std::string host;
    // the console user's sign-in passcode, when their PS5 profile has one:
    // the console asks for it after the control connection logs in
    std::string login_pin;
    std::string rp_key_hex;
    std::string regist_key;
    std::string psn_account_id_b64;
    bool is_ps5 = true;
    int width = 1920;
    int height = 1080;
    int fps = 60;
    int bitrate_kbps = 15000;
    bool prefer_hevc = false;
};

#ifdef SOULSYNC_WITH_CHIAKI
inline void chiaki_stderr_log_cb(ChiakiLogLevel level, const char *msg, void *) {
    if (!msg) return;
    std::cerr << "[chiaki][" << chiaki_log_level_char(level) << "] " << msg << "\n";
}

inline std::string chiaki_quit_code(ChiakiQuitReason reason) {
    switch (reason) {
        case CHIAKI_QUIT_REASON_SESSION_REQUEST_RP_IN_USE:
            return "0x80108b10";
        case CHIAKI_QUIT_REASON_SESSION_REQUEST_RP_CRASH:
            return "0x80108b15";
        case CHIAKI_QUIT_REASON_SESSION_REQUEST_RP_VERSION_MISMATCH:
            return "0x80108b11";
        case CHIAKI_QUIT_REASON_SESSION_REQUEST_CONNECTION_REFUSED:
            return "connection_refused";
        case CHIAKI_QUIT_REASON_CTRL_CONNECTION_REFUSED:
            return "ctrl_connection_refused";
        case CHIAKI_QUIT_REASON_CTRL_CONNECT_FAILED:
            return "ctrl_connect_failed";
        case CHIAKI_QUIT_REASON_STREAM_CONNECTION_REMOTE_DISCONNECTED:
            return "remote_disconnected";
        case CHIAKI_QUIT_REASON_STREAM_CONNECTION_REMOTE_SHUTDOWN:
            return "remote_shutdown";
        case CHIAKI_QUIT_REASON_PSN_REGIST_FAILED:
            return "psn_regist_failed";
        case CHIAKI_QUIT_REASON_STOPPED:
            return "stopped";
        default:
            return "unknown";
    }
}
#endif

class UpstreamSession {
public:
    UpstreamSession(BridgePeers &out, BridgeStats &stats) : out_(out), stats_(stats) {}
    ~UpstreamSession() { stop(); }

    void request_idr() {
        if (!stats_.upstream_connected.load()) return;
        const int64_t now_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
        int64_t prev = last_idr_ms_.load();
        if (now_ms - prev < 250) return;
        if (!last_idr_ms_.compare_exchange_strong(prev, now_ms)) return;
#ifdef SOULSYNC_WITH_MOONLIGHT
        if (kind_ == "moonlight") {
            stats_.idr_requests++;
            LiRequestIdrFrame();
            return;
        }
#endif
#ifdef SOULSYNC_WITH_CHIAKI
        if (kind_ == "chiaki") {
            std::lock_guard<std::mutex> clk(chiaki_ctrl_mu_);
            if (chiaki_active_.load()) {
                stats_.idr_requests++;
                chiaki_session_request_idr(&chiaki_session_);
            }
            return;
        }
#endif
    }

    bool start_moonlight(const MoonlightOptions &opt, std::string &err) {
#ifndef SOULSYNC_WITH_MOONLIGHT
        (void)opt;
        err = "This remote bridge build does not include moonlight-common-c.";
        return false;
#else
        s_active_ = this;
        host_buf_ = opt.host;
        app_ver_buf_ = opt.app_version.empty() ? "7.1.431.0" : opt.app_version;
        gfe_ver_buf_ = opt.gfe_version.empty() ? "3.23.0.74" : opt.gfe_version;
        rtsp_url_buf_ = opt.rtsp_url;
        audio_samples_per_frame_.store(240u);  // Moonlight default 5 ms at 48 kHz
        upstream_hevc_.store(false);
        out_.set_stream_is_hevc(false);
        {
            std::lock_guard<std::mutex> slk(chiaki_state_mu_);
            quit_reason_.clear();
            quit_reason_detail_.clear();
            quit_reason_code_.clear();
        }

        SERVER_INFORMATION sinfo{};
        LiInitializeServerInformation(&sinfo);
        sinfo.address = host_buf_.c_str();
        sinfo.serverInfoAppVersion = app_ver_buf_.c_str();
        sinfo.serverInfoGfeVersion = gfe_ver_buf_.c_str();
        if (!rtsp_url_buf_.empty()) sinfo.rtspSessionUrl = rtsp_url_buf_.c_str();
        if (opt.server_codec_support != 0) sinfo.serverCodecModeSupport = opt.server_codec_support;

        STREAM_CONFIGURATION scfg{};
        LiInitializeStreamConfiguration(&scfg);
        scfg.width = opt.width;
        scfg.height = opt.height;
        scfg.fps = opt.fps;
        scfg.bitrate = opt.bitrate_kbps;
        // LAN uses 1392-byte MTU-safe packets; remote/WAN caps at 1024 to avoid fragmentation.
        scfg.packetSize = (opt.packet_size > 0) ? opt.packet_size : (opt.is_remote ? 1024 : 1392);
        scfg.streamingRemotely = opt.is_remote ? STREAM_CFG_REMOTE : STREAM_CFG_LOCAL;
        scfg.audioConfiguration = AUDIO_CONFIGURATION_STEREO;
        scfg.colorSpace = COLORSPACE_REC_709;
        scfg.supportedVideoFormats = opt.prefer_hevc
                                         ? (VIDEO_FORMAT_H264 | VIDEO_FORMAT_H265)
                                         : VIDEO_FORMAT_H264;
        if (opt.rikey_hex.size() == 32) {
            try {
                for (size_t i = 0; i < 16; ++i) {
                    scfg.remoteInputAesKey[i] =
                        static_cast<char>(std::stoul(opt.rikey_hex.substr(i * 2, 2), nullptr, 16));
                }
            } catch (...) {
                err = "Invalid rikey hex value.";
                s_active_ = nullptr;
                return false;
            }
        }
        // Moonlight/Sunshine expects rikeyid in big-endian (network byte order)
        // in the first 4 bytes of the 16-byte AES IV, zero-padded to 16 bytes.
        std::memset(scfg.remoteInputAesIv, 0, sizeof(scfg.remoteInputAesIv));
        scfg.remoteInputAesIv[0] = static_cast<char>((opt.rikeyid >> 24) & 0xFFu);
        scfg.remoteInputAesIv[1] = static_cast<char>((opt.rikeyid >> 16) & 0xFFu);
        scfg.remoteInputAesIv[2] = static_cast<char>((opt.rikeyid >> 8) & 0xFFu);
        scfg.remoteInputAesIv[3] = static_cast<char>(opt.rikeyid & 0xFFu);

        DECODER_RENDERER_CALLBACKS vcb{};
        LiInitializeVideoCallbacks(&vcb);
        vcb.capabilities = CAPABILITY_DIRECT_SUBMIT;
        vcb.setup = [](int videoFormat, int, int, int, void *, int) -> int {
            if (s_active_) {
                const bool is_hevc = (videoFormat & VIDEO_FORMAT_MASK_H265) != 0;
                s_active_->upstream_hevc_.store(is_hevc);
                s_active_->out_.set_stream_is_hevc(is_hevc);
            }
            return 0;
        };
        vcb.submitDecodeUnit = [](PDECODE_UNIT du) -> int {
            if (!s_active_ || !du) return DR_OK;
            std::vector<uint8_t> buf;
            buf.reserve(du->fullLength);
            for (PLENTRY e = du->bufferList; e != nullptr; e = e->next) {
                const auto *p = reinterpret_cast<const uint8_t *>(e->data);
                buf.insert(buf.end(), p, p + e->length);
            }
            const uint32_t rtp_ts = du->rtpTimestamp != 0u
                                        ? du->rtpTimestamp
                                        : static_cast<uint32_t>(du->presentationTimeUs * 90 / 1000);
            s_active_->out_.send_video(buf.data(), buf.size(), rtp_ts, s_active_->upstream_hevc_.load());
            return DR_OK;
        };

        AUDIO_RENDERER_CALLBACKS acb{};
        LiInitializeAudioCallbacks(&acb);
        acb.capabilities = CAPABILITY_DIRECT_SUBMIT | CAPABILITY_SUPPORTS_ARBITRARY_AUDIO_DURATION;
        acb.init = [](int, const POPUS_MULTISTREAM_CONFIGURATION opusConfig, void *, int) -> int {
            if (s_active_ && opusConfig && opusConfig->samplesPerFrame > 0) {
                s_active_->audio_samples_per_frame_.store(static_cast<uint32_t>(opusConfig->samplesPerFrame));
            }
            return 0;
        };
        acb.decodeAndPlaySample = [](char *data, int len) {
            if (!s_active_ || !data || len <= 0) return;
            const auto *bytes = reinterpret_cast<const uint8_t *>(data);
            const uint32_t spf = opus_packet_samples_48k(
                bytes, static_cast<size_t>(len), s_active_->audio_samples_per_frame_.load());
            const uint32_t pts = s_active_->audio_pts_.fetch_add(spf);
            s_active_->out_.send_opus(bytes, static_cast<size_t>(len), pts);
        };

        CONNECTION_LISTENER_CALLBACKS cl{};
        LiInitializeConnectionCallbacks(&cl);
        cl.stageFailed = [](int stage, int errorCode) {
            if (!s_active_) return;
            const char *sname = LiGetStageName(stage);
            std::lock_guard<std::mutex> slk(s_active_->chiaki_state_mu_);
            s_active_->quit_reason_ = std::string("PC stream failed during ") +
                                      (sname ? sname : "connect");
            s_active_->quit_reason_detail_ = "error " + std::to_string(errorCode);
            s_active_->quit_reason_code_ = "moonlight_stage_failed_" + std::to_string(errorCode);
        };
        cl.connectionStarted = []() {
            if (s_active_) {
                s_active_->stats_.upstream_connected.store(true);
                // Announce controller slot 0 with analog triggers + rumble so Sunshine/Apollo
                // binds the virtual gamepad and forwards controller vibration events.
                LiSendControllerArrivalEvent(0, 1, LI_CTYPE_XBOX, 0xFFFF,
                                             LI_CCAP_ANALOG_TRIGGERS | LI_CCAP_RUMBLE);
            }
        };
        cl.connectionTerminated = [](int errorCode) {
            if (!s_active_) return;
            s_active_->stats_.upstream_connected.store(false);
            std::lock_guard<std::mutex> slk(s_active_->chiaki_state_mu_);
            if (s_active_->quit_reason_.empty()) {
                if (errorCode == 0 || errorCode == ML_ERROR_GRACEFUL_TERMINATION) {
                    s_active_->quit_reason_ = "PC stream ended by host.";
                    s_active_->quit_reason_code_ = "moonlight_ended";
                } else if (errorCode == ML_ERROR_NO_VIDEO_TRAFFIC || errorCode == ML_ERROR_NO_VIDEO_FRAME) {
                    s_active_->quit_reason_ =
                        "No video received from PC (check Sunshine/Apollo UDP ports 47998-48000).";
                    s_active_->quit_reason_detail_ = "error " + std::to_string(errorCode);
                    s_active_->quit_reason_code_ = "moonlight_no_video";
                } else if (errorCode == ML_ERROR_PROTECTED_CONTENT) {
                    s_active_->quit_reason_ = "PC stream blocked by DRM / protected content.";
                    s_active_->quit_reason_code_ = "moonlight_protected_content";
                } else {
                    s_active_->quit_reason_ = "PC stream disconnected unexpectedly.";
                    s_active_->quit_reason_detail_ = "error " + std::to_string(errorCode);
                    s_active_->quit_reason_code_ = "moonlight_terminated_" + std::to_string(errorCode);
                }
            }
        };
        cl.rumble = [](unsigned short controllerNumber, unsigned short lowFreqMotor,
                       unsigned short highFreqMotor) {
            if (!s_active_ || controllerNumber != 0) return;
            s_active_->stats_.rumble_events++;
            s_active_->out_.send_driver_json({
                {"type", "rumble"},
                {"strong", static_cast<double>(lowFreqMotor) / 65535.0},
                {"weak", static_cast<double>(highFreqMotor) / 65535.0},
                {"left", static_cast<int>(lowFreqMotor >> 8)},
                {"right", static_cast<int>(highFreqMotor >> 8)},
                {"source", "moonlight"},
            });
        };

        out_.set_keyframe_cb([this]() { this->request_idr(); });

        if (LiStartConnection(&sinfo, &scfg, &cl, &vcb, &acb, nullptr, 0, nullptr, 0) != 0) {
            std::string q_reason, q_detail, q_code;
            get_quit_status(q_reason, q_detail, q_code);
            err = q_reason.empty() ? "Moonlight LiStartConnection failed." : q_reason;
            if (!q_detail.empty()) err += " (" + q_detail + ")";
            s_active_ = nullptr;
            return false;
        }
        kind_ = "moonlight";
        out_.set_input_cb([](uint32_t buttons, const std::array<int16_t, 4> &axes, uint8_t l2, uint8_t r2) {
            int btn = 0;
            if (buttons & BIT_A) btn |= B_FLAG;
            if (buttons & BIT_B) btn |= A_FLAG;
            if (buttons & BIT_X) btn |= Y_FLAG;
            if (buttons & BIT_Y) btn |= X_FLAG;
            if (buttons & BIT_UP) btn |= UP_FLAG;
            if (buttons & BIT_DOWN) btn |= DOWN_FLAG;
            if (buttons & BIT_LEFT) btn |= LEFT_FLAG;
            if (buttons & BIT_RIGHT) btn |= RIGHT_FLAG;
            if (buttons & BIT_START) btn |= PLAY_FLAG;
            if (buttons & BIT_SELECT) btn |= BACK_FLAG;
            if (buttons & BIT_L) btn |= LB_FLAG;
            if (buttons & BIT_R) btn |= RB_FLAG;
            if (buttons & BIT_L3) btn |= LS_CLK_FLAG;
            if (buttons & BIT_R3) btn |= RS_CLK_FLAG;
            if (buttons & BIT_PS) btn |= SPECIAL_FLAG;
            if (buttons & BIT_TOUCHPAD) btn |= MISC_FLAG;
            LiSendMultiControllerEvent(0, 1, btn, l2, r2, axes[0], static_cast<short>(-axes[1]),
                                       axes[2], static_cast<short>(-axes[3]));
        });
        out_.set_mouse_cb([](const std::string &kind, int a, int b, int c, int d, bool down) {
            if (kind == "mouse_move") {
                const short dx = static_cast<short>(std::clamp(a, -32767, 32767));
                const short dy = static_cast<short>(std::clamp(b, -32767, 32767));
                if (dx != 0 || dy != 0) LiSendMouseMoveEvent(dx, dy);
            } else if (kind == "mouse_pos") {
                const short rw = static_cast<short>(std::clamp(c, 1, 32767));
                const short rh = static_cast<short>(std::clamp(d, 1, 32767));
                const short x = static_cast<short>(std::clamp(a, 0, static_cast<int>(rw)));
                const short y = static_cast<short>(std::clamp(b, 0, static_cast<int>(rh)));
                LiSendMousePositionEvent(x, y, rw, rh);
            } else if (kind == "mouse_btn") {
                if (a >= BUTTON_LEFT && a <= BUTTON_X2) {
                    LiSendMouseButtonEvent(down ? BUTTON_ACTION_PRESS : BUTTON_ACTION_RELEASE, a);
                }
            } else if (kind == "mouse_wheel") {
                const short dx = static_cast<short>(std::clamp(a, -32767, 32767));
                const short dy = static_cast<short>(std::clamp(b, -32767, 32767));
                if (dy != 0) LiSendHighResScrollEvent(dy);
                if (dx != 0) LiSendHighResHScrollEvent(dx);
            }
        });
        out_.set_keyboard_cb([](uint16_t vk, bool down, uint8_t mods) {
            const short key_code = static_cast<short>(0x8000 | (vk & 0xFF));
            LiSendKeyboardEvent2(key_code, down ? KEY_ACTION_DOWN : KEY_ACTION_UP,
                                 static_cast<char>(mods & 0x1F), 0);
        });
        return true;
#endif
    }

    bool start_chiaki(const ChiakiOptions &opt, std::string &err) {
#ifndef SOULSYNC_WITH_CHIAKI
        (void)opt;
        err = "PlayStation Remote Play live streaming is not yet enabled in this bridge build "
              "(discovery, pairing, and standby wakeup are supported).";
        return false;
#else
        if (opt.host.empty()) {
            err = "Missing --host for PlayStation Remote Play.";
            return false;
        }
        uint8_t morning[16]{};
        if (!decode_hex_fixed(opt.rp_key_hex, morning, sizeof(morning))) {
            err = "Invalid --rp-key (expected 32 hex characters).";
            return false;
        }
        if (opt.regist_key.empty() || opt.regist_key.size() > CHIAKI_SESSION_AUTH_SIZE) {
            err = "Invalid --regist-key (expected 1-16 characters).";
            return false;
        }
        uint8_t psn_id[CHIAKI_PSN_ACCOUNT_ID_SIZE]{};
        if (!opt.psn_account_id_b64.empty()) {
            std::vector<uint8_t> decoded;
            if (!decode_base64(opt.psn_account_id_b64, decoded) || decoded.size() != CHIAKI_PSN_ACCOUNT_ID_SIZE) {
                err = "Invalid --psn-account-id (expected base64-encoded 8-byte PSN Account ID).";
                return false;
            }
            std::memcpy(psn_id, decoded.data(), CHIAKI_PSN_ACCOUNT_ID_SIZE);
        }

        static std::once_flag s_chiaki_init_once;
        static ChiakiErrorCode s_chiaki_init_err = CHIAKI_ERR_SUCCESS;
        std::call_once(s_chiaki_init_once, []() { s_chiaki_init_err = chiaki_lib_init(); });
        if (s_chiaki_init_err != CHIAKI_ERR_SUCCESS) {
            err = std::string("chiaki_lib_init failed: ") + chiaki_error_string(s_chiaki_init_err);
            return false;
        }

        host_buf_ = opt.host;
        audio_pts_.store(0u);
        audio_samples_per_frame_.store(480u);  // PlayStation Remote Play default 10 ms at 48 kHz
        last_video_pts_90k_.store(0u);
        video_clock_started_.store(false);
        {
            std::lock_guard<std::mutex> hlk(chiaki_header_mu_);
            chiaki_video_header_.clear();
        }
        {
            std::lock_guard<std::mutex> slk(chiaki_state_mu_);
            chiaki_connected_ = false;
            chiaki_quit_ = false;
            quit_reason_.clear();
            quit_reason_detail_.clear();
            quit_reason_code_.clear();
            pin_quit_reason_.clear();
            pin_quit_code_.clear();
        }
        login_pin_ = opt.login_pin;

        const bool use_hevc = opt.is_ps5 && opt.prefer_hevc;
        upstream_hevc_.store(use_hevc);
        out_.set_stream_is_hevc(use_hevc);

        chiaki_log_init(&chiaki_log_,
                        CHIAKI_LOG_ERROR | CHIAKI_LOG_WARNING | CHIAKI_LOG_INFO,
                        &chiaki_stderr_log_cb, nullptr);

        ChiakiConnectInfo ci{};
        ci.ps5 = opt.is_ps5;
        ci.host = host_buf_.c_str();
        std::memset(ci.regist_key, 0, sizeof(ci.regist_key));
        std::memcpy(ci.regist_key, opt.regist_key.data(), opt.regist_key.size());
        std::memcpy(ci.morning, morning, sizeof(ci.morning));
        std::memcpy(ci.psn_account_id, psn_id, sizeof(ci.psn_account_id));

        ChiakiVideoResolutionPreset res_preset = CHIAKI_VIDEO_RESOLUTION_PRESET_1080p;
        if (opt.height <= 360) res_preset = CHIAKI_VIDEO_RESOLUTION_PRESET_360p;
        else if (opt.height <= 540) res_preset = CHIAKI_VIDEO_RESOLUTION_PRESET_540p;
        else if (opt.height <= 720) res_preset = CHIAKI_VIDEO_RESOLUTION_PRESET_720p;
        const ChiakiVideoFPSPreset fps_preset =
            (opt.fps <= 45) ? CHIAKI_VIDEO_FPS_PRESET_30 : CHIAKI_VIDEO_FPS_PRESET_60;
        chiaki_connect_video_profile_preset(&ci.video_profile, res_preset, fps_preset);
        if (opt.bitrate_kbps > 0) {
            ci.video_profile.bitrate = static_cast<unsigned int>(opt.bitrate_kbps);
        }
        ci.video_profile.codec = use_hevc ? CHIAKI_CODEC_H265 : CHIAKI_CODEC_H264;
        ci.video_profile_auto_downgrade = true;
        ci.enable_keyboard = false;
        ci.enable_dualsense = opt.is_ps5;
        ci.audio_video_disabled = CHIAKI_NONE_DISABLED;
        ci.auto_regist = false;
        ci.holepunch_session = nullptr;
        ci.rudp_sock = nullptr;
        ci.packet_loss_max = 0.0;
        ci.enable_idr_on_fec_failure = true;

        ChiakiErrorCode rc = chiaki_session_init(&chiaki_session_, &ci, &chiaki_log_);
        if (rc != CHIAKI_ERR_SUCCESS) {
            err = std::string("chiaki_session_init failed: ") + chiaki_error_string(rc);
            return false;
        }

        chiaki_session_set_event_cb(&chiaki_session_, &UpstreamSession::chiaki_event_trampoline, this);
        chiaki_session_set_video_sample_cb(&chiaki_session_, &UpstreamSession::chiaki_video_trampoline, this);

        ChiakiAudioSink asink{};
        asink.user = this;
        asink.header_cb = &UpstreamSession::chiaki_audio_header_trampoline;
        asink.frame_cb = &UpstreamSession::chiaki_audio_frame_trampoline;
        chiaki_session_set_audio_sink(&chiaki_session_, &asink);

        if (ci.enable_dualsense) {
            // Native PS5 games send controller vibrations as 3 kHz stereo 16-bit PCM
            // haptic audio frames instead of CHIAKI_EVENT_RUMBLE. Smooth over 30 ms
            // (3 packets), split low/high frequency bands, and shape perceptually into
            // proportional dual-rumble events.
            haptics_rumble_active_.store(false);
            haptics_lp_l_ = 0.0f;
            haptics_lp_r_ = 0.0f;
            haptics_acc_lp_sq_ = 0.0;
            haptics_acc_hp_sq_ = 0.0;
            haptics_acc_samples_ = 0;
            haptics_acc_packets_ = 0;
            ChiakiAudioSink hsink{};
            hsink.user = this;
            hsink.header_cb = &UpstreamSession::chiaki_haptics_header_trampoline;
            hsink.frame_cb = &UpstreamSession::chiaki_haptics_frame_trampoline;
            chiaki_session_set_haptics_sink(&chiaki_session_, &hsink);
        }

        {
            std::lock_guard<std::mutex> clk(chiaki_ctrl_mu_);
            chiaki_controller_state_set_idle(&chiaki_ctrl_state_);
            chiaki_touches_.clear();
            chiaki_touchpad_click_ = false;
            chiaki_pad_buttons_ = 0u;
        }

        out_.set_keyframe_cb([this]() { this->request_idr(); });
        out_.set_input_cb([this](uint32_t buttons, const std::array<int16_t, 4> &axes, uint8_t l2, uint8_t r2) {
            std::lock_guard<std::mutex> clk(chiaki_ctrl_mu_);
            if (!chiaki_active_.load()) return;
            uint32_t mapped = 0u;
            if (buttons & BIT_B)        mapped |= CHIAKI_CONTROLLER_BUTTON_CROSS;
            if (buttons & BIT_A)        mapped |= CHIAKI_CONTROLLER_BUTTON_MOON;
            if (buttons & BIT_Y)        mapped |= CHIAKI_CONTROLLER_BUTTON_BOX;
            if (buttons & BIT_X)        mapped |= CHIAKI_CONTROLLER_BUTTON_PYRAMID;
            if (buttons & BIT_UP)       mapped |= CHIAKI_CONTROLLER_BUTTON_DPAD_UP;
            if (buttons & BIT_DOWN)     mapped |= CHIAKI_CONTROLLER_BUTTON_DPAD_DOWN;
            if (buttons & BIT_LEFT)     mapped |= CHIAKI_CONTROLLER_BUTTON_DPAD_LEFT;
            if (buttons & BIT_RIGHT)    mapped |= CHIAKI_CONTROLLER_BUTTON_DPAD_RIGHT;
            if (buttons & BIT_L)        mapped |= CHIAKI_CONTROLLER_BUTTON_L1;
            if (buttons & BIT_R)        mapped |= CHIAKI_CONTROLLER_BUTTON_R1;
            if (buttons & BIT_L3)       mapped |= CHIAKI_CONTROLLER_BUTTON_L3;
            if (buttons & BIT_R3)       mapped |= CHIAKI_CONTROLLER_BUTTON_R3;
            if (buttons & BIT_START)    mapped |= CHIAKI_CONTROLLER_BUTTON_OPTIONS;
            if (buttons & BIT_SELECT)   mapped |= CHIAKI_CONTROLLER_BUTTON_SHARE;
            if (buttons & BIT_PS)       mapped |= CHIAKI_CONTROLLER_BUTTON_PS;
            if (buttons & BIT_TOUCHPAD) mapped |= CHIAKI_CONTROLLER_BUTTON_TOUCHPAD;
            chiaki_pad_buttons_ = mapped;
            chiaki_ctrl_state_.buttons =
                mapped | (chiaki_touchpad_click_ ? CHIAKI_CONTROLLER_BUTTON_TOUCHPAD : 0u);
            chiaki_ctrl_state_.l2_state = l2;
            chiaki_ctrl_state_.r2_state = r2;
            // Chiaki uses SDL/W3C Gamepad Y-down convention (negative = up, positive = down),
            // matching use-games-webrtc.ts directly (unlike Moonlight which negates Y).
            chiaki_ctrl_state_.left_x = axes[0];
            chiaki_ctrl_state_.left_y = axes[1];
            chiaki_ctrl_state_.right_x = axes[2];
            chiaki_ctrl_state_.right_y = axes[3];
            chiaki_session_set_controller_state(&chiaki_session_, &chiaki_ctrl_state_);
        });
        out_.set_touchpad_cb([this](const std::string &action, int pointer_id, uint16_t x, uint16_t y, bool pressed) {
            std::lock_guard<std::mutex> clk(chiaki_ctrl_mu_);
            if (!chiaki_active_.load()) return;
            if (action == "down") {
                auto it = chiaki_touches_.find(pointer_id);
                if (it != chiaki_touches_.end()) {
                    chiaki_controller_state_set_touch_pos(&chiaki_ctrl_state_, it->second, x, y);
                } else {
                    int8_t tid = chiaki_controller_state_start_touch(&chiaki_ctrl_state_, x, y);
                    if (tid >= 0) chiaki_touches_[pointer_id] = static_cast<uint8_t>(tid);
                }
            } else if (action == "move") {
                auto it = chiaki_touches_.find(pointer_id);
                if (it != chiaki_touches_.end()) {
                    chiaki_controller_state_set_touch_pos(&chiaki_ctrl_state_, it->second, x, y);
                }
            } else if (action == "up" || action == "cancel") {
                auto it = chiaki_touches_.find(pointer_id);
                if (it != chiaki_touches_.end()) {
                    chiaki_controller_state_stop_touch(&chiaki_ctrl_state_, it->second);
                    chiaki_touches_.erase(it);
                }
            } else if (action == "click") {
                chiaki_touchpad_click_ = pressed;
                chiaki_ctrl_state_.buttons =
                    chiaki_pad_buttons_ | (chiaki_touchpad_click_ ? CHIAKI_CONTROLLER_BUTTON_TOUCHPAD : 0u);
            } else {
                return;
            }
            chiaki_session_set_controller_state(&chiaki_session_, &chiaki_ctrl_state_);
        });
        out_.set_motion_cb([this](const std::array<float, 3> &gyro, const std::array<float, 3> &accel,
                                  const std::array<float, 4> &orient) {
            std::lock_guard<std::mutex> clk(chiaki_ctrl_mu_);
            if (!chiaki_active_.load()) return;
            auto clampf = [](float v, float lo, float hi) -> float {
                if (!std::isfinite(v)) return 0.0f;
                return std::clamp(v, lo, hi);
            };
            chiaki_ctrl_state_.gyro_x = clampf(gyro[0], -30.0f, 30.0f);
            chiaki_ctrl_state_.gyro_y = clampf(gyro[1], -30.0f, 30.0f);
            chiaki_ctrl_state_.gyro_z = clampf(gyro[2], -30.0f, 30.0f);
            chiaki_ctrl_state_.accel_x = clampf(accel[0], -5.0f, 5.0f);
            chiaki_ctrl_state_.accel_y = clampf(accel[1], -5.0f, 5.0f);
            chiaki_ctrl_state_.accel_z = clampf(accel[2], -5.0f, 5.0f);
            float ox = std::isfinite(orient[0]) ? orient[0] : 0.0f;
            float oy = std::isfinite(orient[1]) ? orient[1] : 0.0f;
            float oz = std::isfinite(orient[2]) ? orient[2] : 0.0f;
            float ow = std::isfinite(orient[3]) ? orient[3] : 1.0f;
            const float norm = std::sqrt(ox * ox + oy * oy + oz * oz + ow * ow);
            if (norm > 1e-5f) {
                ox /= norm; oy /= norm; oz /= norm; ow /= norm;
            } else {
                ox = 0.0f; oy = 0.0f; oz = 0.0f; ow = 1.0f;
            }
            chiaki_ctrl_state_.orient_x = ox;
            chiaki_ctrl_state_.orient_y = oy;
            chiaki_ctrl_state_.orient_z = oz;
            chiaki_ctrl_state_.orient_w = ow;
            chiaki_session_set_controller_state(&chiaki_session_, &chiaki_ctrl_state_);
        });

        {
            std::lock_guard<std::mutex> clk(chiaki_ctrl_mu_);
            kind_ = "chiaki";
            chiaki_active_.store(true);
        }

        rc = chiaki_session_start(&chiaki_session_);
        if (rc != CHIAKI_ERR_SUCCESS) {
            out_.set_input_cb(nullptr);
            out_.set_touchpad_cb(nullptr);
            out_.set_motion_cb(nullptr);
            out_.set_keyframe_cb(nullptr);
            {
                std::lock_guard<std::mutex> clk(chiaki_ctrl_mu_);
                chiaki_active_.store(false);
                kind_.clear();
            }
            chiaki_session_fini(&chiaki_session_);
            err = std::string("chiaki_session_start failed: ") + chiaki_error_string(rc);
            return false;
        }

        // Wait briefly for initial connect or an immediate console rejection
        // (e.g. 0x80108b10 "Remote Play on Console is already in use" or connection refused).
        bool early_quit = false;
        std::string q_reason;
        std::string q_detail;
        std::string q_code;
        {
            std::unique_lock<std::mutex> slk(chiaki_state_mu_);
            chiaki_state_cv_.wait_for(slk, std::chrono::milliseconds(3500), [&]() {
                return chiaki_connected_ || chiaki_quit_;
            });
            early_quit = chiaki_quit_ && !chiaki_connected_;
            q_reason = quit_reason_;
            q_detail = quit_reason_detail_;
            q_code = quit_reason_code_;
        }
        if (early_quit) {
            stop();
            err = q_reason.empty() ? "PlayStation Remote Play session rejected." : q_reason;
            if (!q_detail.empty() && err.find(q_detail) == std::string::npos) {
                err += " (" + q_detail + ")";
            }
            if (!q_code.empty() && q_code.rfind("0x", 0) == 0 && err.find(q_code) == std::string::npos) {
                err += " [" + q_code + "]";
            }
            return false;
        }
        return true;
#endif
    }

    bool upstream_is_hevc() const { return upstream_hevc_.load(); }
    uint32_t audio_samples_per_frame() const { return audio_samples_per_frame_.load(); }

    void get_quit_status(std::string &reason, std::string &detail, std::string &code) const {
        std::lock_guard<std::mutex> slk(chiaki_state_mu_);
        reason = quit_reason_;
        detail = quit_reason_detail_;
        code = quit_reason_code_;
    }

    void stop() {
        out_.set_input_cb(nullptr);
        out_.set_mouse_cb(nullptr);
        out_.set_keyboard_cb(nullptr);
        out_.set_touchpad_cb(nullptr);
        out_.set_motion_cb(nullptr);
        out_.set_keyframe_cb(nullptr);
#ifdef SOULSYNC_WITH_MOONLIGHT
        if (kind_ == "moonlight") {
            LiStopConnection();
            s_active_ = nullptr;
        }
#endif
#ifdef SOULSYNC_WITH_CHIAKI
        if (kind_ == "chiaki") {
            bool was_active = false;
            {
                std::lock_guard<std::mutex> clk(chiaki_ctrl_mu_);
                was_active = chiaki_active_.exchange(false);
                chiaki_touches_.clear();
                chiaki_touchpad_click_ = false;
                chiaki_pad_buttons_ = 0u;
            }
            if (was_active) {
                if (pin_thread_.joinable()) pin_thread_.join();
                chiaki_session_stop(&chiaki_session_);
                chiaki_session_join(&chiaki_session_);
                chiaki_session_fini(&chiaki_session_);
            }
        }
        if (pin_thread_.joinable()) pin_thread_.join();
#endif
        kind_.clear();
        stats_.upstream_connected.store(false);
    }

private:
#ifdef SOULSYNC_WITH_CHIAKI
    static void chiaki_event_trampoline(ChiakiEvent *event, void *user) {
        if (!event || !user) return;
        static_cast<UpstreamSession *>(user)->on_chiaki_event(event);
    }

    static bool chiaki_video_trampoline(uint8_t *buf, size_t buf_size, int32_t frames_lost,
                                        bool frame_recovered, void *user) {
        (void)frames_lost;
        (void)frame_recovered;
        if (!buf || buf_size == 0 || !user) return true;
        return static_cast<UpstreamSession *>(user)->on_chiaki_video(buf, buf_size);
    }

    static void chiaki_audio_header_trampoline(ChiakiAudioHeader *header, void *user) {
        if (!header || !user) return;
        auto *self = static_cast<UpstreamSession *>(user);
        if (header->frame_size > 0) {
            self->audio_samples_per_frame_.store(header->frame_size);
        }
    }

    static void chiaki_audio_frame_trampoline(uint8_t *buf, size_t buf_size, void *user) {
        if (!buf || buf_size == 0 || !user) return;
        auto *self = static_cast<UpstreamSession *>(user);
        const uint32_t spf = opus_packet_samples_48k(buf, buf_size, self->audio_samples_per_frame_.load());
        const uint32_t pts = self->audio_pts_.fetch_add(spf);
        self->out_.send_opus(buf, buf_size, pts);
    }

    static void chiaki_haptics_header_trampoline(ChiakiAudioHeader *, void *) {}

    static void chiaki_haptics_frame_trampoline(uint8_t *buf, size_t buf_size, void *user) {
        if (!buf || buf_size < 4 || (buf_size % 4) != 0 || !user) return;
        static_cast<UpstreamSession *>(user)->on_chiaki_haptics_frame(buf, buf_size);
    }

    // Convert PS5 DualSense 3 kHz 16-bit stereo PCM haptic frames into proportional,
    // frequency-split dual-rumble events over the WebRTC DataChannel:
    //  - 1st-order ~90 Hz LPF separates heavy low-frequency thumps (left/strong motor)
    //    from subtle high-frequency road/click texture (right/weak motor).
    //  - Averages over 3 packets (~30 ms, matching chiaki-ng's RUMBLE_HAPTICS_PACKETS_PER_RUMBLE)
    //    using true RMS + a perceptual gamma curve (no 3x over-boost, no hard floor, no
    //    50 ms tail hold) so delicate haptics stay subtle and only big impacts hit hard.
    void on_chiaki_haptics_frame(const uint8_t *buf, size_t buf_size) {
        const size_t frames = buf_size / 4;
        if (frames == 0) return;

        // 1st-order IIR low-pass at ~90 Hz for fs = 3000 Hz: alpha = w / (1 + w) ~= 0.16.
        static constexpr float kLpAlpha = 0.16f;
        static constexpr float kInvScale = 1.0f / 32768.0f;
        for (size_t i = 0; i < frames; ++i) {
            int16_t sl = 0, sr = 0;
            std::memcpy(&sl, buf + i * 4, sizeof(int16_t));
            std::memcpy(&sr, buf + i * 4 + 2, sizeof(int16_t));
            const float fl = static_cast<float>(sl) * kInvScale;
            const float fr = static_cast<float>(sr) * kInvScale;
            haptics_lp_l_ += kLpAlpha * (fl - haptics_lp_l_);
            haptics_lp_r_ += kLpAlpha * (fr - haptics_lp_r_);
            const float hp_l = fl - haptics_lp_l_;
            const float hp_r = fr - haptics_lp_r_;
            haptics_acc_lp_sq_ += 0.5 * (static_cast<double>(haptics_lp_l_) * haptics_lp_l_ +
                                         static_cast<double>(haptics_lp_r_) * haptics_lp_r_);
            haptics_acc_hp_sq_ += 0.5 * (static_cast<double>(hp_l) * hp_l +
                                         static_cast<double>(hp_r) * hp_r);
        }
        haptics_acc_samples_ += frames;
        haptics_acc_packets_ += 1;

        // Flush every 3 packets (~30 ms at 3 kHz) or >= 90 stereo frames.
        if (haptics_acc_packets_ < 3 && haptics_acc_samples_ < 90) return;

        const double denom = static_cast<double>(haptics_acc_samples_);
        const double rms_lp = std::sqrt(haptics_acc_lp_sq_ / denom);
        const double rms_hp = std::sqrt(haptics_acc_hp_sq_ / denom);
        haptics_acc_lp_sq_ = 0.0;
        haptics_acc_hp_sq_ = 0.0;
        haptics_acc_samples_ = 0;
        haptics_acc_packets_ = 0;

        // Noise floor ~0.8% (~260/32768), perceptual gamma 1.45, ceiling 0.85 so DualSense
        // voice-coil v2 rumble preserves subtle dynamic range without saturating at max.
        auto shape_motor = [](double rms, double gain) -> uint8_t {
            if (rms < 0.008) return 0u;
            const double norm = std::clamp(rms * 1.15, 0.0, 1.0);
            const double shaped = std::pow(norm, 1.45) * gain;
            const int v = static_cast<int>(std::lround(shaped * 255.0));
            return static_cast<uint8_t>(std::clamp(v, 0, 255));
        };
        const uint8_t left = shape_motor(rms_lp, 0.80);   // low-freq heavy thump
        const uint8_t right = shape_motor(rms_hp, 0.85);  // high-freq crisp texture

        if (left > 0 || right > 0) {
            haptics_rumble_active_.store(true);
            stats_.rumble_events++;
            out_.send_driver_json({
                {"type", "rumble"},
                {"strong", static_cast<double>(left) / 255.0},
                {"weak", static_cast<double>(right) / 255.0},
                {"left", left},
                {"right", right},
                {"source", "haptics"},
            });
        } else if (haptics_rumble_active_.exchange(false)) {
            out_.send_driver_json({
                {"type", "rumble"},
                {"strong", 0.0},
                {"weak", 0.0},
                {"left", 0},
                {"right", 0},
                {"source", "haptics"},
            });
        }
    }

    void on_chiaki_event(ChiakiEvent *event) {
        if (event->type == CHIAKI_EVENT_CONNECTED) {
            stats_.upstream_connected.store(true);
            {
                std::lock_guard<std::mutex> slk(chiaki_state_mu_);
                chiaki_connected_ = true;
                quit_reason_.clear();
                quit_reason_detail_.clear();
                quit_reason_code_.clear();
            }
            chiaki_state_cv_.notify_all();
        } else if (event->type == CHIAKI_EVENT_LOGIN_PIN_REQUEST) {
            // the console user has a sign-in passcode. chiaki raises this with
            // its session lock held and set_login_pin / stop take that lock, so
            // the answer goes from a helper thread (joined in stop())
            const bool wrong = event->login_pin_request.pin_incorrect;
            if (!wrong && !login_pin_.empty()) {
                std::cerr << "[bridge] the console asked for its sign-in passcode: sending the saved one\n";
                run_pin_helper([this]() {
                    chiaki_session_set_login_pin(&chiaki_session_,
                                                 reinterpret_cast<const uint8_t *>(login_pin_.data()),
                                                 login_pin_.size());
                });
            } else {
                {
                    std::lock_guard<std::mutex> slk(chiaki_state_mu_);
                    pin_quit_reason_ = wrong ? "The PlayStation passcode was wrong."
                                             : "The PlayStation asks for its sign-in passcode.";
                    pin_quit_code_ = wrong ? "login_pin_incorrect" : "login_pin_required";
                }
                std::cerr << "[bridge] the console asked for its sign-in passcode ("
                          << (wrong ? "the saved one was wrong" : "none saved") << "): ending\n";
                run_pin_helper([this]() { chiaki_session_stop(&chiaki_session_); });
            }
        } else if (event->type == CHIAKI_EVENT_RUMBLE) {
            // Safe inside on_chiaki_event: only sends JSON over WebRTC DataChannel,
            // never calls back into chiaki_session_* while chiaki holds its lock.
            stats_.rumble_events++;
            const uint8_t left = event->rumble.left;
            const uint8_t right = event->rumble.right;
            out_.send_driver_json({
                {"type", "rumble"},
                {"strong", static_cast<double>(left) / 255.0},
                {"weak", static_cast<double>(right) / 255.0},
                {"left", left},
                {"right", right},
            });
        } else if (event->type == CHIAKI_EVENT_TRIGGER_EFFECTS) {
            stats_.trigger_effect_events++;
            json left_arr = json::array();
            json right_arr = json::array();
            for (size_t i = 0; i < 10; ++i) {
                left_arr.push_back(event->trigger_effects.left[i]);
                right_arr.push_back(event->trigger_effects.right[i]);
            }
            out_.send_driver_json({
                {"type", "trigger_effects"},
                {"type_left", event->trigger_effects.type_left},
                {"type_right", event->trigger_effects.type_right},
                {"left", left_arr},
                {"right", right_arr},
            });
        } else if (event->type == CHIAKI_EVENT_MOTION_RESET) {
            out_.send_driver_json({{"type", "motion_reset"}});
        } else if (event->type == CHIAKI_EVENT_QUIT) {
            stats_.upstream_connected.store(false);
            {
                std::lock_guard<std::mutex> slk(chiaki_state_mu_);
                chiaki_quit_ = true;
                if (!pin_quit_code_.empty()) {
                    // ended for its passcode: that, not chiaki's "stopped"
                    quit_reason_ = pin_quit_reason_;
                    quit_reason_detail_.clear();
                    quit_reason_code_ = pin_quit_code_;
                } else {
                    const char *rs = chiaki_quit_reason_string(event->quit.reason);
                    quit_reason_ = rs ? rs : "Unknown";
                    quit_reason_detail_ = event->quit.reason_str ? event->quit.reason_str : "";
                    quit_reason_code_ = chiaki_quit_code(event->quit.reason);
                }
            }
            chiaki_state_cv_.notify_all();
        }
    }

    void run_pin_helper(std::function<void()> fn) {
        if (pin_thread_.joinable()) pin_thread_.join();
        pin_thread_ = std::thread(std::move(fn));
    }

    uint32_t next_video_pts_90k() {
        const auto now = std::chrono::steady_clock::now();
        if (!video_clock_started_.exchange(true)) {
            video_clock_origin_ = now;
            last_video_pts_90k_.store(0u);
            return 0u;
        }
        const uint64_t us = static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::microseconds>(now - video_clock_origin_).count());
        uint32_t pts = static_cast<uint32_t>((us * 90ULL) / 1000ULL);
        uint32_t prev = last_video_pts_90k_.load();
        if (pts == prev) pts = prev + 1u;
        last_video_pts_90k_.store(pts);
        return pts;
    }

    bool on_chiaki_video(const uint8_t *buf, size_t buf_size) {
        const bool is_hevc = upstream_hevc_.load();
        const AnnexBScan scan = scan_annexb(buf, buf_size, is_hevc);
        if (scan.has_param_sets && !scan.has_vcl) {
            // chiaki delivers SPS/PPS(/VPS) in profile->header on start and adaptive profile switch.
            // Cache it so every IDR (including late-joining WebRTC peers & spectators) gets it in-band.
            std::lock_guard<std::mutex> hlk(chiaki_header_mu_);
            chiaki_video_header_.assign(buf, buf + buf_size);
            return true;
        }
        const uint32_t pts = next_video_pts_90k();
        if (scan.is_idr && !scan.has_param_sets) {
            std::vector<uint8_t> combined;
            {
                std::lock_guard<std::mutex> hlk(chiaki_header_mu_);
                if (!chiaki_video_header_.empty()) {
                    combined.reserve(chiaki_video_header_.size() + buf_size);
                    combined.insert(combined.end(), chiaki_video_header_.begin(), chiaki_video_header_.end());
                    combined.insert(combined.end(), buf, buf + buf_size);
                }
            }
            if (!combined.empty()) {
                out_.send_video(combined.data(), combined.size(), pts, is_hevc);
                return true;
            }
        }
        out_.send_video(buf, buf_size, pts, is_hevc);
        return true;
    }
#endif

    BridgePeers &out_;
    BridgeStats &stats_;
    std::string kind_;
    std::string host_buf_;
    std::string app_ver_buf_;
    std::string gfe_ver_buf_;
    std::string rtsp_url_buf_;
    std::atomic<uint32_t> audio_pts_{0};
    std::atomic<uint32_t> audio_samples_per_frame_{240u};
    std::atomic<bool> upstream_hevc_{false};
    std::atomic<int64_t> last_idr_ms_{0};
    mutable std::mutex chiaki_state_mu_;
    std::condition_variable chiaki_state_cv_;
    bool chiaki_connected_ = false;
    bool chiaki_quit_ = false;
    std::string quit_reason_;
    std::string quit_reason_detail_;
    std::string quit_reason_code_;
    std::string pin_quit_reason_;
    std::string pin_quit_code_;
#ifdef SOULSYNC_WITH_CHIAKI
    ChiakiLog chiaki_log_{};
    ChiakiSession chiaki_session_{};
    std::string login_pin_;
    std::thread pin_thread_;
    std::mutex chiaki_ctrl_mu_;
    ChiakiControllerState chiaki_ctrl_state_{};
    std::unordered_map<int, uint8_t> chiaki_touches_;
    bool chiaki_touchpad_click_ = false;
    uint32_t chiaki_pad_buttons_ = 0u;
    std::atomic<bool> chiaki_active_{false};
    std::mutex chiaki_header_mu_;
    std::vector<uint8_t> chiaki_video_header_;
    std::atomic<bool> video_clock_started_{false};
    std::chrono::steady_clock::time_point video_clock_origin_{};
    std::atomic<uint32_t> last_video_pts_90k_{0};
    std::atomic<bool> haptics_rumble_active_{false};
    float haptics_lp_l_ = 0.0f;
    float haptics_lp_r_ = 0.0f;
    double haptics_acc_lp_sq_ = 0.0;
    double haptics_acc_hp_sq_ = 0.0;
    size_t haptics_acc_samples_ = 0;
    size_t haptics_acc_packets_ = 0;
#endif
    static inline UpstreamSession *s_active_ = nullptr;
};

static json caps_json() {
    json caps = {
        {"webrtc",
#ifdef SOULSYNC_WITH_WEBRTC
         true
#else
         false
#endif
        },
        {"moonlight",
#ifdef SOULSYNC_WITH_MOONLIGHT
         true
#else
         false
#endif
        },
        {"chiaki",
#ifdef SOULSYNC_WITH_CHIAKI
         true
#else
         false
#endif
        },
        {"hevc",
#if defined(SOULSYNC_WITH_WEBRTC) && (defined(SOULSYNC_WITH_MOONLIGHT) || defined(SOULSYNC_WITH_CHIAKI))
         true
#else
         false
#endif
        },
    };
    return {{"caps", caps}};
}

}  // namespace soulsync_bridge

int main(int argc, char **argv) {
    std::string kind;
    soulsync_bridge::MoonlightOptions ml;
    soulsync_bridge::ChiakiOptions ch;

    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        auto next = [&]() -> std::string { return (i + 1 < argc) ? std::string(argv[++i]) : std::string(); };
        if (a == "--caps") {
            std::cout << soulsync_bridge::caps_json().dump() << std::endl;
            return 0;
        }
        if (a == "--kind") kind = next();
        else if (a == "--host") ml.host = next();
        else if (a == "--rikey") ml.rikey_hex = next();
        else if (a == "--rikeyid") ml.rikeyid = static_cast<uint32_t>(std::stoul(next()));
        else if (a == "--app-version") ml.app_version = next();
        else if (a == "--gfe-version") ml.gfe_version = next();
        else if (a == "--rtsp-url") ml.rtsp_url = next();
        else if (a == "--server-codec-support") ml.server_codec_support = std::stoi(next());
        else if (a == "--width") ml.width = std::stoi(next());
        else if (a == "--height") ml.height = std::stoi(next());
        else if (a == "--fps") ml.fps = std::stoi(next());
        else if (a == "--bitrate-kbps" || a == "--bitrate") ml.bitrate_kbps = std::stoi(next());
        else if (a == "--packet-size") ml.packet_size = std::stoi(next());
        else if (a == "--remote") ml.is_remote = true;
        else if (a == "--prefer-hevc") ml.prefer_hevc = true;
        else if (a == "--rp-key") ch.rp_key_hex = next();
        else if (a == "--regist-key") ch.regist_key = next();
        else if (a == "--psn-account-id") ch.psn_account_id_b64 = next();
        else if (a == "--login-pin") ch.login_pin = next();
        else if (a == "--ps4") ch.is_ps5 = false;
    }
    ch.host = ml.host;
    ch.width = ml.width;
    ch.height = ml.height;
    ch.fps = ml.fps;
    ch.bitrate_kbps = ml.bitrate_kbps;
    ch.prefer_hevc = ml.prefer_hevc;

    soulsync_bridge::BridgeStats stats;
    soulsync_bridge::BridgePeers peers(stats);
    soulsync_bridge::UpstreamSession upstream(peers, stats);

    std::string err;
    bool started = false;
    if (kind == "moonlight") {
        started = upstream.start_moonlight(ml, err);
    } else if (kind == "chiaki") {
        started = upstream.start_chiaki(ch, err);
    } else {
        err = "Unknown --kind (expected moonlight or chiaki).";
    }

    std::string init_q_reason, init_q_detail, init_q_code;
    upstream.get_quit_status(init_q_reason, init_q_detail, init_q_code);
    std::cout << json({
        {"ready", started},
        {"kind", kind},
        {"video_codec", upstream.upstream_is_hevc() ? "hevc" : "h264"},
        {"error", err},
        {"quit_reason", init_q_reason},
        {"quit_reason_detail", init_q_detail},
        {"quit_reason_code", init_q_code},
    }).dump() << std::endl;

    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;
        json req;
        try {
            req = json::parse(line);
        } catch (...) {
            std::cout << json({{"ok", false}, {"error", "invalid json"}}).dump() << std::endl;
            continue;
        }
        const std::string cmd = req.value("cmd", "");
        if (cmd == "stop") {
            upstream.stop();
            peers.close();
            std::cout << json({{"ok", true}}).dump() << std::endl;
            break;
        }
        if (cmd == "webrtc_offer") {
            std::pair<uint16_t, uint16_t> pr{0, 0};
            if (req.contains("port_range") && req["port_range"].is_array() && req["port_range"].size() == 2) {
                pr = {static_cast<uint16_t>(req["port_range"][0].get<int>()),
                      static_cast<uint16_t>(req["port_range"][1].get<int>())};
            }
            auto ans = peers.driver().handle_offer(req.value("sdp", ""), req.value("type", "offer"),
                                                   req.value("ice_servers", json::array()), pr, true,
                                                   upstream.upstream_is_hevc());
            std::cout << ans.dump() << std::endl;
        } else if (cmd == "webrtc_ice") {
            auto ans = peers.driver().add_ice(req.value("candidate", ""), req.value("mid", ""));
            std::cout << ans.dump() << std::endl;
        } else if (cmd == "watch_rtc") {
            auto ans = peers.watch_rpc(req);
            std::cout << ans.dump() << std::endl;
        } else if (cmd == "stats") {
            std::string q_reason, q_detail, q_code;
            upstream.get_quit_status(q_reason, q_detail, q_code);
            std::cout << json({
                {"ok", true},
                {"kind", kind},
                {"video_codec", upstream.upstream_is_hevc() ? "hevc" : "h264"},
                {"audio_samples_per_frame", upstream.audio_samples_per_frame()},
                {"upstream_connected", stats.upstream_connected.load()},
                {"webrtc_connected", stats.webrtc_connected.load()},
                {"video_frames", stats.video_frames.load()},
                {"audio_packets", stats.audio_packets.load()},
                {"input_events", stats.input_events.load()},
                {"stale_inputs", stats.stale_inputs.load()},
                {"mouse_events", stats.mouse_events.load()},
                {"keyboard_events", stats.keyboard_events.load()},
                {"touchpad_events", stats.touchpad_events.load()},
                {"motion_events", stats.motion_events.load()},
                {"rumble_events", stats.rumble_events.load()},
                {"trigger_effect_events", stats.trigger_effect_events.load()},
                {"idr_requests", stats.idr_requests.load()},
                {"quit_reason", q_reason},
                {"quit_reason_detail", q_detail},
                {"quit_reason_code", q_code},
            }).dump() << std::endl;
        } else {
            std::cout << json({{"ok", false}, {"error", "unknown cmd"}}).dump() << std::endl;
        }
    }
    upstream.stop();
    peers.close();
    return 0;
}
