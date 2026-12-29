/* A keyboard for the cores that take one: a Dreamcast game you type in, a home
 * computer. Keys come as Windows codes (the "key" message a PC's bridge takes
 * too, services/remote_bridge) and leave the way libretro has them: the core's
 * own callback, and the state it asks for.
 *
 * Nothing here needs FFmpeg or WebRTC: tests/game_keyboard_test.cpp.
 */
#pragma once

#include "libretro_host.h"

#include <array>
#include <atomic>
#include <cstdint>
#include <deque>
#include <functional>
#include <mutex>

namespace soulsync {

struct GameKey {
    unsigned code = RETROK_UNKNOWN;
    char plain = 0;    // what it types (a US keyboard)
    char shifted = 0;
};

inline GameKey game_key(int vk) {
    if (vk >= 'A' && vk <= 'Z') return {static_cast<unsigned>(vk - 'A' + RETROK_a), static_cast<char>(vk + 32), static_cast<char>(vk)};
    if (vk >= '0' && vk <= '9') return {static_cast<unsigned>(vk), static_cast<char>(vk), ")!@#$%^&*("[vk - '0']};
    if (vk >= 0x60 && vk <= 0x69) return {static_cast<unsigned>(RETROK_KP0 + vk - 0x60), static_cast<char>('0' + vk - 0x60), 0};
    if (vk >= 0x70 && vk <= 0x7B) return {static_cast<unsigned>(RETROK_F1 + vk - 0x70), 0, 0};
    switch (vk) {
        case 0x08: return {RETROK_BACKSPACE, 8, 8};
        case 0x09: return {RETROK_TAB, 9, 9};
        case 0x0D: return {RETROK_RETURN, 13, 13};
        case 0x13: return {RETROK_PAUSE, 0, 0};
        case 0x14: return {RETROK_CAPSLOCK, 0, 0};
        case 0x1B: return {RETROK_ESCAPE, 27, 27};
        case 0x20: return {RETROK_SPACE, ' ', ' '};
        case 0x21: return {RETROK_PAGEUP, 0, 0};
        case 0x22: return {RETROK_PAGEDOWN, 0, 0};
        case 0x23: return {RETROK_END, 0, 0};
        case 0x24: return {RETROK_HOME, 0, 0};
        case 0x25: return {RETROK_LEFT, 0, 0};
        case 0x26: return {RETROK_UP, 0, 0};
        case 0x27: return {RETROK_RIGHT, 0, 0};
        case 0x28: return {RETROK_DOWN, 0, 0};
        case 0x2C: return {RETROK_PRINT, 0, 0};
        case 0x2D: return {RETROK_INSERT, 0, 0};
        case 0x2E: return {RETROK_DELETE, 127, 127};
        case 0x5B: return {RETROK_LSUPER, 0, 0};
        case 0x5C: return {RETROK_RSUPER, 0, 0};
        case 0x5D: return {RETROK_MENU, 0, 0};
        case 0x6A: return {RETROK_KP_MULTIPLY, '*', '*'};
        case 0x6B: return {RETROK_KP_PLUS, '+', '+'};
        case 0x6D: return {RETROK_KP_MINUS, '-', '-'};
        case 0x6E: return {RETROK_KP_PERIOD, '.', '.'};
        case 0x6F: return {RETROK_KP_DIVIDE, '/', '/'};
        case 0x90: return {RETROK_NUMLOCK, 0, 0};
        case 0x91: return {RETROK_SCROLLOCK, 0, 0};
        case 0x10: case 0xA0: return {RETROK_LSHIFT, 0, 0};
        case 0xA1: return {RETROK_RSHIFT, 0, 0};
        case 0x11: case 0xA2: return {RETROK_LCTRL, 0, 0};
        case 0xA3: return {RETROK_RCTRL, 0, 0};
        case 0x12: case 0xA4: return {RETROK_LALT, 0, 0};
        case 0xA5: return {RETROK_RALT, 0, 0};
        case 0xBA: return {RETROK_SEMICOLON, ';', ':'};
        case 0xBB: return {RETROK_EQUALS, '=', '+'};
        case 0xBC: return {RETROK_COMMA, ',', '<'};
        case 0xBD: return {RETROK_MINUS, '-', '_'};
        case 0xBE: return {RETROK_PERIOD, '.', '>'};
        case 0xBF: return {RETROK_SLASH, '/', '?'};
        case 0xC0: return {RETROK_BACKQUOTE, '`', '~'};
        case 0xDB: return {RETROK_LEFTBRACKET, '[', '{'};
        case 0xDC: return {RETROK_BACKSLASH, '\\', '|'};
        case 0xDD: return {RETROK_RIGHTBRACKET, ']', '}'};
        case 0xDE: return {RETROK_QUOTE, '\'', '"'};
        default: return {};
    }
}

class GameKeyboard {
public:
    static constexpr int kPorts = 4;
    // a game looks at its keyboard every second or third frame: a press lasts
    // this long, and so does the gap before the same key again
    static constexpr uint64_t kFrames = 3;
    static constexpr size_t kQueue = 256;
    using Plug = std::function<void(unsigned port, unsigned device)>;

    /* ── what the core says (while it loads, and as it runs) ── */
    void set_callback(retro_keyboard_event_t cb) {
        callback_ = cb;
        if (cb) wanted_.store(true);
    }
    // the ports that can hold a keyboard, and what the core calls one there
    void set_controller_info(const struct retro_controller_info *info) {
        devices_.fill(0);
        for (unsigned port = 0; info && info[port].types && port < kPorts; ++port) {
            for (unsigned i = 0; i < info[port].num_types; ++i) {
                if ((info[port].types[i].id & RETRO_DEVICE_MASK) != RETRO_DEVICE_KEYBOARD) continue;
                devices_[port] = info[port].types[i].id;
                wanted_.store(true);
                break;
            }
        }
    }
    int16_t state(unsigned id) {
        wanted_.store(true, std::memory_order_relaxed);  // it asks: it takes one
        return id < keys_.size() && keys_[id].load(std::memory_order_relaxed) ? 1 : 0;
    }

    // a game here can be typed in
    bool wanted() const { return wanted_.load(); }
    // somebody typed: run-ahead would type everything twice
    bool used() const { return used_.load(); }

    /* ── what a player sends (any thread) ── */
    void open() {
        if (!wanted()) return;
        std::lock_guard<std::mutex> lk(mu_);
        closing_ = false;
        used_.store(true);
    }
    void key(int vk, bool down, int mods) {
        const GameKey k = game_key(vk);
        if (k.code == RETROK_UNKNOWN || !wanted()) return;
        std::lock_guard<std::mutex> lk(mu_);
        if (down && queue_.size() >= kQueue) return;  // never a release: a key would stay down
        if (queue_.size() >= kQueue * 2) return;
        closing_ = false;
        used_.store(true);
        const uint16_t m = static_cast<uint16_t>(mods & (RETROKMOD_SHIFT | RETROKMOD_CTRL | RETROKMOD_ALT | RETROKMOD_META));
        const char c = (m & RETROKMOD_SHIFT) ? k.shifted : k.plain;
        queue_.push_back({k.code, down, m, static_cast<uint32_t>(static_cast<unsigned char>(c))});
    }
    // whoever held them is gone, or the seat changed hands
    void let_go() {
        std::lock_guard<std::mutex> lk(mu_);
        queue_.clear();
        let_go_ = true;
        closing_ = true;
    }
    // the machine's own state was replaced: what's plugged in too
    void unplugged() { port_ = -1; }

    /* ── the emulation thread, before each frame ── */
    void step(const std::array<bool, kPorts> &seated, const Plug &plug) {
        ++frame_;
        if (!used_.load()) return;
        // the last port nobody plays in, never the first player's controller
        if (port_ >= 0 && seated[static_cast<size_t>(port_)]) {
            plug(static_cast<unsigned>(port_), RETRO_DEVICE_JOYPAD);
            port_ = -1;
        }
        if (port_ < 0) {
            for (int p = kPorts - 1; p > 0; --p) {
                if (!devices_[static_cast<size_t>(p)] || seated[static_cast<size_t>(p)]) continue;
                port_ = p;
                plug(static_cast<unsigned>(p), devices_[static_cast<size_t>(p)]);
                break;
            }
        }
        std::unique_lock<std::mutex> lk(mu_);
        if (let_go_) {
            let_go_ = false;
            for (unsigned code = 0; code < keys_.size(); ++code)
                if (keys_[code].load()) set(code, false, 0, 0);
            // Re-enable run-ahead after the last release. A reopen or
            // fresh input before this frame cancels the unplug.
            if (closing_) {
                used_.store(false);
                if (port_ >= 0) {
                    const auto old = static_cast<unsigned>(port_);
                    port_ = -1;
                    lk.unlock();
                    plug(old, RETRO_DEVICE_JOYPAD);
                }
                return;
            }
        }
        // in the order they were typed: one that has to wait holds up the rest
        while (!queue_.empty()) {
            const Event e = queue_.front();
            const bool held = keys_[e.code].load();
            if (e.down != held) {
                if (changed_[e.code] && frame_ - changed_[e.code] < kFrames) break;
                set(e.code, e.down, e.character, e.mods);
            }
            queue_.pop_front();
        }
    }

private:
    struct Event {
        unsigned code;
        bool down;
        uint16_t mods;
        uint32_t character;
    };

    void set(unsigned code, bool down, uint32_t character, uint16_t mods) {
        keys_[code].store(down);
        changed_[code] = frame_;
        if (callback_) callback_(down, code, down ? character : 0, mods);
    }

    retro_keyboard_event_t callback_ = nullptr;
    std::array<unsigned, kPorts> devices_{};
    std::atomic<bool> wanted_{false};
    std::atomic<bool> used_{false};
    std::array<std::atomic<bool>, RETROK_LAST> keys_{};
    std::array<uint64_t, RETROK_LAST> changed_{};
    uint64_t frame_ = 0;
    int port_ = -1;
    std::mutex mu_;
    std::deque<Event> queue_;
    bool let_go_ = false;
    bool closing_ = false;
};

}  // namespace soulsync
