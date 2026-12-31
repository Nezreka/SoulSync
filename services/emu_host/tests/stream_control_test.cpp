// unit tests for src/stream_control.hpp: `make test` (no FFmpeg, no WebRTC needed)
#include "../src/stream_control.hpp"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <thread>

static int failures = 0;
#define CHECK(cond)                                                          \
    do {                                                                     \
        if (!(cond)) {                                                       \
            std::fprintf(stderr, "%s:%d: CHECK(%s) failed\n", __FILE__, __LINE__, #cond); \
            failures++;                                                      \
        }                                                                    \
    } while (0)

using namespace soulsync;

// a block of `n` core samples through the servo, as the host's resampler does
static int64_t servoed(const AudioClock &c, int64_t n) { return n + (n * c.servo_delta()) / 48000; }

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

// a core whose sound runs 0.16% fast (800 samples a frame at 60.0988 fps, a
// NES's rate) for 10 minutes: the servo takes it up, nothing is ever dropped
// (without it the sound ran 1.6 ms/s ahead and dropped a block every ~30 s)
static void audio_servo_holds_a_fast_core_without_drops() {
    AudioClock c;
    int64_t made = 0;
    double worst = 0;
    for (int f = 0; f < 60 * 600; ++f) {
        double now = f / 60.0;
        int64_t n = servoed(c, 801);  // 801 vs 800: 0.12% more than real time
        made += n;
        auto p = c.place(n, now);
        CHECK(!p.drop);
        CHECK(p.gap == 0);
        if (f > 600) worst = std::max(worst, std::abs(c.lag_ms()));
    }
    CHECK(c.drops() == 0);
    CHECK(c.gaps() == 0);
    CHECK(worst < 20.0);
    (void)made;
}

// the emulator's catch-up: a frame 80 ms late, then frames back to back until
// it's caught up. placed at each frame's scheduled time (wall minus what the
// loop still owes) the sound never jumps or drops
static void audio_catch_up_never_clicks() {
    AudioClock c;
    double wall = 0;
    for (int f = 0; f < 3600; ++f) {
        double scheduled = f / 60.0;
        if (f % 600 == 300) wall += 0.080;  // a stall: a save, a slow disc read
        wall = std::max(wall + 0.001, scheduled);  // catching up: 1 ms a frame until on time
        double owed = std::max(0.0, wall - scheduled);
        auto p = c.place(servoed(c, 800), wall - owed);
        CHECK(!p.drop);
        CHECK(p.gap == 0);
    }
    CHECK(c.gaps() == 0);
    CHECK(c.drops() == 0);
    // placed at the wall clock instead, the same stalls stay inside the 125 ms slack too
    AudioClock w;
    double t = 0;
    for (int f = 0; f < 3600; ++f) {
        if (f % 600 == 300) t += 0.080;
        t = std::max(t + 0.001, f / 60.0);
        w.place(servoed(w, 800), t);
    }
    CHECK(w.gaps() == 0);
    CHECK(w.drops() == 0);
}

// a game at ~53 fps: the timeline jumps forward instead of the lag growing
static void audio_slow_game_jumps_instead_of_drifting() {
    AudioClock c;
    double worst = 0;
    for (int f = 0; f < 600; ++f) {
        auto p = c.place(servoed(c, 800), f / 53.0);
        CHECK(!p.drop);
        worst = std::max(worst, c.lag_ms());
    }
    CHECK(c.gaps() > 0);
    CHECK(worst <= 125.0);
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

// a core making far more sound than real time (a wrong sample rate): past
// what the servo can take, blocks past the slack are dropped
static void audio_too_much_sound_is_dropped() {
    AudioClock c;
    for (int f = 0; f < 600; ++f) c.place(servoed(c, 900), f / 60.0);  // 54000 samples a second
    CHECK(c.drops() > 0);
    CHECK(c.lag_ms() >= -125.0 - 19.0);
}

static void audio_servo_is_bounded_and_signed() {
    AudioClock c;
    c.place(800, 0.0);
    c.place(800, 1.0 / 60.0 + 0.020);  // 20 ms behind: stretch
    CHECK(c.servo_delta() > 0);
    CHECK(c.servo_delta() <= 240);
    AudioClock d;
    d.place(800, 0.0);
    d.place(800, 1.0 / 60.0 - 0.100);  // 100 ms ahead: shrink, at most 0.5%
    CHECK(d.servo_delta() == -240);
}

static void keyframe_gate_limits_requests_and_keeps_a_refused_one() {
    KeyframeGate g(0.3);
    CHECK(g.request(10.0));
    CHECK(!g.request(10.1));  // inside the window: waits
    CHECK(g.pending());
    CHECK(!g.poll(10.2));
    CHECK(g.poll(10.31));  // the window opened: answered now, not lost
    CHECK(!g.poll(10.32));
    CHECK(g.requests() == 2);
    CHECK(g.granted() == 2);
    KeyframeGate first(0.3);
    CHECK(first.request(0.0));  // the very first request is always answered
    // any keyframe out (a bitrate change's) answers a waiting ask and starts the window
    KeyframeGate k(0.3);
    CHECK(k.request(1.0));
    CHECK(!k.request(1.1));
    k.on_key(1.2);
    CHECK(!k.pending());
    CHECK(!k.poll(1.6));
    CHECK(!k.request(1.4));
}

// 8 Mbps, a burst of heavy loss to the floor of a bad patch, then clean: back
// to 8 Mbps in under 10 s
static void rate_recovers_fast_to_what_worked() {
    RateController r(8000);
    double now = 0;
    CHECK(r.on_report(0.0, 20, now += 1) == 0);  // clean at the ceiling: nothing to do
    while (r.target() > 1000) r.on_report(60.0, 20, now += 1);
    CHECK(r.last_good() == 8000);
    double clean_from = now;
    while (r.target() < 8000 && now - clean_from < 30) r.on_report(0.0, 20, now += 1);
    CHECK(r.target() == 8000);
    CHECK(now - clean_from < 10.0);
}

static void rate_holds_through_light_loss() {
    RateController r(8000);
    double now = 0;
    for (int i = 0; i < 30; ++i) CHECK(r.on_report(i % 2 ? 3.0 : 2.5, 20, now += 1) == 0);  // wifi: hold
    CHECK(r.target() == 8000);
    CHECK(r.on_report(6.0, 20, now += 1) == 0);  // >5% once: still hold
    int t = r.on_report(6.0, 20, now += 1);       // twice running: cut x(1 - 0.03)
    CHECK(t == 7760);
    t = r.on_report(20.0, 20, now += 1);  // >10% in one report: x0.9
    CHECK(t == 6984);
    // a few clean reports after: it climbs again, never past the ceiling
    for (int i = 0; i < 30; ++i) r.on_report(1.0, 20, now += 1);
    CHECK(r.target() == 8000);
}

static void rate_round_trip_needs_two_rising_reports() {
    RateController q(8000);
    double now = 0;
    for (int i = 0; i < 5; ++i) q.on_report(0.0, 20, now += 1);
    CHECK(q.on_report(0.0, 150, now += 1) == 0);  // one spike: hold
    CHECK(q.on_report(0.0, 20, now += 1) == 0);
    CHECK(q.on_report(0.0, 90, now += 1) == 0);
    CHECK(q.on_report(0.0, 90, now += 1) == 0);  // high but flat: a standing queue, hold
    CHECK(q.on_report(0.0, 120, now += 1) == 6800);  // high twice and rising: x0.85
    CHECK(q.target() == 6800);
}

// a 6 Mbps link under an 8 Mbps stream: the queue stands full at ~300 ms,
// flat, and the receiver gets ~5.9 Mbps (most of what was sent). cut to
// what got through, in a few seconds
static void rate_standing_queue_cuts_to_what_got_through() {
    RateController r(8000);
    double now = 0;
    for (int i = 0; i < 3; ++i) r.on_report(0.0, 5, now += 1);
    int reports = 0;
    while (r.target() > 6000 && reports < 20) {
        r.on_report(0.0, 300, now += 1, 5900);
        reports++;
    }
    CHECK(r.target() <= 5100);
    CHECK(reports <= 5);
    // and it settles at the link (a probe a few % over, found in 4 reports)
    // instead of climbing back toward 8 Mbps each time
    int far_over = 0;
    for (int i = 0; i < 120; ++i) {
        bool full = r.target() > 6000;
        if (r.target() > 6900) far_over++;
        r.on_report(0.0, full ? 300 : 5, now += 1, full ? 5900 : r.target());
    }
    CHECK(far_over <= 4);
    CHECK(r.last_good() < 8000);
}

// wifi to LTE: the round trip is higher for good and the receiver is still
// ramping up (far less arriving than sent). a new path, not a queue: the
// base starts again there, no slide to the floor
static void full_delivery_route_change() {
    RateController rate(15000);
    for (int t = 1; t <= 6; ++t) rate.on_report(0, 20, t, 15000, 15000, 2);
    for (int t = 7; t <= 40; ++t) rate.on_report(0, 160 + t % 3, t, 15000, 15000, 2);
    CHECK(rate.cuts() == 0);
    CHECK(rate.target() == 15000);
    CHECK(rate.on_report(28, 210, 41, 6000, 15000, 25) < 15000);
}

static void timing_and_short_taps() {
    for (double fps : {60., 120., 60000. / 1001.}) {
        const auto hour = frame_period_ns(fps) * fps * 3600;
        CHECK(std::abs(hour - 3600e9) < 250000); // less than 0.25 ms/hour
    }
    ShortTaps taps;
    taps.change(0, 1);
    taps.change(1, 0);
    CHECK(taps.sample(0, true) == 1);
    CHECK(taps.sample(0, false) == 1); // second poll in the same frame
    CHECK(taps.sample(0, true) == 0);
    taps.change(0, 2);
    CHECK(taps.sample(2, true) == 2);
    taps.change(2, 0);
    CHECK(taps.sample(0, false) == 0);
    taps.change(0, 64);
    taps.change(64, 128);
    CHECK(taps.sample(128, true) == 128);
    taps.change(0, 1);
    taps = {}; // handoff, pause or disconnected
    CHECK(taps.sample(0, true) == 0);
}

static void rate_new_path_rebases_instead_of_cutting() {
    full_delivery_route_change();
    timing_and_short_taps();
    RateController r(8000);
    double now = 0;
    for (int i = 0; i < 5; ++i) r.on_report(0.0, 20, now += 1, 8000);
    for (int i = 0; i < 12; ++i) r.on_report(0.0, 90, now += 1, i < 6 ? 1000 : 7900);
    CHECK(r.target() == 8000);
    CHECK(r.cuts() == 0);
    // the new base holds: 90 is normal now, 160 rising twice is a queue
    CHECK(r.on_report(0.0, 140, now += 1, 7900) == 0);
    CHECK(r.on_report(0.0, 160, now += 1, 7900) == 6800);
}

// a new peer forgets the old one's link: its round trips and last_good
static void rate_reset_link_forgets_the_last_peer() {
    RateController r(8000);
    double now = 0;
    for (int i = 0; i < 5; ++i) r.on_report(0.0, 5, now += 1, 8000);
    while (r.target() > 2000) r.on_report(50.0, 5, now += 1, 8000);
    CHECK(r.last_good() == 8000);
    r.reset_link();
    CHECK(r.last_good() == 0);
    // 100 ms is this peer's normal: no queue against the old 5 ms base
    for (int i = 0; i < 6; ++i) r.on_report(0.0, 100, now += 1, r.target());
    CHECK(r.cuts() == 4 || r.cuts() == 5 || r.cuts() == 6);  // the loss cuts above, none since
    int cuts = static_cast<int>(r.cuts());
    for (int i = 0; i < 6; ++i) r.on_report(0.0, 100, now += 1, r.target());
    CHECK(static_cast<int>(r.cuts()) == cuts);
}

// a long thin link sets last_good low; when the link comes back the probe
// past it turns into a cold climb after 5 s clean instead of 8% a step
static void rate_thin_link_gone_climbs_back() {
    RateController r(8000);
    double now = 0;
    for (int i = 0; i < 3; ++i) r.on_report(0.0, 5, now += 1);
    for (int i = 0; i < 40; ++i) {
        bool full = r.target() > 400;
        r.on_report(full ? 30.0 : 0.0, full ? 300 : 5, now += 1, full ? 380 : r.target());
    }
    CHECK(r.last_good() < 1000);
    double back = now;
    while (r.target() < 8000 && now - back < 60) r.on_report(0.0, 5, now += 1, r.target());
    CHECK(r.target() == 8000);
    CHECK(now - back <= 25);
}

static void rate_floor_is_300_and_cold_climb() {
    RateController r(8000);
    double now = 0;
    for (int i = 0; i < 40; ++i) r.on_report(90.0, 20, now += 1);  // a 400 kbps link at 8 Mbps
    CHECK(r.target() == 300);
    CHECK(r.floor() == 300);
    RateController c(8000);
    c.start_at(1000);
    now = 0;
    c.on_report(0.0, 20, now += 1);
    CHECK(c.on_report(0.0, 20, now += 1) == 1251);  // nothing known: x1.25
}

// a cut within 5 s of getting back to last_good: it wasn't good
static void rate_last_good_comes_down_when_it_fails_again() {
    RateController r(8000);
    double now = 0;
    while (r.target() > 2000) r.on_report(50.0, 20, now += 1);
    while (r.target() < 8000) r.on_report(0.0, 20, now += 1);
    r.on_report(50.0, 20, now += 1);
    CHECK(r.last_good() == 6800);
}

static void a_link_that_shrank_is_followed_at_once() {
    RateController r(15000);
    double now = 0.0;
    for (int i = 0; i < 5; ++i) r.on_report(0.0, 25, now += 1, 15000, 15000);
    CHECK(r.target() == 15000);
    // 4 Mbps left: half of it lost behind a full queue
    r.on_report(55.0, 320, now += 1, 4100, 15000);
    CHECK(r.target() == 3485);  // 0.85 x 4100, in one step
    CHECK(r.drain_ms() == 295.0);  // and that much is still on its way
    CHECK(r.last_good() == 15000);
    // loss alone, on a link that isn't full (wifi), isn't a size
    RateController w(15000);
    for (int i = 0; i < 5; ++i) w.on_report(0.0, 25, i + 1.0, 15000, 15000);
    w.on_report(12.0, 26, 6.0, 13000, 15000);
    CHECK(w.target() == 14100);
    CHECK(w.drain_ms() == 0.0);
    // and with nothing known of what arrived, the loss decides
    RateController u(15000);
    u.on_report(50.0, 25, 1.0);
    CHECK(u.target() == 11250);
}

static void a_full_link_drains_only_when_nobody_else_watches() {
    PeerRatePool pool(15000);
    for (int i = 1; i < 4; ++i) pool.on_report(0, 0.0, 25, i, 15000, 15000);
    pool.on_report(0, 55.0, 320, 4.0, 4100, 15000);
    CHECK(pool.drain_ms(0, 4.0) == 295.0);
    pool.on_report(0, 0.0, 25, 5.0, 3000, 3146);
    CHECK(pool.drain_ms(0, 5.0) == 0.0);
    for (int i = 6; i < 9; ++i) pool.on_report(1, 0.0, 25, i, 3000, 3146);
    pool.on_report(1, 55.0, 320, 9.0, 1000, 3146);
    CHECK(pool.drain_ms(1, 9.0) == 0.0);  // seat 0 was here 4 s ago
    CHECK(pool.drain_ms(1, 11.0) == 295.0);
}

static void a_rate_nobody_sent_is_no_good_rate() {
    RateController r(15000);
    double now = 0.0;
    r.on_report(0.0, 25, now += 1, 15000, 15000);
    r.on_report(55.0, 320, now += 1, 4100, 15000);
    // the encoder still sends 3240: the target waits for it at twice that
    for (int i = 0; i < 12; ++i) r.on_report(0.0, 25, now += 1, 3200, 3240);
    CHECK(r.target() == 6481);
    // and what failed is what was sent, not what was hoped for
    r.on_report(40.0, 320, now += 1, 4000, 5400);
    CHECK(r.last_good() == 5400);
    CHECK(r.target() == 3400);
}

static void bitrate_plan_steps_and_waits() {
    BitratePlan p(8000, 300, 2.0);
    CHECK(p.step_for(8000, 8000) == 8000);
    CHECK(p.step_for(7000, 8000) == 6400);  // down: the step under the target
    CHECK(p.step_for(7900, 6400) == 8000);  // up: the nearest step
    CHECK(p.step_for(6500, 6400) == 6400);
    CHECK(p.step_for(250, 8000) == 300);
    CHECK(p.update(7000, 0.0) == 6400);
    CHECK(p.update(3000, 0.3) == 0);     // a cut: 0.5 s after the last cut at most
    CHECK(p.update(3000, 0.6) == 2621);  // not the 2 s a raise waits
    CHECK(p.update(8000, 1.5) == 0);     // a raise: one change per 2 s
    CHECK(p.update(8000, 2.7) == 8000);
    CHECK(p.update(8000, 4.5) == 0);  // the same step: no change (no IDR)
    BitratePlan x(8000, 300, 0.0);    // x264: no IDR, no wait
    CHECK(x.update(5000, 0.0) == 4096);
    CHECK(x.update(3000, 0.1) == 2621);
    // an encoder opened again for each change: few of them, and big ones
    BitratePlan again(15000, 300, 6.0, 0.6, 2.0);
    CHECK(again.update(14000, 0.0) == 0);     // close enough
    CHECK(again.update(13000, 0.1) == 9000);
    CHECK(again.update(8000, 1.0) == 0);
    CHECK(again.update(8000, 2.2) == 5400);
    CHECK(again.update(6900, 9.0) == 0);      // not worth one
    CHECK(again.update(8500, 9.1) == 9000);
    for (double at = 9.2; at < 12.0; at += 0.1) CHECK(again.update(8500, at) == 0);  // and it stays there
    CHECK(again.update(15000, 12.0) == 0);    // and up not before 6 s
    CHECK(again.update(1000, 12.1) == 700);   // a link that fell apart: at once, one time
    CHECK(again.update(15000, 18.2) == 15000);
}

static void quality_steps_down_on_a_thin_link_and_back() {
    QualityStep q;
    CHECK(q.update(1200, 0.0) == 0);
    CHECK(q.update(1200, 2.0) == 0);
    CHECK(q.update(1200, 3.1) == 1);
    CHECK(q.update(2000, 4.0) == 1);  // between: stays
    CHECK(q.update(3000, 5.0) == 1);
    CHECK(q.update(1800, 7.0) == 1);  // dipped: the 5 s start over
    CHECK(q.update(3000, 8.0) == 1);
    CHECK(q.update(3000, 13.1) == 0);
    // a link thinner still: half height at half rate, then back a step at a time
    CHECK(q.update(400, 20.0) == 0);
    CHECK(q.update(400, 23.1) == 1);
    CHECK(q.update(400, 24.0) == 1);
    CHECK(q.update(400, 26.2) == 1);
    CHECK(q.update(400, 27.1) == 2);
    CHECK(q.update(1000, 27.5) == 2);  // between: stays
    CHECK(q.update(1300, 28.0) == 2);
    CHECK(q.update(1300, 33.1) == 1);
    CHECK(q.update(1300, 40.0) == 1);  // under the first step's high: stays
    CHECK(q.update(3000, 41.0) == 1);
    CHECK(q.update(3000, 46.1) == 0);
}

struct Pad {
    uint32_t mask;
    int16_t axes[4];
    uint64_t seq;
    bool bound;
};

static void seqlock_never_tears() {
    SeqLock<Pad> lock;
    std::atomic<bool> stop{false};
    std::thread writer([&]() {
        for (uint32_t i = 1; !stop.load(); ++i) {
            Pad p{i, {static_cast<int16_t>(i), static_cast<int16_t>(i), static_cast<int16_t>(i),
                      static_cast<int16_t>(i)}, i, true};
            lock.store(p);
        }
    });
    // 2 s at least and 2M loads: on a busy machine the two threads only
    // overlap now and then, and a broken lock has to be caught in that time
    int torn = 0;
    auto until = std::chrono::steady_clock::now() + std::chrono::seconds(2);
    for (int n = 0; n < 2000000 || std::chrono::steady_clock::now() < until; ++n) {
        Pad p = lock.load();
        if (p.seq != p.mask || p.axes[0] != static_cast<int16_t>(p.mask) ||
            p.axes[3] != static_cast<int16_t>(p.mask))
            torn++;
    }
    stop.store(true);
    writer.join();
    CHECK(torn == 0);
}

static void vbv_is_one_frame() {
    CHECK(vbv_bits(8000, 60.0) == 133333);
    CHECK(vbv_bits(8000, 30.0) == 266667);
    CHECK(vbv_bits(8000, 0) == 133333);
    CHECK(vbv_bits(20000, 50.0) == 400000);
}

static void peer_rate_pool_wan_and_multi_peer() {
    PeerRatePool pool(18000);
    double now = 10.0;
    // Host reports clean LAN link
    pool.on_report(0, 0.0, 4.0, now);
    CHECK(pool.effective_target(now) == 18000);
    CHECK(pool.opus_fec_loss_pct(now) == 0);

    // Remote WAN handoff/co-op guest connects: cold-starts at <= 6000 kbps
    int wan_start = pool.start_wan_peer(1, now += 1.0);
    CHECK(wan_start == 6000);
    CHECK(pool.effective_target(now) == 6000);

    // Remote guest reports heavy loss -> pulls shared stream below 6000 and enables Opus FEC
    int cut = pool.on_report(1, 20.0, 55.0, now += 1.0);
    CHECK(cut > 0 && cut < 6000);
    CHECK(pool.effective_target(now) == cut);
    CHECK(pool.opus_fec_loss_pct(now) == 20);

    // Host reporting clean LAN does NOT override the active remote peer's lower target
    pool.on_report(0, 0.0, 4.0, now += 0.5);
    CHECK(pool.effective_target(now) == cut);
    CHECK(pool.opus_fec_loss_pct(now) == 20);

    // Remote guest disconnects -> clearing peer 1 immediately restores host target and 0% FEC
    pool.clear_peer(1);
    CHECK(pool.effective_target(now) == 18000);
    CHECK(pool.opus_fec_loss_pct(now) == 0);
}

// Delay-gradient / jitter-trend reaction on a slow link with 0% packet loss:
// cuts bitrate proactively before RTT hits +30 ms or packets drop.
static void rate_delay_gradient_cuts_before_packet_loss() {
    RateController r(15000);
    double now = 0.0;
    for (int i = 0; i < 3; ++i) r.on_report(0.0, 12.0, now += 1.0, 15000.0, 15000.0, 2.0);
    CHECK(r.target() == 15000);
    // Slow link begins queuing: 0% loss, RTT only +16 ms over base (<30 ms),
    // but jitter jumps to 24 ms for two reports -> proactive 0.88x trim.
    CHECK(r.on_report(0.0, 26.0, now += 1.0, 13000.0, 15000.0, 24.0) == 0);
    int cut = r.on_report(0.0, 28.0, now += 1.0, 12500.0, 15000.0, 25.0);
    CHECK(cut > 0 && cut < 15000);
    CHECK(r.cuts() == 1);
}

static void binary_input_packet_roundtrip() {
    uint8_t pkt[24] = {};
    pkt[0] = 0x53;  // 'S'
    pkt[1] = 0x01;  // v1 input snapshot
    pkt[2] = 2;     // slot P2
    // buttons = 0x00000105 (LE)
    pkt[4] = 0x05; pkt[5] = 0x01;
    // axes[0] = -12345 (0xCFC7 LE), axes[1] = 32767 (0x7FFF LE)
    int16_t lx = -12345, ly = 32767;
    std::memcpy(pkt + 8, &lx, 2);
    std::memcpy(pkt + 10, &ly, 2);
    // seq = 42, epoch = 7
    pkt[16] = 42;
    pkt[20] = 7;

    BinaryInputPacket out{};
    CHECK(parse_binary_input_packet(pkt, sizeof(pkt), out));
    CHECK(out.slot == 2);
    CHECK(out.buttons == 0x0105u);
    CHECK(out.axes[0] == -12345);
    CHECK(out.axes[1] == 32767);
    CHECK(out.axes[2] == 0);
    CHECK(out.seq == 42u);
    CHECK(out.epoch == 7u);
    // Bad magic or short packet rejected.
    pkt[0] = 0x00;
    CHECK(!parse_binary_input_packet(pkt, sizeof(pkt), out));
    CHECK(!parse_binary_input_packet(pkt, 12, out));
}

static void a_trigger_is_as_far_as_it_is_pulled() {
    uint8_t pkt[26] = {};
    pkt[0] = 0x53;
    pkt[1] = 0x02;  // v2: the pulls after a v1 snapshot
    pkt[2] = 3;
    pkt[16] = 9;
    pkt[20] = 2;
    pkt[24] = 128;
    pkt[25] = 255;
    BinaryInputPacket out{};
    CHECK(parse_binary_input_packet(pkt, sizeof(pkt), out));
    CHECK(out.slot == 3 && out.seq == 9u && out.epoch == 2u);
    CHECK(out.l2 == 128 && out.r2 == 255);
    CHECK(!parse_binary_input_packet(pkt, 24, out));  // a v2 cut short is no input
    pkt[1] = 0x01;
    CHECK(parse_binary_input_packet(pkt, sizeof(pkt), out));
    CHECK(out.l2 == 0 && out.r2 == 0);  // v1 never carries them
    pkt[1] = 0x03;
    CHECK(!parse_binary_input_packet(pkt, sizeof(pkt), out));

    CHECK(trigger_axis(0, false) == 0);
    CHECK(trigger_axis(0, true) == 0x7fff);  // a keyboard, an old client: all or nothing
    CHECK(trigger_axis(255, true) == 0x7fff);
    CHECK(trigger_axis(1, false) > 0);
    CHECK(trigger_axis(128, true) > 0x3f00 && trigger_axis(128, true) < 0x4100);
}

static void rumble_keeps_both_motors() {
    PadRumble r;
    PadRumble::Motors m;
    CHECK(!r.due(0, 1.0, m));  // nothing asked for, nothing to say
    // a core sets one motor, then the other: one message with both
    r.set(0, true, 0.75f);
    r.set(0, false, 0.25f);
    CHECK(r.due(0, 1.0, m) && m.strong == 0.75f && m.weak == 0.25f);
    // and the same again every frame: held, not sent sixty times a second
    int sent = 0;
    for (int i = 1; i <= 60; ++i) {
        r.set(0, true, 0.75f);
        r.set(0, false, 0.25f);
        if (r.due(0, 1.0 + i / 60.0, m)) sent++;
    }
    CHECK(sent >= 8 && sent <= 10);
    CHECK(m.strong == 0.75f && m.weak == 0.25f);
    r.set(0, true, 0.0f);
    r.set(0, false, 0.0f);
    CHECK(r.due(0, 2.001, m) && m.off());  // the stop goes out at once
    CHECK(!r.due(0, 9.0, m));              // and once
    CHECK(!r.due(1, 9.0, m));              // the others never buzzed
    r.set(7, true, 1.0f);                  // no such port
    CHECK(!r.due(7, 9.0, m));
    r.set(2, true, 5.0f);
    CHECK(r.due(2, 9.0, m) && m.strong == 1.0f);
    r.stop();
    CHECK(r.due(2, 9.001, m) && m.off());
}

static void run_ahead_stays_inside_the_frame() {
    RunAheadBudget fast;
    for (int i = 0; i < 600; ++i) CHECK(fast.allow(2, 3.0, 16.6, i / 60.0) == 2);
    // each frame of the game takes 8 ms here: two spare ones don't fit, one does
    RunAheadBudget slow;
    int now_allowed = 2;
    double t = 0.0;
    for (int i = 0; i < 60 * 30; ++i, t += 1 / 60.0) now_allowed = slow.allow(2, 6.0 * (1 + now_allowed), 16.6, t);
    CHECK(now_allowed == 1);
    // and none where even one is too much
    RunAheadBudget slower;
    now_allowed = 2;
    t = 0.0;
    for (int i = 0; i < 60 * 30; ++i, t += 1 / 60.0) now_allowed = slower.allow(2, 10.0 * (1 + now_allowed), 16.6, t);
    CHECK(now_allowed == 0);
    // a busy minute (another game starting) is over: it comes back
    for (int i = 0; i < 60 * 65; ++i, t += 1 / 60.0) now_allowed = slower.allow(2, 2.0, 16.6, t);
    CHECK(now_allowed == 1);
    CHECK(slower.allow(0, 2.0, 16.6, t) == 0);
    // bsnes, 9 ms a frame: full speed within a second, not half of it for three
    RunAheadBudget heavy;
    now_allowed = 2;
    for (t = 0.0; t < 1.0; t += std::max(16.6, 9.0 * (1 + now_allowed)) / 1000.0)
        now_allowed = heavy.allow(2, 9.0 * (1 + now_allowed), 16.6, t);
    CHECK(now_allowed == 0);
    // one slow frame at the start (a file read) says nothing about the rest
    RunAheadBudget hiccup;
    for (int i = 0; i < 600; ++i) CHECK(hiccup.allow(2, i == 1 ? 90.0 : 3.0, 16.6, i / 60.0) == 2);
}

static void a_still_picture_is_sent_again() {
    StillPicture s;
    CHECK(!s.due(0.0, false));  // nothing was ever drawn
    s.frame(10.0);
    CHECK(!s.due(10.05, false));
    CHECK(s.due(10.1, false));   // the last frame again: a lost one is repaired
    CHECK(!s.due(10.2, false));
    CHECK(s.due(10.4, false));
    for (double t = 10.5; t < 20.0; t += 0.05) CHECK(!s.due(t, false));  // then nothing: no idle traffic
    CHECK(s.due(20.0, true));    // a new viewer, or a broken picture
    CHECK(!s.due(20.05, false));
    // a game running at full speed never repeats
    for (int i = 0; i < 60; ++i) {
        s.frame(30.0 + i / 60.0);
        CHECK(!s.due(30.0 + (i + 0.9) / 60.0, true));
    }
}

static void opus_pacing() {
    using namespace std::chrono;
    OpusPacer p;
    OpusPacer::Time t{};
    uint32_t stamp = UINT32_MAX - 479;
    CHECK(p.schedule(stamp, t) == t);
    CHECK(p.schedule(0, t) == t + milliseconds(10));  // RTP wrap
    CHECK(p.schedule(480, t + milliseconds(17)) == t + milliseconds(20));
    CHECK(p.schedule(960, t + milliseconds(17)) == t + milliseconds(30));
    CHECK(p.schedule(1440, t + milliseconds(55)) <= t + milliseconds(55));
    CHECK(p.schedule(1920, t + seconds(1)) == t + seconds(1));
    CHECK(p.schedule(9600, t + seconds(1)) == t + seconds(1));
    for (unsigned i = 1; i <= 10; ++i)
        CHECK(p.schedule(9600 + 480*i, t + seconds(1)) <= t + milliseconds(1020));
}

static void recover_encoder_after_guest() {
    for (bool leave : {true, false}) {
        PeerRatePool pool(18000);
        pool.on_report(0, 0, 4, 10);
        CHECK(pool.start_wan_peer(2, 11) == 6000);
        int requested = pool.on_report(2, 20, 55, 12, 5000, 6000, 20);
        CHECK(requested > 0 && requested < 6000);
        if (leave) pool.clear_peer(2);
        for (int t = 13; t <= 72; ++t) {
            int next = pool.on_report(0, 0, 4, t, requested, requested, 2);
            CHECK(next == (t == (leave ? 13 : 18) ? 18000 : 0));
            if (next > 0) requested = next;
            CHECK(requested == pool.effective_target(t));
        }
    }
    PeerRatePool pool(18000);
    pool.start_wan_peer(1, 1);
    pool.on_report(1, 20, 55, 2);
    pool.start_wan_peer(2, 3);
    pool.clear_peer(1);
    CHECK(pool.on_report(0, 0, 4, 4) == 6000);
}

static void transfer_cost_probe() {
    for (double gpu : {0.5, 0.96, 2.0}) {
        TransferProbe probe;
        CHECK(probe.baseline());
        for (size_t i = 0; i < TransferProbe::kCount; ++i) probe.readback(i == 10 ? 200 : 1);
        CHECK(!probe.baseline());
        for (size_t i = 0; i < TransferProbe::kCount; ++i) {
            const bool fallback = probe.slower(i == 12 ? 200 : gpu);
            CHECK(fallback == (i + 1 == TransferProbe::kCount && gpu >= 0.95));
        }
        CHECK(probe.done() && probe.cpu_ms() == 1 && probe.gpu_ms() == gpu);
        CHECK(!probe.slower(100)); // decision is final
    }
}

static void rate_tracks_the_payload() {
    VideoRate rate;
    CHECK(rate.sample(500, 1) == 0);
    CHECK(rate.sample(1500500, 2) == 12000);
    CHECK(rate.sample(1500501, 2.1) == 0);
    CHECK(rate.sample(1500502, 10) == 0);
    CHECK(rate.sample(1, 11) == 0);
    auto route = [](double sent, double got, double buffer) {
        RateController r(15000);
        for (int t = 1; t <= 9; ++t)
            r.on_report(0, t <= 5 ? 20 : 160, t, got, 15000, 2, {sent, buffer});
        return r.target();
    };
    CHECK(route(12000, 12000, 5) == 15000);
    CHECK(route(6000, 6000, 5) == 15000);
    CHECK(route(15000, 12000, 5) == 10200);
    CHECK(route(15000, 6000, 5) < 15000);
    // A large frame crosses a sampling boundary during a route change.
    RateController moving(15000);
    moving.on_report(0, 20, 1);
    for (int t = 2; t <= 5; ++t)
        moving.on_report(0, 160 + t % 2, t, t % 2 ? 13000 : 11000, 15000, 2, {12000, 5});
    CHECK(moving.target() == 15000);
    CHECK(route(12000, 12000, 70) < 15000);

    // The longer way comes while the rate still climbs back from a loss.
    auto climbing = [](double scene, double link, double way_ms) {
        RateController r(15000);
        int low = 15000;
        for (int t = 1; t <= 40; ++t) {
            const double sent = std::min<double>(r.target(), scene);
            const double rtt = t < 10 ? 20 : 20 + way_ms + (sent > link ? 140 : 0);
            r.on_report(t == 6 || t == 7 ? 20 : 0, rtt, t, t < 10 ? sent : std::min(sent, link), r.target(), 2, {sent, 5});
            if (t > 14) low = std::min(low, r.target());
        }
        return std::array<int, 2>{low, r.target()};
    };
    // a quiet scene says nothing about the link: no cut at all
    CHECK(climbing(2000, 1e6, 140)[0] > 11000);
    CHECK(climbing(7000, 1e6, 140)[0] > 11000);
    // a busy one may cost one cut, that didn't help, so none after it
    CHECK(climbing(15000, 1e6, 140)[0] > 10000);
    CHECK(climbing(15000, 1e6, 140)[1] == 15000);
    // a full line lets less through, so it's never taken for a longer way
    CHECK(climbing(15000, 9000, 0)[1] < 11000);
    CHECK(climbing(15000, 5000, 140)[1] < 6500);
}

static void recover_a_missing_tap() {
    PadHistory history;
    std::array<uint8_t, 52> p{};
    p[0] = p[26] = 0x53;
    p[1] = p[27] = 2;
    p[2] = p[28] = 1;
    p[16] = 3; p[42] = 2; p[30] = 1;
    int downs = 0;
    auto receive = [&](BinaryInputPacket pkt) { if (pkt.buttons) ++downs; };
    history.receive(p.data(), p.size(), receive);
    history.receive(p.data(), p.size(), receive);
    CHECK(downs == 1);
    p[16] = 5; p[42] = 4; p[46] = 1; // old epoch
    history.receive(p.data(), p.size(), receive);
    CHECK(downs == 1);
}

static void a_failed_checkpoint_stops_run_ahead() {
    for (int extra : {1, 2, 4}) {
        for (int fault : {0, 1, 2}) {
            int runs = 0, shown = 0, restores = 0;
            bool suppressed = false;
            const bool ok = run_ahead_tick(extra, suppressed,
                [&] { ++runs; if (!suppressed) ++shown; },
                [&] { CHECK(runs == 1); return fault != 1; },
                [&] { ++restores; return fault != 2; });
            CHECK(ok == (fault == 0));
            CHECK(!suppressed);
            CHECK(runs == (fault == 1 ? 1 : extra + 1));
            CHECK(shown == (fault == 1 ? 0 : 1));
            CHECK(restores == shown);
        }
    }
}

static void output_belongs_to_the_submitted_frame() {
    FrameTimeline t;
    const auto now = std::chrono::steady_clock::now();
    for (int i = 1; i <= 4; ++i) t.submit({i * 1500, now, {0, uint64_t(i), 0, 9}});
    auto f = t.output(1500, true);
    CHECK(f.seqs[1] == 1 && f.seqs[3] == 9 && f.queued == now);
    CHECK(t.output(2999, true).seqs[1] == 0);
    CHECK(t.output(4500, true).seqs[1] == 3);  // skipped input
    CHECK(t.output(3000, true).seqs[1] == 0);  // never guess a late ACK
    CHECK(t.output(9000, false).pts == 6000);
    CHECK(t.output(9000, false).seqs[3] == 0);
    for (int64_t i = 1; i <= 64; ++i) t.submit({(1LL << 32) + i, now, {uint64_t(i)}});
    CHECK(t.output(0, false).seqs[0] == 33);
    CHECK(t.output((1LL << 32) + 63, true).seqs[0] == 63);
    t.clear();
    CHECK(t.output(0, false).seqs[0] == 0);
}

static void stereo_packet_boundaries() {
    StereoPackets<480> packets;
    std::array<int16_t, 480 * 2 * 10> pcm{};
    for (size_t i = 0; i < pcm.size(); ++i) pcm[i] = int16_t(i);
    size_t input = 0, output = 0, direct = 0;
    auto encode = [&](const int16_t *block) {
        if (block == pcm.data() + output) ++direct;
        CHECK(std::equal(block, block + 960, pcm.data() + output));
        output += 960;
    };
    for (size_t count : {1, 0, 479, 960, 17, 1600, 1743}) {
        packets.push(pcm.data() + input, count, encode);
        input += count * 2;
    }
    CHECK(packets.empty() && input == pcm.size() && output == input && direct == 7);
    packets.push(pcm.data(), 479, encode);
    CHECK(!packets.empty());
    packets.clear();
    CHECK(packets.empty());
}

int main() {
    output_belongs_to_the_submitted_frame();
    stereo_packet_boundaries();
    a_failed_checkpoint_stops_run_ahead();
    recover_a_missing_tap();
    rate_tracks_the_payload();
    transfer_cost_probe();
    recover_encoder_after_guest();
    opus_pacing();
    audio_full_speed_is_continuous();
    audio_servo_holds_a_fast_core_without_drops();
    audio_catch_up_never_clicks();
    audio_slow_game_jumps_instead_of_drifting();
    audio_pause_is_one_gap();
    audio_too_much_sound_is_dropped();
    audio_servo_is_bounded_and_signed();
    keyframe_gate_limits_requests_and_keeps_a_refused_one();
    rate_recovers_fast_to_what_worked();
    rate_holds_through_light_loss();
    rate_round_trip_needs_two_rising_reports();
    rate_standing_queue_cuts_to_what_got_through();
    rate_new_path_rebases_instead_of_cutting();
    rate_reset_link_forgets_the_last_peer();
    rate_thin_link_gone_climbs_back();
    rate_floor_is_300_and_cold_climb();
    rate_last_good_comes_down_when_it_fails_again();
    a_link_that_shrank_is_followed_at_once();
    a_full_link_drains_only_when_nobody_else_watches();
    a_rate_nobody_sent_is_no_good_rate();
    bitrate_plan_steps_and_waits();
    quality_steps_down_on_a_thin_link_and_back();
    seqlock_never_tears();
    vbv_is_one_frame();
    peer_rate_pool_wan_and_multi_peer();
    rate_delay_gradient_cuts_before_packet_loss();
    binary_input_packet_roundtrip();
    a_trigger_is_as_far_as_it_is_pulled();
    rumble_keeps_both_motors();
    run_ahead_stays_inside_the_frame();
    a_still_picture_is_sent_again();
    if (failures) {
        std::fprintf(stderr, "%d check(s) failed\n", failures);
        return 1;
    }
    std::printf("stream_control: all checks passed\n");
    return 0;
}
