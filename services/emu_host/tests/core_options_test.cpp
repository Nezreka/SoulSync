// unit tests for src/core_options.hpp: `make test` (no FFmpeg, no WebRTC needed)
#include "../src/core_options.hpp"

#include <cstdio>
#include <cstring>

using namespace soulsync;

static int failures = 0;
#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #cond);    \
            ++failures;                                                        \
        }                                                                      \
    } while (0)

// as bsnes declares it
static const struct retro_variable BSNES[] = {
    {"bsnes_ppu_fast", "PPU (Video) - Fast Mode; ON|OFF"},
    {"bsnes_run_ahead_frames", "Internal Run-Ahead; OFF|1|2|3|4"},
    {nullptr, nullptr},
};
static const struct retro_variable SNES9X[] = {{"snes9x_region", "Console Region; auto|ntsc|pal"}, {nullptr, nullptr}};

static bool is(CoreOptions &options, const char *key, const char *value) {
    const char *now = options.get(key);
    return now && std::strcmp(now, value) == 0;
}

static void a_setting_is_the_override_or_the_default() {
    CoreOptions options;
    options.declare_variables(SNES9X);
    CHECK(is(options, "snes9x_region", "auto"));
    CHECK(options.get("unknown") == nullptr);
    options.set_overrides({{"snes9x_region", "pal"}});
    CHECK(is(options, "snes9x_region", "pal"));
}

static void bsnes_is_told_how_far_to_run_ahead() {
    CoreOptions options;
    options.declare_variables(BSNES);
    CHECK(options.runs_ahead_itself());
    CHECK(options.own_run_ahead() == 0);
    CHECK(!options.take_changed());

    options.set_own_run_ahead(2);
    CHECK(is(options, "bsnes_run_ahead_frames", "2"));
    CHECK(options.take_changed());
    CHECK(!options.take_changed());  // the core asks every frame, and hears of it once

    options.set_own_run_ahead(2);
    CHECK(!options.take_changed());  // the same again is no news

    options.set_own_run_ahead(0);  // a second player sat down, or the machine is too slow
    CHECK(is(options, "bsnes_run_ahead_frames", "OFF"));
    CHECK(options.take_changed());
    options.set_own_run_ahead(0);
    CHECK(!options.take_changed());
    CHECK(is(options, "bsnes_ppu_fast", "ON"));
}

static void a_number_the_admin_picked_is_read_back() {
    CoreOptions options;
    options.set_overrides({{"bsnes_run_ahead_frames", "3"}});
    options.declare_variables(BSNES);
    CHECK(options.own_run_ahead() == 3);
    CHECK(!options.take_changed());
}

static void another_core_is_run_ahead_from_outside() {
    CoreOptions options;
    options.declare_variables(SNES9X);
    CHECK(!options.runs_ahead_itself());
    CHECK(options.own_run_ahead() == 0);
}

int main() {
    a_setting_is_the_override_or_the_default();
    bsnes_is_told_how_far_to_run_ahead();
    a_number_the_admin_picked_is_read_back();
    another_core_is_run_ahead_from_outside();
    if (failures) return 1;
    std::puts("core_options: ok");
    return 0;
}
