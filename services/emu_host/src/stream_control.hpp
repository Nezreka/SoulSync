/* The stream's small decisions, kept apart from FFmpeg and libdatachannel so
 * each is unit tested (tests/stream_control_test.cpp):
 *
 *   AudioClock       where each block of sound sits on the wall clock: steered
 *                    to it by the resampler (a slow servo, +-0.5%), a gap or a
 *                    drop only when it's 125 ms off (a pause, a stall)
 *   KeyframeGate     a receiver's keyframe requests (PLI/FIR): one keyframe
 *                    per interval, a refused ask kept and answered when the
 *                    window opens, any keyframe out answers it
 *   RateController   the bitrate under loss and delay: holds through light
 *                    loss, cuts on heavy loss or a growing queue, climbs back
 *                    fast to what last worked, then slowly past it
 *   BitratePlan      the bitrate the encoder gets: in ~25% steps, at most one
 *                    change per interval (NVENC makes an IDR for each)
 *   QualityStep      a lower stream height while the link is too thin for it
 *   SeqLock          one writer, readers on any thread, never a torn copy
 *   vbv_bits         a one-frame encoder buffer: no frame much bigger than the rest
 */
#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <deque>
#include <type_traits>

namespace soulsync {

// No B frames. Keep a bounded history of submitted frames because
// an asynchronous encoder can output a previous input (or several).
struct FrameTiming {
    int64_t pts = 0;
    std::chrono::steady_clock::time_point queued{};
    std::array<uint64_t, 4> seqs{};
};

class FrameTimeline {
    static constexpr size_t capacity = 32;
    std::array<FrameTiming, capacity> frames_{};
    size_t head_ = 0, count_ = 0;
public:
    void clear() { count_ = 0; }
    void submit(const FrameTiming &frame) {
        if (count_ == capacity) pop();
        frames_[(head_ + count_++) % capacity] = frame;
    }
    FrameTiming output(int64_t pts, bool stamped) {
        // A packet without timestamps takes the oldest outstanding frame.
        // Never label an unmatched packet with a later frame's controls.
        if (!stamped && count_) return pop();
        while (count_ && frames_[head_].pts < pts) pop();
        if (count_ && frames_[head_].pts == pts) return pop();
        return FrameTiming{pts};
    }
private:
    FrameTiming pop() {
        const auto frame = frames_[head_];
        head_ = (head_ + 1) % capacity;
        --count_;
        return frame;
    }
};

// Stereo interleaved PCM. Feed full packets directly out of the resampler
// and keep only the incomplete tail across calls.
template<size_t Samples>
class StereoPackets {
    std::array<int16_t, Samples * 2> tail_{};
    size_t used_ = 0;
public:
    void clear() { used_ = 0; }
    bool empty() const { return used_ == 0; }

    template<class Encode>
    void push(const int16_t *src, size_t frames, Encode encode) {
        size_t n = frames * 2;
        if (used_) {
            const auto take = std::min(tail_.size() - used_, n);
            std::copy_n(src, take, tail_.data() + used_);
            used_ += take;
            src += take;
            n -= take;
            if (used_ != tail_.size()) return;
            encode(tail_.data());
            used_ = 0;
        }
        while (n >= tail_.size()) {
            encode(src);
            src += tail_.size();
            n -= tail_.size();
        }
        if (n) std::copy_n(src, n, tail_.data());
        used_ = n;
    }
};

// One counter per sending track, one sampling window per data channel. The
// encoder setting is only a ceiling. A quiet scene can be far below it.
struct Delivery {
    double sent_kbps = 0;
    double buffer_ms = 0;
};

class VideoRate {
    uint64_t bytes_ = 0;
    double at_ = -1;
public:
    double sample(uint64_t bytes, double now) {
        const double span = now - at_;
        const double rate = at_ >= 0 && span >= 0.5 && span <= 3 && bytes >= bytes_
            ? (bytes - bytes_) * 0.008 / span : 0;
        at_ = now;
        bytes_ = bytes;
        return rate;
    }
};

// In auto mode compare render-thread cost at the same output size. Use the
// ordinary readback for the first frames, then the CUDA pool. Exclude initial
// allocations, require a measurable win, and decide only once per session.
class TransferProbe {
public:
    static constexpr size_t kWarm = 4, kSample = 21, kCount = kWarm + kSample;
    bool baseline() const { return cpu_count_ < kCount; }
    bool done() const { return gpu_count_ == kCount; }
    void readback(double ms) {
        if (!baseline()) return;
        if (cpu_count_ >= kWarm) cpu_[cpu_count_ - kWarm] = ms;
        ++cpu_count_;
    }
    bool slower(double ms) {
        if (baseline() || done()) return false;
        if (gpu_count_ >= kWarm) gpu_[gpu_count_ - kWarm] = ms;
        ++gpu_count_;
        if (!done()) return false;
        std::sort(cpu_.begin(), cpu_.end());
        std::sort(gpu_.begin(), gpu_.end());
        return gpu_[kSample / 2] >= cpu_[kSample / 2] * 0.95;
    }
    double cpu_ms() const { return cpu_[kSample / 2]; }
    double gpu_ms() const { return gpu_[kSample / 2]; }
private:
    size_t cpu_count_ = 0, gpu_count_ = 0;
    std::array<double, kSample> cpu_{}, gpu_{};
};


// Cores produce a frame's worth of sound at once. Space the 10 ms Opus
// packets by their RTP clock, not by callback arrival. Never prime a buffer:
// the first packet (also after a gap) is due immediately.
class OpusPacer {
public:
    using Clock = std::chrono::steady_clock;
    using Time = Clock::time_point;

    Time schedule(uint32_t stamp, Time now) {
        using namespace std::chrono;
        if (!started_ || stamp - last_ != 480u || now > due_ + milliseconds(30)) {
            due_ = now;
        } else {
            // Keep the original cadence across small late wakes. Compress
            // catch-up bursts rather than growing a second jitter buffer.
            due_ = std::min(due_ + milliseconds(10), now + milliseconds(20));
        }
        started_ = true;
        last_ = stamp;
        return due_;
    }

private:
    bool started_ = false;
    uint32_t last_ = 0;
    Time due_{};
};

// the encoder's buffer for one frame at this bitrate (bits): a keyframe can't
// be ten frames' worth, and the stream never queues behind one
inline int64_t vbv_bits(int bitrate_kbps, double fps) {
    double f = fps > 1.0 ? fps : 60.0;
    return std::max<int64_t>(8000, static_cast<int64_t>(std::llround(bitrate_kbps * 1000.0 / f)));
}

/* The sound's place on the wall clock.
 *
 * Each block of resampled sound gets a timeline position in 48 kHz samples.
 * Blocks follow on (position += size): the sound is continuous. But the sound
 * is made as fast as the game runs, and a receiver plays it at real time: a
 * game at 90% speed sends 0.9 s of sound a second, every packet a little later
 * than its timestamp says. The receiver reads that as a network getting worse
 * and grows its buffer (Chrome's went to 0.7 s, its target to 1.5 s) while
 * the picture stays immediate: the sound drifts further behind the picture.
 *
 * So the timeline is held to the wall clock, gently: servo_delta() is the
 * resampler's correction (swr_set_compensation, at most +-0.5%, a tenth of
 * the lag a second) that steers the lag to 0 with no audible step. Only past
 * `slack` (125 ms: a pause, a stall, a game far below full speed) does the
 * timeline jump forward (a gap) or a block go (a drop). The emulator's
 * catch-up after a late frame (up to 100 ms of frames back to back) stays
 * inside that, and its caller places sound at the frame's scheduled time
 * (wall clock minus what the loop still owes), so catching up never clicks. */
class AudioClock {
public:
    explicit AudioClock(int rate = 48000, int slack_samples = 6000) : rate_(rate), slack_(slack_samples) {}

    struct Placement {
        bool drop = false;     // don't send this block
        int64_t gap = 0;       // samples the timeline jumped forward before it
        int64_t position = 0;  // the block's first sample on the timeline
    };

    // a block of n samples made at wall time now_s (seconds since the media epoch)
    Placement place(int64_t n, double now_s) {
        Placement p;
        const auto wall = static_cast<int64_t>(std::llround(now_s * rate_));
        if (!started_) {
            started_ = true;
            pos_ = wall - n;
        }
        // how far the end of this block is behind real time
        lag_ = wall - (pos_ + n);
        if (lag_ > slack_) {
            p.gap = lag_;
            pos_ += lag_;
            gaps_++;
            lag_ = 0;
        } else if (lag_ < -slack_) {
            p.drop = true;
            drops_++;
            p.position = pos_;
            return p;
        }
        p.position = pos_;
        pos_ += n;
        return p;
    }

    // the resampler's correction toward lag 0, in samples per `rate` samples:
    // positive stretches (more sound: it's behind), negative shrinks
    int servo_delta() const {
        const int64_t most = rate_ / 200;  // 0.5%
        return static_cast<int>(std::clamp<int64_t>(lag_ / 10, -most, most));
    }

    int64_t lag_samples() const { return lag_; }
    double lag_ms() const { return lag_ * 1000.0 / rate_; }
    uint64_t gaps() const { return gaps_; }
    uint64_t drops() const { return drops_; }
    void reset() { *this = AudioClock(rate_, static_cast<int>(slack_)); }

private:
    int rate_;
    int64_t slack_;
    bool started_ = false;
    int64_t pos_ = 0;
    int64_t lag_ = 0;
    uint64_t gaps_ = 0;
    uint64_t drops_ = 0;
};

/* Keyframe requests (a receiver's PLI or FIR, a new viewer): one keyframe per
 * interval at most. a receiver asks again while the first answer is still on
 * the way; every ask answered would be a keyframe storm on a lossy link. An
 * ask inside the window isn't lost: it's kept and answered when the window
 * opens (poll). Any keyframe that goes out (a bitrate change's, HLS's) starts
 * the window and answers what was waiting (on_key). */
class KeyframeGate {
public:
    explicit KeyframeGate(double min_interval_s = 0.3) : min_interval_(min_interval_s) {}

    // a request at now_s: true when it should make a keyframe now; else it waits
    bool request(double now_s) {
        requests_++;
        if (keyed_ && now_s - last_ < min_interval_) {
            pending_ = true;
            return false;
        }
        grant(now_s);
        return true;
    }

    // a waiting request whose window has opened: true once, when it should key now
    bool poll(double now_s) {
        if (!pending_ || (keyed_ && now_s - last_ < min_interval_)) return false;
        grant(now_s);
        return true;
    }

    // a keyframe went out (for any reason)
    void on_key(double now_s) {
        keyed_ = true;
        last_ = now_s;
        pending_ = false;
    }

    bool pending() const { return pending_; }
    uint64_t requests() const { return requests_; }
    uint64_t granted() const { return granted_; }

private:
    void grant(double now_s) {
        on_key(now_s);
        granted_++;
    }

    double min_interval_;
    double last_ = 0.0;
    bool keyed_ = false;
    bool pending_ = false;
    uint64_t requests_ = 0;
    uint64_t granted_ = 0;
};

// Keep the fractional microseconds of e.g. 60000/1001 Hz. Quantizing to
// integer microseconds per frame advances the core clock over a long session.
inline int64_t frame_period_ns(double fps) {
    return std::llround(1e9 / fps);
}

// Only an observed down/up pair between samples needs stretching. A release
// after an observed press takes effect immediately. Direction changes always
// use the newest state, so a fast reversal cannot press left and right.
class ShortTaps {
public:
    void change(uint32_t old_mask, uint32_t mask) {
        constexpr uint32_t directions = 0xf0u; // libretro up/down/left/right
        pending_ |= mask & ~old_mask & ~directions;
    }
    uint32_t sample(uint32_t mask, bool new_frame) {
        if (new_frame) held_ = 0;
        held_ |= pending_ & ~mask;
        pending_ = 0;
        return mask | held_;
    }
private:
    uint32_t pending_ = 0;
    uint32_t held_ = 0;
};

/* The bitrate under what the receiver reports once a second over the data
 * channel: the share of packets lost (after NACK) and the round trip.
 *
 *   hold   2-10% loss, or a round trip up once: no cut, no climb (wifi's
 *          everyday loss is repaired by NACK and isn't the bitrate's fault)
 *   cut    x(1 - loss/2) on >10% loss in one report or >5% two in a row; with
 *          a queue behind the loss (or a quarter lost) straight to 0.85x of
 *          what the receiver got: a link that shrank from 15 to 4 Mbps was a
 *          frozen picture for as long as small cuts took to get there;
 *          on a round trip past max(1.5x base, base + 30 ms) two reports
 *          running and still rising (a queue building): 0.85x; or four
 *          running (a queue standing full: a link sent exactly what it
 *          carries): to 0.85x of what the receiver got (its received kbps:
 *          the link's real size), at most 0.85x the target. Rebase on a
 *          stable higher RTT with clean delivery: at the ceiling, when the
 *          game sends far less than it may, or when a cut didn't shorten the
 *          trip (a queue would be shorter). Only fall back to the old
 *          quiet-scene heuristic when no sender sample is available.
 *   climb  after 2 clean reports: x1.5 a second back to 85% of last_good (the
 *          rate before this episode's first cut), +8% a second to last_good,
 *          then +8% per 2 s probing past it to the ceiling; never more than
 *          twice what is being sent (an encoder follows in steps, and a rate
 *          nobody sent proves nothing). with no last_good
 *          (a cold start) x1.25 a second. a cut within 5 s of getting back to
 *          last_good means it wasn't good: last_good comes down 15%; a cut
 *          after climbing (still short of last_good) makes the rate that
 *          failed the new last_good
 *
 * never above the configured bitrate (the ceiling) or below 300 kbps */
class RateController {
public:
    static constexpr int kFloorKbps = 300;

    RateController() : RateController(8000) {}
    explicit RateController(int ceiling_kbps) { set_ceiling(ceiling_kbps); }

    void set_ceiling(int ceiling_kbps) {
        ceiling_ = std::max(kFloorKbps, ceiling_kbps);
        floor_ = std::min(kFloorKbps, ceiling_);
        target_ = ceiling_;
        last_good_ = 0;
        in_episode_ = false;
        clean_ = 0;
        high_jitter_run_ = 0;
    }

    // a new peer: what was learnt about the last one's link (its round
    // trip, a queue, an episode) says nothing about this one
    void reset_link() {
        rtts_.clear();
        delivered_run_ = 0;
        high_run_ = 0;
        high_jitter_run_ = 0;
        standing_ = false;
        prev_high_ = false;
        prev_rtt_ = 0.0;
        prev_loss_ = 0.0;
        clean_ = 0;
        last_good_ = 0;
        in_episode_ = false;
        raised_in_episode_ = false;
        reached_good_at_ = -100.0;
    }

    // start below the ceiling with nothing known (a cold climb from here)
    void start_at(int kbps) {
        target_ = std::clamp(kbps, floor_, ceiling_);
        last_good_ = 0;
        in_episode_ = false;
    }

    // a receiver report: packets lost since the last one (%), the round trip
    // (ms; 0 unknown), the video it received (kbps; 0 unknown), what the
    // encoder sends now (kbps; 0: the target), and video arrival jitter (ms;
    // 0 unknown). Reacts early to rising delay / jitter gradient before packet
    // loss occurs. returns the new target, or 0 if unchanged
    int on_report(double loss_pct, double rtt_ms, double now_s, double recv_kbps = 0.0,
                  double applied_kbps = 0.0, double jitter_ms = 0.0, Delivery delivery = {}) {
        if (applied_kbps <= 0) applied_kbps = target_;
        drain_ms_ = 0.0;
        bool high = false, rtt_trigger = false, jitter_trigger = false;
        standing_ = false;
        double base = 0.0;
        if (rtt_ms <= 0) delivered_run_ = 0;
        if (rtt_ms > 0) {
            rtts_.push_back(rtt_ms);
            if (rtts_.size() > 30) rtts_.pop_front();
            base = *std::min_element(rtts_.begin(), rtts_.end());
            high = rtt_ms > std::max(base * 1.5, base + 30.0);
            high_run_ = high ? high_run_ + 1 : 0;
            // A millisecond of noise on a higher-latency path is not a
            // growing queue. Require corroboration before sacrificing detail.
            bool rising = high && prev_high_ && rtt_ms > prev_rtt_ + 3.0;
            bool standing = high_run_ >= 4;
            // Never rebase during a recovery probe. A rate just above the
            // real limit can get nearly all its packets through a full queue.
            // Compare against encoded payload, allowing packetization and
            // sampling skew. Require four clean seconds and a flat RTT.
            const bool measured = delivery.sent_kbps > 0;
            const double sent = measured ? delivery.sent_kbps : applied_kbps;
            // The sender and receiver do not sample on the same frame.
            // Compare across the whole high-RTT window, so moving a large
            // IDR across one sample boundary cannot cause a bitrate cut.
            // Below the ceiling a rate just above the link's gets through a
            // full queue too, so only when the game sends far less than it
            // may, or when the last cut didn't move the round trip at all.
            const bool telling = target_ == ceiling_ || (measured && sent < applied_kbps * 0.7) || cut_rtt_ > 0;
            const bool clean = high && telling && loss_pct == 0 && jitter_ms < 10 &&
                               delivery.buffer_ms < 45 && recv_kbps > 0;
            if (!high) cut_rtt_ = 0;
            if (!clean || high_run_ == 1) delivered_run_ = 0;
            if (clean) {
                if (!delivered_run_) window_sent_ = window_received_ = 0;
                window_sent_ += sent;
                window_received_ += recv_kbps;
                ++delivered_run_;
            }
            bool delivered = false;
            if (standing && delivered_run_ >= 4 && rtts_.size() >= 4) {
                const auto range = std::minmax_element(rtts_.end() - 4, rtts_.end());
                delivered = *range.second - *range.first <= 3.0 &&
                            window_received_ >= window_sent_ * 0.98;
                if (delivered && cut_rtt_ > 0 && target_ != ceiling_)
                    delivered = std::abs(rtt_ms - cut_rtt_) <= 3.0;
            }
            if (standing && !rising && recv_kbps > 0 && ((!measured && recv_kbps < applied_kbps * 0.7) || delivered)) {
                // A route change can arrive during ramp-up or at full rate.
                // Keep the standing-queue response for partial delivery.
                rtts_.assign(1, rtt_ms);
                cut_rtt_ = 0;
                high_run_ = 0;
                high = false;
                standing = false;
                base = rtt_ms;
            }
            rtt_trigger = rising || standing;
            standing_ = standing;
            // Delay-gradient / jitter-trend reaction: trim proactively before
            // the queue fills enough to spike RTT by >30 ms or drop packets.
            if (jitter_ms >= 20.0 && rtt_ms > base + 12.0) {
                high_jitter_run_++;
                if (high_jitter_run_ >= 2 || (jitter_ms >= 30.0 && prev_rtt_ > 0.0 && rtt_ms > prev_rtt_ + 5.0)) {
                    jitter_trigger = true;
                }
            } else {
                high_jitter_run_ = 0;
            }
            prev_high_ = high;
            prev_rtt_ = rtt_ms;
        }
        bool loss_trigger = loss_pct > 10.0 || (loss_pct > 5.0 && prev_loss_ > 5.0);
        prev_loss_ = loss_pct;

        if (loss_trigger || rtt_trigger || jitter_trigger) {
            clean_ = 0;
            if (cuts_ > 0 && now_s - last_cut_ < 0.9) return 0;  // the last cut hasn't shown yet
            double factor = 1.0;
            if (loss_trigger) factor = 1.0 - 0.5 * std::min(loss_pct, 100.0) / 100.0;
            if (rtt_trigger) factor = std::min(factor, 0.85);
            if (jitter_trigger) factor = std::min(factor, 0.88);
            int next = std::max(floor_, static_cast<int>(target_ * factor));
            // the link's real size: what got through
            const bool drowned = loss_pct > 10.0 && (high || loss_pct > 25.0) && recv_kbps < applied_kbps * 0.9;
            if ((standing_ || drowned) && recv_kbps > 0)
                next = std::max(floor_, std::min(next, static_cast<int>(recv_kbps * 0.85)));
            if (drowned && base > 0) drain_ms_ = std::clamp(rtt_ms - base, 0.0, 500.0);
            // what was really sent when it failed: the encoder follows the
            // target in steps, and a target it never reached worked for nobody
            const int sent = std::max(floor_, std::min(target_, static_cast<int>(applied_kbps)));
            if (rtt_trigger) high_run_ = 0;
            // a queue is shorter four reports after this, a longer way isn't
            if (standing_ && rtt_ms > 0) cut_rtt_ = rtt_ms;
            if (jitter_trigger) high_jitter_run_ = 0;
            if (in_episode_ && raised_in_episode_) {
                // climbed back and failed again: the rate that just failed is
                // the most this link takes for now
                last_good_ = std::min(last_good_, sent);
                raised_in_episode_ = false;
            }
            if (!in_episode_) {
                in_episode_ = true;
                raised_in_episode_ = false;
                if (last_good_ > 0 && now_s - reached_good_at_ < 5.0) {
                    last_good_ = std::max(floor_, static_cast<int>(last_good_ * 0.85));
                } else {
                    last_good_ = sent;
                }
            }
            last_cut_ = now_s;
            if (next == target_) return 0;
            target_ = next;
            cuts_++;
            return target_;
        }
        if (loss_pct >= 2.0 || high || jitter_ms >= 15.0) {  // hold while jitter is elevated
            clean_ = 0;
            return 0;
        }
        clean_++;
        if (clean_ < 2 || target_ >= ceiling_ || now_s - last_raise_ < 0.9) return 0;
        int next = target_;
        if (last_good_ > 0 && target_ < static_cast<int>(last_good_ * 0.85)) {
            next = std::min(static_cast<int>(last_good_ * 0.85), static_cast<int>(target_ * 1.5));
        } else if (last_good_ > 0 && target_ < last_good_) {
            next = std::min(last_good_, static_cast<int>(target_ * 1.08) + 1);
        } else if (last_good_ > 0 &&
                   (in_episode_ || now_s - reached_good_at_ < 5.0 || target_ < last_good_ * 5 / 4)) {
            if (now_s - last_raise_ < 1.9) return 0;  // past what worked: probe slowly
            next = static_cast<int>(target_ * 1.08) + 1;
        } else {
            // nothing known, or 5 s and a quarter past what worked with no
            // cut: what worked was a thin link that has gone (a long squeeze
            // set it low)
            next = static_cast<int>(target_ * 1.25) + 1;
        }
        next = std::min({ceiling_, next, static_cast<int>(applied_kbps * 2.0) + 1});
        if (next <= target_) return 0;
        if (in_episode_ && last_good_ > 0 && next >= last_good_) {
            in_episode_ = false;
            reached_good_at_ = now_s;
        }
        target_ = next;
        last_raise_ = now_s;
        raises_++;
        raised_in_episode_ = in_episode_;
        return target_;
    }

    int target() const { return target_; }
    int ceiling() const { return ceiling_; }
    int floor() const { return floor_; }
    int last_good() const { return last_good_; }
    // after the last report: how much is still queued on a link that couldn't
    // carry it (ms). whatever is sent now waits behind that, or falls off
    double drain_ms() const { return drain_ms_; }
    uint64_t cuts() const { return cuts_; }
    uint64_t raises() const { return raises_; }

private:
    int ceiling_ = 8000;
    int floor_ = kFloorKbps;
    int target_ = 8000;
    double drain_ms_ = 0.0;
    int last_good_ = 0;
    bool in_episode_ = false;
    bool raised_in_episode_ = false;
    double reached_good_at_ = -100.0;
    int clean_ = 0;
    double prev_loss_ = 0.0;
    bool prev_high_ = false;
    int high_run_ = 0;
    double window_sent_ = 0;
    double window_received_ = 0;
    double cut_rtt_ = 0;
    int delivered_run_ = 0;
    int high_jitter_run_ = 0;
    bool standing_ = false;
    double prev_rtt_ = 0.0;
    double last_cut_ = -100.0;
    double last_raise_ = -100.0;
    uint64_t cuts_ = 0;
    uint64_t raises_ = 0;
    std::deque<double> rtts_;
};

/* The bitrate the encoder gets, from the controller's target: one of the
 * ceiling's ~25% steps (ceiling x 0.8^k), and at most one change per
 * `min_interval` (NVENC turns every bitrate change into an IDR: FFmpeg's
 * reconfig resets the encoder). Down: the step at or under the target. Up:
 * a step the target nearly reaches (7%), so 1% under the ceiling isn't held a
 * step low.
 *
 * An encoder that has to be opened again for it (AMF, VAAPI) gets bigger steps
 * and a longer wait after a cut (`step`, `cut_gap`). */
class BitratePlan {
public:
    BitratePlan(int ceiling_kbps, int floor_kbps, double min_interval_s, double step = 0.8, double cut_gap_s = 0.5)
        : ceiling_(ceiling_kbps), floor_(std::min(floor_kbps, ceiling_kbps)), min_interval_(min_interval_s),
          step_(step), cut_gap_(std::min(cut_gap_s, min_interval_s)), applied_(ceiling_kbps) {}

    int step_for(int target, int current) const {
        if (target >= ceiling_) return ceiling_;
        // the same margin both ways: a step taken for a target a little under
        // it would be left again the next moment, and taken again
        if (target < current && target >= current * kNear) return current;
        const double reach = target < current ? target : target / kNear;
        double below = floor_;
        for (double l = ceiling_; l >= floor_; l *= step_) {
            if (l > reach) continue;
            below = l;
            break;
        }
        const int pick = std::max(floor_, static_cast<int>(std::lround(below)));
        return target < current ? pick : std::max(pick, current);
    }

    // the new encoder bitrate, or 0 for no change now. raises wait out
    // min_interval; a cut doesn't (a link that just shrank can't wait 2 s),
    // only `cut_gap` after the last cut
    int update(int target, double now_s) {
        int want = step_for(target, applied_);
        if (want == applied_) return 0;
        if (want > applied_ && now_s - last_change_ < min_interval_) return 0;
        if (want < applied_ && now_s - last_down_ < cut_gap_) return 0;
        if (want < applied_) last_down_ = now_s;
        applied_ = want;
        last_change_ = now_s;
        return applied_;
    }

    int applied() const { return applied_; }

private:
    static constexpr double kNear = 0.93;
    int ceiling_;
    int floor_;
    double min_interval_;
    double step_;
    double cut_gap_;
    int applied_;
    double last_change_ = -100.0;
    double last_down_ = -100.0;
};

/* A thinner picture for a thin link: below `low` kbps for 3 s the stream
 * drops a step in height (an 8 kbps-per-line picture goes to blocks; fewer
 * lines at the same bitrate stay sharp); below `low2` for 3 s more it drops
 * to half height at half the frame rate (a busy game at 300 kbps overshoots
 * any 60 fps picture). at or above the step's `high` for 5 s it goes back one
 * step. returns the level: 0 full, 1 reduced, 2 half height + half rate */
class QualityStep {
public:
    explicit QualityStep(int low_kbps = 1500, int high_kbps = 2500, int low2_kbps = 700, int high2_kbps = 1200)
        : low_(low_kbps), high_(high_kbps), low2_(low2_kbps), high2_(high2_kbps) {}

    int update(int kbps, double now_s) {
        int down = level_ == 0 ? low_ : low2_;
        int up = level_ == 2 ? high2_ : high_;
        if (level_ < 2 && kbps < down) {
            if (since_ < 0 || rising_) since_ = now_s;
            rising_ = false;
            if (now_s - since_ >= 3.0) {
                ++level_;
                since_ = -1;
            }
        } else if (level_ > 0 && kbps >= up) {
            if (since_ < 0 || !rising_) since_ = now_s;
            rising_ = true;
            if (now_s - since_ >= 5.0) {
                --level_;
                since_ = -1;
            }
        } else {
            since_ = -1;
        }
        return level_;
    }

    int level() const { return level_; }

private:
    int low_;
    int high_;
    int low2_;
    int high2_;
    bool rising_ = false;
    int level_ = 0;
    double since_ = -1;
};

/* One writer, any number of readers on any thread (a threaded core polls
 * input from its own): the reader retries until it copied a value no write
 * overlapped, so a frame never reads half of one input and half the next */
template <typename T>
class SeqLock {
    static_assert(std::is_trivially_copyable<T>::value, "SeqLock holds plain data");
    static constexpr size_t kWords = (sizeof(T) + 7) / 8;

public:
    void store(const T &value) {
        uint64_t buf[kWords] = {};
        std::memcpy(buf, &value, sizeof(T));
        const uint32_t s = seq_.load(std::memory_order_relaxed);
        seq_.store(s + 1, std::memory_order_relaxed);
        std::atomic_thread_fence(std::memory_order_release);
        for (size_t i = 0; i < kWords; ++i) words_[i].store(buf[i], std::memory_order_relaxed);
        seq_.store(s + 2, std::memory_order_release);
    }

    T load() const {
        uint64_t buf[kWords];
        uint32_t s1 = 0, s2 = 0;
        do {
            s1 = seq_.load(std::memory_order_acquire);
            for (size_t i = 0; i < kWords; ++i) buf[i] = words_[i].load(std::memory_order_relaxed);
            std::atomic_thread_fence(std::memory_order_acquire);
            s2 = seq_.load(std::memory_order_relaxed);
        } while ((s1 & 1u) || s1 != s2);
        T value;
        std::memcpy(&value, buf, sizeof(T));
        return value;
    }

private:
    std::atomic<uint32_t> seq_{0};
    std::array<std::atomic<uint64_t>, kWords> words_{};
};

/* Per-peer rate controllers across the host (seat 0) and up to 4 remote player
 * peers (seats 1..4). Because all peers share the single H.264 encode, the
 * encoder's target is the conservative minimum across peers that reported
 * recently (within kStaleSeconds), and Opus FEC receives the maximum reported
 * loss across active peers. A WAN peer cold-starts at min(ceiling, kWanStartKbps)
 * and climbs cleanly via RateController instead of bursting at full LAN rate. */
class PeerRatePool {
public:
    static constexpr size_t kMaxPeers = 5;
    static constexpr int kWanStartKbps = 6000;
    static constexpr double kStaleSeconds = 5.0;

    explicit PeerRatePool(int ceiling_kbps = 8000) { set_ceiling(ceiling_kbps); }

    void set_ceiling(int ceiling_kbps) {
        last_requested_ = ceiling_ = std::max(RateController::kFloorKbps, ceiling_kbps);
        for (size_t i = 0; i < kMaxPeers; ++i) {
            peers_[i].set_ceiling(ceiling_);
            seen_at_[i] = -1e9;
            loss_[i] = 0.0;
        }
    }

    void reset_peer(size_t idx) {
        if (idx >= kMaxPeers) return;
        peers_[idx].reset_link();
        loss_[idx] = 0.0;
    }

    void clear_peer(size_t idx) {
        if (idx >= kMaxPeers) return;
        peers_[idx].set_ceiling(ceiling_);
        seen_at_[idx] = -1e9;
        loss_[idx] = 0.0;
    }

    int start_wan_peer(size_t idx, double now_s) {
        if (idx >= kMaxPeers) return ceiling_;
        peers_[idx].reset_link();
        peers_[idx].start_at(std::min(ceiling_, kWanStartKbps));
        seen_at_[idx] = now_s;
        loss_[idx] = 0.0;
        last_requested_ = effective_target(now_s);
        return last_requested_;
    }

    int on_report(size_t idx, double loss_pct, double rtt_ms, double now_s,
                  double recv_kbps = 0.0, double applied_kbps = 0.0, double jitter_ms = 0.0, Delivery delivery = {}) {
        if (idx >= kMaxPeers) return 0;
        const int step = peers_[idx].on_report(loss_pct, rtt_ms, now_s, recv_kbps, applied_kbps, jitter_ms, delivery);
        seen_at_[idx] = now_s;
        loss_[idx] = std::clamp(loss_pct, 0.0, 100.0);
        const int next_eff = effective_target(now_s);
        // A peer can leave or time out between reports. Compare against the
        // encoder request, since both snapshots taken now would omit that peer.
        if (next_eff != last_requested_ || step > 0) {
            last_requested_ = next_eff;
            return next_eff;
        }
        return 0;
    }

    // RateController::drain_ms, while nobody else is on the stream: a guest's
    // full link doesn't stop everyone's picture
    double drain_ms(size_t idx, double now_s) const {
        if (idx >= kMaxPeers) return 0.0;
        for (size_t i = 0; i < kMaxPeers; ++i)
            if (i != idx && now_s - seen_at_[i] <= kStaleSeconds) return 0.0;
        return peers_[idx].drain_ms();
    }

    int effective_target(double now_s) const {
        int best = ceiling_;
        bool any = false;
        for (size_t i = 0; i < kMaxPeers; ++i) {
            if (now_s - seen_at_[i] <= kStaleSeconds) {
                best = std::min(best, peers_[i].target());
                any = true;
            }
        }
        return any ? best : peers_[0].target();
    }

    int opus_fec_loss_pct(double now_s) const {
        double worst = 0.0;
        for (size_t i = 0; i < kMaxPeers; ++i) {
            if (now_s - seen_at_[i] <= kStaleSeconds) {
                worst = std::max(worst, loss_[i]);
            }
        }
        if (worst <= 0.0) return 0;
        return std::clamp(static_cast<int>(std::ceil(worst)), 1, 100);
    }

    uint64_t total_cuts() const {
        uint64_t sum = 0;
        for (const auto &p : peers_) sum += p.cuts();
        return sum;
    }

    uint64_t total_raises() const {
        uint64_t sum = 0;
        for (const auto &p : peers_) sum += p.raises();
        return sum;
    }

    const RateController &primary() const { return peers_[0]; }
    int ceiling() const { return ceiling_; }

private:
    int ceiling_ = 8000;
    int last_requested_ = 8000;
    std::array<RateController, kMaxPeers> peers_{};
    std::array<double, kMaxPeers> seen_at_{-1e9, -1e9, -1e9, -1e9, -1e9};
    std::array<double, kMaxPeers> loss_{};
};

/* Compact 24-byte little-endian binary DataChannel input packet (version 1):
 *   [0]     magic 'S' (0x53)
 *   [1]     type/ver  (0x01 = input snapshot)
 *   [2]     slot      (1..4)
 *   [3]     reserved  (0)
 *   [4..7]  buttons_mask (uint32 LE)
 *   [8..15] axes[0..3]   (4 x int16 LE)
 *   [16..19] seq         (uint32 LE)
 *   [20..23] epoch       (uint32 LE)
 * and version 2 (type 0x02, 26 bytes), the same and then how far the two
 * triggers are pulled, which a remote play bridge has always taken:
 *   [24]    l2           (0..255)
 *   [25]    r2           (0..255)
 * Eliminates JSON allocation & parsing on the 250 Hz gamepad poll hot path. */
struct BinaryInputPacket {
    int slot = 1;
    uint32_t buttons = 0;
    std::array<int16_t, 4> axes{0, 0, 0, 0};
    uint8_t l2 = 0;
    uint8_t r2 = 0;
    uint64_t seq = 0;
    uint64_t epoch = 1;
};

inline bool parse_binary_input_packet(const uint8_t *data, size_t size, BinaryInputPacket &out) {
    if (!data || size < 24 || data[0] != 0x53u) return false;
    const bool pulls = data[1] == 0x02u;
    if ((!pulls && data[1] != 0x01u) || (pulls && size < 26)) return false;
    auto u16 = [&](size_t off) -> uint16_t {
        return static_cast<uint16_t>(data[off]) | (static_cast<uint16_t>(data[off + 1]) << 8);
    };
    auto u32 = [&](size_t off) -> uint32_t {
        return static_cast<uint32_t>(data[off]) | (static_cast<uint32_t>(data[off + 1]) << 8) |
               (static_cast<uint32_t>(data[off + 2]) << 16) | (static_cast<uint32_t>(data[off + 3]) << 24);
    };
    out.slot = static_cast<int>(data[2]);
    if (out.slot < 1 || out.slot > 4) out.slot = 1;
    out.buttons = u32(4);
    for (size_t i = 0; i < 4; ++i) out.axes[i] = static_cast<int16_t>(u16(8 + i * 2));
    out.seq = u32(16);
    out.epoch = u32(20);
    out.l2 = pulls ? data[24] : uint8_t{0};
    out.r2 = pulls ? data[25] : uint8_t{0};
    return true;
}

// A v4-capable peer accepts a v2 snapshot with at most two earlier
// button transitions appended, oldest first. Only recover gaps in this
// seat and handoff. The session still checks ownership, epoch and order.
class PadHistory {
    std::array<uint64_t, 4> last_{};
public:
    template<class Send>
    void receive(const uint8_t *data, size_t size, Send send) {
        BinaryInputPacket now{};
        if (!parse_binary_input_packet(data, size, now)) return;
        auto &last = last_[now.slot - 1];
        if (data[1] == 2 && (size == 52 || size == 78)) {
            for (size_t i = 26; i < size; i += 26) {
                BinaryInputPacket old{};
                if (data[i + 1] != 2 || !parse_binary_input_packet(data + i, 26, old) ||
                    old.slot != now.slot || old.epoch != now.epoch ||
                    old.seq <= last || old.seq >= now.seq) continue;
                send(old);
                last = old.seq;
            }
        }
        send(now);
        last = std::max(last, now.seq);
    }
};

// a trigger as a core reads it (RETRO_DEVICE_INDEX_ANALOG_BUTTON, 0..0x7fff):
// how far it's pulled, or all the way for one that's only a button
inline int16_t trigger_axis(uint8_t pull, bool pressed) {
    if (pull > 0) return static_cast<int16_t>(static_cast<int>(pull) * 0x7fff / 255);
    return pressed ? int16_t{0x7fff} : int16_t{0};
}

/**
 * What a game wants each controller's two motors to do. A core sets one motor
 * at a time and most set both every frame: each call went out as a message of
 * its own with the other motor at 0, so the two cancelled each other sixty
 * times a second. This keeps both, and says when there's something to send:
 * a change at once, a rumble that's still on every `again` seconds (a client
 * plays it for a moment only, so a lost message never leaves a pad buzzing).
 */
class PadRumble {
public:
    static constexpr int kPorts = 4;
    struct Motors {
        float strong = 0.0f;
        float weak = 0.0f;
        bool operator==(const Motors &o) const { return strong == o.strong && weak == o.weak; }
        bool off() const { return strong <= 0.0f && weak <= 0.0f; }
    };

    void set(int port, bool strong_motor, float strength) {
        if (port < 0 || port >= kPorts) return;
        (strong_motor ? want_[port].strong : want_[port].weak) = std::clamp(strength, 0.0f, 1.0f);
    }
    void stop() { want_ = {}; }

    // once a frame: true when `out` is to be sent to this port's player
    bool due(int port, double now, Motors &out, double again = 0.1) {
        if (port < 0 || port >= kPorts) return false;
        const Motors &w = want_[port];
        const bool changed = !(w == sent_[port]);
        if (!changed && (w.off() || now - sent_at_[port] < again)) return false;
        sent_[port] = w;
        sent_at_[port] = now;
        out = w;
        return true;
    }

private:
    std::array<Motors, kPorts> want_{};
    std::array<Motors, kPorts> sent_{};
    std::array<double, kPorts> sent_at_{};
};

// Run one real frame and show a speculative frame only after the
// checkpoint succeeded. Failure disables further speculation for this
// session. An unsaved canonical frame must never be advanced again.
template<class Run, class Save, class Restore>
bool run_ahead_tick(int extra, bool &suppress, Run run, Save save, Restore restore) {
    suppress = true;
    run();
    if (!save()) {
        suppress = false;
        return false;
    }
    for (int i = 1; i < extra; ++i) run();
    suppress = false;
    run();
    return restore();
}

/**
 * How many run-ahead frames a machine can afford. Each one is the whole game
 * run again inside one frame's time: past what the server can do, the game
 * itself slowed down, which is worse than the lag it was hiding. The spare
 * frames go one at a time while the work takes too much of the frame (at once
 * when it takes more than all of it: bsnes began each game at half speed for
 * three seconds), and one comes back after a minute with plenty of room.
 */
class RunAheadBudget {
public:
    // `want` frames asked for; `ms` the last tick's work, `period_ms` its time
    int allow(int want, double ms, double period_ms, double now) {
        if (want <= 0 || period_ms <= 0.0) return std::max(0, want);
        // the plain average at first: one slow frame at the start isn't the machine
        if (ms > 0.0) avg_ += (ms - avg_) * std::max(0.03, 1.0 / ++seen_);
        const double share = avg_ / period_ms;
        if (seen_ >= kEnough && (share > 1.0 || now - moved_at_ >= kSettle)) {
            if (share > kTooMuch && cap_ > 0 && std::min(cap_, want) > 0) {
                // past the whole frame: straight to what fits, each frame costs the same
                const int runs = std::min(cap_, want) + 1;
                const int fits = share > 1.0 ? static_cast<int>(kTooMuch * runs / share) : runs - 1;
                cap_ = std::max(0, fits - 1);
                moved(now);
            } else if (cap_ < want && share < kPlenty && now - moved_at_ >= wait_) {
                cap_++;
                wait_ *= 2.0;  // one that didn't hold isn't tried again so soon
                moved(now);
            }
        }
        return std::min(want, cap_);
    }

private:
    static constexpr double kTooMuch = 0.8;
    static constexpr double kPlenty = 0.35;
    static constexpr double kSettle = 2.0;
    static constexpr int kEnough = 15;  // frames
    void moved(double now) {
        moved_at_ = now;
        avg_ = 0.0;
        seen_ = 0;
    }
    double avg_ = 0.0;
    int seen_ = 0;
    double moved_at_ = -1e9;
    double wait_ = 60.0;
    int cap_ = 8;
};

/**
 * When a picture that stopped changing is sent again. A paused game, a menu a
 * core doesn't redraw: no new frame came, so a new viewer saw nothing, a
 * receiver's ask for a keyframe was never answered, and a last frame whose
 * packets were lost stayed broken (nothing came after it to show the gap).
 * Twice after it stops, then only when a keyframe is asked for.
 */
class StillPicture {
public:
    // a new frame went out at `now` (seconds)
    void frame(double now) {
        last_ = now;
        repeats_ = 0;
    }
    // how long to wait for a new frame before asking due()
    double wait_s() const { return repeats_ == 0 ? kFirst : kPoll; }
    // no new frame came: send the last one again?
    bool due(double now, bool key_wanted) {
        const double still = now - last_ + kSlack;  // a timer that woke a hair early
        const bool settle = (repeats_ == 0 && still >= kFirst) || (repeats_ == 1 && still >= kSecond);
        if (!settle && !(key_wanted && still >= kPoll)) return false;
        if (repeats_ < 2) repeats_++;
        return true;
    }

private:
    static constexpr double kFirst = 0.1;
    static constexpr double kSecond = 0.4;
    static constexpr double kPoll = 0.05;
    static constexpr double kSlack = 0.005;
    double last_ = 0.0;
    int repeats_ = 2;
};

}  // namespace soulsync
