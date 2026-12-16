/* The stream's small decisions, kept apart from FFmpeg and libdatachannel so
 * each is unit tested (tests/stream_control_test.cpp):
 *
 *   AudioClock       where each block of sound sits on the wall clock: a game
 *                    running below full speed (or a pause) leaves a gap instead
 *                    of sound that arrives later and later
 *   KeyframeGate     a receiver's keyframe requests (PLI/FIR), at most one
 *                    keyframe per interval
 *   RateController   the bitrate under loss and delay: down fast, up slowly,
 *                    never past the configured ceiling
 *   vbv_bits         a one-frame encoder buffer: no frame much bigger than the rest
 */
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <deque>

namespace soulsync {

// the encoder's buffer for one frame at this bitrate (bits): a keyframe can't
// be ten frames' worth, and the stream never queues behind one
inline int64_t vbv_bits(int bitrate_kbps, double fps) {
    double f = fps > 1.0 ? fps : 60.0;
    return std::max<int64_t>(8000, static_cast<int64_t>(std::llround(bitrate_kbps * 1000.0 / f)));
}

/* The sound's place on the wall clock.
 *
 * Each block of resampled sound gets a timeline position in 48 kHz samples.
 * Normally blocks follow on (position += size): the sound is continuous. But
 * the sound is made as fast as the game runs, and a receiver plays it at real
 * time: a game running at 90% speed sends 0.9 s of sound a second, every
 * packet a little later than its timestamp says it should be. The receiver
 * reads that as a network getting worse and grows its buffer (Chrome's went
 * to 0.7 s, its target to 1.5 s) while the picture stays immediate: the sound
 * drifts further and further behind the picture.
 *
 * So the timeline is held to the wall clock: when the sound falls more than
 * `slack` behind real time, the timeline jumps forward to real time (the
 * receiver hears a short gap, as a slow game sounds anyway, and its buffer
 * stays small); when it runs more than `slack` ahead (a core that makes more
 * sound than it says), the block is dropped. */
class AudioClock {
public:
    explicit AudioClock(int rate = 48000, int slack_samples = 2400) : rate_(rate), slack_(slack_samples) {}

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

    int64_t lag_samples() const { return lag_; }
    double lag_ms() const { return lag_ * 1000.0 / rate_; }
    uint64_t gaps() const { return gaps_; }
    uint64_t drops() const { return drops_; }
    void reset() { *this = AudioClock(rate_, slack_); }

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
 * the way; every ask answered would be a keyframe storm on a lossy link */
class KeyframeGate {
public:
    explicit KeyframeGate(double min_interval_s = 0.3) : min_interval_(min_interval_s) {}

    // a request at now_s: true when it should make a keyframe
    bool request(double now_s) {
        requests_++;
        if (granted_ > 0 && now_s - last_ < min_interval_) return false;
        last_ = now_s;
        granted_++;
        return true;
    }

    uint64_t requests() const { return requests_; }
    uint64_t granted() const { return granted_; }

private:
    double min_interval_;
    double last_ = 0.0;
    uint64_t requests_ = 0;
    uint64_t granted_ = 0;
};

/* The bitrate under what the receiver reports (loss, round trip), once a
 * second over the data channel. Down at once when packets are lost or the
 * round trip climbs (a queue is building); up 10% at a time after a few clean
 * seconds; never above the configured bitrate (the ceiling) or below a floor */
class RateController {
public:
    explicit RateController(int ceiling_kbps = 8000) { set_ceiling(ceiling_kbps); }

    void set_ceiling(int ceiling_kbps) {
        ceiling_ = std::max(500, ceiling_kbps);
        floor_ = std::max(500, ceiling_ / 8);
        target_ = ceiling_;
        clean_ = 0;
    }

    // a receiver report: the share of packets lost since the last one (%), and
    // the round trip (ms; 0 unknown). returns the new target, or 0 if unchanged
    int on_report(double loss_pct, double rtt_ms, double now_s) {
        if (rtt_ms > 0) {
            rtts_.push_back(rtt_ms);
            if (rtts_.size() > 30) rtts_.pop_front();
        }
        double base = rtts_.empty() ? 0.0 : *std::min_element(rtts_.begin(), rtts_.end());
        // a round trip well past its own best: a queue is building on the way
        bool queueing = rtt_ms > 0 && base > 0 && rtt_ms > std::max(base * 2.0, base + 60.0);
        double cut = 1.0;
        if (loss_pct >= 10.0) cut = 0.6;
        else if (loss_pct >= 4.0) cut = 0.8;
        else if (loss_pct >= 2.0 || queueing) cut = 0.9;

        if (cut < 1.0) {
            clean_ = 0;
            if (now_s - last_cut_ < 1.0 && cuts_ > 0) return 0;  // the last cut hasn't shown yet
            int next = std::max(floor_, static_cast<int>(target_ * cut));
            if (next == target_) return 0;
            target_ = next;
            last_cut_ = now_s;
            cuts_++;
            return target_;
        }
        if (loss_pct < 1.0) clean_++;
        else clean_ = 0;
        if (target_ >= ceiling_ || clean_ < 3 || now_s - last_raise_ < 3.0 || now_s - last_cut_ < 3.0) return 0;
        int next = std::min(ceiling_, std::max(target_ + 250, static_cast<int>(target_ * 1.1)));
        target_ = next;
        last_raise_ = now_s;
        raises_++;
        clean_ = 0;
        return target_;
    }

    int target() const { return target_; }
    int ceiling() const { return ceiling_; }
    int floor() const { return floor_; }
    uint64_t cuts() const { return cuts_; }
    uint64_t raises() const { return raises_; }

private:
    int ceiling_ = 8000;
    int floor_ = 1000;
    int target_ = 8000;
    int clean_ = 0;
    double last_cut_ = -100.0;
    double last_raise_ = -100.0;
    uint64_t cuts_ = 0;
    uint64_t raises_ = 0;
    std::deque<double> rtts_;
};

}  // namespace soulsync
