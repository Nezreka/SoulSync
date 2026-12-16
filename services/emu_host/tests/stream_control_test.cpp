// unit tests for src/stream_control.hpp: `make test` (no FFmpeg, no WebRTC needed)
#include "../src/stream_control.hpp"

#include <cstdio>
#include <cstdlib>

static int failures = 0;
#define CHECK(cond)                                                          \
    do {                                                                     \
        if (!(cond)) {                                                       \
            std::fprintf(stderr, "%s:%d: CHECK(%s) failed\n", __FILE__, __LINE__, #cond); \
            failures++;                                                      \
        }                                                                    \
    } while (0)

using namespace soulsync;

// a game at full speed: 800 samples a frame at 60 fps, a little scheduling
// jitter. the sound stays continuous: no gaps, no drops
static void audio_full_speed_is_continuous() {
    AudioClock c;
    int64_t expect = 0;
    for (int f = 0; f < 600; ++f) {
        double jitter = (f % 7) * 0.0009;  // up to ~5 ms late
        auto p = c.place(800, f / 60.0 + jitter);
        if (f == 0) expect = p.position;
        CHECK(!p.drop);
        CHECK(p.gap == 0);
        CHECK(p.position == expect);
        expect += 800;
    }
    CHECK(c.gaps() == 0);
    CHECK(c.drops() == 0);
}

// a game at ~88% speed: every block is later than the last. the timeline jumps
// forward (a gap) instead of the lag growing: it never ends up more than the
// slack behind real time
static void audio_slow_game_jumps_instead_of_drifting() {
    AudioClock c;
    double worst = 0;
    for (int f = 0; f < 600; ++f) {
        auto p = c.place(800, f / 53.0);
        CHECK(!p.drop);
        worst = std::max(worst, c.lag_ms());
    }
    CHECK(c.gaps() > 0);
    CHECK(worst <= 50.0);
    // without the jumps, 600 frames at 53 fps would be ~1.3 s behind
}

// a pause: the first block after it lands at real time, one gap
static void audio_pause_is_one_gap() {
    AudioClock c;
    for (int f = 0; f < 60; ++f) c.place(800, f / 60.0);
    auto p = c.place(800, 3.0);
    CHECK(p.gap > 48000);
    CHECK(c.gaps() == 1);
    auto q = c.place(800, 3.0 + 1 / 60.0);
    CHECK(q.gap == 0);
    CHECK(q.position == p.position + 800);
}

// a core making more sound than real time (a wrong sample rate): blocks past
// the slack are dropped, so the sound never runs far ahead
static void audio_too_much_sound_is_dropped() {
    AudioClock c;
    for (int f = 0; f < 600; ++f) c.place(900, f / 60.0);  // 54000 samples a second
    CHECK(c.drops() > 0);
    CHECK(c.lag_ms() >= -50.0 - 19.0);
}

static void keyframe_gate_limits_requests() {
    KeyframeGate g(0.3);
    CHECK(g.request(10.0));
    CHECK(!g.request(10.1));
    CHECK(!g.request(10.29));
    CHECK(g.request(10.31));
    CHECK(g.requests() == 4);
    CHECK(g.granted() == 2);
    KeyframeGate first(0.3);
    CHECK(first.request(0.0));  // the very first request is always answered
}

static void rate_cuts_on_loss_and_recovers_slowly() {
    RateController r(8000);
    CHECK(r.target() == 8000);
    CHECK(r.on_report(0.0, 20, 0) == 0);  // clean at the ceiling: nothing to do
    int t = r.on_report(12.0, 20, 1.0);   // heavy loss: a big cut
    CHECK(t == 4800);
    CHECK(r.on_report(12.0, 20, 1.5) == 0);  // too soon for another
    t = r.on_report(5.0, 20, 2.1);
    CHECK(t == 3840);
    // clean seconds: up 10% after three, never more than once per 3 s
    int raised = 0;
    double now = 2.1;
    for (int i = 0; i < 60; ++i) {
        now += 1.0;
        int n = r.on_report(0.0, 20, now);
        if (n) {
            CHECK(n > t);
            CHECK(n <= 8000);
            t = n;
            raised++;
        }
    }
    CHECK(raised > 0);
    CHECK(r.target() == 8000);  // back at the ceiling, never past it
}

static void rate_floor_and_queueing() {
    RateController r(8000);
    double now = 0;
    for (int i = 0; i < 40; ++i) r.on_report(50.0, 20, now += 1.1);
    CHECK(r.target() == r.floor());
    CHECK(r.floor() == 1000);
    RateController q(8000);
    for (int i = 0; i < 5; ++i) q.on_report(0.0, 20, i);
    // no loss, but the round trip went from 20 to 120 ms: a queue
    CHECK(q.on_report(0.0, 120, 10) == 7200);
}

static void vbv_is_one_frame() {
    CHECK(vbv_bits(8000, 60.0) == 133333);
    CHECK(vbv_bits(8000, 0) == 133333);
    CHECK(vbv_bits(20000, 50.0) == 400000);
}

int main() {
    audio_full_speed_is_continuous();
    audio_slow_game_jumps_instead_of_drifting();
    audio_pause_is_one_gap();
    audio_too_much_sound_is_dropped();
    keyframe_gate_limits_requests();
    rate_cuts_on_loss_and_recovers_slowly();
    rate_floor_and_queueing();
    vbv_is_one_frame();
    if (failures) {
        std::fprintf(stderr, "%d check(s) failed\n", failures);
        return 1;
    }
    std::printf("stream_control: all checks passed\n");
    return 0;
}
