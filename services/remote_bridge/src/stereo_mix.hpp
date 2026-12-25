/* A PC's surround sound mixed to stereo, for a player who can't take it as it
 * is: somebody watching along in a browser that knows only stereo. Whoever can
 * play it gets the PC's own packets, untouched.
 *
 * SPDX-License-Identifier: LicenseRef-AGPL-3.0-only-OpenSSL
 */
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <vector>

#include "bridge_core.hpp"

#ifdef SOULSYNC_WITH_OPUS
#include <opus/opus.h>
#include <opus/opus_multistream.h>
#endif

namespace soulsync_bridge {

// front left and right, centre, bass, then the pairs behind and beside. the
// centre is where the voices are; the bass channel alone is left out, as
// everywhere when it's mixed down
inline void mix_to_stereo(const float *in, size_t frames, int channels, float *out) {
    constexpr float kFront = 0.55f, kCentre = 0.39f, kAround = 0.39f;
    for (size_t i = 0; i < frames; ++i, in += channels, out += 2) {
        float left = in[0] * kFront, right = in[1] * kFront;
        if (channels >= 3) {
            left += in[2] * kCentre;
            right += in[2] * kCentre;
        }
        for (int c = 4; c + 1 < channels; c += 2) {
            left += in[c] * kAround;
            right += in[c + 1] * kAround;
        }
        out[0] = std::clamp(left, -1.0f, 1.0f);
        out[1] = std::clamp(right, -1.0f, 1.0f);
    }
}

class StereoMix {
public:
    StereoMix() = default;
    StereoMix(const StereoMix &) = delete;
    StereoMix &operator=(const StereoMix &) = delete;

#ifdef SOULSYNC_WITH_OPUS
    static constexpr bool kWorks = true;
    ~StereoMix() { drop(); }

    // one packet in, one out; empty when it can't be read
    const std::vector<uint8_t> &mix(const SoundLayout &sound, const uint8_t *data, size_t size) {
        out_.clear();
        if (!open(sound)) return out_;
        const int frames = opus_multistream_decode_float(from_, data, static_cast<opus_int32>(size), wide_.data(),
                                                         kMostFrames, 0);
        if (frames <= 0) return out_;
        mix_to_stereo(wide_.data(), static_cast<size_t>(frames), channels_, two_.data());
        out_.resize(1500);
        const opus_int32 n = opus_encode_float(to_, two_.data(), frames, out_.data(), static_cast<opus_int32>(out_.size()));
        out_.resize(n > 0 ? static_cast<size_t>(n) : 0);
        return out_;
    }

private:
    static constexpr int kMostFrames = 5760;  // 120 ms, the longest packet there is

    bool open(const SoundLayout &sound) {
        if (from_ && to_ && channels_ == sound.channels) return true;
        drop();
        int err = 0;
        from_ = opus_multistream_decoder_create(48000, sound.channels, sound.streams, sound.coupled,
                                                sound.mapping.data(), &err);
        if (err != OPUS_OK) return drop();
        to_ = opus_encoder_create(48000, 2, OPUS_APPLICATION_RESTRICTED_LOWDELAY, &err);
        if (err != OPUS_OK) return drop();
        opus_encoder_ctl(to_, OPUS_SET_BITRATE(192000));
        channels_ = sound.channels;
        wide_.resize(static_cast<size_t>(kMostFrames) * static_cast<size_t>(channels_));
        two_.resize(static_cast<size_t>(kMostFrames) * 2);
        return true;
    }
    bool drop() {
        if (from_) opus_multistream_decoder_destroy(from_);
        if (to_) opus_encoder_destroy(to_);
        from_ = nullptr;
        to_ = nullptr;
        channels_ = 0;
        return false;
    }

    OpusMSDecoder *from_ = nullptr;
    OpusEncoder *to_ = nullptr;
    int channels_ = 0;
    std::vector<float> wide_, two_;
#else
    static constexpr bool kWorks = false;
    const std::vector<uint8_t> &mix(const SoundLayout &, const uint8_t *, size_t) { return out_; }

private:
#endif
    std::vector<uint8_t> out_;
};

}  // namespace soulsync_bridge
