/* SoulSync Remote Game Streaming Bridge (`soulsync-remote-bridge`).
 *
 * Translates PC/Steam (Sunshine/Apollo via moonlight-common-c) and PlayStation 5/4
 * (Remote Play via libchiaki) streams directly into SoulSync's WebRTC pipeline
 * (libdatachannel H.264 Annex-B RTP + 48 kHz Opus RTP + unreliable "soulsync-input"
 * DataChannel) with ZERO server-side video re-encoding!
 *
 * Speaks the exact same NDJSON-RPC stdin/stdout protocol as `soulsync-emu-host`:
 *   --caps
 *   {"cmd":"webrtc_offer","sdp":...,"ice_servers":[...],"port_range":[a,b]}
 *   {"cmd":"webrtc_ice","candidate":...,"mid":...}
 *   {"cmd":"input","slot":1,"buttons_mask":...,"axes":[lx,ly,rx,ry],"seq":...}
 *   {"cmd":"stats"}
 *   {"cmd":"stop"}
 */

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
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

static constexpr uint8_t kVideoPayloadType = 96;
static constexpr uint8_t kAudioPayloadType = 111;
static constexpr uint32_t kVideoSsrc = 0x53535201u;
static constexpr uint32_t kAudioSsrc = 0x53535202u;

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
};

struct BridgeStats {
    std::atomic<uint64_t> video_frames{0};
    std::atomic<uint64_t> audio_packets{0};
    std::atomic<uint64_t> input_events{0};
    std::atomic<bool> upstream_connected{false};
    std::atomic<bool> webrtc_connected{false};
};

class WebRtcOut {
public:
    using InputCb = std::function<void(uint32_t buttons, const std::array<int16_t, 4> &axes)>;

    explicit WebRtcOut(BridgeStats &stats) : stats_(stats) {}
    ~WebRtcOut() { close(); }

    void set_input_cb(InputCb cb) {
        std::lock_guard<std::mutex> lk(mu_);
        input_cb_ = std::move(cb);
    }

    json handle_offer(const std::string &sdp, const std::string &type,
                      const json &ice_servers, std::pair<uint16_t, uint16_t> port_range,
                      bool allow_input = true) {
#ifndef SOULSYNC_WITH_WEBRTC
        (void)sdp; (void)type; (void)ice_servers; (void)port_range;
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
            stats_.webrtc_connected.store(st == rtc::PeerConnection::State::Connected);
        });
        if (allow_input) pc_->onDataChannel([this](std::shared_ptr<rtc::DataChannel> dc) {
            {
                std::lock_guard<std::mutex> dlk(mu_);
                input_dc_ = dc;
            }
            dc->onMessage([this](auto data) {
                if (!std::holds_alternative<std::string>(data)) return;
                try {
                    auto msg = json::parse(std::get<std::string>(data));
                    uint32_t buttons = msg.value("buttons_mask", 0u);
                    std::array<int16_t, 4> axes{0, 0, 0, 0};
                    if (msg.contains("axes") && msg["axes"].is_array()) {
                        for (size_t i = 0; i < 4 && i < msg["axes"].size(); ++i)
                            axes[i] = static_cast<int16_t>(std::clamp<int>(msg["axes"][i].get<int>(), -32767, 32767));
                    }
                    InputCb cb;
                    {
                        std::lock_guard<std::mutex> clk(mu_);
                        cb = input_cb_;
                    }
                    if (cb) {
                        stats_.input_events++;
                        cb(buttons, axes);
                    }
                } catch (...) {}
            });
        });

        rtc::Description::Video vdesc("video", rtc::Description::Direction::SendOnly);
        vdesc.addH264Codec(kVideoPayloadType, "profile-level-id=42e01f;packetization-mode=1;level-asymmetry-allowed=1");
        vdesc.addSSRC(kVideoSsrc, "soulsync-remote-v", "soulsync-remote");
        video_track_ = pc_->addTrack(vdesc);
        video_cfg_ = std::make_shared<rtc::RtpPacketizationConfig>(kVideoSsrc, "soulsync-remote-v", kVideoPayloadType, 90000);
        auto vpkt = std::make_shared<rtc::H264RtpPacketizer>(rtc::NalUnit::Separator::StartSequence, video_cfg_);
        video_track_->setMediaHandler(vpkt);

        rtc::Description::Audio adesc("audio", rtc::Description::Direction::SendOnly);
        adesc.addOpusCodec(kAudioPayloadType);
        adesc.addSSRC(kAudioSsrc, "soulsync-remote-a", "soulsync-remote");
        audio_track_ = pc_->addTrack(adesc);
        audio_cfg_ = std::make_shared<rtc::RtpPacketizationConfig>(kAudioSsrc, "soulsync-remote-a", kAudioPayloadType, 48000);
        auto apkt = std::make_shared<rtc::OpusRtpPacketizer>(audio_cfg_);
        audio_track_->setMediaHandler(apkt);

        lk.unlock();
        try {
            pc_->setRemoteDescription(rtc::Description(sdp, type));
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
        return {{"ok", true}, {"sdp", local.generateSdp()}, {"type", local.typeString()}};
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

    void send_h264(const uint8_t *data, size_t size, uint32_t pts_90k) {
#ifdef SOULSYNC_WITH_WEBRTC
        std::lock_guard<std::mutex> lk(mu_);
        if (!video_track_ || !video_track_->isOpen() || !video_cfg_) return;
        video_cfg_->timestamp = pts_90k;
        try {
            video_track_->send(reinterpret_cast<const std::byte *>(data), size);
            stats_.video_frames++;
        } catch (...) {}
#else
        (void)data; (void)size; (void)pts_90k;
#endif
    }

    void send_opus(const uint8_t *data, size_t size, uint32_t pts_48k) {
#ifdef SOULSYNC_WITH_WEBRTC
        std::lock_guard<std::mutex> lk(mu_);
        if (!audio_track_ || !audio_track_->isOpen() || !audio_cfg_) return;
        audio_cfg_->timestamp = pts_48k;
        try {
            audio_track_->send(reinterpret_cast<const std::byte *>(data), size);
            stats_.audio_packets++;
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
    void close_locked() {
#ifdef SOULSYNC_WITH_WEBRTC
        if (input_dc_) { input_dc_->close(); input_dc_.reset(); }
        if (video_track_) { video_track_->close(); video_track_.reset(); }
        if (audio_track_) { audio_track_->close(); audio_track_.reset(); }
        if (pc_) { pc_->close(); pc_.reset(); }
#endif
        stats_.webrtc_connected.store(false);
    }

    BridgeStats &stats_;
    std::mutex mu_;
    InputCb input_cb_;
#ifdef SOULSYNC_WITH_WEBRTC
    std::shared_ptr<rtc::PeerConnection> pc_;
    std::shared_ptr<rtc::Track> video_track_;
    std::shared_ptr<rtc::Track> audio_track_;
    std::shared_ptr<rtc::DataChannel> input_dc_;
    std::shared_ptr<rtc::RtpPacketizationConfig> video_cfg_;
    std::shared_ptr<rtc::RtpPacketizationConfig> audio_cfg_;
#endif
};

// Media-only spectator pool (no DataChannel, no co-op, no handoff) fanning out
// the same passthrough H.264 + Opus frames from UpstreamSession to viewers.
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
    explicit BridgePeers(BridgeStats &stats) : driver_(stats), stats_(stats) {
        for (auto &v : viewers_) v.rtc = std::make_unique<WebRtcOut>(stats_);
    }
    WebRtcOut &driver() { return driver_; }
    void set_input_cb(WebRtcOut::InputCb cb) { driver_.set_input_cb(std::move(cb)); }

    void send_h264(const uint8_t *data, size_t size, uint32_t pts_90k) {
        driver_.send_h264(data, size, pts_90k);
        const auto t = now_s();
        for (auto &v : viewers_) if (v.until.load() > t) v.rtc->send_h264(data, size, pts_90k);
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
                                                req.value("ice_servers", json::array()), pr, false);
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
    std::array<Viewer, 8> viewers_;
};

// ── Upstream bridge backends (Moonlight + Chiaki) ─────────────────────────

class UpstreamSession {
public:
    UpstreamSession(BridgePeers &out, BridgeStats &stats) : out_(out), stats_(stats) {}
    ~UpstreamSession() { stop(); }

    bool start_moonlight(const std::string &host, const std::string &rikey_hex, int rikeyid,
                         int width, int height, int fps, int bitrate_kbps, std::string &err) {
#ifndef SOULSYNC_WITH_MOONLIGHT
        (void)host; (void)rikey_hex; (void)rikeyid; (void)width; (void)height; (void)fps; (void)bitrate_kbps;
        err = "This remote bridge build does not include moonlight-common-c.";
        return false;
#else
        s_active_ = this;
        SERVER_INFORMATION sinfo{};
        LiInitializeServerInformation(&sinfo);
        sinfo.address = host.c_str();
        sinfo.serverInfoAppVersion = "7.1.431.0";
        sinfo.serverInfoGfeVersion = "3.23.0.74";

        STREAM_CONFIGURATION scfg{};
        LiInitializeStreamConfiguration(&scfg);
        scfg.width = width;
        scfg.height = height;
        scfg.fps = fps;
        scfg.bitrate = bitrate_kbps;
        scfg.packetSize = 1024;
        scfg.streamingRemotely = STREAM_CFG_AUTO;
        scfg.audioConfiguration = AUDIO_CONFIGURATION_STEREO;
        scfg.supportedVideoFormats = VIDEO_FORMAT_H264;
        if (rikey_hex.size() == 32) {
            for (size_t i = 0; i < 16; ++i) {
                scfg.remoteInputAesKey[i] = static_cast<char>(std::stoul(rikey_hex.substr(i * 2, 2), nullptr, 16));
            }
        }
        std::memcpy(scfg.remoteInputAesIv, &rikeyid, sizeof(int));

        DECODER_RENDERER_CALLBACKS vcb{};
        LiInitializeVideoCallbacks(&vcb);
        vcb.capabilities = CAPABILITY_DIRECT_SUBMIT;
        vcb.submitDecodeUnit = [](PDECODE_UNIT du) -> int {
            if (!s_active_ || !du) return DR_OK;
            std::vector<uint8_t> buf;
            buf.reserve(du->fullLength);
            for (PLENTRY e = du->bufferList; e != nullptr; e = e->next) {
                const auto *p = reinterpret_cast<const uint8_t *>(e->data);
                buf.insert(buf.end(), p, p + e->length);
            }
            s_active_->out_.send_h264(buf.data(), buf.size(), static_cast<uint32_t>(du->presentationTimeUs * 90 / 1000));
            return DR_OK;
        };

        AUDIO_RENDERER_CALLBACKS acb{};
        LiInitializeAudioCallbacks(&acb);
        acb.capabilities = CAPABILITY_DIRECT_SUBMIT;
        acb.decodeAndPlaySample = [](char *data, int len) {
            if (!s_active_ || !data || len <= 0) return;
            uint32_t pts = s_active_->audio_pts_.fetch_add(480);
            s_active_->out_.send_opus(reinterpret_cast<const uint8_t *>(data), static_cast<size_t>(len), pts);
        };

        CONNECTION_LISTENER_CALLBACKS cl{};
        LiInitializeConnectionCallbacks(&cl);
        cl.connectionStarted = []() { if (s_active_) s_active_->stats_.upstream_connected.store(true); };
        cl.connectionTerminated = [](int) { if (s_active_) s_active_->stats_.upstream_connected.store(false); };

        if (LiStartConnection(&sinfo, &scfg, &cl, &vcb, &acb, nullptr, 0, nullptr, 0) != 0) {
            err = "Moonlight LiStartConnection failed.";
            return false;
        }
        kind_ = "moonlight";
        out_.set_input_cb([](uint32_t buttons, const std::array<int16_t, 4> &axes) {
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
            unsigned char lt = (buttons & BIT_L2) ? 255 : 0;
            unsigned char rt = (buttons & BIT_R2) ? 255 : 0;
            LiSendMultiControllerEvent(0, 1, btn, lt, rt, axes[0], static_cast<short>(-axes[1]),
                                       axes[2], static_cast<short>(-axes[3]));
        });
        return true;
#endif
    }

    bool start_chiaki(const std::string &host, const std::string &rp_key_hex, const std::string &regist_key_hex,
                      bool is_ps5, int width, int height, int fps, int bitrate_kbps, std::string &err) {
#ifndef SOULSYNC_WITH_CHIAKI
        (void)host; (void)rp_key_hex; (void)regist_key_hex; (void)is_ps5;
        (void)width; (void)height; (void)fps; (void)bitrate_kbps;
        err = "This remote bridge build does not include libchiaki.";
        return false;
#else
        (void)width; (void)height; (void)fps; (void)bitrate_kbps; (void)is_ps5;
        (void)host; (void)rp_key_hex; (void)regist_key_hex;
        err = "Chiaki native session wiring requires matching libchiaki SDK version.";
        return false;
#endif
    }

    void stop() {
#ifdef SOULSYNC_WITH_MOONLIGHT
        if (kind_ == "moonlight") {
            LiStopConnection();
            s_active_ = nullptr;
        }
#endif
        kind_.clear();
        stats_.upstream_connected.store(false);
    }

private:
    BridgePeers &out_;
    BridgeStats &stats_;
    std::string kind_;
    std::atomic<uint32_t> audio_pts_{0};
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
    };
    return {{"caps", caps}};
}

}  // namespace soulsync_bridge

int main(int argc, char **argv) {
    std::string kind;
    std::string host;
    std::string rikey;
    int rikeyid = 0;
    std::string rp_key;
    std::string regist_key;
    bool is_ps5 = true;
    int width = 1920;
    int height = 1080;
    int fps = 60;
    int bitrate_kbps = 15000;

    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        auto next = [&]() -> std::string { return (i + 1 < argc) ? std::string(argv[++i]) : std::string(); };
        if (a == "--caps") {
            std::cout << soulsync_bridge::caps_json().dump() << std::endl;
            return 0;
        }
        if (a == "--kind") kind = next();
        else if (a == "--host") host = next();
        else if (a == "--rikey") rikey = next();
        else if (a == "--rikeyid") rikeyid = std::stoi(next());
        else if (a == "--rp-key") rp_key = next();
        else if (a == "--regist-key") regist_key = next();
        else if (a == "--ps4") is_ps5 = false;
        else if (a == "--width") width = std::stoi(next());
        else if (a == "--height") height = std::stoi(next());
        else if (a == "--fps") fps = std::stoi(next());
        else if (a == "--bitrate-kbps") bitrate_kbps = std::stoi(next());
    }

    soulsync_bridge::BridgeStats stats;
    soulsync_bridge::BridgePeers peers(stats);
    soulsync_bridge::UpstreamSession upstream(peers, stats);

    std::string err;
    bool started = false;
    if (kind == "moonlight") {
        started = upstream.start_moonlight(host, rikey, rikeyid, width, height, fps, bitrate_kbps, err);
    } else if (kind == "chiaki") {
        started = upstream.start_chiaki(host, rp_key, regist_key, is_ps5, width, height, fps, bitrate_kbps, err);
    } else {
        err = "Unknown --kind (expected moonlight or chiaki).";
    }

    std::cout << json({{"ready", started}, {"kind", kind}, {"error", err}}).dump() << std::endl;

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
                                                   req.value("ice_servers", json::array()), pr, true);
            std::cout << ans.dump() << std::endl;
        } else if (cmd == "webrtc_ice") {
            auto ans = peers.driver().add_ice(req.value("candidate", ""), req.value("mid", ""));
            std::cout << ans.dump() << std::endl;
        } else if (cmd == "watch_rtc") {
            auto ans = peers.watch_rpc(req);
            std::cout << ans.dump() << std::endl;
        } else if (cmd == "stats") {
            std::cout << json({
                {"ok", true},
                {"kind", kind},
                {"upstream_connected", stats.upstream_connected.load()},
                {"webrtc_connected", stats.webrtc_connected.load()},
                {"video_frames", stats.video_frames.load()},
                {"audio_packets", stats.audio_packets.load()},
                {"input_events", stats.input_events.load()},
            }).dump() << std::endl;
        } else {
            std::cout << json({{"ok", false}, {"error", "unknown cmd"}}).dump() << std::endl;
        }
    }
    upstream.stop();
    peers.close();
    return 0;
}
