// the bridge's own parts (bridge_core.hpp, opus_red.hpp): input packets, what's
// let go of when a player drops out, when a whole picture is asked for.
//   make test   (no streaming library needed)
#include "../src/bridge_core.hpp"
#include "../src/opus_red.hpp"

#include <cstdio>

using namespace soulsync_bridge;

static int failures = 0;
#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #cond);    \
            ++failures;                                                        \
        }                                                                      \
    } while (0)

static void packets() {
    std::vector<uint8_t> p(26, 0);
    p[0] = 0x53;
    p[1] = 0x02;
    p[2] = 3;
    p[5] = 0x10;  // L2 the button
    p[8] = 0x00; p[9] = 0x80;  // left x all the way
    p[16] = 7;
    p[24] = 40;
    p[25] = 200;
    uint32_t buttons = 0;
    std::array<int16_t, 4> axes{};
    uint8_t l2 = 0, r2 = 0;
    CHECK(parse_binary_input(p.data(), 26, buttons, axes, l2, r2));
    CHECK(binary_input_slot(p.data(), 26) == 3 && buttons == BIT_L2 && axes[0] == -32768 && l2 == 40 && r2 == 200);
    CHECK(binary_input_seq(p.data(), 26) == 7);
    p[1] = 0x01;
    p[2] = 0;  // an old client's: the first controller, its triggers on or off
    CHECK(parse_binary_input(p.data(), 24, buttons, axes, l2, r2));
    CHECK(binary_input_slot(p.data(), 24) == 1 && l2 == 255 && r2 == 0);
    p[2] = 9;
    CHECK(binary_input_slot(p.data(), 24) == 1);
    CHECK(!parse_binary_input(p.data(), 23, buttons, axes, l2, r2));
    p[1] = 0x03;
    CHECK(!parse_binary_input(p.data(), 26, buttons, axes, l2, r2));
}

static void newest_first() {
    InputOrder o;
    CHECK(o.fresh(5) && !o.fresh(5) && !o.fresh(4) && o.fresh(6));
    InputOrder wraps;
    CHECK(wraps.fresh(0xFFFFFFFEu) && wraps.fresh(1) && !wraps.fresh(0xFFFFFFFFu));
}

static void a_player_who_drops_out_lets_go() {
    HeldInput h;
    const std::array<int16_t, 4> still{0, 0, 0, 0}, pushed{0, -20000, 0, 0};
    CHECK(h.with([&](HeldInput &in) {
        in.pad(1, 0, pushed, 0, 0);
        in.pad(2, 0, still, 0, 0);
        in.key('W', true);
        in.key('A', true);
        in.key('W', true);  // a repeat
        in.key('A', false);
        in.button(1, true);
        in.touch("down", 4, false);
        in.touch("click", 0, true);
    }));
    HeldInput::Release got;
    h.let_go(false, [&](const HeldInput::Release &r) { got = r; });
    CHECK(got.pads == std::vector<int>{1} && got.extra_pads.empty());
    CHECK(got.keys == std::vector<uint16_t>{'W'} && got.buttons == std::vector<int>{1});
    CHECK(got.touches == std::vector<int>{4} && got.click);
    // once: nothing is held now, and the second controller is still plugged in
    h.let_go(false, [&](const HeldInput::Release &r) { got = r; });
    CHECK(got.pads.empty() && got.keys.empty() && got.buttons.empty() && got.touches.empty() && !got.click);
    h.let_go(true, [&](const HeldInput::Release &r) { got = r; });
    CHECK(got.extra_pads == std::vector<int>{2});
    // its connection is over: a packet still on its way presses nothing
    CHECK(!h.with([](HeldInput &) { CHECK(false); }));
    int again = 0;
    h.let_go(true, [&](const HeldInput::Release &) { ++again; });
    CHECK(again == 0);
}

static void a_whole_picture_is_asked_for_and_not_forgotten() {
    KeyframeGate g;
    CHECK(!g.due(0));
    CHECK(g.ask(1000));
    CHECK(!g.due(1300));      // nobody asked since
    CHECK(!g.ask(1100));      // too soon after the last
    CHECK(!g.due(1200));
    CHECK(g.due(1250));       // but it's asked for once it may be
    CHECK(!g.due(1600));
}

static void frames() {
    const uint8_t idr[] = {0, 0, 0, 1, 0x67, 1, 0, 0, 0, 1, 0x68, 2, 0, 0, 1, 0x65, 3, 4, 5, 6};
    const auto a = scan_annexb(idr, sizeof idr, false);
    CHECK(a.has_param_sets && a.has_vcl && a.is_idr);
    const uint8_t head[] = {0, 0, 0, 1, 0x67, 1, 0, 0, 0, 1, 0x68, 2, 9, 9};
    const auto b = scan_annexb(head, sizeof head, false);
    CHECK(b.has_param_sets && !b.has_vcl && !b.is_idr);
    const uint8_t p[] = {0, 0, 1, 0x41, 1, 2, 3, 4};
    const auto c = scan_annexb(p, sizeof p, false);
    CHECK(c.has_vcl && !c.is_idr && !c.has_param_sets);
    const uint8_t hevc[] = {0, 0, 0, 1, 0x40, 1, 0, 0, 0, 1, 0x26, 1, 2, 3, 4};  // VPS, then IDR_W_RADL
    const auto d = scan_annexb(hevc, sizeof hevc, true);
    CHECK(d.has_param_sets && d.is_idr);
}

static void sound_packets_carry_the_one_before() {
    soulsync::OpusRed red;
    const uint8_t one[] = {1, 2, 3}, two[] = {4, 5};
    auto got = red.pack(one, 3, 480, 111);
    CHECK((got == std::vector<uint8_t>{111, 1, 2, 3}));
    got = red.pack(two, 2, 960, 111);
    // 480 back, 3 bytes of it; then this one
    const uint32_t head = 0x80000000u | 111u << 24 | 480u << 10 | 3u;
    CHECK((got == std::vector<uint8_t>{uint8_t(head >> 24), uint8_t(head >> 16), uint8_t(head >> 8), uint8_t(head),
                                       111, 1, 2, 3, 4, 5}));
    // after a silence, too far back for its header: this one alone
    got = red.pack(one, 3, 960 + 48000, 111);
    CHECK(got.size() == 4 && got[0] == 111);
    red.reset();
    CHECK(red.pack(two, 2, 960 + 48480, 111).size() == 3);
}

int main() {
    packets();
    newest_first();
    a_player_who_drops_out_lets_go();
    a_whole_picture_is_asked_for_and_not_forgotten();
    frames();
    sound_packets_carry_the_one_before();
    if (failures) {
        std::fprintf(stderr, "%d check(s) failed\n", failures);
        return 1;
    }
    std::printf("bridge_core: all checks passed\n");
    return 0;
}
