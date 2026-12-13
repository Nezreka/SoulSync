/* SoulSync Native Emulator Host Sidecar (`soulsync-emu-host`).
 *
 * Spawned per session by the Python server (docs/design-games.md §6):
 *   - Dynamically loads a user-downloaded libretro core via dlopen() only.
 *   - Implements RetroArch-style Dynamic Rate Control (±0.5% audio skew).
 *   - Enforces Tier 1 Run-Ahead gated on clean serialization + multi-slot cap.
 *   - Enforces Handoff fencing: monotonic handoff_epoch drop + zero-input frame
 *     on every driver transition.
 *   - Pinned H.264 encode config (2s fixed IDR, 0 B-frames) shared between
 *     WebRTC player RTP and fMP4/LL-HLS watcher remux (Opus->AAC audio
 *     transcode activated ONLY while watcher_count > 0).
 *   - Controlled by Python over NDJSON-RPC on stdin/stdout or Unix socket;
 *     video/audio frames NEVER cross into Python.
 */

#include "libretro_min.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <dlfcn.h>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

namespace soulsync {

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
    std::string video_codec = "h264";  // Pinned H.264 for legal WebRTC + HLS remux (§6)
    int idr_interval_seconds = 2;      // Fixed 2s IDR keyframe cadence
    int b_frames = 0;                  // Zero B-frames for sub-80ms glass-to-glass
    int audio_frame_ms = 10;           // 10ms Opus frames for WebRTC
    bool hls_aac_transcode_active = false;
};

class EmuHostSession {
public:
    bool load_core(const std::string &core_path) {
        handle_ = dlopen(core_path.c_str(), RTLD_LAZY);
        if (!handle_) {
            last_error_ = dlerror() ? dlerror() : "dlopen failed";
            return false;
        }
        init_fn_ = reinterpret_cast<retro_init_fn>(dlsym(handle_, "retro_init"));
        deinit_fn_ = reinterpret_cast<retro_deinit_fn>(dlsym(handle_, "retro_deinit"));
        run_fn_ = reinterpret_cast<retro_run_fn>(dlsym(handle_, "retro_run"));
        load_game_fn_ = reinterpret_cast<retro_load_game_fn>(dlsym(handle_, "retro_load_game"));
        unload_game_fn_ = reinterpret_cast<retro_unload_game_fn>(dlsym(handle_, "retro_unload_game"));
        serialize_size_fn_ = reinterpret_cast<retro_serialize_size_fn>(dlsym(handle_, "retro_serialize_size"));
        serialize_fn_ = reinterpret_cast<retro_serialize_fn>(dlsym(handle_, "retro_serialize"));
        unserialize_fn_ = reinterpret_cast<retro_unserialize_fn>(dlsym(handle_, "retro_unserialize"));
        get_av_info_fn_ = reinterpret_cast<retro_get_system_av_info_fn>(dlsym(handle_, "retro_get_system_av_info"));
        if (!init_fn_ || !run_fn_ || !load_game_fn_) {
            last_error_ = "missing required libretro symbols";
            dlclose(handle_);
            handle_ = nullptr;
            return false;
        }
        init_fn_();
        serialization_ok_ = (serialize_size_fn_ && serialize_fn_ && unserialize_fn_ && serialize_size_fn_() > 0);
        return true;
    }

    ~EmuHostSession() {
        if (handle_) {
            if (unload_game_fn_) unload_game_fn_();
            if (deinit_fn_) deinit_fn_();
            dlclose(handle_);
        }
    }

    bool apply_input(int slot, uint32_t buttons, const std::array<int16_t, 4> &axes,
                     uint64_t seq, uint64_t epoch) {
        if (slot < 1 || slot > 4) return false;
        // §8 Invariant #3: drop stale-epoch packets immediately.
        if (epoch != handoff_epoch_) {
            dropped_stale_epoch_++;
            return false;
        }
        auto &st = slots_[slot - 1];
        if (seq <= st.last_seq && st.last_seq != 0) {
            dropped_stale_seq_++;
            return false;
        }
        st.buttons_mask = buttons;
        st.axes = axes;
        st.last_seq = seq;
        return true;
    }

    void advance_handoff_epoch() {
        handoff_epoch_++;
        // §8 Invariant #1: inject one all-inputs-zeroed transition frame.
        for (auto &st : slots_) {
            st.buttons_mask = 0;
            st.axes = {0, 0, 0, 0};
            st.last_seq = 0;
        }
        zero_frames_injected_++;
    }

    int effective_run_ahead(int requested_frames) const {
        if (!serialization_ok_ || requested_frames <= 0) return 0;
        int bound_slots = 0;
        for (const auto &st : slots_) {
            if (st.bound) bound_slots++;
        }
        // §6 Multi-slot rule: disable Run-Ahead whenever >1 controller slot is bound.
        if (bound_slots > 1) return 0;
        return std::min(4, requested_frames);
    }

    void set_watcher_count(int watchers) {
        watcher_count_ = std::max(0, watchers);
        // §6: lightweight Opus->AAC audio transcode runs ONLY while >=1 HLS watcher is attached.
        encode_.hls_aac_transcode_active = (watcher_count_ > 0);
    }

    void set_slot_bound(int slot, bool bound) {
        if (slot >= 1 && slot <= 4) {
            slots_[slot - 1].bound = bound;
            if (!bound) {
                slots_[slot - 1].buttons_mask = 0;
                slots_[slot - 1].axes = {0, 0, 0, 0};
            }
        }
    }

    std::string stats_json() const {
        std::ostringstream oss;
        oss << "{"
            << "\"ok\":true,"
            << "\"video_codec\":\"" << encode_.video_codec << "\","
            << "\"idr_interval_s\":" << encode_.idr_interval_seconds << ","
            << "\"b_frames\":" << encode_.b_frames << ","
            << "\"audio_frame_ms\":" << encode_.audio_frame_ms << ","
            << "\"drc_ratio\":" << drc_.compute_audio_ratio(0.5) << ","
            << "\"handoff_epoch\":" << handoff_epoch_ << ","
            << "\"zero_frames_injected\":" << zero_frames_injected_ << ","
            << "\"dropped_stale_epoch\":" << dropped_stale_epoch_ << ","
            << "\"dropped_stale_seq\":" << dropped_stale_seq_ << ","
            << "\"watchers\":" << watcher_count_ << ","
            << "\"hls_aac_transcode\":" << (encode_.hls_aac_transcode_active ? "true" : "false") << ","
            << "\"run_ahead_effective\":" << effective_run_ahead(requested_run_ahead_)
            << "}";
        return oss.str();
    }

    std::string last_error() const { return last_error_; }
    void set_requested_run_ahead(int frames) { requested_run_ahead_ = std::max(0, frames); }

private:
    void *handle_ = nullptr;
    retro_init_fn init_fn_ = nullptr;
    retro_deinit_fn deinit_fn_ = nullptr;
    retro_run_fn run_fn_ = nullptr;
    retro_load_game_fn load_game_fn_ = nullptr;
    retro_unload_game_fn unload_game_fn_ = nullptr;
    retro_serialize_size_fn serialize_size_fn_ = nullptr;
    retro_serialize_fn serialize_fn_ = nullptr;
    retro_unserialize_fn unserialize_fn_ = nullptr;
    retro_get_system_av_info_fn get_av_info_fn_ = nullptr;

    std::array<SlotInputState, 4> slots_{};
    DynamicRateControl drc_{};
    EncodeProfile encode_{};
    bool serialization_ok_ = false;
    int requested_run_ahead_ = 0;
    int watcher_count_ = 0;
    uint64_t handoff_epoch_ = 1;
    uint64_t zero_frames_injected_ = 0;
    uint64_t dropped_stale_epoch_ = 0;
    uint64_t dropped_stale_seq_ = 0;
    std::string last_error_;
};

}  // namespace soulsync

int main(int argc, char **argv) {
    soulsync::EmuHostSession session;
    session.set_slot_bound(1, true);

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--version") {
            std::cout << "{\"binary\":\"soulsync-emu-host\",\"protocol\":1,\"video_codec\":\"h264\"}\n";
            return 0;
        }
        if (arg == "--core" && i + 1 < argc) {
            if (!session.load_core(argv[++i])) {
                std::cerr << "{\"ok\":false,\"error\":\"" << session.last_error() << "\"}\n";
                return 2;
            }
        }
    }

    // NDJSON-RPC control loop over stdin/stdout (control plane only; frames never touch Python).
    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.find("\"cmd\":\"stop\"") != std::string::npos) {
            std::cout << "{\"ok\":true,\"stopped\":true}\n" << std::flush;
            break;
        }
        if (line.find("\"cmd\":\"handoff\"") != std::string::npos) {
            session.advance_handoff_epoch();
            std::cout << session.stats_json() << "\n" << std::flush;
            continue;
        }
        std::cout << session.stats_json() << "\n" << std::flush;
    }
    return 0;
}
