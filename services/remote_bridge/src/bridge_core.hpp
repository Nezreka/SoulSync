/* The parts of the remote bridge that need no streaming library: what the
 * players' packets say, what's held down, when a whole picture is asked for.
 *
 * SPDX-License-Identifier: LicenseRef-AGPL-3.0-only-OpenSSL
 *
 * tests/bridge_core_test.cpp builds this alone (`make test`).
 */
#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <deque>
#include <memory>
#include <mutex>
#include <string>
#include <utility>
#include <vector>

namespace soulsync_bridge {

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
    bool has_hdr_info = false;  // HEVC: the picture brings its own HDR10 metadata
    size_t vcl_at = 0;          // where the picture itself starts (its start code)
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
            else if (ntype == 39 && nal_pos + 2 < size && (buf[nal_pos + 2] == 137 || buf[nal_pos + 2] == 144)) {
                out.has_hdr_info = true;
            } else if (ntype <= 31) {
                out.has_vcl = true;
                out.vcl_at = i;
                if (ntype >= 16 && ntype <= 21) out.is_idr = true;
            }
        } else {
            const uint8_t ntype = buf[nal_pos] & 0x1Fu;
            if (ntype == 7 || ntype == 8) out.has_param_sets = true;
            else if (ntype >= 1 && ntype <= 5) {
                out.has_vcl = true;
                out.vcl_at = i;
                if (ntype == 5) out.is_idr = true;
            }
        }
        // the picture comes last, and its first bytes say what the frame is:
        // the rest (a megabyte of it, 60 times a second) isn't read
        if (out.has_vcl) break;
        i = nal_pos + 1;
    }
    return out;
}

// The colours and brightness an HDR picture was made for (HDR10's static
// metadata). A PC says them next to the stream; put into the stream they reach
// every decoder there is, a TV's as well as a browser's.
struct HdrInfo {
    std::array<uint16_t, 6> rgb{};   // red, green and blue, x and y of each in 1/50000
    std::array<uint16_t, 2> white{};
    uint32_t max_nits = 0;
    uint32_t min_nits_10000 = 0;     // in 1/10000 of a nit
    uint16_t max_content = 0;        // the brightest spot, in nits (0: not known)
    uint16_t max_average = 0;        // the brightest picture as a whole
    bool known() const { return max_nits > 0 && white[0] > 0 && white[1] > 0; }
};

// ... as a HEVC message of its own (SEI 137 and 144), start code included
inline std::vector<uint8_t> hdr_info_nal(const HdrInfo &h) {
    std::vector<uint8_t> body;
    const auto u16 = [&](uint32_t v) {
        body.push_back(static_cast<uint8_t>(v >> 8));
        body.push_back(static_cast<uint8_t>(v));
    };
    const auto u32 = [&](uint32_t v) { u16(v >> 16); u16(v & 0xFFFFu); };
    body.push_back(137);
    body.push_back(24);
    for (const size_t c : {2u, 4u, 0u}) {  // green, blue, red
        u16(h.rgb[c]);
        u16(h.rgb[c + 1]);
    }
    u16(h.white[0]);
    u16(h.white[1]);
    u32(h.max_nits * 10000u);
    u32(h.min_nits_10000);
    body.push_back(144);
    body.push_back(4);
    u16(h.max_content);
    u16(h.max_average);
    body.push_back(0x80);
    std::vector<uint8_t> out{0, 0, 0, 1, 39u << 1, 1};
    int zeros = 0;
    for (const uint8_t b : body) {
        // three bytes that would read as a start code are kept apart
        if (zeros == 2 && b <= 3) {
            out.push_back(3);
            zeros = 0;
        }
        out.push_back(b);
        zeros = b == 0 ? zeros + 1 : 0;
    }
    return out;
}

// How a surround stream's channels are packed (Opus' own words for it). A
// player has to know before it asks for the stream.
struct SoundLayout {
    int channels = 2;
    int streams = 1;
    int coupled = 1;
    std::array<uint8_t, 8> mapping{0, 1};
    bool surround() const { return channels > 2; }
    std::vector<int> mapped() const {
        const auto n = static_cast<size_t>(std::clamp(channels, 0, 8));
        return std::vector<int>(mapping.begin(), mapping.begin() + static_cast<std::ptrdiff_t>(n));
    }
};

// "a=b" out of "x=1;a=b;y=2", or `fallback`
inline std::string sdp_value(const std::string &line, const std::string &key, const std::string &fallback) {
    size_t at = 0;
    while (at < line.size()) {
        size_t end = line.find(';', at);
        if (end == std::string::npos) end = line.size();
        while (at < end && line[at] == ' ') ++at;
        if (end - at > key.size() && line.compare(at, key.size(), key) == 0 && line[at + key.size()] == '=')
            return line.substr(at + key.size() + 1, end - at - key.size() - 1);
        at = end + 1;
    }
    return fallback;
}

// The last whole picture and all that came after it, for a player who joins
// just then. The start of a stream was there before the player was, and a PS5
// takes a second to send another whole picture: the screen stayed black for
// that long. Copies are only kept for a moment after a whole picture.
struct Picture {
    uint64_t number = 0;
    uint32_t pts = 0;
    std::vector<uint8_t> data;
};

// A joining peer may still be replaying a cached GOP on its onOpen
// thread. Never hold up the upstream decoder or the other peers behind it.
// Both paths return true only when a new random-access picture is needed.
class PictureDelivery {
    std::mutex mu_;
    std::atomic<uint64_t> overtaken_{0};
    bool joined_ = false;
    uint64_t sent_ = 0;
    int64_t retry_ms_ = 0;

    bool refresh(int64_t now) {
        sent_ = 0;
        if (now < retry_ms_) return false;
        retry_ms_ = now + 500;
        return true;
    }
public:
    void reset() {
        std::lock_guard<std::mutex> lock(mu_);
        joined_ = false;
        sent_ = 0;
        retry_ms_ = 0;
        overtaken_ = 0;
    }
    template<class Open, class Snapshot, class Send>
    bool replay(int64_t now, Open open, Snapshot snapshot, Send send) {
        std::lock_guard<std::mutex> lock(mu_);
        if (joined_ || !open()) return false;
        joined_ = true;
        const auto cached = snapshot();
        if (cached.empty()) return refresh(now);
        for (const auto &p : cached) {
            // A concurrent send already included in the snapshot is safe.
            if (overtaken_.load() > cached.back()->number || !send(*p)) return refresh(now);
            sent_ = p->number;
        }
        if (overtaken_.load() > sent_) return refresh(now);
        return false;
    }

    template<class Send>
    bool live(uint64_t number, bool whole, int64_t now, Send send) {
        std::unique_lock<std::mutex> lock(mu_, std::try_to_lock);
        if (!lock) {
            overtaken_ = number;
            return false;
        }
        if (!joined_ || number <= sent_) return false;
        if (!whole && (!sent_ || number != sent_ + 1)) return refresh(now);
        if (!send()) return refresh(now);
        sent_ = number;
        retry_ms_ = 0;
        return false;
    }
};

// The caller holds the decode unit for this synchronous send. A single
// unmodified packet needs no assembly buffer. Fragmented pictures and
// HEVC IDRs with possible HDR edits must be owned until sent.
template <typename Entry, typename Edit, typename Send>
void forward_picture(Entry *first, size_t length, bool edit, std::vector<uint8_t> &scratch,
                     Edit modify, Send send) {
    if (!first) return;
    if (!edit && !first->next && first->data && first->length > 0 &&
        static_cast<size_t>(first->length) == length) {
        send(reinterpret_cast<const uint8_t *>(first->data), length);
        return;
    }
    scratch.clear();
    scratch.reserve(length + 128);
    for (auto *e = first; e; e = e->next) {
        if (e->length <= 0 || !e->data) continue;
        const auto *p = reinterpret_cast<const uint8_t *>(e->data);
        scratch.insert(scratch.end(), p, p + e->length);
    }
    if (scratch.empty()) return;
    if (edit) modify(scratch);
    send(scratch.data(), scratch.size());
}

class JoinBuffer {
public:
    // Low-motion pictures can be tiny. A byte budget alone allowed dozens
    // of frames to hit a new decoder at once. Six frames cost at most
    // 100 ms of decode work at 60 fps or 50 ms at 120 fps at real time.
    static constexpr size_t kMaxPictures = 6;
    static constexpr size_t kMaxBytes = 12u << 20;

    // Start a new source. Keep picture numbers monotonic across a
    // quality restart so existing tracks cannot mistake it for a replay.
    void keep_for(int64_t ms, int kbps = 0, int replay_ms = 0) {
        std::lock_guard<std::mutex> lk(mu_);
        kept_.clear();
        open_ = false;
        bytes_ = 0;
        keep_ms_ = ms;
        source_kbps_ = kbps > 0 ? kbps : 15000;
        replay_ms_ = replay_ms;
    }

    // the number of this picture (from 1)
    uint64_t add(const uint8_t *data, size_t size, uint32_t pts, bool whole, int64_t now_ms) {
        std::lock_guard<std::mutex> lk(mu_);
        ++number_;
        if (whole) {
            kept_.clear();
            bytes_ = 0;
            since_ms_ = now_ms;
            open_ = true;
        }
        if (!open_) return number_;
        if (kept_.size() >= kMaxPictures || now_ms - since_ms_ > keep_ms_ ||
            size > kMaxBytes - bytes_ || (!whole && bytes_ + size > budget(source_kbps_))) {
            // Never replay a suffix without its references. catch_up will
            // request an IDR, and live peers continue receiving every frame.
            kept_.clear();
            open_ = false;
            return number_;
        }
        bytes_ += size;
        auto p = std::make_shared<Picture>();
        p->number = number_;
        p->pts = pts;
        p->data.assign(data, data + size);
        kept_.push_back(std::move(p));
        return number_;
    }

    // from the whole picture on, oldest first; empty when that's too long ago
    std::vector<std::shared_ptr<const Picture>> since_whole(int64_t now_ms, int recent_kbps = 0) const {
        std::lock_guard<std::mutex> lk(mu_);
        if (!open_ || now_ms - since_ms_ > keep_ms_) return {};
        if (recent_kbps > 0 && bytes_ > budget(recent_kbps)) return {};
        return kept_;
    }

private:
    // Bound the burst of dependent frames in wire time. Always allow
    // one keyframe within the hard cap: asking again costs one anyway.
    size_t budget(int kbps) const {
        if (replay_ms_ <= 0) return kMaxBytes;
        const size_t burst = static_cast<size_t>(kbps) * replay_ms_ / 8;
        const size_t first = kept_.empty() ? 0 : kept_.front()->data.size();
        return std::min(kMaxBytes, std::max(first, burst));
    }
    int source_kbps_ = 15000;
    int replay_ms_ = 0;
    mutable std::mutex mu_;
    int64_t keep_ms_ = 1200;
    int64_t since_ms_ = 0;
    uint64_t number_ = 0;
    size_t bytes_ = 0;
    bool open_ = false;
    std::vector<std::shared_ptr<const Picture>> kept_;
};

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

// where on the 48 kHz clock each packet of sound belongs: right behind the last
// one, or later when nothing came for a while. a PC sends no sound while nothing
// plays on it. a packet after such a pause that says it follows the last one
// looks late to its player, which from then on keeps as much sound in line as
// the pause was long: a second of silence, and all of it came 0.75 s late
class SoundClock {
public:
    // a packet with this many samples, just now
    uint32_t packet(uint32_t samples, int64_t now_ms) {
        if (came_ms_ >= 0 && now_ms - came_ms_ >= kPauseMs) {
            const uint32_t here = last_ + static_cast<uint32_t>((now_ms - came_ms_) * 48);
            if (static_cast<int32_t>(here - next_) > 0) next_ = here;
        }
        came_ms_ = now_ms;
        last_ = next_;
        next_ += samples;
        return last_;
    }

    // one that got lost on the way: its place stays empty
    void lost(uint32_t samples) { next_ += samples; }

private:
    // less is a network that wobbles, and the player deals with that (the
    // emulator host's clock has the same limit)
    static constexpr int64_t kPauseMs = 125;
    int64_t came_ms_ = -1;
    uint32_t last_ = 0;
    uint32_t next_ = 0;
};

// The pictures' clock. A PC that starts its stream over counts from the start
// again; for whoever plays it, time only ever goes on.
class PictureClock {
public:
    uint32_t at(uint32_t ts, int64_t now_ms) {
        if (over_ && last_ms_ >= 0) {
            const int64_t since = std::max<int64_t>(1, now_ms - last_ms_);
            ahead_ = last_ + static_cast<uint32_t>(since * 90) - ts;
        }
        over_ = false;
        // A repeated host timestamp or a reset without a new offer must
        // never run RTP backwards. Unsigned subtraction allows ordinary wrap.
        const uint32_t delta = ts + ahead_ - last_;
        if (last_ms_ >= 0 && (delta == 0 || delta >= 0x80000000u)) {
            const auto elapsed = std::max<int64_t>(1, now_ms - last_ms_);
            ahead_ = last_ + static_cast<uint32_t>(elapsed * 90) - ts;
        }
        last_ = ts + ahead_;
        last_ms_ = now_ms;
        return last_;
    }

    // the next one is the first of a new stream
    void start_over() { over_ = true; }

private:
    bool over_ = false;
    int64_t last_ms_ = -1;
    uint32_t last_ = 0;
    uint32_t ahead_ = 0;
};

// Chiaki supplies complete pictures and a loss count, without a presentation
// timestamp. Preserve their negotiated cadence through short arrival bursts.
// Track persistent clock error gradually and re-anchor after a real pause.
// This only timestamps pictures. Never sleep or build a playout queue here.
class ConsolePictureClock {
public:
    void reset(int fps) {
        step_ = fps <= 45 ? 3000 : 1500;
        gap_ = static_cast<double>(step_);
        came_ = 0;
        origin_us_ = -1;
    }

    uint32_t at(int64_t now_us, int lost) {
        if (origin_us_ < 0) {
            origin_us_ = now_us;
            pts_ = 0;
            return 0;
        }
        const int64_t elapsed = (now_us - origin_us_) * 9 / 100;
        const int pictures = 1 + std::clamp(lost, 0, 60);
        // what really comes, over the last quarter second or so. a console may
        // send fewer pictures than were agreed on, and counting those at the
        // agreed pace put them on a clock that ran slow and jumped
        const double gap = static_cast<double>(elapsed - came_) / pictures;
        came_ = elapsed;
        gap_ += (std::clamp(gap, 0.0, 4.0 * static_cast<double>(step_)) - gap_) / 16;
        const int64_t measured = std::llround(gap_);
        const int64_t step = std::abs(measured - step_) <= step_ / 16 ? step_ : std::max(step_ / 2, measured);
        const int64_t next = pts_ + step * pictures;
        const int64_t error = elapsed - next;
        if (error > 2 * step || error < -2 * step) {
            pts_ = std::max(pts_ + 1, elapsed);
        } else {
            const auto band = step / 3;
            const auto excess = error - std::clamp(error, -band, band);
            pts_ = next + std::clamp(excess, -step / 16, step / 16);
        }
        return static_cast<uint32_t>(pts_);
    }
private:
    int64_t origin_us_ = -1;
    int64_t came_ = 0;
    double gap_ = 1500.0;
    int64_t step_ = 1500;
    int64_t pts_ = 0;
};

// Whether the network carries the stream. A PC sends what it was asked for, come
// what may: over a network that's too small for it most of it gets lost, and the
// picture stands still for as long as that lasts (72 Mbps into 40: not one
// picture shown). The player says every second what got through. Too many bad
// seconds in a row, and the stream has to come smaller.
class NetworkWatch {
public:
    struct Second {
        double lost_pct = 0;  // of the packets on the way to the player
        int got_kbps = 0;     // what got there
        int sent_kbps = 0;    // what left here
        int asked = 0;        // whole pictures the player had to ask for
        int missing = 0;      // pictures of the host that never got here
        double rtt_ms = 0;
        double jitter_ms = 0;
        double queue_ms = 0;  // interval mean video jitter buffer residence
    };
    // what got through and what was sent in the middle one of the bad seconds:
    // the first is half a good one, and in one of them next to nothing may
    // have got there
    struct Verdict {
        bool too_much = false;
        int got_kbps = 0;
        int sent_kbps = 0;
        bool stable = false;
    };

    Verdict note(const Second &s) {
        // High, steady RTT is normal on some routes. Require a growing
        // queue and independent jitter or buffering evidence on three reports.
        const bool rising = previous_ms_ > 0 && s.rtt_ms >= previous_ms_ + 10 &&
                            (s.jitter_ms >= 18 || s.queue_ms >= 45);
        previous_ms_ = s.rtt_ms;
        if (skip_ > 0) {
            --skip_;
            return {};
        }
        // a whole picture asked for where nothing got lost is the player's own
        // business (a decoder that starts over), and no smaller stream helps
        const bool losing = s.lost_pct > 0 || lost_before_;
        lost_before_ = s.lost_pct > 0;
        int bad = 0;
        if (s.lost_pct >= 3 || (s.asked > 0 && losing) || s.missing >= 3) bad = 1;
        if (s.lost_pct >= 20 || s.missing >= 15) bad = 2;  // nothing to see at all: that's quicker
        last_.push_back({s, bad});
        if (last_.size() > kLook) last_.pop_front();
        int sum = 0;
        std::vector<int> got;
        std::vector<int> sent;
        for (const auto &[second, points] : last_) {
            if (points == 0) continue;
            sum += points;
            got.push_back(second.got_kbps);
            sent.push_back(second.sent_kbps);
        }
        rising_ = rising ? rising_ + 1 : 0;
        severe_ = bad == 2 ? severe_ + 1 : 0;
        // One minute of useful, clean traffic earns a cautious probe on
        // the next launch. Do not restart a working stream to try it.
        if (bad || s.lost_pct > 0 || rising || s.jitter_ms >= 18 ||
            s.queue_ms >= 45 || s.got_kbps < 1000 || s.sent_kbps < 1000)
            clean_ = 0;
        else if (clean_ < 60 && ++clean_ == 60)
            return {false, 0, 0, true};
        if (sum < kTooMuch && severe_ < 2 && rising_ < 3) return {};
        if (severe_ >= 2 && got.size() == 2) {
            // Two reports have no middle. The first can include traffic
            // from before the collapse. Prefer the latest complete interval.
            // A single near-blackout gets one more reading for the median.
            if (s.lost_pct >= 95 && last_[last_.size() - 2].first.lost_pct < 95) return {};
            start_over();
            return {true, s.got_kbps, s.sent_kbps};
        }
        if (rising_ >= 3 && sum < kTooMuch && severe_ < 2) {
            // No measured loss. Take a conservative step from the profile,
            // never infer link capacity from the bitrate of a still scene.
            start_over();
            return {true, 0, 0};
        }
        start_over();
        return {true, middle(got), middle(sent)};
    }

    // a new stream: its first moments are one big picture, and say nothing
    void start_over() {
        last_.clear();
        clean_ = rising_ = severe_ = 0;
        previous_ms_ = 0;
        lost_before_ = false;
        skip_ = 2;
    }

private:
    static int middle(std::vector<int> &v) {
        std::sort(v.begin(), v.end());
        return v[v.size() / 2];
    }
    static constexpr size_t kLook = 8;
    static constexpr int kTooMuch = 5;
    std::deque<std::pair<Second, int>> last_;
    int clean_ = 0, rising_ = 0, severe_ = 0;
    double previous_ms_ = 0;
    bool lost_before_ = false;
    int skip_ = 2;
};

// Matches compact binary input packets from use-games-webrtc.ts:
//   v1 (24 bytes): [0x53, 0x01, slot, kind, buttons:u32, axes[4]:i16, seq:u32, epoch:u32]
//   v2 (26 bytes): same + [l2:u8, r2:u8] for full 0..255 analog triggers
// slot is the controller, 1 to 4: a PC takes four
inline int binary_input_slot(const uint8_t *data, size_t size) {
    return data && size > 2 && data[2] >= 1 && data[2] <= 4 ? data[2] : 1;
}
// kind is what a PC should take it for. 0, as every older player says: an Xbox
// controller, which every PC game knows
inline constexpr uint8_t PAD_PLAYSTATION = 1u;   // a PlayStation one, for games that show its buttons
inline constexpr uint8_t PAD_MOTION = 2u;        // that also says how it's turned and held
inline constexpr uint8_t PAD_AS_BEFORE = 0xFFu;  // not in a packet: whatever it was
inline uint8_t pad_kind(int said) {
    return (said & PAD_PLAYSTATION) ? static_cast<uint8_t>(said & (PAD_PLAYSTATION | PAD_MOTION)) : 0;
}
inline uint8_t binary_input_kind(const uint8_t *data, size_t size) {
    return data && size > 3 ? pad_kind(data[3]) : 0;
}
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

// A v4 player may append two previous v2 button transitions, oldest
// first. Admit each transition just once even if release arrives first.
template<class Send>
bool recover_buttons(InputOrder &order, const uint8_t *data, size_t size, Send send) {
    const auto seq = binary_input_seq(data, size);
    if (seq && data[1] == 2 && (size == 52 || size == 78)) {
        for (size_t i = 26; i < size; i += 26) {
            const auto *old = data + i;
            const auto n = binary_input_seq(old, 26);
            if (old[0] != 0x53 || old[1] != 2 || old[2] != data[2] ||
                !std::equal(old + 20, old + 24, data + 20) ||
                !n || static_cast<int32_t>(seq - n) <= 0 || !order.fresh(n)) continue;
            send(old);
        }
    }
    return order.fresh(seq);
}

// The controllers a PC has from us, and what it takes each of them for. It asks
// that only when one is plugged in, so one that turns out to be something else
// is taken out and plugged in again. pad counts from 0.
//   out(pad, mask) takes one out, in(pad, mask, kind) plugs one in
class PcPads {
public:
    struct Now {
        uint16_t mask;
        uint8_t kind;
    };

    // the first one's kind, when it's known before anything is pressed
    void expect(uint8_t kind) {
        std::lock_guard<std::mutex> lk(mu_);
        kinds_[0] = kind;
    }

    // a stream begins: the PC gets the first one at once, some games look for a
    // controller only when they start. the others come with their next press
    template <typename In>
    void begin(In &&in) {
        std::lock_guard<std::mutex> lk(mu_);
        mask_ = 1;
        in(0, mask_, kinds_[0]);
    }

    // one says something, and the PC has it, as what it is, before it hears it
    template <typename Out, typename In>
    Now use(int pad, uint8_t kind, Out &&out, In &&in) {
        std::lock_guard<std::mutex> lk(mu_);
        const auto bit = static_cast<uint16_t>(1u << pad);
        uint8_t &was = kinds_.at(static_cast<size_t>(pad));
        if (kind == PAD_AS_BEFORE) kind = was;
        // one that said how it's turned and can't any more (its cable is out) stays
        // what it is: it would be out and in again for nothing
        if ((kind & PAD_PLAYSTATION) && (was & PAD_PLAYSTATION)) kind |= was;
        if ((mask_ & bit) && was != kind) {
            mask_ = static_cast<uint16_t>(mask_ & ~bit);
            out(pad, mask_);
        }
        was = kind;
        if (!(mask_ & bit)) {
            mask_ = static_cast<uint16_t>(mask_ | bit);
            in(pad, mask_, kind);
        }
        return {mask_, kind};
    }

    // its player left
    template <typename Out>
    void gone(int pad, Out &&out) {
        std::lock_guard<std::mutex> lk(mu_);
        mask_ = static_cast<uint16_t>(mask_ & ~(1u << pad));
        out(pad, mask_);
    }

private:
    std::mutex mu_;
    uint16_t mask_ = 0;
    std::array<uint8_t, 4> kinds_{};
};

// What a game does to a DualSense's triggers: for each its mode (5: nothing) and
// ten values. A PC names the ones it changes, the other one stays as it was.
struct TriggerEffects {
    static constexpr uint8_t kRight = 0x04, kLeft = 0x08;
    uint8_t type_left = 0x05, type_right = 0x05;
    std::array<uint8_t, 10> left{}, right{};
    void change(uint8_t which, uint8_t to_left, uint8_t to_right, const uint8_t *l, const uint8_t *r) {
        if (which & kLeft) {
            type_left = to_left;
            std::copy_n(l, left.size(), left.begin());
        }
        if (which & kRight) {
            type_right = to_right;
            std::copy_n(r, right.size(), right.begin());
        }
    }
};

// A finger on the touchpad comes as 0..1920 and 0..942, a PS4's. A PS5's is
// higher: its lower edge was out of reach.
inline std::pair<uint16_t, uint16_t> on_a_ps5(uint16_t x, uint16_t y) {
    return {std::min<uint16_t>(x, 1919), static_cast<uint16_t>(std::min<int>(y, 942) * 1079 / 942)};
}

// What a player is holding down, by one connection. A connection that ended
// with a key or a stick held left it held on the PC for good: whatever is in
// here when it ends is let go, once, and nothing more from it counts.
class HeldInput {
public:
    struct Release {
        std::vector<int> pads;        // controllers with anything pressed or pushed
        std::vector<int> extra_pads;  // controllers 2 to 4 that were there at all
        std::vector<uint16_t> keys;
        std::vector<int> buttons;     // the mouse's
        std::vector<int> touches;
        bool click = false;           // the touchpad pressed in
        bool turning = false;         // it said how it's turned
    };

    // false: this connection is over, and its input doesn't count
    template <typename Fn>
    bool with(Fn &&fn) {
        std::lock_guard<std::mutex> lk(mu_);
        if (over_) return false;
        fn(*this);
        return true;
    }

    void pad(int slot, uint32_t buttons, const std::array<int16_t, 4> &axes, uint8_t l2, uint8_t r2) {
        const size_t i = static_cast<size_t>(slot - 1);
        if (i >= held_.size()) return;
        there_[i] = true;
        held_[i] = buttons != 0 || l2 || r2 || axes[0] || axes[1] || axes[2] || axes[3];
    }
    void key(uint16_t vk, bool down) { keep(keys_, vk, down); }
    void button(int b, bool down) { keep(buttons_, b, down); }
    void touch(const std::string &action, int id, bool pressed) {
        if (action == "down") keep(touches_, id, true);
        else if (action == "up" || action == "cancel") keep(touches_, id, false);
        else if (action == "click") click_ = pressed;
    }
    bool touching(int id) const { return std::find(touches_.begin(), touches_.end(), id) != touches_.end(); }
    // how it turns goes on in the game as it was last heard of. true, once: it
    // has gone quiet (its cable is out, the last word got lost), and lies still
    void turned(int64_t now_ms) { turning_ = true; turned_at_ = now_ms; }
    bool lies_still(int64_t now_ms) {
        if (!turning_ || now_ms < turned_at_ + 250) return false;
        turning_ = false;
        return true;
    }
    // everything held, given to `fn` to let go of. last: the connection is over
    template <typename Fn>
    void let_go(bool last, Fn &&fn) {
        std::lock_guard<std::mutex> lk(mu_);
        if (over_) return;
        Release r;
        for (size_t i = 0; i < held_.size(); ++i) {
            if (held_[i]) r.pads.push_back(static_cast<int>(i) + 1);
            if (i > 0 && there_[i]) r.extra_pads.push_back(static_cast<int>(i) + 1);
        }
        r.keys.swap(keys_);
        r.buttons.swap(buttons_);
        r.touches.swap(touches_);
        r.click = click_;
        click_ = false;
        r.turning = turning_;
        turning_ = false;
        held_.fill(false);
        if (last) {
            over_ = true;
            there_.fill(false);
        } else {
            r.extra_pads.clear();
        }
        fn(r);
    }

private:
    template <typename T>
    static void keep(std::vector<T> &all, T v, bool down) {
        const auto it = std::find(all.begin(), all.end(), v);
        if (down && it == all.end()) all.push_back(v);
        if (!down && it != all.end()) all.erase(it);
    }

    std::mutex mu_;
    bool over_ = false;
    std::array<bool, 4> held_{};
    std::array<bool, 4> there_{};
    std::vector<uint16_t> keys_;
    std::vector<int> buttons_;
    std::vector<int> touches_;
    bool click_ = false;
    bool turning_ = false;
    int64_t turned_at_ = 0;
};

// A whole picture is asked of the PC or console at most four times a second.
// A request that came too soon was dropped, and whoever joined right after
// someone else waited for a picture nobody had asked for: it's kept, and
// asked as soon as it may be (`due`, looked at with every frame).
class KeyframeGate {
public:
    static constexpr int64_t kEveryMs = 250;
    bool ask(int64_t now_ms) {
        std::lock_guard<std::mutex> lk(mu_);
        waiting_ = true;
        return take(now_ms);
    }
    bool due(int64_t now_ms) {
        if (!waiting_.load(std::memory_order_relaxed)) return false;
        std::lock_guard<std::mutex> lk(mu_);
        return take(now_ms);
    }

private:
    bool take(int64_t now_ms) {
        if (!waiting_ || (any_ && now_ms - last_ms_ < kEveryMs)) return false;
        waiting_ = false;
        any_ = true;
        last_ms_ = now_ms;
        return true;
    }
    std::mutex mu_;
    std::atomic<bool> waiting_{false};
    bool any_ = false;
    int64_t last_ms_ = 0;
};

}  // namespace soulsync_bridge
