/* What's plugged into the machine. A core names the controllers each port takes
 * (SET_CONTROLLER_INFO), and a plain pad isn't always the right one:
 *
 *   - a PlayStation's plain pad is the first one, without sticks: Ape Escape
 *     can't be played with it, and nothing shakes. its DualShock starts as a
 *     plain pad and the game switches the sticks on, as on the console, so it
 *     fits every game.
 *   - a Super Nintendo takes a third and a fourth player through a Multitap.
 *
 * And a machine from before sticks is played with the left one all the same: it
 * is the d-pad there.
 *
 * Nothing here needs FFmpeg or WebRTC: tests/controller_ports_test.cpp.
 */
#pragma once

#include "libretro_host.h"

#include <array>
#include <cctype>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <string>

namespace soulsync {

class ControllerPorts {
public:
    static constexpr unsigned kPorts = 4;
    using Plug = std::function<void(unsigned port, unsigned device)>;

    // what the core says each port takes
    void set_info(const struct retro_controller_info *info) {
        pads_.fill(RETRO_DEVICE_JOYPAD);
        tap_ = 0;
        for (unsigned port = 0; info && port < kPorts && info[port].types; ++port) {
            for (unsigned i = 0; i < info[port].num_types; ++i) {
                const auto &type = info[port].types[i];
                const std::string name = lower(type.desc);
                const unsigned base = type.id & RETRO_DEVICE_MASK;
                if (base != RETRO_DEVICE_JOYPAD && base != RETRO_DEVICE_ANALOG) continue;
                if (pads_[port] == RETRO_DEVICE_JOYPAD && name.find("dualshock") != std::string::npos)
                    pads_[port] = type.id;
                // the second port's: the first player keeps a pad of their own
                if (port == 1 && !tap_ && name == "multitap") tap_ = type.id;
            }
        }
    }

    // the controller a player holds in this port
    unsigned pad(unsigned port) const { return port < kPorts ? pads_[port] : RETRO_DEVICE_JOYPAD; }

    // a pad in every port, once the game is loaded
    void plug_all(const Plug &plug) {
        tapped_ = false;
        for (unsigned port = 0; port < kPorts; ++port) plug(port, pads_[port]);
    }

    // before each frame: the Multitap goes in with the third player, and stays.
    // pulling it out mid-game would be a controller going missing
    void step(const std::array<bool, kPorts> &seated, const Plug &plug) {
        if (tapped_ || !tap_ || (!seated[2] && !seated[3])) return;
        tapped_ = true;
        plug(1, tap_);
    }

private:
    static std::string lower(const char *s) {
        std::string out = s ? s : "";
        for (char &c : out) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
        return out;
    }

    std::array<unsigned, kPorts> pads_{{RETRO_DEVICE_JOYPAD, RETRO_DEVICE_JOYPAD, RETRO_DEVICE_JOYPAD, RETRO_DEVICE_JOYPAD}};
    unsigned tap_ = 0;
    bool tapped_ = false;
};

// the left stick as a d-pad: eight ways, each as wide as the next, once it's
// pushed nearly half way
inline uint32_t stick_as_dpad(int16_t x, int16_t y) {
    constexpr int64_t kPushed = 14700;  // 45 %
    const int64_t ax = std::abs(static_cast<int>(x)), ay = std::abs(static_cast<int>(y));
    if (ax * ax + ay * ay < kPushed * kPushed) return 0;
    uint32_t mask = 0;
    // 414/1000: the tangent of 22.5 degrees
    if (ax * 1000 > ay * 414) mask |= 1u << (x < 0 ? RETRO_DEVICE_ID_JOYPAD_LEFT : RETRO_DEVICE_ID_JOYPAD_RIGHT);
    if (ay * 1000 > ax * 414) mask |= 1u << (y < 0 ? RETRO_DEVICE_ID_JOYPAD_UP : RETRO_DEVICE_ID_JOYPAD_DOWN);
    return mask;
}

}  // namespace soulsync
