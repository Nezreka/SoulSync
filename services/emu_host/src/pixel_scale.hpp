/* A 2D console's picture made bigger, each pixel a crisp block.
 *
 * swscale's nearest neighbour took 4 ms for a 320x240 picture at 1280x960:
 * more than the video chip took to encode it, on every frame. The rows of a
 * bigger picture repeat, so a source row is widened once and copied for the
 * rest. The three formats a libretro core draws in, out as BGR0, which NVENC
 * takes as it is (it makes the YUV on the GPU).
 *
 * No FFmpeg here: tests/pixel_scale_test.cpp builds it alone.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

namespace soulsync {

enum class SourcePixels { xrgb8888, rgb565, rgb1555 };

inline uint32_t bgr0_of(uint32_t p) { return p & 0x00FFFFFFu; }
inline uint32_t bgr0_of_565(uint16_t p) {
    const uint32_t r = (p >> 11) & 0x1F, g = (p >> 5) & 0x3F, b = p & 0x1F;
    return ((r << 3 | r >> 2) << 16) | ((g << 2 | g >> 4) << 8) | (b << 3 | b >> 2);
}
inline uint32_t bgr0_of_1555(uint16_t p) {
    const uint32_t r = (p >> 10) & 0x1F, g = (p >> 5) & 0x1F, b = p & 0x1F;
    return ((r << 3 | r >> 2) << 16) | ((g << 3 | g >> 2) << 8) | (b << 3 | b >> 2);
}

/**
 * Keeps the columns' map between frames; one of these per stream.
 */
class PixelScaler {
public:
    // any size to any size; whole multiples come out as even blocks. `pitch`
    // may be negative (rows bottom up). false: nothing to draw
    bool scale(const void *src, int sw, int sh, ptrdiff_t pitch, SourcePixels fmt,
               uint8_t *dst, int dw, int dh, ptrdiff_t dst_pitch) {
        if (!src || !dst || sw <= 0 || sh <= 0 || dw <= 0 || dh <= 0) return false;
        map_columns(sw, dw);
        int drawn = -1;  // the source row the last output row shows
        for (int y = 0; y < dh; ++y) {
            // the source row under this row's middle
            const int from = static_cast<int>((static_cast<int64_t>(2 * y + 1) * sh) / (2 * static_cast<int64_t>(dh)));
            auto *out = reinterpret_cast<uint32_t *>(dst + y * dst_pitch);
            if (from == drawn) {
                std::memcpy(out, dst + (y - 1) * dst_pitch, static_cast<size_t>(dw) * 4);
                continue;
            }
            const auto *row = static_cast<const uint8_t *>(src) + from * pitch;
            switch (fmt) {
                case SourcePixels::xrgb8888: widen(reinterpret_cast<const uint32_t *>(row), sw, dw, out, bgr0_of); break;
                case SourcePixels::rgb565: widen(reinterpret_cast<const uint16_t *>(row), sw, dw, out, bgr0_of_565); break;
                case SourcePixels::rgb1555: widen(reinterpret_cast<const uint16_t *>(row), sw, dw, out, bgr0_of_1555); break;
            }
            drawn = from;
        }
        return true;
    }

private:
    void map_columns(int sw, int dw) {
        if (sw == map_sw_ && dw == map_dw_) return;
        columns_.resize(static_cast<size_t>(dw));
        for (int x = 0; x < dw; ++x)
            columns_[static_cast<size_t>(x)] = static_cast<uint16_t>((static_cast<int64_t>(2 * x + 1) * sw) / (2 * static_cast<int64_t>(dw)));
        map_sw_ = sw;
        map_dw_ = dw;
    }

    template <typename Px, typename Convert>
    void widen(const Px *in, int sw, int dw, uint32_t *out, Convert convert) {
        const int times = dw / sw;
        if (times >= 1 && times * sw == dw) {
            for (int x = 0; x < sw; ++x) {
                const uint32_t v = convert(in[x]);
                for (int i = 0; i < times; ++i) *out++ = v;
            }
            return;
        }
        for (int x = 0; x < dw; ++x) out[x] = convert(in[columns_[static_cast<size_t>(x)]]);
    }

    std::vector<uint16_t> columns_;
    int map_sw_ = 0;
    int map_dw_ = 0;
};

}  // namespace soulsync
