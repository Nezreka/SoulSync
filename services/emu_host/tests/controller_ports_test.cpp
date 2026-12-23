// unit tests for src/controller_ports.hpp: `make test` (no FFmpeg, no WebRTC needed)
#include "../src/controller_ports.hpp"

#include <cstdio>
#include <vector>

using namespace soulsync;

static int failures = 0;
#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #cond);    \
            ++failures;                                                        \
        }                                                                      \
    } while (0)

using Types = std::vector<struct retro_controller_description>;

struct Plugged {
    std::vector<std::pair<unsigned, unsigned>> all;
    ControllerPorts::Plug plug = [this](unsigned port, unsigned device) { all.push_back({port, device}); };
};

static ControllerPorts ports_of(const Types &first, const Types &second) {
    ControllerPorts ports;
    const struct retro_controller_info info[] = {
        {first.data(), static_cast<unsigned>(first.size())},
        {second.data(), static_cast<unsigned>(second.size())},
        {first.data(), static_cast<unsigned>(first.size())},
        {nullptr, 0},
    };
    ports.set_info(info);
    return ports;
}

static void a_playstation_gets_the_pad_with_sticks() {
    // as SwanStation lists them
    const Types psx = {{"Digital Controller (Gamepad)", 1}, {"Analog Controller (DualShock)", 261},
                       {"Analog Joystick", 517}, {"NeGcon", 773}, {"PlayStation Mouse", 258}, {nullptr, 0}};
    ControllerPorts ports = ports_of(psx, psx);
    CHECK(ports.pad(0) == 261);
    CHECK(ports.pad(1) == 261);
    CHECK(ports.pad(3) == RETRO_DEVICE_JOYPAD);  // the core said nothing of it
    CHECK(ports.pad(9) == RETRO_DEVICE_JOYPAD);
    Plugged got;
    ports.plug_all(got.plug);
    CHECK(got.all.size() == 4);
    CHECK(got.all[0] == std::make_pair(0u, 261u));
    CHECK(got.all[3] == std::make_pair(3u, 1u));
    ports.step({true, true, true, true}, got.plug);
    CHECK(got.all.size() == 4);  // no Multitap to plug in
}

static void a_super_nintendo_gets_a_multitap_for_a_third() {
    // as snes9x lists them
    const Types one = {{"None", 0}, {"SNES Joypad", 1}, {"SNES Mouse", 2}, {"Multitap", 257}};
    const Types two = {{"None", 0}, {"SNES Joypad", 1}, {"SNES Mouse", 2}, {"Multitap", 257}, {"SuperScope", 260}};
    ControllerPorts ports = ports_of(one, two);
    Plugged got;
    ports.plug_all(got.plug);
    CHECK(got.all[0] == std::make_pair(0u, 1u));
    CHECK(got.all[1] == std::make_pair(1u, 1u));
    got.all.clear();
    ports.step({true, true, false, false}, got.plug);
    CHECK(got.all.empty());
    ports.step({true, true, true, false}, got.plug);
    CHECK(got.all.size() == 1 && got.all[0] == std::make_pair(1u, 257u));
    ports.step({true, true, true, true}, got.plug);
    ports.step({true, false, false, false}, got.plug);
    ports.step({true, true, true, false}, got.plug);
    CHECK(got.all.size() == 1);  // once in, it stays
}

static void a_core_that_says_nothing_gets_plain_pads() {
    ControllerPorts ports;
    Plugged got;
    ports.plug_all(got.plug);
    for (unsigned port = 0; port < 4; ++port) CHECK(got.all[port] == std::make_pair(port, 1u));
    ports.set_info(nullptr);
    ports.step({true, true, true, true}, got.plug);
    CHECK(got.all.size() == 4);
}

static void the_left_stick_is_a_dpad() {
    const uint32_t up = 1u << 4, down = 1u << 5, left = 1u << 6, right = 1u << 7;
    CHECK(stick_as_dpad(0, 0) == 0);
    CHECK(stick_as_dpad(9000, -9000) == 0);  // resting a little off centre
    CHECK(stick_as_dpad(32767, 0) == right);
    CHECK(stick_as_dpad(-32768, 0) == left);
    CHECK(stick_as_dpad(0, -32768) == up);
    CHECK(stick_as_dpad(0, 32767) == down);
    CHECK(stick_as_dpad(30000, 9000) == right);  // nearly straight is straight
    CHECK(stick_as_dpad(23000, 23000) == (right | down));
    CHECK(stick_as_dpad(-12000, -12000) == (left | up));
}

int main() {
    a_playstation_gets_the_pad_with_sticks();
    a_super_nintendo_gets_a_multitap_for_a_third();
    a_core_that_says_nothing_gets_plain_pads();
    the_left_stick_is_a_dpad();
    if (failures) return 1;
    std::puts("controller_ports: ok");
    return 0;
}
