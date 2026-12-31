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
 *   {"cmd":"pause"}                      the PC's stream ends, the player stays
 *   {"cmd":"again","height":...,...}     ... and comes back as large as this
 *   {"cmd":"stop"}
 * and, with --events, says by itself:
 *   {"event":"too_much","got_kbps":...,"sent_kbps":...}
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
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <functional>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>

#include <nlohmann/json.hpp>

#include "bridge_core.hpp"
#include "opus_red.hpp"
#include "viewer_queue.hpp"
#include "stereo_mix.hpp"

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

inline int64_t now_ms() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}

// one line for the server. the main loop answers it there, and another thread
// may have something to say of its own
inline void say(const json &line) {
    static std::mutex mu;
    std::lock_guard<std::mutex> lk(mu);
    std::cout << line.dump() << std::endl;
}

// what the stream is, for whoever wants to play it
struct StreamKind {
    bool hevc = false;
    bool ten_bit = false;  // HEVC Main 10, what HDR comes in
    SoundLayout sound;
};

inline std::string lower(std::string s) {
    for (char &c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

struct BridgeStats {
    std::atomic<uint64_t> stale_inputs{0};
    std::atomic<uint64_t> video_bytes{0};
    // pictures the PC or console sent that never arrived whole
    std::atomic<uint64_t> upstream_frames_lost{0};
    // what the PC took to capture and encode one, in tenths of a ms (Sunshine says)
    std::atomic<int> host_latency_tenths{0};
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
    // whole pictures the player couldn't go on without
    std::atomic<uint64_t> pictures_asked{0};
    std::atomic<bool> upstream_connected{false};
    std::atomic<bool> webrtc_connected{false};
};

class WebRtcOut {
public:
    using InputCb = std::function<void(int slot, uint32_t buttons, const std::array<int16_t, 4> &axes, uint8_t l2,
                                       uint8_t r2, uint8_t kind)>;
    using PadGoneCb = std::function<void(int slot)>;
    using MouseCb =
        std::function<void(const std::string &kind, int a, int b, int c, int d, bool down)>;
    using KeyboardCb = std::function<void(uint16_t vk, bool down, uint8_t mods)>;
    using TouchpadCb =
        std::function<void(const std::string &action, int pointer_id, uint16_t x, uint16_t y, bool pressed)>;
    using MotionCb = std::function<void(const std::array<float, 3> &gyro, const std::array<float, 3> &accel,
                                        const std::array<float, 4> &orient)>;
    using KeyframeCb = std::function<void()>;
    using NetCb = std::function<void(NetworkWatch::Second)>;

    explicit WebRtcOut(BridgeStats &stats, const JoinBuffer &join, bool track_driver_state = true)
        : stats_(stats), join_(join), track_driver_state_(track_driver_state) {}
    ~WebRtcOut() { close(); }

    void set_input_cb(InputCb cb) { change([&](Callbacks &c) { c.input = std::move(cb); }); }
    void set_pad_gone_cb(PadGoneCb cb) { change([&](Callbacks &c) { c.pad_gone = std::move(cb); }); }
    void set_mouse_cb(MouseCb cb) { change([&](Callbacks &c) { c.mouse = std::move(cb); }); }
    void set_keyboard_cb(KeyboardCb cb) { change([&](Callbacks &c) { c.keyboard = std::move(cb); }); }
    void set_touchpad_cb(TouchpadCb cb) { change([&](Callbacks &c) { c.touchpad = std::move(cb); }); }
    void set_motion_cb(MotionCb cb) { change([&](Callbacks &c) { c.motion = std::move(cb); }); }
    void request_viewer_refresh() {
        if (const auto cbs = callbacks(); cbs->keyframe) cbs->keyframe();
    }
    void set_keyframe_cb(KeyframeCb cb) { change([&](Callbacks &c) { c.keyframe = std::move(cb); }); }
    void set_net_cb(NetCb cb) { change([&](Callbacks &c) { c.net = std::move(cb); }); }

    // what the player holds is let go of on the PC or console. last: the
    // connection it came over is done with, and nothing more of it counts
    void let_go(bool last) {
        std::shared_ptr<HeldInput> held;
        {
            std::lock_guard<std::mutex> lk(mu_);
            held = held_;
        }
        if (held) release(*held, last);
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

    json handle_offer(const std::string &sdp, const std::string &type,
                      const json &ice_servers, std::pair<uint16_t, uint16_t> port_range,
                      bool allow_input, const StreamKind &kind,
                      std::shared_ptr<soulsync_stream::RefreshGate> gate = {}) {
#ifndef SOULSYNC_WITH_WEBRTC
        (void)sdp; (void)type; (void)ice_servers; (void)port_range; (void)allow_input; (void)kind; (void)gate;
        return {{"ok", false}, {"error", "built without libdatachannel WebRTC support"}};
#else
        close();
        std::unique_lock<std::mutex> lk(mu_);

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
        // Callbacks may outlive a replaced peer. A delayed disconnect
        // must never release the new player's buttons or claim its channel.
        const std::weak_ptr<rtc::PeerConnection> owner = pc_;
        pc_->onStateChange([this, owner](rtc::PeerConnection::State st) {
            if (track_driver_state_) {
                std::shared_ptr<HeldInput> held;
                {
                    std::lock_guard<std::mutex> lk(mu_);
                    if (!pc_ || owner.lock() != pc_) return;
                    stats_.webrtc_connected.store(st == rtc::PeerConnection::State::Connected);
                    held = held_;
                }
                if (held && (st == rtc::PeerConnection::State::Disconnected ||
                             st == rtc::PeerConnection::State::Failed ||
                             st == rtc::PeerConnection::State::Closed))
                    release(*held, st != rtc::PeerConnection::State::Disconnected);
            }
        });
        if (allow_input) pc_->onDataChannel([this, owner](std::shared_ptr<rtc::DataChannel> dc) {
            auto held = std::make_shared<HeldInput>();
            std::shared_ptr<HeldInput> before;
            {
                std::lock_guard<std::mutex> dlk(mu_);
                if (!pc_ || owner.lock() != pc_) return;
                pending_input_.store(0);
                input_dc_ = dc;
                before = std::exchange(held_, held);
            }
            if (before) release(*before, true);
            dc->onClosed([this, held]() { release(*held, true); });
            // newest first, for each controller of its own
            auto order = std::make_shared<std::array<InputOrder, 4>>();
            auto last_press = std::make_shared<uint64_t>(0);
            // the mouse, a key or the touchpad; false for anything else
            const auto event = [this, held](const json &msg, const std::string &mtype) {
                const auto cbs = callbacks();
                if (mtype == "mouse_move" || mtype == "mouse_pos" || mtype == "mouse_btn" ||
                    mtype == "mouse_wheel") {
                    if (cbs->mouse) held->with([&](HeldInput &h) {
                        const auto &mcb = cbs->mouse;
                        stats_.mouse_events++;
                        if (mtype == "mouse_move") {
                            mcb(mtype, msg.value("dx", 0), msg.value("dy", 0), 0, 0, false);
                        } else if (mtype == "mouse_pos") {
                            mcb(mtype, msg.value("x", 0), msg.value("y", 0),
                                msg.value("ref_w", 1920), msg.value("ref_h", 1080), false);
                        } else if (mtype == "mouse_btn") {
                            // a click lands where it was made, even when the move there got lost
                            if (msg.contains("ref_w"))
                                mcb("mouse_pos", msg.value("x", 0), msg.value("y", 0),
                                    msg.value("ref_w", 1920), msg.value("ref_h", 1080), false);
                            h.button(msg.value("button", 1), msg.value("down", false));
                            mcb(mtype, msg.value("button", 1), 0, 0, 0, msg.value("down", false));
                        } else {
                            mcb(mtype, msg.value("dx", 0), msg.value("dy", 0), 0, 0, false);
                        }
                    });
                    return true;
                }
                if (mtype == "key") {
                    const int vk = msg.value("vk", 0);
                    const bool down = msg.value("down", false);
                    const int mods = msg.value("mods", 0);
                    if (cbs->keyboard && vk > 0 && vk <= 0xFF) held->with([&](HeldInput &h) {
                        stats_.keyboard_events++;
                        h.key(static_cast<uint16_t>(vk), down);
                        cbs->keyboard(static_cast<uint16_t>(vk), down, static_cast<uint8_t>(mods & 0x1F));
                    });
                    return true;
                }
                if (mtype == "touchpad") {
                    const std::string action = msg.value("action", "");
                    const int ptr_id = msg.value("pointer_id", 0);
                    const uint16_t tx = static_cast<uint16_t>(std::clamp<int>(msg.value("x", 0), 0, 1920));
                    const uint16_t ty = static_cast<uint16_t>(std::clamp<int>(msg.value("y", 0), 0, 942));
                    const bool pressed = msg.value("pressed", false);
                    if (cbs->touchpad) held->with([&](HeldInput &h) {
                        // where a finger went that isn't on it: it's up again, or the word it's down is still to come
                        if (action == "move" && !h.touching(ptr_id)) return;
                        stats_.touchpad_events++;
                        h.touch(action, ptr_id, pressed);
                        cbs->touchpad(action, ptr_id, tx, ty, pressed);
                    });
                    return true;
                }
                return false;
            };
            dc->onMessage([this, order, held, event, last_press](auto data) {
                const auto cbs = callbacks();
                int slot = 1;
                uint32_t seq = 0;
                uint32_t buttons = 0;
                std::array<int16_t, 4> axes{0, 0, 0, 0};
                uint8_t l2 = 0;
                uint8_t r2 = 0;
                uint8_t kind = 0;
                if (std::holds_alternative<rtc::binary>(data)) {
                    const auto &bin = std::get<rtc::binary>(data);
                    if (!parse_binary_input(reinterpret_cast<const uint8_t *>(bin.data()), bin.size(), buttons, axes,
                                            l2, r2)) {
                        return;
                    }
                    slot = binary_input_slot(reinterpret_cast<const uint8_t *>(bin.data()), bin.size());
                    kind = binary_input_kind(reinterpret_cast<const uint8_t *>(bin.data()), bin.size());
                    seq = binary_input_seq(reinterpret_cast<const uint8_t *>(bin.data()), bin.size());
                    const auto recover = [&](const uint8_t *old) {
                        uint32_t mask = 0;
                        std::array<int16_t, 4> prior{};
                        uint8_t left = 0, right = 0;
                        if (cbs->input && parse_binary_input(old, 26, mask, prior, left, right))
                            held->with([&](HeldInput &h) {
                                h.pad(slot, mask, prior, left, right);
                                cbs->input(slot, mask, prior, left, right, kind);
                            });
                    };
                    if (!recover_buttons((*order)[static_cast<size_t>(slot - 1)],
                                         reinterpret_cast<const uint8_t *>(bin.data()), bin.size(), recover)) {
                        stats_.stale_inputs++;
                        return;
                    }
                } else if (std::holds_alternative<std::string>(data)) {
                    try {
                        json msg = json::parse(std::get<std::string>(data));
                        const std::string mtype = msg.value("type", "");
                        // HeldInput guards controller actions. These reports
                        // also affect the active stream, so check the channel.
                        if (mtype == "video_refresh" || mtype == "net") {
                            std::lock_guard<std::mutex> lk(mu_);
                            if (held_ != held) return;
                        }
                        if (mtype == "video_refresh") {
                            request_viewer_refresh();
                            return;
                        }
                        if (mtype == "net") {
                            if (msg.value("probe_video", false))
                                send_data_json({{"type", "video_progress"}, {"frames", stats_.video_frames.load()}});
                            // the player's last second: what got lost, and what got through
                            if (cbs->net) {
                                NetworkWatch::Second sample;
                                sample.lost_pct = std::clamp(msg.value("loss_pct", 0.0), 0.0, 100.0);
                                sample.got_kbps = std::clamp(msg.value("recv_kbps", 0), 0, 500000);
                                sample.rtt_ms = std::clamp(msg.value("rtt_ms", 0.0), 0.0, 10000.0);
                                sample.jitter_ms = std::clamp(msg.value("jitter_ms", 0.0), 0.0, 10000.0);
                                sample.queue_ms = std::clamp(msg.value("video_buffer_ms", 0.0), 0.0, 10000.0);
                                // A quick reconnect can reuse a recent delivery
                                // estimate. Never borrow another viewer's rate.
                                if (sample.got_kbps > 0) {
                                    recent_kbps_.store(sample.got_kbps);
                                    recent_at_.store(now_ms());
                                }
                                cbs->net(sample);
                            }
                            return;
                        }
                        if (event(msg, mtype)) return;
                        if (mtype == "presses") {
                            // the last few, oldest first, numbered from 1: one that
                            // was lost comes with the next, and none counts twice
                            for (const json &p : msg.at("log")) {
                                const uint64_t n = p.at("n").get<uint64_t>();
                                if (n <= *last_press) continue;
                                *last_press = n;
                                event(p, p.value("type", ""));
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
                            if (cbs->motion) held->with([&](HeldInput &h) {
                                stats_.motion_events++;
                                h.turned(now_ms());
                                cbs->motion(gyro, accel, orient);
                            });
                            return;
                        }
                        // a message of a kind this build doesn't know is no controller's
                        if (!mtype.empty() && mtype != "input") return;
                        slot = std::clamp(msg.value("slot", 1), 1, 4);
                        seq = static_cast<uint32_t>(msg.value("seq", uint64_t{0}));
                        if (!(*order)[static_cast<size_t>(slot - 1)].fresh(seq)) {
                            stats_.stale_inputs++;
                            return;
                        }
                        buttons = msg.value("buttons_mask", 0u);
                        kind = pad_kind(msg.value("kind", 0));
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
                if (cbs->input) held->with([&](HeldInput &h) {
                    stats_.input_events++;
                    h.pad(slot, buttons, axes, l2, r2);
                    cbs->input(slot, buttons, axes, l2, r2, kind);
                    if (slot == 1 && seq) pending_input_.store(seq);
                    if (h.lies_still(now_ms())) lies_still(*cbs);
                });
            });
        });

        // Answerer flow (matching emu_host): attach packetizers + RTCP SR +
        // NACK + PLI directly onto the browser's offered recvonly transceivers
        // so payload types, playout-delay, A/V lip-sync, and IDR recovery work.
        pc_->onTrack([this, kind, owner, gate](std::shared_ptr<rtc::Track> track) {
            auto desc = track->description();
            if (desc.type() == "video") {
                int h264_pt = -1;
                int h265_pt = -1;     // the one made for this stream
                int h265_any = -1;    // one of another profile
                for (int payload_type : desc.payloadTypes()) {
                    const auto *rm = desc.rtpMap(payload_type);
                    if (!rm) continue;
                    const std::string format = lower(rm->format);
                    if (format == "h265" || format == "hevc") {
                        std::string profile = "1";
                        for (const auto &f : rm->fmtps) profile = sdp_value(f, "profile-id", profile);
                        if (h265_any < 0) h265_any = payload_type;
                        if (h265_pt < 0 && profile == (kind.ten_bit ? "2" : "1")) h265_pt = payload_type;
                    } else if (h264_pt < 0 && format == "h264") {
                        h264_pt = payload_type;
                    }
                }
                // what plays 10 bits plays 8 as well, but not the other way round
                if (h265_pt < 0 && !kind.ten_bit) h265_pt = h265_any;
                if (h264_pt < 0) h264_pt = 96;
                const bool use_hevc = kind.hevc && h265_pt >= 0;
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
                // a third of a second at 50 Mbps, to send again (the default 512
                // packets are a tenth of one)
                vpkt->addToChain(std::make_shared<rtc::RtcpNackResponder>(2048));
                auto pli = std::make_shared<rtc::PliHandler>([this, owner, gate]() {
                    {
                        std::lock_guard<std::mutex> lk(mu_);
                        if (!pc_ || owner.lock() != pc_) return;
                    }
                    if (gate && !gate->allow()) return;
                    if (track_driver_state_) stats_.pictures_asked++;
                    if (const auto cbs = callbacks(); cbs->keyframe) cbs->keyframe();
                });
                vpkt->addToChain(pli);
                track->setMediaHandler(vpkt);

                track->onOpen([this, owner]() {
                    {
                        std::lock_guard<std::mutex> olk(mu_);
                        if (!pc_ || owner.lock() != pc_) return;
                        opened_at_ = std::chrono::steady_clock::now();
                        last_video_sr_ = {};
                        last_audio_sr_ = {};
                    }
                    // from the last whole picture on when that was just now,
                    // or a new one is asked for
                    if (catch_up(owner)) return;
                    if (const auto cbs = callbacks(); cbs->keyframe) cbs->keyframe();
                });

                std::lock_guard<std::mutex> tlk(mu_);
                if (!pc_ || owner.lock() != pc_) return;
                negotiated_hevc_.store(use_hevc);
                no_hevc_.store(kind.hevc && h265_pt < 0);
                no_hdr_.store(kind.hevc && h265_pt < 0 && h265_any >= 0);
                video_track_ = track;
                video_cfg_ = vcfg;
                video_sr_ = sr;
            } else if (desc.type() == "audio") {
                int pt = -1;
                int red_pt = -1;
                int surround_pt = -1;
                for (int payload_type : desc.payloadTypes()) {
                    const auto *rm = desc.rtpMap(payload_type);
                    if (!rm) continue;
                    const std::string format = lower(rm->format);
                    if (pt < 0 && format == "opus") pt = payload_type;
                    if (red_pt < 0 && format == "red" && rm->clockRate == 48000) red_pt = payload_type;
                    if (surround_pt < 0 && format == "multiopus" &&
                        rm->encParams == std::to_string(kind.sound.channels))
                        surround_pt = payload_type;
                }
                // a surround stream goes as it is to who can play it (nothing
                // comes before a packet of it), and mixed to stereo to the rest
                const bool surround = kind.sound.surround() && surround_pt >= 0;
                if (surround) {
                    pt = surround_pt;
                    red_pt = -1;
                }
                if (pt < 0) {
                    pt = 111;
                    red_pt = -1;
                }
                desc.addSSRC(kAudioSsrc, std::string(kStreamCname), std::string(kStreamId), "audio");
                track->setDescription(desc);
                auto acfg = std::make_shared<rtc::RtpPacketizationConfig>(
                    kAudioSsrc, kStreamCname, static_cast<uint8_t>(red_pt >= 0 ? red_pt : pt), 48000);
                auto apkt = std::make_shared<rtc::OpusRtpPacketizer>(acfg);
                auto sr = std::make_shared<rtc::RtcpSrReporter>(acfg);
                apkt->addToChain(sr);
                track->setMediaHandler(apkt);

                std::lock_guard<std::mutex> tlk(mu_);
                if (!pc_ || owner.lock() != pc_) return;
                mixed_.store(kind.sound.surround() && !surround);
                audio_track_ = track;
                audio_cfg_ = acfg;
                audio_sr_ = sr;
                // Keep the previous track's packet history alive until
                // any in-flight send finishes outside the bridge lock.
                red_ = red_pt >= 0 ? std::make_shared<soulsync::OpusRed>() : nullptr;
                opus_pt_ = static_cast<uint8_t>(pt);
            }
        });

        auto pc_local = pc_;
        lk.unlock();
        try {
            pc_local->setRemoteDescription(rtc::Description(sdp, type));
        } catch (const std::exception &ex) {
            close();
            return {{"ok", false}, {"error", std::string("invalid SDP offer: ") + ex.what()}};
        }
        if (no_hevc_.load()) {
            // it would connect, and stay black: the stream is passed on as it
            // comes, and this device can't show it
            const bool hdr = no_hdr_.load();
            close();
            return {{"ok", false},
                    {"code", hdr ? "needs_hdr" : "needs_hevc"},
                    {"error", hdr ? "This stream is in HDR, and this browser or device can't play that."
                                  : "This stream is in HEVC, and this browser or device can't play that."}};
        }
        {
            std::unique_lock<std::mutex> glk(*gmu);
            const auto wait_ms = has_turn ? std::chrono::milliseconds(3500) : std::chrono::milliseconds(1500);
            gcv->wait_for(glk, wait_ms, [&]() { return gathered->load(); });
        }
        lk.lock();
        if (pc_ != pc_local || !pc_->localDescription().has_value()) {
            return {{"ok", false}, {"error", "failed to generate SDP answer"}};
        }
        auto local = pc_->localDescription().value();
        return {
            {"ok", true},
            {"sdp", local.generateSdp()},
            {"type", local.typeString()},
            {"video_codec", negotiated_hevc_.load() ? "hevc" : "h264"},
            {"hdr", negotiated_hevc_.load() && kind.ten_bit},
            {"audio_channels", mixed_.load() ? 2 : kind.sound.channels},
            // the newest input this build reads (2: how far each trigger is
            // pulled, 3: numbered presses, 4: pad history)
            {"input_version", 4},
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

    void send_video(uint64_t number, const uint8_t *data, size_t size, uint32_t pts_90k,
                    bool is_hevc, bool whole, soulsync_stream::RefreshGate *gate = nullptr) {
#ifdef SOULSYNC_WITH_WEBRTC
        if (negotiated_hevc_.load() != is_hevc) return;
        const bool refresh = delivery_.live(number, whole, now_ms(), [&]() {
            std::shared_ptr<rtc::Track> track;
            std::shared_ptr<rtc::RtpPacketizationConfig> cfg;
            {
                std::lock_guard<std::mutex> lk(mu_);
                if (!video_track_ || !video_track_->isOpen() || !video_cfg_) return false;
                track = video_track_;
                cfg = video_cfg_;
                maybe_report_locked(video_sr_, last_video_sr_);
            }
            // A passthrough frame cannot prove the game read this input.
            const auto seq = pending_input_.exchange(0);
            if (!send_picture(*track, *cfg, data, size, pts_90k)) return false;
            if (seq) send_data_json({{"type", "bridge_frame"}, {"slot", 1}, {"seq", seq}, {"rtp", pts_90k}});
            return true;
        });
        if (refresh && (!gate || gate->allow())) request_viewer_refresh();
#else
        (void)number; (void)data; (void)size; (void)pts_90k; (void)is_hevc; (void)whole; (void)gate;
#endif
    }

    // whether this one hears a surround stream mixed to stereo
    bool mixed() const { return mixed_.load(); }

    void send_opus(const uint8_t *data, size_t size, uint32_t pts_48k) {
#ifdef SOULSYNC_WITH_WEBRTC
        std::shared_ptr<rtc::Track> track;
        std::shared_ptr<rtc::RtpPacketizationConfig> cfg;
        std::shared_ptr<soulsync::OpusRed> red;
        uint8_t opus_pt = 111;
        std::lock_guard<std::mutex> slk(audio_send_mu_);
        {
            std::lock_guard<std::mutex> lk(mu_);
            if (!audio_track_ || !audio_track_->isOpen() || !audio_cfg_) return;
            track = audio_track_;
            cfg = audio_cfg_;
            red = red_;
            opus_pt = opus_pt_;
            maybe_report_locked(audio_sr_, last_audio_sr_);
        }
        cfg->timestamp = pts_48k;
        try {
            if (red) {
                const auto &pair = red->pack(data, size, pts_48k, opus_pt);
                track->send(reinterpret_cast<const std::byte *>(pair.data()), pair.size());
            } else {
                track->send(reinterpret_cast<const std::byte *>(data), size);
            }
            if (track_driver_state_) stats_.audio_packets++;
        } catch (...) {}
#else
        (void)data; (void)size; (void)pts_48k;
#endif
    }

    void close() {
        std::shared_ptr<HeldInput> held;
#ifdef SOULSYNC_WITH_WEBRTC
        std::shared_ptr<rtc::PeerConnection> pc;
        std::shared_ptr<rtc::Track> video, audio;
        std::shared_ptr<rtc::DataChannel> dc;
#endif
        {
            std::lock_guard<std::mutex> lk(mu_);
            held = std::move(held_);
#ifdef SOULSYNC_WITH_WEBRTC
            pc = std::move(pc_);
            video = std::move(video_track_);
            audio = std::move(audio_track_);
            dc = std::move(input_dc_);
            pc_.reset();
            video_track_.reset();
            audio_track_.reset();
            input_dc_.reset();
            video_cfg_.reset();
            audio_cfg_.reset();
            red_.reset();
            video_sr_.reset();
            audio_sr_.reset();
#endif
            held_.reset();
            negotiated_hevc_.store(false);
            no_hevc_.store(false);
            no_hdr_.store(false);
            mixed_.store(false);
        }
        if (held) release(*held, true);
#ifdef SOULSYNC_WITH_WEBRTC
        if (dc) dc->close();
        if (video) video->close();
        if (audio) audio->close();
        if (pc) pc->close();
        delivery_.reset();
#endif
        if (track_driver_state_) stats_.webrtc_connected.store(false);
    }

private:
#ifdef SOULSYNC_WITH_WEBRTC
    bool send_picture(rtc::Track &track, rtc::RtpPacketizationConfig &cfg, const uint8_t *data, size_t size,
                      uint32_t pts_90k) {
        cfg.timestamp = pts_90k;
        try {
            track.send(reinterpret_cast<const std::byte *>(data), size);
            if (track_driver_state_) {
                stats_.video_frames++;
                stats_.video_bytes += size;
            }
            return true;
        } catch (...) { return false; }
    }

    // what this player missed while it connected, at once: it plays them as
    // fast as it can and is there. false: there's nothing that would help
    bool catch_up(const std::weak_ptr<rtc::PeerConnection> &owner) {
        std::shared_ptr<rtc::Track> track;
        std::shared_ptr<rtc::RtpPacketizationConfig> cfg;
        const auto now = now_ms();
        const bool refresh = delivery_.replay(now, [&]() {
            std::lock_guard<std::mutex> lk(mu_);
            if (!pc_ || owner.lock() != pc_) return false;
            track = video_track_;
            cfg = video_cfg_;
            return track && cfg;
        }, [&]() {
            return join_.since_whole(now, now - recent_at_.load() < 5000 ? recent_kbps_.load() : 0);
        }, [&](const Picture &p) {
            return send_picture(*track, *cfg, p.data.data(), p.data.size(), p.pts);
        });
        return !refresh;
    }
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

    struct Callbacks {
        InputCb input;
        PadGoneCb pad_gone;
        MouseCb mouse;
        KeyboardCb keyboard;
        TouchpadCb touchpad;
        MotionCb motion;
        KeyframeCb keyframe;
        NetCb net;
    };

    // a controller nobody hears from doesn't go on turning in the game
    static void lies_still(const Callbacks &cbs) {
        if (cbs.motion) cbs.motion({0.0f, 0.0f, 0.0f}, {0.0f, 1.0f, 0.0f}, {0.0f, 0.0f, 0.0f, 1.0f});
    }

    template <typename Fn>
    void change(Fn &&fn) {
        std::lock_guard<std::mutex> lk(cb_mu_);
        auto next = std::make_shared<Callbacks>(*cbs_);
        fn(*next);
        cbs_ = std::move(next);
    }
    // of their own lock: input never waits for a picture on its way out
    std::shared_ptr<const Callbacks> callbacks() const {
        std::lock_guard<std::mutex> lk(cb_mu_);
        return cbs_;
    }

    void release(HeldInput &held, bool last) {
        const auto cbs = callbacks();
        held.let_go(last, [&](const HeldInput::Release &r) {
            if (cbs->input)
                for (const int slot : r.pads) cbs->input(slot, 0, {0, 0, 0, 0}, 0, 0, PAD_AS_BEFORE);
            if (cbs->pad_gone)
                for (const int slot : r.extra_pads) cbs->pad_gone(slot);
            if (cbs->keyboard)
                for (const uint16_t vk : r.keys) cbs->keyboard(vk, false, 0);
            if (cbs->mouse)
                for (const int b : r.buttons) cbs->mouse("mouse_btn", b, 0, 0, 0, false);
            if (cbs->touchpad) {
                for (const int id : r.touches) cbs->touchpad("cancel", id, 0, 0, false);
                if (r.click) cbs->touchpad("click", 0, 0, 0, false);
            }
            if (r.turning) lies_still(*cbs);
        });
    }

    BridgeStats &stats_;
    const JoinBuffer &join_;
    bool track_driver_state_;
    std::atomic<uint32_t> pending_input_{0};
    std::mutex mu_;
    mutable std::mutex cb_mu_;
    std::shared_ptr<const Callbacks> cbs_ = std::make_shared<Callbacks>();
    std::shared_ptr<HeldInput> held_;
    std::atomic<bool> negotiated_hevc_{false};
    std::atomic<bool> no_hevc_{false};
    std::atomic<bool> no_hdr_{false};
    std::atomic<bool> mixed_{false};
#ifdef SOULSYNC_WITH_WEBRTC
    PictureDelivery delivery_;
    std::atomic<int64_t> recent_at_{0};
    std::atomic<int> recent_kbps_{0};
    std::mutex audio_send_mu_;
    std::shared_ptr<soulsync::OpusRed> red_;
    uint8_t opus_pt_ = 111;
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
        soulsync_stream::ViewerQueue video;
        soulsync_stream::ViewerAudio audio;
        void stop() {
            until = 0;
            video.stop();
            audio.stop();
            rtc->close();
            id.clear();
        }
    };
    static int64_t now_s() {
        return std::chrono::duration_cast<std::chrono::seconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
    }
public:
    explicit BridgePeers(BridgeStats &stats) : driver_(stats, join_, true), stats_(stats) {
        for (auto &v : viewers_) v.rtc = std::make_unique<WebRtcOut>(stats_, join_, false);
    }
    WebRtcOut &driver() { return driver_; }
    void set_input_cb(WebRtcOut::InputCb cb) { driver_.set_input_cb(std::move(cb)); }
    void set_pad_gone_cb(WebRtcOut::PadGoneCb cb) { driver_.set_pad_gone_cb(std::move(cb)); }
    void let_go() { driver_.let_go(false); }
    void set_mouse_cb(WebRtcOut::MouseCb cb) { driver_.set_mouse_cb(std::move(cb)); }
    void set_keyboard_cb(WebRtcOut::KeyboardCb cb) { driver_.set_keyboard_cb(std::move(cb)); }
    void set_touchpad_cb(WebRtcOut::TouchpadCb cb) { driver_.set_touchpad_cb(std::move(cb)); }
    void set_motion_cb(WebRtcOut::MotionCb cb) { driver_.set_motion_cb(std::move(cb)); }
    void set_net_cb(WebRtcOut::NetCb cb) { driver_.set_net_cb(std::move(cb)); }
    void send_driver_json(const json &msg) { driver_.send_data_json(msg); }
    void set_keyframe_cb(WebRtcOut::KeyframeCb cb) {
        driver_.set_keyframe_cb(cb);
        for (auto &v : viewers_) v.rtc->set_keyframe_cb(cb);
    }
    void set_video(bool hevc, bool ten_bit) {
        std::lock_guard<std::mutex> lk(kind_mu_);
        kind_.hevc = hevc;
        kind_.ten_bit = hevc && ten_bit;
    }
    void set_sound(const SoundLayout &sound) {
        std::lock_guard<std::mutex> lk(kind_mu_);
        kind_.sound = sound;
    }
    StreamKind kind() const {
        std::lock_guard<std::mutex> lk(kind_mu_);
        return kind_;
    }
    // for how long after a whole picture one who joins starts with that one
    void join_within(int64_t ms, int kbps, int burst_ms) { join_.keep_for(ms, kbps, burst_ms); }
    // the next picture is the first of a new stream. nothing may be sent just now
    void start_over() { clock_.start_over(); }

    // whole: a picture that needs none before it
    void send_video(const uint8_t *data, size_t size, uint32_t its_time, bool is_hevc, bool whole) {
        const int64_t now = now_ms();
        const uint32_t pts_90k = clock_.at(its_time, now);
        const uint64_t number = join_.add(data, size, pts_90k, whole, now);
        driver_.send_video(number, data, size, pts_90k, is_hevc, whole);
        const auto t = now_s();
        // A single shared copy, only while somebody watches.
        soulsync_stream::ViewerQueue::Item frame;
        bool refresh = false;
        for (auto &v : viewers_) {
            if (v.until.load() <= t) continue;
            if (!frame) frame = std::make_shared<soulsync_stream::Frame>(
                soulsync_stream::Frame{number, pts_90k, is_hevc, whole, {data, data + size}});
            if (v.video.push(frame)) refresh = true;
        }
        if (refresh) driver_.request_viewer_refresh();
    }

    void send_opus(const uint8_t *data, size_t size, uint32_t pts_48k) {
        const bool driver_stereo = driver_.mixed();
        if (!driver_stereo) driver_.send_opus(data, size, pts_48k);
        const auto t = now_s();
        bool mix = driver_stereo;
        soulsync_stream::ViewerAudio::Item original;
        for (auto &v : viewers_) {
            if (v.until.load() <= t) continue;
            if (v.rtc->mixed()) mix = true;
            else v.audio.push(original, data, size, pts_48k);
        }
        if (!mix) return;
        const auto &stereo = mixer_.mix(kind().sound, data, size);
        if (stereo.empty()) return;
        if (driver_stereo) driver_.send_opus(stereo.data(), stereo.size(), pts_48k);
        soulsync_stream::ViewerAudio::Item downmix;
        for (auto &v : viewers_)
            if (v.until.load() > t && v.rtc->mixed())
                v.audio.push(downmix, stereo.data(), stereo.size(), pts_48k);
    }

    json watch_rpc(const json &req) {
        const auto id = req.value("viewer", "");
        const auto action = req.value("action", "");
        if (id.empty()) return {{"ok", false}};
        Viewer *free_slot = nullptr;
        for (auto &v : viewers_) {
            if (v.until.load() <= now_s()) {
                if (!v.id.empty()) v.stop();
                if (!free_slot) free_slot = &v;
            } else if (v.id == id) {
                if (action == "renew") { v.until = now_s() + 30; return {{"ok", true}}; }
                if (action == "ice") {
                    v.until = now_s() + 30;
                    return v.rtc->add_ice(req.value("candidate", ""), req.value("mid", ""));
                }
                if (action != "close" && action != "offer") return {{"ok", false}};
                v.stop();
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
        auto gate = std::make_shared<soulsync_stream::RefreshGate>();
        auto res = free_slot->rtc->handle_offer(req.value("sdp", ""), "offer",
                                                req.value("ice_servers", json::array()), pr, false, kind(), gate);
        if (res.value("ok", false)) {
            if (!free_slot->video.start([free_slot, gate](const soulsync_stream::Frame &f) {
                    free_slot->rtc->send_video(f.number, f.data.data(), f.data.size(), f.pts, f.hevc, f.whole, gate.get());
                }, [free_slot] { free_slot->rtc->request_viewer_refresh(); }, gate) ||
                !free_slot->audio.start([free_slot](const soulsync_stream::ViewerAudio::Packet &p) {
                    free_slot->rtc->send_opus(p.data.data(), p.data.size(), p.pts);
                })) {
                free_slot->stop();
                return {{"ok", false}};
            }
            free_slot->id = id;
            free_slot->until = now_s() + 30;
        }
        else free_slot->rtc->close();
        return res;
    }

    void close() {
        for (auto &v : viewers_) v.stop();
        driver_.close();
    }

private:
    JoinBuffer join_;
    WebRtcOut driver_;
    BridgeStats &stats_;
    mutable std::mutex kind_mu_;
    StreamKind kind_;
    StereoMix mixer_;  // only the sound's own thread uses it
    PictureClock clock_;  // and this one the pictures'
    std::array<Viewer, 8> viewers_;
};

// ── Upstream bridge backend (Moonlight/Sunshine) ──────────────────────────

// its library's own lines: they went to stdout, between the answers the
// server reads there
static void library_says(const char *format, ...) {
    va_list args;
    va_start(args, format);
    std::vfprintf(stderr, format, args);
    va_end(args);
}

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
    bool prefer_hevc = false;
    bool hdr = false;
    int audio_channels = 2;
    int pad_kind = 0;  // what the player holds, when that's known already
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
    bool hdr = false;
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
        if (stats_.upstream_connected.load() && keyframes_.ask(now_ms())) ask_upstream();
    }

    // with every frame: the request that came too soon after another
    void keyframe_if_due() {
        if (keyframes_.due(now_ms())) ask_upstream();
    }

    void ask_upstream() {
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

    // before the first start: what the player holds, so the PC has it right at once
    void expect_pad(int kind) { pads_.expect(pad_kind(kind)); }

#ifdef SOULSYNC_WITH_MOONLIGHT
    static void plug_into_pc(int pad, uint16_t mask, uint8_t kind) {
        uint16_t can = LI_CCAP_ANALOG_TRIGGERS | LI_CCAP_RUMBLE;
        // one that's heard and spoken to in full: its touchpad and its light are there too
        if (kind & PAD_MOTION) can |= LI_CCAP_ACCEL | LI_CCAP_GYRO | LI_CCAP_TOUCHPAD | LI_CCAP_RGB_LED;
        LiSendControllerArrivalEvent(static_cast<uint8_t>(pad), mask, kind ? LI_CTYPE_PS : LI_CTYPE_XBOX,
                                     0xFFFF | (kind ? TOUCHPAD_FLAG : 0), can);
    }
    static void unplug_from_pc(int pad, uint16_t mask) {
        // with a button none of ours has: the library makes one message of two that wait with
        // the same buttons, so the next arrival swallowed this one and the PC never heard of it
        LiSendMultiControllerEvent(static_cast<uint8_t>(pad), mask, PADDLE4_FLAG, 0, 0, 0, 0, 0, 0);
        if (pad != 0 || !s_active_) return;
        // the next one is asked anew
        s_active_->pc_wants_gyro_.store(false);
        s_active_->pc_wants_accel_.store(false);
    }
#endif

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
        pc_wants_gyro_.store(false);
        pc_wants_accel_.store(false);
        light_.store(-1);
        triggers_ = {};
        audio_samples_per_frame_.store(240u);  // Moonlight default 5 ms at 48 kHz
        set_video(false, false);
        out_.set_sound(SoundLayout{});
        out_.start_over();
        last_frame_ = 0;
        // a PC sends a whole picture as soon as it's asked: the start is only
        // worth sending again while it's a short one
        out_.join_within(400, opt.bitrate_kbps, 120);
        {
            std::lock_guard<std::mutex> slk(chiaki_state_mu_);
            quit_reason_.clear();
            quit_reason_detail_.clear();
            quit_reason_code_.clear();
        }

        LiSetLoggingCallback(library_says);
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
        // the library makes the packets smaller for a PC that isn't in this
        // network (over a VPN they'd be cut in two). where the player is says
        // nothing about that way
        scfg.packetSize = 1392;
        scfg.streamingRemotely = STREAM_CFG_AUTO;
        scfg.audioConfiguration = opt.audio_channels >= 8   ? AUDIO_CONFIGURATION_71_SURROUND
                                  : opt.audio_channels >= 6 ? AUDIO_CONFIGURATION_51_SURROUND
                                                            : AUDIO_CONFIGURATION_STEREO;
        scfg.colorSpace = COLORSPACE_REC_709;
        scfg.supportedVideoFormats = VIDEO_FORMAT_H264;
        if (opt.prefer_hevc) scfg.supportedVideoFormats |= VIDEO_FORMAT_H265;
        // the PC's screen in HDR comes as it is, one that isn't in 10 bits
        if (opt.prefer_hevc && opt.hdr) scfg.supportedVideoFormats |= VIDEO_FORMAT_H265_MAIN10;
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
            if (s_active_)
                s_active_->set_video((videoFormat & VIDEO_FORMAT_MASK_H265) != 0,
                                     (videoFormat & VIDEO_FORMAT_MASK_10BIT) != 0);
            return 0;
        };
        vcb.submitDecodeUnit = [](PDECODE_UNIT du) -> int {
            if (!s_active_ || !du) return DR_OK;
            auto &buf = s_active_->frame_;  // one thread, one frame at a time
            const bool is_hevc = s_active_->upstream_hevc_.load();
            const bool whole = du->frameType == FRAME_TYPE_IDR;
            if (du->fullLength <= 0) return DR_OK;
            const uint32_t rtp_ts = du->rtpTimestamp != 0u
                                        ? du->rtpTimestamp
                                        : static_cast<uint32_t>(du->presentationTimeUs * 90 / 1000);
            forward_picture(du->bufferList, static_cast<size_t>(du->fullLength), whole && is_hevc, buf,
                [](std::vector<uint8_t> &picture) { s_active_->add_hdr_info(picture); },
                [=](const uint8_t *data, size_t size) {
                    s_active_->out_.send_video(data, size, rtp_ts, is_hevc, whole);
                });
            auto &stats = s_active_->stats_;
            if (s_active_->last_frame_ > 0 && du->frameNumber > s_active_->last_frame_ + 1)
                stats.upstream_frames_lost += static_cast<uint64_t>(du->frameNumber - s_active_->last_frame_ - 1);
            s_active_->last_frame_ = du->frameNumber;
            if (const int took = du->frameHostProcessingLatency; took > 0) {
                const int was = stats.host_latency_tenths.load();
                stats.host_latency_tenths.store(was == 0 ? took : (was * 15 + took + 8) / 16);
            }
            s_active_->keyframe_if_due();
            return DR_OK;
        };

        AUDIO_RENDERER_CALLBACKS acb{};
        LiInitializeAudioCallbacks(&acb);
        acb.capabilities = CAPABILITY_DIRECT_SUBMIT | CAPABILITY_SUPPORTS_ARBITRARY_AUDIO_DURATION;
        acb.init = [](int, const POPUS_MULTISTREAM_CONFIGURATION opusConfig, void *, int) -> int {
            if (!s_active_ || !opusConfig) return 0;
            if (opusConfig->samplesPerFrame > 0)
                s_active_->audio_samples_per_frame_.store(static_cast<uint32_t>(opusConfig->samplesPerFrame));
            SoundLayout sound;
            sound.channels = opusConfig->channelCount;
            sound.streams = opusConfig->streams;
            sound.coupled = opusConfig->coupledStreams;
            for (size_t i = 0; i < sound.mapping.size(); ++i) sound.mapping[i] = opusConfig->mapping[i];
            s_active_->out_.set_sound(sound);
            return 0;
        };
        acb.decodeAndPlaySample = [](char *data, int len) {
            if (!s_active_) return;
            if (!data || len <= 0) {  // one that got lost on the way here
                s_active_->sound_clock_.lost(s_active_->audio_samples_per_frame_.load());
                return;
            }
            s_active_->send_sound(reinterpret_cast<const uint8_t *>(data), static_cast<size_t>(len));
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
                s_active_->pads_.begin(plug_into_pc);
            }
        };
        // the PC says when it has a use for how a controller is turned and held
        cl.setMotionEventState = [](uint16_t pad, uint8_t what, uint16_t rate_hz) {
            if (!s_active_ || pad != 0) return;
            if (what == LI_MOTION_TYPE_GYRO) s_active_->pc_wants_gyro_.store(rate_hz > 0);
            if (what == LI_MOTION_TYPE_ACCEL) s_active_->pc_wants_accel_.store(rate_hz > 0);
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
            if (!s_active_ || controllerNumber > 3) return;
            s_active_->stats_.rumble_events++;
            s_active_->out_.send_driver_json({
                {"type", "rumble"},
                {"slot", static_cast<int>(controllerNumber) + 1},
                {"strong", static_cast<double>(lowFreqMotor) / 65535.0},
                {"weak", static_cast<double>(highFreqMotor) / 65535.0},
                {"left", static_cast<int>(lowFreqMotor >> 8)},
                {"right", static_cast<int>(highFreqMotor >> 8)},
                {"source", "moonlight"},
            });
        };

        cl.setControllerLED = [](uint16_t pad, uint8_t r, uint8_t g, uint8_t b) {
            if (s_active_ && pad == 0) s_active_->light(r, g, b);
        };

        // Sunshine on Linux makes a whole DualSense, whose triggers a game can stiffen
        cl.setAdaptiveTriggers = [](uint16_t pad, uint8_t which, uint8_t type_left, uint8_t type_right, uint8_t *left,
                                    uint8_t *right) {
            if (s_active_ && pad == 0) s_active_->triggers(which, type_left, type_right, left, right);
        };

        cl.setHdrMode = [](bool on) {
            if (s_active_) s_active_->pc_hdr(on);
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
        {
            std::lock_guard<std::mutex> lk(net_mu_);
            network_.start_over();
        }
        out_.set_net_cb([this](NetworkWatch::Second s) { note_network(s); });
        out_.set_pad_gone_cb([this](int slot) {
            // a player who left takes their controller out of the PC
            pads_.gone(slot - 1, unplug_from_pc);
        });
        out_.set_motion_cb([this](const std::array<float, 3> &gyro, const std::array<float, 3> &accel,
                                  const std::array<float, 4> &) {
            // rad/s and g here, degrees a second and m/s2 there. the axes are the same
            const auto say = [](uint8_t what, const std::array<float, 3> &v, float by) {
                if (std::isfinite(v[0]) && std::isfinite(v[1]) && std::isfinite(v[2]))
                    LiSendControllerMotionEvent(0, what, v[0] * by, v[1] * by, v[2] * by);
            };
            if (pc_wants_gyro_.load()) say(LI_MOTION_TYPE_GYRO, gyro, 57.29578f);
            if (pc_wants_accel_.load()) say(LI_MOTION_TYPE_ACCEL, accel, 9.80665f);
        });
        out_.set_touchpad_cb([](const std::string &action, int finger, uint16_t x, uint16_t y, bool) {
            if (action == "click") return;  // comes with the buttons
            const uint8_t what = action == "down"   ? LI_TOUCH_EVENT_DOWN
                                 : action == "move" ? LI_TOUCH_EVENT_MOVE
                                 : action == "up"   ? LI_TOUCH_EVENT_UP
                                                    : LI_TOUCH_EVENT_CANCEL;
            const bool on_it = what == LI_TOUCH_EVENT_DOWN || what == LI_TOUCH_EVENT_MOVE;
            LiSendControllerTouchEvent(0, what, static_cast<uint32_t>(finger), x / 1921.0f, y / 943.0f, on_it ? 1.0f : 0.0f);
        });
        out_.set_input_cb([this](int slot, uint32_t buttons, const std::array<int16_t, 4> &axes, uint8_t l2,
                                 uint8_t r2, uint8_t kind) {
            const auto pad = static_cast<uint8_t>(slot - 1);
            // a second player's controller is plugged into the PC with its first press
            const auto now = pads_.use(pad, kind, unplug_from_pc, plug_into_pc);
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
            if (buttons & BIT_TOUCHPAD) btn |= now.kind ? TOUCHPAD_FLAG : MISC_FLAG;
            // up is the other way round on a PC; -(-32768) is no 16-bit number
            const auto up = [](int16_t v) { return static_cast<short>(std::min(32767, -static_cast<int>(v))); };
            LiSendMultiControllerEvent(pad, now.mask, btn, l2, r2, axes[0], up(axes[1]), axes[2], up(axes[3]));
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
        sound_clock_ = {};
        audio_samples_per_frame_.store(480u);  // PlayStation Remote Play default 10 ms at 48 kHz
        console_clock_.reset(opt.fps);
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
        const bool use_hdr = use_hevc && opt.hdr;
        set_video(use_hevc, use_hdr);
        hdr_on_.store(use_hdr);
        out_.set_sound(SoundLayout{});
        // the console takes a second for another whole picture
        out_.join_within(1500, opt.bitrate_kbps, 300);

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
        ci.video_profile.codec = use_hdr ? CHIAKI_CODEC_H265_HDR : use_hevc ? CHIAKI_CODEC_H265 : CHIAKI_CODEC_H264;
        ci.video_profile_auto_downgrade = true;
        ci.enable_keyboard = false;
        ci.enable_dualsense = opt.is_ps5;
        ci.audio_video_disabled = CHIAKI_NONE_DISABLED;
        ci.auto_regist = false;
        ci.holepunch_session = nullptr;
        ci.rudp_sock = nullptr;
        // Match chiaki-ng's GetPacketLossReportedMax default. Zero masks
        // all upstream losses in chiaki_congestion_control_start.
        ci.packet_loss_max = 0.05;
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
        out_.set_input_cb([this](int slot, uint32_t buttons, const std::array<int16_t, 4> &axes, uint8_t l2,
                                 uint8_t r2, uint8_t) {
            std::lock_guard<std::mutex> clk(chiaki_ctrl_mu_);
            if (!chiaki_active_.load() || slot != 1) return;  // Remote Play has one controller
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
        out_.set_touchpad_cb([this, ps5 = opt.is_ps5](const std::string &action, int pointer_id, uint16_t x, uint16_t y,
                                                      bool pressed) {
            if (ps5) std::tie(x, y) = on_a_ps5(x, y);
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
        light_.store(-1);
        out_.set_net_cb([this](NetworkWatch::Second s) { note_network(s); });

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
            out_.set_net_cb(nullptr);
            {
                std::lock_guard<std::mutex> clk(chiaki_ctrl_mu_);
                chiaki_active_.store(false);
                kind_.clear();
            }
            chiaki_session_fini(&chiaki_session_);
            err = std::string("chiaki_session_start failed: ") + chiaki_error_string(rc);
            return false;
        }

        // until it's connected, or the console says no ("Remote Play is
        // already in use", a passcode). saying "ready" before that left the
        // player with a black screen
        bool refused = false;
        std::string q_reason;
        std::string q_detail;
        std::string q_code;
        {
            std::unique_lock<std::mutex> slk(chiaki_state_mu_);
            chiaki_state_cv_.wait_for(slk, std::chrono::milliseconds(kConsoleConnectMs), [&]() {
                return chiaki_connected_ || chiaki_quit_;
            });
            refused = !chiaki_connected_;
            if (refused && !chiaki_quit_ && quit_reason_code_.empty()) {
                quit_reason_ = "The PlayStation didn't answer in time.";
                quit_reason_code_ = "console_timeout";
            }
            q_reason = quit_reason_;
            q_detail = quit_reason_detail_;
            q_code = quit_reason_code_;
        }
        if (refused) {
            stop();
            {
                // stopping it says "stopped", which isn't why
                std::lock_guard<std::mutex> slk(chiaki_state_mu_);
                quit_reason_ = q_reason;
                quit_reason_detail_ = q_detail;
                quit_reason_code_ = q_code;
            }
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
    // whether the picture is an HDR one at the moment
    bool hdr() const { return upstream_ten_bit_.load() && hdr_on_.load(); }
    uint32_t audio_samples_per_frame() const { return audio_samples_per_frame_.load(); }

    // the console goes to rest mode, and the stream ends with it
    bool rest(std::string &err) {
#ifdef SOULSYNC_WITH_CHIAKI
        if (kind_ == "chiaki") {
            std::lock_guard<std::mutex> clk(chiaki_ctrl_mu_);
            if (chiaki_active_.load() && stats_.upstream_connected.load()) {
                const ChiakiErrorCode rc = chiaki_session_goto_bed(&chiaki_session_);
                if (rc == CHIAKI_ERR_SUCCESS) return true;
                err = chiaki_error_string(rc);
                return false;
            }
            err = "The stream isn't connected.";
            return false;
        }
#endif
        err = "Only a PlayStation has a rest mode.";
        return false;
    }

    // the way to the PC or console and back, in ms (0: not known)
    double upstream_rtt_ms() {
#ifdef SOULSYNC_WITH_MOONLIGHT
        if (kind_ == "moonlight") {
            uint32_t rtt = 0, spread = 0;
            return stats_.upstream_connected.load() && LiGetEstimatedRttInfo(&rtt, &spread) ? rtt : 0.0;
        }
#endif
#ifdef SOULSYNC_WITH_CHIAKI
        if (kind_ == "chiaki" && stats_.upstream_connected.load())
            return static_cast<double>(chiaki_session_.rtt_us) / 1000.0;  // measured as it connected
#endif
        return 0.0;
    }

    void get_quit_status(std::string &reason, std::string &detail, std::string &code) const {
        std::lock_guard<std::mutex> slk(chiaki_state_mu_);
        reason = quit_reason_;
        detail = quit_reason_detail_;
        code = quit_reason_code_;
    }

    void stop() {
        out_.let_go();
        out_.set_input_cb(nullptr);
        out_.set_pad_gone_cb(nullptr);
        out_.set_mouse_cb(nullptr);
        out_.set_keyboard_cb(nullptr);
        out_.set_touchpad_cb(nullptr);
        out_.set_motion_cb(nullptr);
        out_.set_keyframe_cb(nullptr);
        out_.set_net_cb(nullptr);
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

    // the server wants to hear when the network doesn't carry the stream
    void say_too_much() { says_too_much_ = true; }

    // it came back smaller: the player is told, more than once, because what's
    // said on that channel can get lost
    void eased(int was, int height, int kbps) {
        std::lock_guard<std::mutex> lk(net_mu_);
        eased_ = {{"type", "eased"}, {"n", ++times_eased_}, {"was", was}, {"height", height}, {"kbps", kbps}};
        say_eased_ = 4;
    }

private:
    // the color a game gives the controller's light. said again once a second: a
    // message can get lost, and whoever connects later never heard it
    void light(uint8_t r, uint8_t g, uint8_t b) {
        light_.store(r << 16 | g << 8 | b);
        say_light();
    }
    void say_light() {
        const int c = light_.load();
        if (c >= 0) out_.send_driver_json({{"type", "light"}, {"r", c >> 16}, {"g", c >> 8 & 0xFF}, {"b", c & 0xFF}});
    }
    std::atomic<int> light_{-1};  // -1: no game said

    // only ever from the one thread its host's words come on
    void triggers(uint8_t which, uint8_t type_left, uint8_t type_right, const uint8_t *left, const uint8_t *right) {
        stats_.trigger_effect_events++;
        triggers_.change(which, type_left, type_right, left, right);
        out_.send_driver_json({
            {"type", "trigger_effects"},
            {"type_left", triggers_.type_left},
            {"type_right", triggers_.type_right},
            {"left", triggers_.left},
            {"right", triggers_.right},
        });
    }
    TriggerEffects triggers_;

    // the player's last second, once a second
    void note_network(NetworkWatch::Second s) {
        say_light();
        const int64_t now = now_ms();
        const uint64_t bytes = stats_.video_bytes.load();
        const uint64_t asked = stats_.pictures_asked.load();
        const uint64_t missing = stats_.upstream_frames_lost.load();
        NetworkWatch::Verdict v;
        json news;
        {
            std::lock_guard<std::mutex> lk(net_mu_);
            // Reports travel unordered. Bursts must not count as seconds.
            if (net_at_ > 0 && now - net_at_ < 500) return;
            if (net_at_ > 0 && now - net_at_ > 3000) network_.start_over();
            if (net_at_ > 0 && now > net_at_)
                s.sent_kbps = static_cast<int>(static_cast<int64_t>(bytes - net_bytes_) * 8 / (now - net_at_));
            s.asked = static_cast<int>(asked - net_asked_);
            s.missing = static_cast<int>(missing - net_missing_);
            net_at_ = now;
            net_bytes_ = bytes;
            net_asked_ = asked;
            net_missing_ = missing;
            v = network_.note(s);
            if (say_eased_ > 0) {
                --say_eased_;
                news = eased_;
            }
        }
        if (!news.is_null()) out_.send_driver_json(news);
        if (v.stable && says_too_much_) say({{"event", "stable"}});
        if (v.too_much && says_too_much_)
            say({{"event", "too_much"}, {"got_kbps", v.got_kbps}, {"sent_kbps", v.sent_kbps}});
    }
    std::mutex net_mu_;
    NetworkWatch network_;
    bool says_too_much_ = false;
    int64_t net_at_ = 0;
    uint64_t net_bytes_ = 0;
    uint64_t net_asked_ = 0;
    uint64_t net_missing_ = 0;
    json eased_;
    int times_eased_ = 0;
    int say_eased_ = 0;
    // the first one takes a moment to come out of rest mode, and a console
    // that lost a request is asked once more
    static constexpr int kConsoleConnectMs = 12000;

    void set_video(bool hevc, bool ten_bit) {
        upstream_hevc_.store(hevc);
        upstream_ten_bit_.store(hevc && ten_bit);
        out_.set_video(hevc, ten_bit);
    }

    void send_sound(const uint8_t *data, size_t size) {
        const uint32_t samples = opus_packet_samples_48k(data, size, audio_samples_per_frame_.load());
        out_.send_opus(data, size, sound_clock_.packet(samples, now_ms()));
    }

#ifdef SOULSYNC_WITH_MOONLIGHT
    // the PC's screen went to HDR or back, and what it can show
    void pc_hdr(bool on) {
        std::vector<uint8_t> nal;
        SS_HDR_METADATA m{};
        if (on && LiGetHdrMetadata(&m)) {
            HdrInfo info;
            for (size_t i = 0; i < 3; ++i) {
                info.rgb[i * 2] = m.displayPrimaries[i].x;
                info.rgb[i * 2 + 1] = m.displayPrimaries[i].y;
            }
            info.white = {m.whitePoint.x, m.whitePoint.y};
            info.max_nits = m.maxDisplayLuminance;
            info.min_nits_10000 = m.minDisplayLuminance;
            info.max_content = m.maxContentLightLevel;
            info.max_average = m.maxFrameAverageLightLevel;
            if (info.known()) nal = hdr_info_nal(info);
        }
        {
            std::lock_guard<std::mutex> lk(hdr_mu_);
            hdr_nal_ = std::move(nal);
        }
        std::cerr << "[bridge] the PC's screen is in " << (on ? "HDR" : "SDR") << "\n";
        // the pictures that say so start with a whole one
        if (hdr_on_.exchange(on) != on) request_idr();
    }

    void add_hdr_info(std::vector<uint8_t> &frame) {
        if (!hdr()) return;
        std::lock_guard<std::mutex> lk(hdr_mu_);
        if (hdr_nal_.empty()) return;
        const AnnexBScan scan = scan_annexb(frame.data(), frame.size(), true);
        if (!scan.has_vcl || scan.has_hdr_info) return;
        frame.insert(frame.begin() + static_cast<std::ptrdiff_t>(scan.vcl_at), hdr_nal_.begin(), hdr_nal_.end());
    }
    std::mutex hdr_mu_;
    std::vector<uint8_t> hdr_nal_;
#endif

#ifdef SOULSYNC_WITH_CHIAKI
    static void chiaki_event_trampoline(ChiakiEvent *event, void *user) {
        if (!event || !user) return;
        static_cast<UpstreamSession *>(user)->on_chiaki_event(event);
    }

    static bool chiaki_video_trampoline(uint8_t *buf, size_t buf_size, int32_t frames_lost,
                                        bool frame_recovered, void *user) {
        (void)frame_recovered;
        if (!buf || buf_size == 0 || !user) return true;
        auto *self = static_cast<UpstreamSession *>(user);
        if (frames_lost > 0) self->stats_.upstream_frames_lost += static_cast<uint64_t>(frames_lost);
        self->keyframe_if_due();
        return self->on_chiaki_video(buf, buf_size, frames_lost);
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
        self->send_sound(buf, buf_size);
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
            triggers(TriggerEffects::kLeft | TriggerEffects::kRight, event->trigger_effects.type_left,
                     event->trigger_effects.type_right, event->trigger_effects.left, event->trigger_effects.right);
        } else if (event->type == CHIAKI_EVENT_MOTION_RESET) {
            out_.send_driver_json({{"type", "motion_reset"}});
        } else if (event->type == CHIAKI_EVENT_LED_COLOR) {
            light(event->led_state[0], event->led_state[1], event->led_state[2]);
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

    bool on_chiaki_video(const uint8_t *buf, size_t buf_size, int32_t frames_lost) {
        const bool is_hevc = upstream_hevc_.load();
        const AnnexBScan scan = scan_annexb(buf, buf_size, is_hevc);
        if (scan.has_param_sets && !scan.has_vcl) {
            // chiaki delivers SPS/PPS(/VPS) in profile->header on start and adaptive profile switch.
            // Cache it so every IDR (including late-joining WebRTC peers & spectators) gets it in-band.
            std::lock_guard<std::mutex> hlk(chiaki_header_mu_);
            chiaki_video_header_.assign(buf, buf + buf_size);
            return true;
        }
        const auto now = std::chrono::steady_clock::now().time_since_epoch();
        const uint32_t pts = console_clock_.at(
            std::chrono::duration_cast<std::chrono::microseconds>(now).count(), frames_lost);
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
                out_.send_video(combined.data(), combined.size(), pts, is_hevc, true);
                return true;
            }
        }
        out_.send_video(buf, buf_size, pts, is_hevc, scan.is_idr);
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
    SoundClock sound_clock_;  // only the sound's own thread uses it
    std::atomic<uint32_t> audio_samples_per_frame_{240u};
    std::atomic<bool> upstream_hevc_{false};
    std::atomic<bool> upstream_ten_bit_{false};
    std::atomic<bool> hdr_on_{false};
    KeyframeGate keyframes_;
    std::vector<uint8_t> frame_;
    int last_frame_ = 0;
    PcPads pads_;  // the controllers the PC has
    std::atomic<bool> pc_wants_gyro_{false};
    std::atomic<bool> pc_wants_accel_{false};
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
    ConsolePictureClock console_clock_;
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
    // the keys come over stdin, never where any user of the machine can read them
    caps["secrets_stdin"] = true;
    // controllers 2 to 4 (a PC's)
    caps["pads"] = 4;
    // a PlayStation controller is one on a PC too, for games that show its buttons
    caps["pad_kinds"] = caps["moonlight"];
    // HEVC Main 10: a PS5's HDR and a PC's
    caps["hdr"] = caps["hevc"];
    // a PC's sound in 5.1 and 7.1. without libopus nobody with two speakers
    // would hear any of it
#ifdef SOULSYNC_WITH_OPUS
    caps["surround"] = caps["moonlight"];
#else
    caps["surround"] = false;
#endif
    // a PlayStation can be put to rest mode
    caps["rest"] = caps["chiaki"];
    // a PC's stream that's too much for the network can come back smaller,
    // without the player starting over
    caps["eases"] = caps["moonlight"];
    // Chiaki-only builds can report congestion for the next launch too.
    caps["network_events"] = caps["moonlight"].get<bool>() || caps["chiaki"].get<bool>();
    return {{"caps", caps}};
}

}  // namespace soulsync_bridge

int main(int argc, char **argv) {
    std::string kind;
    soulsync_bridge::MoonlightOptions ml;
    soulsync_bridge::ChiakiOptions ch;
    bool secrets_stdin = false;
    bool events = false;
    bool bad_args = false;

    try {
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        auto next = [&]() -> std::string { return (i + 1 < argc) ? std::string(argv[++i]) : std::string(); };
        if (a == "--caps") {
            soulsync_bridge::say(soulsync_bridge::caps_json());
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
        else if (a == "--prefer-hevc") ml.prefer_hevc = true;
        else if (a == "--hdr") ml.hdr = true;
        else if (a == "--audio-channels") ml.audio_channels = std::stoi(next());
        else if (a == "--pad-kind") ml.pad_kind = std::stoi(next());
        else if (a == "--rp-key") ch.rp_key_hex = next();
        else if (a == "--regist-key") ch.regist_key = next();
        else if (a == "--psn-account-id") ch.psn_account_id_b64 = next();
        else if (a == "--login-pin") ch.login_pin = next();
        else if (a == "--ps4") ch.is_ps5 = false;
        else if (a == "--secrets-stdin") secrets_stdin = true;
        else if (a == "--events") events = true;
    }
    if (secrets_stdin) {
        std::string first;
        std::getline(std::cin, first);
        const json s = json::parse(first);
        ml.rikey_hex = s.value("rikey", ml.rikey_hex);
        ml.rikeyid = s.value("rikeyid", ml.rikeyid);
        ml.rtsp_url = s.value("rtsp_url", ml.rtsp_url);
        ch.rp_key_hex = s.value("rp_key", ch.rp_key_hex);
        ch.regist_key = s.value("regist_key", ch.regist_key);
        ch.psn_account_id_b64 = s.value("psn_account_id", ch.psn_account_id_b64);
        ch.login_pin = s.value("login_pin", ch.login_pin);
    }
    } catch (const std::exception &) {
        bad_args = true;
    }
    ch.host = ml.host;
    ch.width = ml.width;
    ch.height = ml.height;
    ch.fps = ml.fps;
    ch.bitrate_kbps = ml.bitrate_kbps;
    ch.prefer_hevc = ml.prefer_hevc;
    ch.hdr = ml.hdr;

    soulsync_bridge::BridgeStats stats;
    soulsync_bridge::BridgePeers peers(stats);
    soulsync_bridge::UpstreamSession upstream(peers, stats);
    if (events) upstream.say_too_much();
    std::string err;
    bool started = false;
    if (bad_args) {
        err = "The bridge was started with values it can't read.";
    } else if (kind == "moonlight") {
        upstream.expect_pad(ml.pad_kind);
        started = upstream.start_moonlight(ml, err);
    } else if (kind == "chiaki") {
        started = upstream.start_chiaki(ch, err);
    } else {
        err = "Unknown --kind (expected moonlight or chiaki).";
    }

    std::string init_q_reason, init_q_detail, init_q_code;
    upstream.get_quit_status(init_q_reason, init_q_detail, init_q_code);
    const soulsync_bridge::StreamKind got = peers.kind();
    soulsync_bridge::say({
        {"ready", started},
        {"kind", kind},
        {"video_codec", got.hevc ? "hevc" : "h264"},
        // what a player's offer has to say to be sent this stream
        {"hdr", got.ten_bit},
        {"sound",
         {{"channels", got.sound.channels},
          {"streams", got.sound.streams},
          {"coupled", got.sound.coupled},
          {"mapping", got.sound.mapped()}}},
        {"error", err},
        {"quit_reason", init_q_reason},
        {"quit_reason_detail", init_q_detail},
        {"quit_reason_code", init_q_code},
    });

    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;
        json req;
        try {
            req = json::parse(line);
        } catch (...) {
            soulsync_bridge::say({{"ok", false}, {"error", "invalid json"}});
            continue;
        }
        // a request with a word where a number belongs ended the stream with it
        try {
        const std::string cmd = req.value("cmd", "");
        if (cmd == "stop") {
            upstream.stop();
            peers.close();
            soulsync_bridge::say({{"ok", true}});
            break;
        }
        if (cmd == "webrtc_offer") {
            std::pair<uint16_t, uint16_t> pr{0, 0};
            if (req.contains("port_range") && req["port_range"].is_array() && req["port_range"].size() == 2) {
                pr = {static_cast<uint16_t>(req["port_range"][0].get<int>()),
                      static_cast<uint16_t>(req["port_range"][1].get<int>())};
            }
            auto ans = peers.driver().handle_offer(req.value("sdp", ""), req.value("type", "offer"),
                                                   req.value("ice_servers", json::array()), pr, true, peers.kind());
            soulsync_bridge::say(ans);
        } else if (cmd == "rest") {
            std::string why;
            const bool ok = upstream.rest(why);
            soulsync_bridge::say({{"ok", ok}, {"error", why}});
        } else if (cmd == "pause") {
            // the PC has to be done with this one before it's asked for the next
            const bool pc = kind == "moonlight";
            if (pc) upstream.stop();
            soulsync_bridge::say({{"ok", pc}, {"error", pc ? "" : "Only a PC's stream can come back smaller."}});
        } else if (cmd == "again") {
            const int lines = ml.height;
            ml.width = req.value("width", ml.width);
            ml.height = req.value("height", ml.height);
            ml.bitrate_kbps = req.value("bitrate_kbps", ml.bitrate_kbps);
            ml.rikey_hex = req.value("rikey", ml.rikey_hex);
            ml.rikeyid = req.value("rikeyid", ml.rikeyid);
            ml.rtsp_url = req.value("rtsp_url", ml.rtsp_url);
            const soulsync_bridge::StreamKind was = peers.kind();
            std::string why;
            upstream.stop();
            const bool ok = kind == "moonlight" && upstream.start_moonlight(ml, why);
            const soulsync_bridge::StreamKind is = peers.kind();
            // the player asked for what it was. something else, and it has to ask again
            const bool same = is.hevc == was.hevc && is.ten_bit == was.ten_bit &&
                              is.sound.channels == was.sound.channels;
            if (ok && !same) peers.close();
            if (ok) upstream.eased(lines, ml.height, ml.bitrate_kbps);
            soulsync_bridge::say({{"ok", ok}, {"error", why}, {"same", same}});
        } else if (cmd == "webrtc_ice") {
            auto ans = peers.driver().add_ice(req.value("candidate", ""), req.value("mid", ""));
            soulsync_bridge::say(ans);
        } else if (cmd == "watch_rtc") {
            auto ans = peers.watch_rpc(req);
            soulsync_bridge::say(ans);
        } else if (cmd == "stats") {
            std::string q_reason, q_detail, q_code;
            upstream.get_quit_status(q_reason, q_detail, q_code);
            soulsync_bridge::say({
                {"ok", true},
                {"kind", kind},
                {"video_codec", upstream.upstream_is_hevc() ? "hevc" : "h264"},
                {"hdr", upstream.hdr()},
                {"audio_channels", peers.kind().sound.channels},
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
                {"video_bytes", stats.video_bytes.load()},
                {"upstream_frames_lost", stats.upstream_frames_lost.load()},
                {"upstream_rtt_ms", upstream.upstream_rtt_ms()},
                {"host_latency_ms", stats.host_latency_tenths.load() / 10.0},
                {"quit_reason", q_reason},
                {"quit_reason_detail", q_detail},
                {"quit_reason_code", q_code},
            });
        } else {
            soulsync_bridge::say({{"ok", false}, {"error", "unknown cmd"}});
        }
        } catch (const std::exception &ex) {
            soulsync_bridge::say({{"ok", false}, {"error", std::string("bad request: ") + ex.what()}});
        }
    }
    upstream.stop();
    peers.close();
    return 0;
}
