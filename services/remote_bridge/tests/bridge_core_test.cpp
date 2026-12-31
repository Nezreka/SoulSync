// the bridge's own parts (bridge_core.hpp, opus_red.hpp): input packets, what's
// let go of when a player drops out, when a whole picture is asked for.
//   make test   (no streaming library needed)
#include "../src/bridge_core.hpp"
#include "../src/opus_red.hpp"
#include "../src/stereo_mix.hpp"

#include "../src/viewer_queue.hpp"
#include <future>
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
    // what the controller is: an older player leaves it at 0
    CHECK(binary_input_kind(p.data(), 26) == 0);
    p[3] = 1;
    CHECK(binary_input_kind(p.data(), 26) == PAD_PLAYSTATION);
    p[3] = 3;
    CHECK(binary_input_kind(p.data(), 26) == (PAD_PLAYSTATION | PAD_MOTION));
    p[3] = 2;  // motion alone says nothing about its buttons
    CHECK(binary_input_kind(p.data(), 26) == 0);
    p[3] = 0xFF;  // nobody outside says "as before"
    CHECK(binary_input_kind(p.data(), 26) == (PAD_PLAYSTATION | PAD_MOTION) && binary_input_kind(p.data(), 3) == 0);
    p[3] = 0;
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

static void a_pc_knows_what_each_controller_is() {
    PcPads pads;
    std::string did;
    const auto out = [&](int pad, uint16_t mask) { did += "-" + std::to_string(pad) + "/" + std::to_string(mask) + " "; };
    const auto in = [&](int pad, uint16_t mask, uint8_t kind) {
        did += "+" + std::to_string(pad) + "/" + std::to_string(mask) + "=" + std::to_string(kind) + " ";
    };
    const auto after = [&](const std::string &what) {
        const bool same = did == what;
        if (!same) std::fprintf(stderr, "  it did: %s\n", did.c_str());
        did.clear();
        return same;
    };
    pads.expect(PAD_PLAYSTATION);
    pads.begin(in);
    CHECK(after("+0/1=1 "));                                     // at once, as what it is
    CHECK(pads.use(0, PAD_PLAYSTATION, out, in).mask == 1 && after(""));
    CHECK(pads.use(1, 0, out, in).mask == 3 && after("+1/3=0 "));  // the second player's, with its first press
    // the first one is an Xbox one from now on: out, and in again. the second stays
    CHECK(pads.use(0, 0, out, in).kind == 0 && after("-0/2 +0/3=0 "));
    CHECK(pads.use(0, PAD_AS_BEFORE, out, in).kind == 0 && after(""));  // let go of
    pads.use(1, PAD_PLAYSTATION | PAD_MOTION, out, in);
    CHECK(after("-1/1 +1/3=3 "));
    CHECK(pads.use(1, PAD_AS_BEFORE, out, in).kind == 3 && after(""));
    CHECK(pads.use(1, PAD_PLAYSTATION, out, in).kind == 3 && after(""));  // its cable is out
    pads.gone(1, out);
    CHECK(after("-1/1 "));
    CHECK(pads.use(1, 0, out, in).mask == 3 && after("+1/3=0 "));
    // the stream comes back smaller: the PC has none of them, and none is asked again what it is
    pads.use(0, PAD_PLAYSTATION, out, in);
    did.clear();
    pads.begin(in);
    CHECK(after("+0/1=1 "));
    CHECK(pads.use(1, PAD_AS_BEFORE, out, in).mask == 3 && after("+1/3=0 "));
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
        in.turned(1000);
    }));
    HeldInput::Release got;
    h.let_go(false, [&](const HeldInput::Release &r) { got = r; });
    CHECK(got.pads == std::vector<int>{1} && got.extra_pads.empty());
    CHECK(got.keys == std::vector<uint16_t>{'W'} && got.buttons == std::vector<int>{1});
    CHECK(got.touches == std::vector<int>{4} && got.click && got.turning);
    // once: nothing is held now, and the second controller is still plugged in
    h.let_go(false, [&](const HeldInput::Release &r) { got = r; });
    CHECK(got.pads.empty() && got.keys.empty() && got.buttons.empty() && got.touches.empty() && !got.click && !got.turning);
    h.let_go(true, [&](const HeldInput::Release &r) { got = r; });
    CHECK(got.extra_pads == std::vector<int>{2});
    // its connection is over: a packet still on its way presses nothing
    CHECK(!h.with([](HeldInput &) { CHECK(false); }));
    int again = 0;
    h.let_go(true, [&](const HeldInput::Release &) { ++again; });
    CHECK(again == 0);
}

static void a_trigger_stays_as_it_was_while_the_other_changes() {
    TriggerEffects t;
    CHECK(t.type_left == 5 && t.type_right == 5);  // neither does anything yet
    const uint8_t a[10] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10}, b[10] = {11};
    t.change(TriggerEffects::kLeft | TriggerEffects::kRight, 0x21, 0x26, a, b);
    t.change(TriggerEffects::kRight, 0, 0x05, b, a);
    CHECK(t.type_left == 0x21 && t.left[9] == 10);
    CHECK(t.type_right == 0x05 && t.right[9] == 10);
    t.change(0, 1, 1, b, b);
    CHECK(t.type_left == 0x21 && t.type_right == 0x05 && t.left[0] == 1);
}

static void a_finger_on_the_touchpad() {
    HeldInput h;
    h.touch("down", 7, false);
    h.touch("move", 7, false);
    CHECK(h.touching(7) && !h.touching(8));  // 8 moved, and nobody ever said it's down
    h.touch("up", 7, false);
    CHECK(!h.touching(7));
    // the whole of a PS5's touchpad, down to its lower edge
    CHECK((on_a_ps5(0, 0) == std::pair<uint16_t, uint16_t>{0, 0}));
    CHECK((on_a_ps5(960, 471) == std::pair<uint16_t, uint16_t>{960, 539}));
    CHECK((on_a_ps5(1920, 942) == std::pair<uint16_t, uint16_t>{1919, 1079}));
    CHECK((on_a_ps5(65535, 65535) == std::pair<uint16_t, uint16_t>{1919, 1079}));
}

static void a_controller_gone_quiet_lies_still() {
    HeldInput h;
    CHECK(!h.lies_still(5000));  // one that never said how it's turned
    h.turned(1000);
    CHECK(!h.lies_still(1249));
    h.turned(1240);
    CHECK(!h.lies_still(1400));
    CHECK(h.lies_still(1490) && !h.lies_still(1500));  // once
    h.turned(9000);
    CHECK(h.lies_still(9250));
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
    CHECK(d.has_param_sets && d.is_idr && !d.has_hdr_info);
    CHECK(d.vcl_at == 6);
}

// what HDR10 needs a decoder to know, byte for byte as the standard has it
static void hdr_metadata_goes_into_the_stream() {
    HdrInfo h;
    CHECK(!h.known());
    h.rgb = {34000, 16000, 13250, 34500, 7500, 3000};  // P3: red, green, blue
    h.white = {15635, 16450};
    h.max_nits = 1000;
    h.min_nits_10000 = 50;
    h.max_content = 1000;
    h.max_average = 400;
    CHECK(h.known());
    const std::vector<uint8_t> want{
        0, 0, 0, 1, 0x4E, 0x01, 137, 24,
        0x33, 0xC2, 0x86, 0xC4,              // green first,
        0x1D, 0x4C, 0x0B, 0xB8,              // blue,
        0x84, 0xD0, 0x3E, 0x80,              // then red
        0x3D, 0x13, 0x40, 0x42,              // white
        0x00, 0x98, 0x96, 0x80,              // 1000 nits
        0x00, 0x00, 0x03, 0x00, 0x32,        // 0.005: its zeros aren't a start code
        144, 4, 0x03, 0xE8, 0x01, 0x90, 0x80};
    CHECK(hdr_info_nal(h) == want);
    // it goes between the headers and the picture, and is found there again
    std::vector<uint8_t> frame{0, 0, 0, 1, 0x40, 1, 7, 0, 0, 0, 1, 0x28, 1, 9, 9, 9};
    const auto before = scan_annexb(frame.data(), frame.size(), true);
    CHECK(before.vcl_at == 7 && before.is_idr && !before.has_hdr_info);
    frame.insert(frame.begin() + static_cast<std::ptrdiff_t>(before.vcl_at), want.begin(), want.end());
    const auto after = scan_annexb(frame.data(), frame.size(), true);
    CHECK(after.has_hdr_info && after.is_idr && after.has_param_sets && after.vcl_at == 7 + want.size());
}

static void who_joins_starts_with_the_last_whole_picture() {
    JoinBuffer j;
    j.keep_for(1000);
    const uint8_t a[] = {1, 2, 3}, b[] = {4};
    CHECK(j.add(b, 1, 10, false, 0) == 1);
    CHECK(j.since_whole(0).empty());  // it leads nowhere without the one before
    CHECK(j.add(a, 3, 20, true, 100) == 2);
    CHECK(j.add(b, 1, 30, false, 200) == 3);
    auto got = j.since_whole(300);
    CHECK(got.size() == 2 && got[0]->number == 2 && got[0]->pts == 20 && got[0]->data == std::vector<uint8_t>({1, 2, 3}));
    CHECK(got[1]->number == 3 && got[1]->pts == 30);
    // a new whole one: from there
    CHECK(j.add(a, 3, 40, true, 400) == 4);
    got = j.since_whole(1400);
    CHECK(got.size() == 1 && got[0]->number == 4);
    // too long ago: better a new one than a second of catching up
    CHECK(j.since_whole(1401).empty());
    CHECK(j.add(b, 1, 50, false, 1401) == 5);
    CHECK(j.add(b, 1, 60, false, 1402) == 6);
    CHECK(j.since_whole(1402).empty());
    // nor more than a player could swallow
    CHECK(j.add(a, 3, 70, true, 2000) == 7);
    const std::vector<uint8_t> big(JoinBuffer::kMaxBytes, 0);
    j.add(big.data(), big.size(), 80, false, 2001);
    CHECK(j.since_whole(2001).empty());
}

static void an_offers_words() {
    CHECK(sdp_value("level-id=153;profile-id=2;tx-mode=SRST", "profile-id", "1") == "2");
    CHECK(sdp_value("profile-id=1", "profile-id", "") == "1");
    CHECK(sdp_value("a=1; profile-id=2", "profile-id", "1") == "2");
    CHECK(sdp_value("x-profile-id=2;level-id=93", "profile-id", "1") == "1");
    CHECK(sdp_value("", "profile-id", "1") == "1");
    SoundLayout s;
    CHECK(!s.surround() && s.mapped() == std::vector<int>({0, 1}));
    s.channels = 6;
    s.mapping = {0, 1, 4, 5, 2, 3, 9, 9};
    CHECK(s.surround() && s.mapped() == std::vector<int>({0, 1, 4, 5, 2, 3}));
}

static void surround_mixed_to_stereo_keeps_the_voices() {
    //                 left  right centre bass  back  back
    const float in[] = {0.5f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f,
                        0.0f, 0.0f, 0.5f, 0.0f, 0.0f, 0.0f,
                        0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.5f,
                        1.0f, 0.0f, 1.0f, 1.0f, 1.0f, 0.0f};
    float out[8];
    mix_to_stereo(in, 4, 6, out);
    CHECK(out[0] > 0.2f && out[1] == 0.0f);
    CHECK(out[2] > 0.1f && out[2] == out[3]);
    CHECK(out[4] == 0.0f && out[5] > 0.1f);
    CHECK(out[6] == 1.0f && out[7] > 0.3f && out[7] < 0.5f);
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

static void sound_knows_what_time_it_is() {
    SoundClock clock;
    CHECK(clock.packet(240, 1000) == 0);
    CHECK(clock.packet(240, 1005) == 240);
    // late ones all come at once, and one that got lost has its place
    CHECK(clock.packet(240, 1100) == 480);
    clock.lost(240);
    CHECK(clock.packet(240, 1100) == 960);
    // nothing played for three seconds, or a fifth of one: that much later
    CHECK(clock.packet(240, 4100) == 960 + 3 * 48000);
    CHECK(clock.packet(240, 4105) == 960 + 3 * 48000 + 240);
    CHECK(clock.packet(240, 4305) == 960 + 3200 * 48 + 240);
    // half a second in which all of it got lost isn't counted twice
    for (int i = 0; i < 100; ++i) clock.lost(240);
    CHECK(clock.packet(240, 4810) == 960 + 3200 * 48 + 240 + 505 * 48);
}

static void picture_ownership() {
    struct Part { const uint8_t *data; int length; Part *next; };
    const uint8_t data[] = {1, 2, 3, 4};
    Part first{data, 4, nullptr}, tail{data + 2, 2, nullptr};
    std::vector<uint8_t> scratch;
    const auto edit = [](auto &picture) { picture[2] = 7; };
    int sent = 0;
    forward_picture(&first, 4, false, scratch, edit, [&](const uint8_t *p, size_t n) {
        CHECK(p == data && n == 4);
        ++sent;
    });
    CHECK(scratch.capacity() == 0);
    forward_picture(&first, 4, true, scratch, edit, [&](const uint8_t *p, size_t n) {
        CHECK(p != data && n == 4 && p[2] == 7 && data[2] == 3);
        ++sent;
    });
    first.length = 2;
    first.next = &tail;
    forward_picture(&first, 4, false, scratch, edit, [&](const uint8_t *p, size_t n) {
        CHECK(p != data && n == 4 && std::equal(p, p + n, data));
        ++sent;
    });
    CHECK(sent == 3);
}

static void console_frame_pacing() {
    picture_ownership();
    for (int fps : {30, 60}) {
        ConsolePictureClock clock;
        clock.reset(fps);
        const int period = 90000 / fps;
        CHECK(clock.at(0, 0) == 0);
        for (int i = 1; i < 600; ++i) {
            const int jitter = (i % 2 ? 5000 : -5000);
            CHECK(clock.at(i * 1000000LL / fps + jitter, 0) == static_cast<uint32_t>(i * period));
        }
        CHECK(clock.at(602000000LL / fps, 2) == static_cast<uint32_t>(602 * period));
        CHECK(clock.at(30000000, 0) == 2700000);
        clock.reset(fps);
        CHECK(clock.at(100000, 0) == 0);
        // Variable cadence and clock drift stay bounded against wall time.
        for (int i = 1; i < 6000; ++i) {
            const auto stamp = clock.at(100000 + i * 1001000LL / fps, 0);
            const auto error = i * 90090LL / fps - stamp;
            CHECK(error >= -period && error <= period);
        }
    }
    // half the pictures that were agreed on: each is still given its own time
    for (int fps : {30, 40}) {
        ConsolePictureClock clock;
        clock.reset(60);
        const int64_t gap = 90000 / fps;
        uint32_t last = 0;
        for (int i = 0; i < 600; ++i) {
            const uint32_t at = clock.at(i * 1000000LL / fps, 0);
            if (i > 60) {
                CHECK(std::abs(static_cast<int64_t>(at - last) - gap) <= gap / 8);
                CHECK(std::abs(static_cast<int64_t>(at) - i * gap) <= gap);
            }
            last = at;
        }
    }
    PictureClock pc;
    CHECK(pc.at(7500, 1000) == 7500);
    CHECK(pc.at(7500, 1017) == 9030);
    CHECK(pc.at(0, 1033) == 10470);
    CHECK(pc.at(1500, 1050) == 11970);
    PictureClock wrap;
    CHECK(wrap.at(0xfffffff0u, 10) == 0xfffffff0u);
    CHECK(wrap.at(1484, 27) == 1484);
}

static void a_stream_that_starts_over_goes_on_in_time() {
    console_frame_pacing();
    PictureClock clock;
    CHECK(clock.at(5000, 1000) == 5000);
    CHECK(clock.at(6500, 1017) == 6500);
    // the PC counts from anywhere again, a second and a half later
    clock.start_over();
    CHECK(clock.at(90, 2517) == 6500 + 1500 * 90);
    CHECK(clock.at(90 + 1500, 2534) == 6500 + 1500 * 90 + 1500);
    // and once more, also backwards and over the end of the count
    clock.start_over();
    const uint32_t before = 6500 + 1500 * 90 + 1500;
    CHECK(clock.at(0xFFFFFFF0u, 2535) == before + 90);
    CHECK(clock.at(0xFFFFFFF0u + 1500u, 2551) == before + 90 + 1500);
}

static void a_network_too_small_is_noticed() {
    using S = NetworkWatch::Second;
    const S fine{0, 72000, 72000, 0, 0};
    const S gone{70, 37000, 72000, 5, 0};     // measured: 72 Mbps into 40
    const S rough{4, 30000, 31000, 0, 0};
    const S far{0, 20000, 20000, 0, 20};      // the PC's own wi-fi
    const auto after = [](NetworkWatch &w, const S &s) {
        for (int i = 1; i <= 30; ++i)
            if (w.note(s).too_much) return i;
        return 0;
    };
    for (int mode = 0; mode < 4; ++mode) {
        NetworkWatch watch;
        for (int i = 0; i < 25; ++i) {
            S sample = fine;
            sample.rtt_ms = i < 5 ? 20 : mode == 0 ? 160 : 20 + (i - 4) * 25;
            sample.jitter_ms = mode < 2 ? 25 : 0;
            sample.queue_ms = mode == 2 ? 50 : 0;
            auto verdict = watch.note(sample);
            if (i == 7 && (mode == 1 || mode == 2)) {
                CHECK(verdict.too_much && verdict.got_kbps == 0);
                break;
            }
            CHECK(!verdict.too_much);
        }
    }
    NetworkWatch stable;
    for (int i = 0; i < 61; ++i) CHECK(!stable.note(fine).stable);
    CHECK(!stable.note(rough).stable);
    for (int i = 1; i <= 120; ++i) CHECK(stable.note(fine).stable == (i == 60));
    stable.start_over();
    for (int i = 0; i < 90; ++i) CHECK(!stable.note(S{}).stable);
    NetworkWatch w;
    CHECK(after(w, fine) == 0);
    // nothing to see: two consecutive seconds. what got through comes with it
    CHECK(!w.note(gone).too_much);
    const auto v = w.note(gone);
    CHECK(v.too_much && v.got_kbps == 37000 && v.sent_kbps == 72000);
    // it starts over: the first two seconds of the new one don't count
    CHECK(after(w, gone) == 4);
    // losses that only disturb: five seconds
    NetworkWatch r;
    CHECK(after(r, fine) == 0);
    CHECK(after(r, rough) == 5);
    NetworkWatch f;
    CHECK(after(f, fine) == 0);
    CHECK(after(f, far) == 2);
    // a bad moment now and then is no reason
    NetworkWatch m;
    for (int i = 0; i < 60; ++i) CHECK(!m.note(i % 4 == 0 ? gone : fine).too_much);
    // the good seconds don't water down what it got in the bad ones
    NetworkWatch b;
    CHECK(after(b, fine) == 0);
    b.note(gone);
    b.note(fine);
    b.note(gone);
    const auto got = b.note(gone);
    CHECK(got.too_much && got.got_kbps == 37000);
    // the first bad second is half a good one, and says too much for a small
    // network: the one in the middle counts
    NetworkWatch fast;
    CHECK(after(fast, fine) == 0);
    CHECK(!fast.note({25, 55000, 72000, 0, 0}).too_much);
    const auto early = fast.note({78, 15000, 70000, 4, 0});
    CHECK(early.too_much && early.got_kbps == 15000 && early.sent_kbps == 70000);
    NetworkWatch n;
    CHECK(after(n, fine) == 0);
    n.note({5, 55000, 72000, 0, 0});
    n.note({78, 15000, 72000, 4, 0});
    CHECK(n.note({78, 16000, 72000, 4, 0}).got_kbps == 16000);
    // and where nearly nothing came for a second, that one doesn't
    NetworkWatch d;
    CHECK(after(d, fine) == 0);
    d.note({40, 40000, 72000, 1, 0});
    CHECK(!d.note({97, 2000, 72000, 1, 0}).too_much);
    CHECK(d.note({80, 15000, 72000, 1, 0}).got_kbps == 15000);
    // a player that asks for whole pictures while nothing gets lost has another
    // trouble: a smaller stream wouldn't help it
    const S asks{0, 72000, 72000, 1, 0};
    NetworkWatch p;
    CHECK(after(p, asks) == 0);
    // with losses it's the network, also where they're few and a second older
    NetworkWatch q;
    CHECK(after(q, fine) == 0);
    CHECK(after(q, S{0.5, 71000, 72000, 1, 0}) == 5);
    NetworkWatch o;
    CHECK(after(o, fine) == 0);
    int bad = 0;
    for (int i = 0; i < 20 && !bad; ++i)
        if (o.note(i % 2 == 0 ? S{1, 71000, 72000, 0, 0} : asks).too_much) bad = i + 1;
    CHECK(bad == 0);  // four of the last eight: not enough
}

static void slow_viewer_does_not_block_play() {
    using namespace soulsync_stream;
    using namespace std::chrono_literals;
    for (int mode : {0, 1, 2}) {
        std::promise<void> entered, release, resumed;
        auto gate = release.get_future();
        std::vector<uint64_t> seen;
        ViewerQueue q;
        CHECK(q.start([&](const Frame &frame) {
            seen.push_back(frame.number);
            if (frame.number == 1) {
                entered.set_value();
                gate.wait();
            } else if (frame.number == 7) resumed.set_value();
        }));
        // Control producer time independently of thread scheduling.
        const auto start = std::chrono::steady_clock::now() + 5s;
        auto push = [&](uint64_t n, bool whole = false) {
            auto f = std::make_shared<Frame>(Frame{n, 0, false, whole, {1}});
            f->queued = start;
            if (mode == 1 && n == 5) f->queued += 51ms;
            if (mode == 2 && n == 5) f->data.resize(ViewerQueue::kBytes);
            return q.push(f);
        };
        CHECK(!push(1, true));
        CHECK(entered.get_future().wait_for(2s) == std::future_status::ready);
        CHECK(!push(2));
        if (mode == 0) {
            CHECK(!push(3));
            CHECK(!push(4));
        }
        CHECK(push(5)); // frame, age or byte bound asks for one keyframe
        CHECK(!push(6)); // and not again at once: it's a big picture for the player too
        CHECK(!push(7, true));
        release.set_value();
        CHECK(resumed.get_future().wait_for(2s) == std::future_status::ready);
        q.stop();
        CHECK((seen == std::vector<uint64_t>{1, 7}));
        CHECK(!push(8)); // disconnected
        CHECK(q.start([](const Frame &) {}));
        q.stop();
    }
}

static void stale_viewer_frame_is_discarded_without_another_push() {
    using namespace soulsync_stream;
    using namespace std::chrono_literals;
    std::promise<void> refresh, sent;
    std::vector<uint64_t> seen;
    ViewerQueue q;
    CHECK(q.start([&](const Frame &f) {
        seen.push_back(f.number);
        if (f.number == 3) sent.set_value();
    }, [&] { refresh.set_value(); }));
    const auto now = std::chrono::steady_clock::now();
    CHECK(!q.push(std::make_shared<Frame>(Frame{1, 0, false, false, {1}, now - 100ms})));
    CHECK(refresh.get_future().wait_for(2s) == std::future_status::ready);
    CHECK(!q.push(std::make_shared<Frame>(Frame{2, 0, false, false, {1}, now + 5s})));
    CHECK(!q.push(std::make_shared<Frame>(Frame{3, 0, false, true, {1}, now + 5s})));
    CHECK(sent.get_future().wait_for(2s) == std::future_status::ready);
    q.stop();
    CHECK((seen == std::vector<uint64_t>{3}));
}

static void pad_loss_and_reordering() {
    InputOrder order;
    std::array<uint8_t, 78> p{};
    p[0] = p[26] = p[52] = 0x53;
    p[1] = p[27] = p[53] = 2;
    p[2] = p[28] = p[54] = 1;
    p[16] = 4; p[42] = 2; p[68] = 3;
    std::vector<int> got;
    auto save = [&](const uint8_t *old) { got.push_back(old[16]); };
    CHECK(recover_buttons(order, p.data(), 78, save));
    CHECK(!recover_buttons(order, p.data(), 78, save));
    CHECK(!order.fresh(2));
    CHECK(got.size() == 2 && got[0] == 2 && got[1] == 3);
    p[16] = 8; p[42] = 5; p[68] = 6;
    p[28] = 2; p[72] = 1; // another seat and another handoff
    CHECK(recover_buttons(order, p.data(), 78, save));
    CHECK(got.size() == 2);
}

static void a_join_never_replays_a_long_burst() {
    JoinBuffer j;
    std::vector<uint8_t> pic(31250); // 15 Mbps at 60 fps
    for (int ms : {120, 300}) {
        j.keep_for(1500, 15000, ms);
        CHECK(j.since_whole(0).empty());
        for (int i = 0; i < 90; ++i) {
            j.add(pic.data(), pic.size(), i * 1500, i == 0, i * 1000 / 60);
            const auto count = j.since_whole(i * 1000 / 60).size();
            CHECK(count == (i < 6 ? static_cast<size_t>(i + 1) : 0));
            if (i == 2) CHECK(j.since_whole(34, 2000).empty());
        }
        j.add(pic.data(), pic.size(), 0, true, 1600);
        CHECK(j.since_whole(1600, 100).size() == 1);
    }
}

static void startup_respects_both_decode_work_and_wire_time() {
    JoinBuffer j;
    const uint8_t tiny[] = {1};
    for (int hz : {60, 120}) {
        j.keep_for(1500, 15000, 300);
        for (int i = 0; i < 60; ++i) {
            j.add(tiny, 1, i * 90000 / hz, i == 0, i * 1000 / hz);
            CHECK(j.since_whole(i * 1000 / hz).size() == (i < 6 ? size_t(i + 1) : 0));
        }
        // An oversized GOP must not cost the next randomly accessible frame.
        j.add(tiny, 1, 90000, true, 1000);
        CHECK(j.since_whole(1000).size() == 1);
    }
    // Byte limits still win on busy scenes. 8 Mbps for 120 ms is 120 kB.
    std::vector<uint8_t> picture(120001);
    j.keep_for(400, 8000, 120);
    j.add(picture.data(), 60000, 0, true, 0);
    j.add(picture.data(), 60000, 1500, false, 16);
    CHECK(j.since_whole(16).size() == 2);
    CHECK(j.since_whole(16, 7999).empty());
    j.add(tiny, 1, 3000, false, 33);
    CHECK(j.since_whole(33).empty());
    j.add(picture.data(), picture.size(), 4500, true, 50);
    CHECK(j.since_whole(50, 100).size() == 1);
    j.add(tiny, 1, 6000, false, 67);
    CHECK(j.since_whole(67).empty());
    // Fail the hard size check before accessing the buffer.
    j.add(tiny, JoinBuffer::kMaxBytes + 1, 7500, true, 83);
    CHECK(j.since_whole(83).empty());
}

static void a_stalled_listener_cannot_hold_the_sound_thread() {
    using namespace soulsync_stream;
    using namespace std::chrono_literals;
    ViewerAudio stalled, live;
    std::promise<void> entered, release, heard, drained;
    auto wait = release.get_future();
    std::vector<uint32_t> stamps;
    CHECK(stalled.start([&](const ViewerAudio::Packet &p) {
        stamps.push_back(p.pts);
        CHECK(p.data.size() == 1 && p.data[0] == p.pts);
        if (p.pts == 1) {
            entered.set_value();
            wait.wait();
        }
        if (p.pts == 14) drained.set_value();
    }));
    CHECK(live.start([&](const ViewerAudio::Packet &p) {
        if (p.pts == 14) heard.set_value();
    }));
    for (uint8_t i = 1; i <= 14; ++i) {
        ViewerAudio::Item shared;
        // Give ordinary packets a generous deadline on a loaded CI runner.
        auto now = ViewerAudio::Clock::now();
        if (i != 2) shared = std::make_shared<ViewerAudio::Packet>(
            ViewerAudio::Packet{i, {i}, i == 7 ? now - 1s : now + 5s});
        stalled.push(shared, &i, 1, i);
        live.push(shared, &i, 1, i);
        if (i == 1) CHECK(entered.get_future().wait_for(2s) == std::future_status::ready);
    }
    CHECK(heard.get_future().wait_for(2s) == std::future_status::ready);
    release.set_value();
    CHECK(drained.get_future().wait_for(2s) == std::future_status::ready);
    stalled.stop();
    live.stop();
    // 2..6 fell outside the packet limit, 7 aged out while blocked.
    CHECK((stamps == std::vector<uint32_t>{1, 8, 9, 10, 11, 12, 13, 14}));
    ViewerAudio::Item shared;
    uint8_t byte = 9;
    stalled.push(shared, &byte, ViewerAudio::kMaxBytes + 1, 15);
    CHECK(!shared);
    CHECK(stalled.start([](const ViewerAudio::Packet &) {}));
    stalled.stop();
}

static void replay_yields_to_live_video() {
    using namespace std::chrono_literals;
    PictureDelivery delivery;
    std::promise<void> entered, resume;
    auto wait = resume.get_future();
    int replayed = 0, live = 0;
    auto send = [&] { ++live; return true; };
    auto snapshot = [] {
        return std::array<std::shared_ptr<Picture>, 2>{
            std::make_shared<Picture>(Picture{1, 0, {1}}), std::make_shared<Picture>(Picture{2, 1500, {2}})};
    };
    CHECK(!delivery.live(1, true, 0, send));
    auto replay = std::async(std::launch::async, [&] {
        return delivery.replay(0, [] { return true; }, snapshot, [&](const Picture &) {
            if (++replayed == 1) {
                entered.set_value();
                wait.wait();
            }
            return true;
        });
    });
    CHECK(entered.get_future().wait_for(2s) == std::future_status::ready);
    auto incoming = std::async(std::launch::async, [&] { return delivery.live(3, false, 17, send); });
    CHECK(incoming.wait_for(2s) == std::future_status::ready);
    resume.set_value();
    CHECK(!incoming.get());
    CHECK(replay.get() && replayed == 1);
    CHECK(!delivery.live(4, false, 33, send));
    CHECK(delivery.live(5, false, 510, send)); // retry a lost keyframe request
    CHECK(live == 0);
    CHECK(!delivery.live(6, true, 527, send));
    CHECK(!delivery.live(7, false, 543, send));
    CHECK(delivery.live(9, false, 576, send));
    CHECK(live == 2);
    delivery.reset();
    CHECK(!delivery.replay(600, [] { return false; }, snapshot, [](const Picture &) { return true; }));
    CHECK(!delivery.replay(620, [] { return true; }, snapshot, [](const Picture &) { return true; }));
    CHECK(!delivery.live(2, false, 630, send)); // duplicate
    CHECK(!delivery.live(3, false, 645, send));
    CHECK(live == 3);
    CHECK(delivery.live(4, false, 661, [] { return false; }));
    CHECK(!delivery.live(5, false, 678, send));
    CHECK(live == 3);
}

static void simultaneous_guests_share_one_picture() {
    using namespace soulsync_stream;
    using namespace std::chrono_literals;
    const auto now = std::chrono::steady_clock::now();
    RefreshGate budget;
    CHECK(budget.allow(now));
    CHECK(!budget.allow(now + 1999ms));
    CHECK(budget.allow(now + 2s));
    ViewerQueue guest, spectator;
    std::promise<void> blocked, resume, seen;
    auto wait = resume.get_future();
    auto gate = std::make_shared<RefreshGate>();
    CHECK(guest.start([&](const Frame &) {
        blocked.set_value();
        wait.wait();
    }));
    const Frame *received = nullptr;
    CHECK(spectator.start([&](const Frame &frame) {
        received = &frame;
        seen.set_value();
    }, {}, gate));
    auto frame = std::make_shared<Frame>(Frame{1, 1500, false, true, {1}});
    frame->queued = now + 5s;
    frame->seqs[2] = 42;
    CHECK(!guest.push(frame));
    CHECK(blocked.get_future().wait_for(2s) == std::future_status::ready);
    CHECK(!spectator.push(frame));
    CHECK(seen.get_future().wait_for(2s) == std::future_status::ready);
    resume.set_value();
    guest.stop();
    CHECK(received == frame.get() && received->seqs[2] == 42);
    CHECK(gate->allow()); // RTCP already asked
    auto large = std::make_shared<Frame>(*frame);
    large->data.resize(ViewerQueue::kBytes + 1);
    CHECK(!spectator.push(large)); // same budget for queue overflow
    spectator.stop();
}

int main() {
    replay_yields_to_live_video();
    simultaneous_guests_share_one_picture();
    a_stalled_listener_cannot_hold_the_sound_thread();
    startup_respects_both_decode_work_and_wire_time();
    a_join_never_replays_a_long_burst();
    pad_loss_and_reordering();
    stale_viewer_frame_is_discarded_without_another_push();
    slow_viewer_does_not_block_play();
    sound_knows_what_time_it_is();
    a_stream_that_starts_over_goes_on_in_time();
    a_network_too_small_is_noticed();
    packets();
    a_pc_knows_what_each_controller_is();
    newest_first();
    a_player_who_drops_out_lets_go();
    a_trigger_stays_as_it_was_while_the_other_changes();
    a_finger_on_the_touchpad();
    a_controller_gone_quiet_lies_still();
    a_whole_picture_is_asked_for_and_not_forgotten();
    frames();
    hdr_metadata_goes_into_the_stream();
    who_joins_starts_with_the_last_whole_picture();
    an_offers_words();
    surround_mixed_to_stereo_keeps_the_voices();
    sound_packets_carry_the_one_before();
    if (failures) {
        std::fprintf(stderr, "%d check(s) failed\n", failures);
        return 1;
    }
    std::printf("bridge_core: all checks passed\n");
    return 0;
}
