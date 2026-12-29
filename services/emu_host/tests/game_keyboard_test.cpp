// unit tests for src/game_keyboard.hpp: `make test` (no FFmpeg, no WebRTC needed)
#include "../src/game_keyboard.hpp"

#include <cstdio>
#include <string>
#include <utility>
#include <vector>

static int failures = 0;
#define CHECK(cond)                                                          \
    do {                                                                     \
        if (!(cond)) {                                                       \
            std::fprintf(stderr, "%s:%d: CHECK(%s) failed\n", __FILE__, __LINE__, #cond); \
            failures++;                                                      \
        }                                                                    \
    } while (0)

using namespace soulsync;

static std::string typed;
static int downs = 0, ups = 0;
static void RETRO_CALLCONV on_key(bool down, unsigned, uint32_t character, uint16_t) {
    (down ? downs : ups)++;
    if (down && character) typed += static_cast<char>(character);
}

static const std::array<bool, 4> kAlone = {true, false, false, false};
using Plugs = std::vector<std::pair<unsigned, unsigned>>;
static GameKeyboard::Plug into(Plugs &plugs) {
    return [&plugs](unsigned port, unsigned device) { plugs.push_back({port, device}); };
}

static void reset() {
    typed.clear();
    downs = ups = 0;
}

// the ports of a Dreamcast, as flycast lists them
static const retro_controller_description kPads[] = {{"Controller", RETRO_DEVICE_JOYPAD}, {"Keyboard", RETRO_DEVICE_KEYBOARD}};
static const retro_controller_info kPorts[] = {{kPads, 2}, {kPads, 2}, {kPads, 2}, {kPads, 2}, {nullptr, 0}};

static void a_core_without_one_never_gets_a_key() {
    GameKeyboard kb;
    Plugs plugs;
    CHECK(!kb.wanted());
    kb.open();
    kb.key('A', true, 0);
    for (int i = 0; i < 10; ++i) kb.step(kAlone, into(plugs));
    CHECK(plugs.empty() && !kb.used());
    const retro_controller_description pad[] = {{"Controller", RETRO_DEVICE_JOYPAD}};
    const retro_controller_info only_pads[] = {{pad, 1}, {nullptr, 0}};
    kb.set_controller_info(only_pads);
    CHECK(!kb.wanted());
    // one that asks for keys without a word before
    CHECK(kb.state(RETROK_a) == 0 && kb.wanted());
}

static void a_word_arrives_whole_however_fast_it_was_typed() {
    reset();
    GameKeyboard kb;
    Plugs plugs;
    kb.set_callback(on_key);
    const std::string word = "Hello, Woorld 2!";
    // all at once, faster than any frame
    const std::pair<int, int> keys[] = {{'H', 1}, {'E', 0}, {'L', 0}, {'L', 0}, {'O', 0}, {0xBC, 0}, {0x20, 0}, {'W', 1},
                                        {'O', 0}, {'O', 0}, {'R', 0}, {'L', 0}, {'D', 0}, {0x20, 0}, {'2', 0}, {'1', 1}};
    for (auto [vk, mods] : keys) {
        kb.key(vk, true, mods);
        kb.key(vk, false, mods);
        kb.key(vk, false, mods);  // a release is said again in case one is lost
    }
    // and a game that looks at the keys every third frame sees each one
    std::string seen;
    std::array<bool, RETROK_LAST> before{};
    for (int f = 0; f < 16 * 8; ++f) {
        kb.step(kAlone, into(plugs));
        if (f % 3) continue;
        for (unsigned k = 0; k < RETROK_LAST; ++k) {
            const bool now = kb.state(k) != 0;
            if (now && !before[k]) seen += static_cast<char>(k);
            before[k] = now;
        }
    }
    CHECK(typed == word);
    CHECK(seen == "hello, woorld 21");
    CHECK(downs == 16 && ups == 16);
}

static void it_goes_in_the_last_free_port_and_makes_room() {
    GameKeyboard kb;
    Plugs plugs;
    kb.set_controller_info(kPorts);
    CHECK(kb.wanted());
    kb.step(kAlone, into(plugs));
    CHECK(plugs.empty());  // not before somebody opens it
    kb.open();
    kb.step(kAlone, into(plugs));
    kb.step(kAlone, into(plugs));
    CHECK((plugs == Plugs{{3, RETRO_DEVICE_KEYBOARD}}));
    plugs.clear();
    kb.step({true, false, false, true}, into(plugs));  // a fourth player sits down
    CHECK((plugs == Plugs{{3, RETRO_DEVICE_JOYPAD}, {2, RETRO_DEVICE_KEYBOARD}}));
    plugs.clear();
    kb.step({true, true, true, true}, into(plugs));  // full: nobody loses a controller
    CHECK((plugs == Plugs{{2, RETRO_DEVICE_JOYPAD}}));
    plugs.clear();
    kb.step(kAlone, into(plugs));
    kb.unplugged();  // a loaded state
    kb.step(kAlone, into(plugs));
    CHECK((plugs == Plugs{{3, RETRO_DEVICE_KEYBOARD}, {3, RETRO_DEVICE_KEYBOARD}}));
}

static void nothing_stays_held() {
    reset();
    GameKeyboard kb;
    Plugs plugs;
    kb.set_callback(on_key);
    kb.key('W', true, 0);
    kb.key(0xA0, true, 1);
    kb.step(kAlone, into(plugs));
    CHECK(kb.state(RETROK_w) == 1 && kb.state(RETROK_LSHIFT) == 1);
    kb.key('D', true, 0);
    kb.let_go();
    kb.step(kAlone, into(plugs));
    CHECK(kb.state(RETROK_w) == 0 && kb.state(RETROK_LSHIFT) == 0 && kb.state(RETROK_d) == 0);
    CHECK(downs == 2 && ups == 2);
    // a flood is cut short, and what went down comes up again
    for (int i = 0; i < 5000; ++i) {
        kb.key('A' + i % 26, true, 0);
        kb.key('A' + i % 26, false, 0);
    }
    for (int f = 0; f < 5000; ++f) kb.step(kAlone, into(plugs));
    for (unsigned k = 0; k < RETROK_LAST; ++k) CHECK(kb.state(k) == 0);
    CHECK(downs == ups);
}

static void unknown_keys_are_nothing() {
    for (int vk : {-1, 0, 7, 0x5F, 0x7C, 0xFF, 100000}) CHECK(game_key(vk).code == RETROK_UNKNOWN);
    for (int vk = 0; vk < 256; ++vk) CHECK(game_key(vk).code < RETROK_LAST);
    CHECK(game_key('Z').code == RETROK_z && game_key(0x7B).code == RETROK_F12 && game_key(0x69).code == RETROK_KP9);
}

static void close_unblocks_run_ahead_after_release() {
    GameKeyboard kb;
    Plugs plugs;
    kb.set_controller_info(kPorts);
    kb.key('A', true, 0);
    kb.step(kAlone, into(plugs));
    CHECK(kb.used() && kb.state(RETROK_a));
    kb.let_go();
    CHECK(kb.used());
    kb.step(kAlone, into(plugs));
    CHECK(!kb.used() && !kb.state(RETROK_a));
    CHECK((plugs == Plugs{{3, RETRO_DEVICE_KEYBOARD}, {3, RETRO_DEVICE_JOYPAD}}));
    kb.open();
    kb.let_go();
    kb.open();
    kb.step(kAlone, into(plugs));
    CHECK(kb.used());
    kb.let_go();
    kb.key('B', true, 0);
    kb.step(kAlone, into(plugs));
    CHECK(kb.used() && kb.state(RETROK_b));
}

int main() {
    close_unblocks_run_ahead_after_release();
    a_core_without_one_never_gets_a_key();
    a_word_arrives_whole_however_fast_it_was_typed();
    it_goes_in_the_last_free_port_and_makes_room();
    nothing_stays_held();
    unknown_keys_are_nothing();
    if (failures) return 1;
    std::puts("game_keyboard: ok");
    return 0;
}
