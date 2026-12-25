// the 2D picture made bigger (pixel_scale.hpp): right pixels, right colors, fast.
//   make test   (builds and runs it, no FFmpeg or libretro needed)
#include "../src/pixel_scale.hpp"

#include <chrono>
#include <cstdio>

using namespace soulsync;

static int failures = 0;
#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #cond);    \
            ++failures;                                                        \
        }                                                                      \
    } while (0)

static uint32_t at(const std::vector<uint8_t> &d, int pitch, int x, int y) {
    uint32_t v;
    std::memcpy(&v, d.data() + y * pitch + x * 4, 4);
    return v;
}

static void every_pixel_is_an_even_block() {
    // 3x2 with a gap at the end of each row, to 12x6
    const uint32_t src[8] = {0xFF000001, 0xFF000002, 0xFF000003, 0xDEADBEEF, 4, 5, 6, 0xDEADBEEF};
    std::vector<uint8_t> dst(static_cast<size_t>(64 * 6), 0xEE);
    PixelScaler s;
    CHECK(s.scale(src, 3, 2, 16, SourcePixels::xrgb8888, dst.data(), 12, 6, 64));
    for (int y = 0; y < 6; ++y)
        for (int x = 0; x < 12; ++x) CHECK(at(dst, 64, x, y) == static_cast<uint32_t>((y / 3) * 3 + x / 4 + 1));
    CHECK(at(dst, 64, 12, 0) == 0xEEEEEEEEu);  // nothing past the width
}

static void rows_from_the_bottom_up() {
    const uint32_t src[4] = {1, 2, 3, 4};
    std::vector<uint8_t> dst(4 * 4 * 4);
    PixelScaler s;
    CHECK(s.scale(src + 2, 2, 2, -8, SourcePixels::xrgb8888, dst.data(), 4, 4, 16));
    CHECK(at(dst, 16, 0, 0) == 3 && at(dst, 16, 3, 0) == 4 && at(dst, 16, 0, 3) == 1);
}

static void a_size_that_is_no_multiple() {
    // a core that switched to a wide mode in the middle of a stream
    std::vector<uint32_t> src(512 * 224);
    for (int y = 0; y < 224; ++y)
        for (int x = 0; x < 512; ++x) src[static_cast<size_t>(y * 512 + x)] = static_cast<uint32_t>(y << 12 | x);
    std::vector<uint8_t> dst(768 * 672 * 4);
    PixelScaler s;
    CHECK(s.scale(src.data(), 512, 224, 512 * 4, SourcePixels::xrgb8888, dst.data(), 768, 672, 768 * 4));
    CHECK(at(dst, 768 * 4, 0, 0) == 0);
    CHECK(at(dst, 768 * 4, 767, 671) == static_cast<uint32_t>(223 << 12 | 511));
    int last = -1;
    for (int x = 0; x < 768; ++x) {  // left to right, none skipped by more than one
        const int v = static_cast<int>(at(dst, 768 * 4, x, 0));
        CHECK(v >= last && v <= last + 1);
        last = v;
    }
}

static void sixteen_bit_colors_reach_full_white() {
    const uint16_t c565[4] = {0xFFFF, 0xF800, 0x07E0, 0x001F};
    const uint16_t c1555[4] = {0x7FFF, 0x7C00, 0x03E0, 0x001F};
    const uint32_t want[4] = {0xFFFFFF, 0xFF0000, 0x00FF00, 0x0000FF};
    std::vector<uint8_t> dst(8 * 4);
    PixelScaler s;
    CHECK(s.scale(c565, 4, 1, 8, SourcePixels::rgb565, dst.data(), 8, 1, 32));
    for (int i = 0; i < 4; ++i) CHECK(at(dst, 32, i * 2 + 1, 0) == want[i]);
    CHECK(s.scale(c1555, 4, 1, 8, SourcePixels::rgb1555, dst.data(), 8, 1, 32));
    for (int i = 0; i < 4; ++i) CHECK(at(dst, 32, i * 2, 0) == want[i]);
}

static void nothing_to_draw_is_no_crash() {
    uint32_t one = 0;
    PixelScaler s;
    CHECK(!s.scale(nullptr, 1, 1, 4, SourcePixels::xrgb8888, reinterpret_cast<uint8_t *>(&one), 1, 1, 4));
    CHECK(!s.scale(&one, 0, 1, 4, SourcePixels::xrgb8888, reinterpret_cast<uint8_t *>(&one), 1, 1, 4));
}

int main() {
    every_pixel_is_an_even_block();
    rows_from_the_bottom_up();
    a_size_that_is_no_multiple();
    sixteen_bit_colors_reach_full_white();
    nothing_to_draw_is_no_crash();
    if (failures) {
        std::fprintf(stderr, "%d check(s) failed\n", failures);
        return 1;
    }
    std::vector<uint32_t> src(320 * 240, 0x336699);
    std::vector<uint8_t> dst(1280 * 960 * 4);
    PixelScaler s;
    const auto t0 = std::chrono::steady_clock::now();
    for (int i = 0; i < 100; ++i) s.scale(src.data(), 320, 240, 1280, SourcePixels::xrgb8888, dst.data(), 1280, 960, 5120);
    const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count() / 100;
    std::printf("pixel_scale: all checks passed (320x240 to 1280x960 in %.2f ms)\n", ms);
    return 0;
}
