/* Synthetic test-only libretro core for verifying soulsync-emu-host end-to-end
 * (dlopen, XRGB8888 frames, stereo PCM audio, joypad input, SRAM, serialization,
 * rumble callback, and multi-disc control). Not a real console emulator.
 */
#include "libretro_min.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <pthread.h>
#include <unistd.h>
#include <time.h>
#endif

/* measurement modes, picked by SOULSYNC_TEST_CORE_MODE (unset: the animated
 * gradient and a 440 Hz tone, as before):
 *   latency  dark screen, full green while B is held: press-to-screen ground truth
 *   av       dark and silent, then every 120 frames one white frame and a 1 kHz
 *            click in that same frame's sound: audio/video offset
 *   busy     a scrolling field of random 8x8 tiles: detailed and moving, the
 *            way a game is (keyframe sizes against the frames between them)
 * and, with any mode:
 *   SOULSYNC_TEST_CORE_DUPE=1     every other frame is a dupe (video_cb NULL)
 *   SOULSYNC_TEST_CORE_SLOW_MS=n  each frame takes n ms (an emulator below full speed)
 *   SOULSYNC_TEST_CORE_KEYBOARD=1 takes a keyboard, and says on stderr what's typed
 *   SOULSYNC_TEST_CORE_LEFT=1     the tone in the left ear only
 *   SOULSYNC_TEST_CORE_PULLS=1    says on stderr how far L2 and R2 are pulled
 *   SOULSYNC_TEST_CORE_STACK_KB=n the sound comes with n KB of stack left, as
 *                                 from bsnes's chips (n up to 60)
 *   SOULSYNC_TEST_CORE_CLOSES_AT=n closes itself at frame n, as a PSP game's own
 *                                 "Quit" does, with a word to the player
 *   SOULSYNC_TEST_CORE_OWN_AHEAD=1 runs ahead by itself, as bsnes does: says on
 *                                 stderr how far, each frame of it costs its
 *                                 time, and a state loaded in its first second
 *                                 leaves it black for good
 * START rumbles both motors (strong 48000, weak 16000) for as long as it's held */
enum { MODE_DEFAULT = 0, MODE_LATENCY, MODE_AV, MODE_BUSY };
static int g_mode = MODE_DEFAULT;
static int g_dupe = 0;
static int g_slow_ms = 0;
static int g_left = 0;
static int g_pulls = 0;
static int g_stack_kb = 0;
static int g_own_ahead = 0, g_ahead = 0, g_broken = 0;
static uint32_t g_rng = 0x12345678u;

static retro_environment_t        g_env   = NULL;
static retro_video_refresh_t      g_video = NULL;
static retro_audio_sample_batch_t g_audio = NULL;
static retro_input_poll_t         g_poll  = NULL;
static retro_input_state_t        g_input = NULL;
static struct retro_rumble_interface g_rumble = { NULL };

#define FB_W 320
#define FB_H 240
#define AUDIO_RATE 48000.0
#define CORE_FPS   60.0988
#define SAMPLES_PER_FRAME 800

static uint32_t g_fb[FB_W * FB_H];
static int16_t  g_pcm[SAMPLES_PER_FRAME * 2];
static uint8_t  g_sram[64];

/* windows rounds a stack up to 64 KB: a smaller one is that, partly used up */
#define SMALL_STACK (64u * 1024u)
#ifdef _WIN32
static DWORD WINAPI sound_main(LPVOID unused) {
#else
static void *sound_main(void *unused) {
#endif
    volatile char used[SMALL_STACK - (size_t)g_stack_kb * 1024u];
    (void)unused;
    for (size_t i = sizeof(used); i > 0; i -= i < 4096 ? i : 4096) used[i - 1] = 1;
    g_audio(g_pcm, SAMPLES_PER_FRAME);
    used[0] = 0;
    return 0;
}

static void send_sound(void) {
    if (!g_audio) return;
    if (g_stack_kb <= 0) { g_audio(g_pcm, SAMPLES_PER_FRAME); return; }
    size_t bytes = SMALL_STACK;
#ifdef _WIN32
    HANDLE t = CreateThread(NULL, bytes, sound_main, NULL, STACK_SIZE_PARAM_IS_A_RESERVATION, NULL);
    if (t) { WaitForSingleObject(t, INFINITE); CloseHandle(t); }
#else
    pthread_attr_t attr;
    pthread_t t;
    pthread_attr_init(&attr);
    if (pthread_attr_setstacksize(&attr, bytes) == 0 && pthread_create(&t, &attr, sound_main, NULL) == 0)
        pthread_join(t, NULL);
    pthread_attr_destroy(&attr);
#endif
}

struct core_state {
    uint32_t frame;
    int32_t  box_x;
    int32_t  box_y;
    uint32_t disc_index;
    uint32_t ejected;
    double   phase;
};

static struct core_state g_state;

static void on_key(bool down, unsigned code, uint32_t character, uint16_t mods) {
    fprintf(stderr, "test key %s %u '%c' mods %u state %d\n", down ? "down" : "up", code,
            character >= 32 && character < 127 ? (char)character : '.', (unsigned)mods,
            g_input ? g_input(3, RETRO_DEVICE_KEYBOARD, 0, code) : -1);
    fflush(stderr);
}

static bool disk_set_eject(bool ejected) {
    g_state.ejected = ejected ? 1u : 0u;
    return true;
}
static bool disk_get_eject(void) { return g_state.ejected != 0u; }
static unsigned disk_get_index(void) { return g_state.disc_index; }
static bool disk_set_index(unsigned idx) {
    if (idx >= 2u) return false;
    g_state.disc_index = idx;
    return true;
}
static unsigned disk_get_num(void) { return 2u; }
static bool disk_replace(unsigned idx, const struct retro_game_info *info) {
    (void)idx; (void)info; return true;
}
static bool disk_add(void) { return true; }

static struct retro_disk_control_callback g_disk_cb = {
    disk_set_eject, disk_get_eject, disk_get_index, disk_set_index,
    disk_get_num, disk_replace, disk_add
};

unsigned retro_api_version(void) { return RETRO_API_VERSION; }

void retro_get_system_info(struct retro_system_info *info) {
    info->library_name     = "soulsync_test_core";
    info->library_version  = "1.0";
    info->valid_extensions = "sfc|bin|m3u";
    info->need_fullpath    = false;
    info->block_extract    = false;
}

void retro_set_environment(retro_environment_t cb)        { g_env = cb; }
void retro_set_video_refresh(retro_video_refresh_t cb)    { g_video = cb; }
void retro_set_audio_sample(retro_audio_sample_t cb)      { (void)cb; }
void retro_set_audio_sample_batch(retro_audio_sample_batch_t cb) { g_audio = cb; }
void retro_set_input_poll(retro_input_poll_t cb)          { g_poll = cb; }
void retro_set_input_state(retro_input_state_t cb)        { g_input = cb; }

void retro_init(void) {
    memset(&g_state, 0, sizeof(g_state));
    memset(g_sram, 0, sizeof(g_sram));
    g_state.box_x = FB_W / 2;
    g_state.box_y = FB_H / 2;
    {
        const char *m = getenv("SOULSYNC_TEST_CORE_MODE");
        g_mode = !m ? MODE_DEFAULT : !strcmp(m, "latency") ? MODE_LATENCY
               : !strcmp(m, "av") ? MODE_AV : !strcmp(m, "busy") ? MODE_BUSY : MODE_DEFAULT;
        const char *d = getenv("SOULSYNC_TEST_CORE_DUPE");
        g_dupe = d && d[0] == '1';
        const char *w = getenv("SOULSYNC_TEST_CORE_SLOW_MS");
        g_slow_ms = w ? atoi(w) : 0;
        g_left = getenv("SOULSYNC_TEST_CORE_LEFT") != NULL;
        g_pulls = getenv("SOULSYNC_TEST_CORE_PULLS") != NULL;
        const char *stack = getenv("SOULSYNC_TEST_CORE_STACK_KB");
        g_stack_kb = stack ? atoi(stack) : 0;
        if (g_stack_kb > 60) g_stack_kb = 60;
        g_own_ahead = getenv("SOULSYNC_TEST_CORE_OWN_AHEAD") != NULL;
    }
    if (g_env) {
        bool dupe = true;
        g_env(RETRO_ENVIRONMENT_GET_CAN_DUPE, &dupe);
        enum retro_pixel_format fmt = RETRO_PIXEL_FORMAT_XRGB8888;
        g_env(RETRO_ENVIRONMENT_SET_PIXEL_FORMAT, &fmt);
        g_env(RETRO_ENVIRONMENT_GET_RUMBLE_INTERFACE, &g_rumble);
        g_env(RETRO_ENVIRONMENT_SET_DISK_CONTROL_INTERFACE, &g_disk_cb);
        if (getenv("SOULSYNC_TEST_CORE_KEYBOARD")) {
            struct retro_keyboard_callback kb = { on_key };
            g_env(RETRO_ENVIRONMENT_SET_KEYBOARD_CALLBACK, &kb);
        }
    }
}

static void read_own_ahead(void) {
    struct retro_variable var = { "bsnes_run_ahead_frames", NULL };
    if (g_env && g_env(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value) g_ahead = atoi(var.value);
    fprintf(stderr, "test runs ahead %d\n", g_ahead);
    fflush(stderr);
}

void retro_deinit(void) {}

bool retro_load_game(const struct retro_game_info *game) {
    (void)game;
    if (g_own_ahead && g_env) {
        static const struct retro_variable vars[] = {
            { "bsnes_run_ahead_frames", "Internal Run-Ahead; OFF|1|2|3|4" }, { NULL, NULL },
        };
        g_env(RETRO_ENVIRONMENT_SET_VARIABLES, (void *)vars);
        read_own_ahead();
    }
    return true;
}

void retro_unload_game(void) {
    /* a core whose threads don't stop never gets out of here (Dolphin) */
    while (getenv("SOULSYNC_TEST_CORE_NEVER_UNLOADS")) {
#ifdef _WIN32
        Sleep(1000);
#else
        sleep(1);
#endif
    }
}

void retro_get_system_av_info(struct retro_system_av_info *info) {
    info->geometry.base_width   = FB_W;
    info->geometry.base_height  = FB_H;
    info->geometry.max_width    = FB_W;
    info->geometry.max_height   = FB_H;
    info->geometry.aspect_ratio = 4.0f / 3.0f;
    info->timing.fps            = CORE_FPS;
    info->timing.sample_rate    = AUDIO_RATE;
}

void retro_run(void) {
    static int frames = 0;
    const char *closes = getenv("SOULSYNC_TEST_CORE_CLOSES_AT");
    if (closes && ++frames == atoi(closes)) {
        struct retro_message said = { "Goodbye.", 60 };
        g_env(RETRO_ENVIRONMENT_SET_MESSAGE, &said);
        g_env(RETRO_ENVIRONMENT_SHUTDOWN, NULL);
    }
    if (g_poll) g_poll();
    bool changed = false;
    if (g_own_ahead && g_env && g_env(RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE, &changed) && changed) read_own_ahead();
    if (g_input) {
        if (getenv("SOULSYNC_TEST_P2_AXES")) {
            static int reported = 0;
            int x = g_input(1, RETRO_DEVICE_ANALOG, RETRO_DEVICE_INDEX_ANALOG_RIGHT, RETRO_DEVICE_ID_ANALOG_X);
            int y = g_input(1, RETRO_DEVICE_ANALOG, RETRO_DEVICE_INDEX_ANALOG_RIGHT, RETRO_DEVICE_ID_ANALOG_Y);
            if (!reported && (x || y)) {
                fprintf(stderr, "test P2 right stick %d %d\n", x, y);
                fflush(stderr);
                reported = 1;
            }
        }
        if (g_input(0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_LEFT))  g_state.box_x -= 2;
        if (g_input(0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_RIGHT)) g_state.box_x += 2;
        if (g_input(0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_UP))    g_state.box_y -= 2;
        if (g_input(0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_DOWN))  g_state.box_y += 2;
        if (g_rumble.set_rumble_state) {
            /* one motor, then the other, every frame: what most cores do */
            int on = g_input(0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_START);
            g_rumble.set_rumble_state(0, RETRO_RUMBLE_STRONG, on ? 48000 : 0);
            g_rumble.set_rumble_state(0, RETRO_RUMBLE_WEAK, on ? 16000 : 0);
        }
        if (g_pulls) {
            static int was_l = 0, was_r = 0;
            int l = g_input(0, RETRO_DEVICE_ANALOG, RETRO_DEVICE_INDEX_ANALOG_BUTTON, RETRO_DEVICE_ID_JOYPAD_L2);
            int r = g_input(0, RETRO_DEVICE_ANALOG, RETRO_DEVICE_INDEX_ANALOG_BUTTON, RETRO_DEVICE_ID_JOYPAD_R2);
            if (l != was_l || r != was_r) {
                fprintf(stderr, "test pulls %d %d\n", l, r);
                fflush(stderr);
                was_l = l;
                was_r = r;
            }
        }
    }
    if (g_state.box_x < 16) g_state.box_x = 16;
    if (g_state.box_x > FB_W - 16) g_state.box_x = FB_W - 16;
    if (g_state.box_y < 16) g_state.box_y = 16;
    if (g_state.box_y > FB_H - 16) g_state.box_y = FB_H - 16;

    g_state.frame++;
    g_sram[0] = (uint8_t)(g_state.frame & 0xFFu);
    g_sram[1] = (uint8_t)(g_state.disc_index & 0xFFu);

    if (g_slow_ms > 0) {
        /* a busy wait, not a sleep: a sleep's length depends on the OS timer */
#ifdef _WIN32
        LARGE_INTEGER f, a, b;
        QueryPerformanceFrequency(&f);
        QueryPerformanceCounter(&a);
        do { QueryPerformanceCounter(&b); } while ((b.QuadPart - a.QuadPart) * 1000 < (LONGLONG)g_slow_ms * (1 + g_ahead) * f.QuadPart);
#else
        struct timespec a, b;
        clock_gettime(CLOCK_MONOTONIC, &a);
        do { clock_gettime(CLOCK_MONOTONIC, &b); }
        while ((b.tv_sec - a.tv_sec) * 1000.0 + (b.tv_nsec - a.tv_nsec) / 1e6 < g_slow_ms * (1 + g_ahead));
#endif
    }
    if (g_mode != MODE_DEFAULT) {
        int pressed = g_input && g_input(0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_B);
        int flash = g_mode == MODE_AV && (g_state.frame % 120u) == 0u;
        uint32_t fill = g_mode == MODE_LATENCY ? (pressed ? 0x00FF00u : 0x202020u)
                      : flash ? 0xFFFFFFu : 0x202020u;
        for (int i = 0; i < FB_W * FB_H; ++i) {
            if (g_mode == MODE_BUSY) {
                /* tile (x+scroll)/8, y/8 hashed to a color */
                uint32_t tx = (uint32_t)((i % FB_W) + (int)g_state.frame * 2) / 8u, ty = (uint32_t)(i / FB_W) / 8u;
                uint32_t h = (tx * 73856093u) ^ (ty * 19349663u) ^ g_rng;
                h ^= h >> 13; h *= 0x5bd1e995u; h ^= h >> 15;
                g_fb[i] = h & 0xFFFFFFu;
            } else {
                g_fb[i] = fill;
            }
        }
        if (g_video) {
            if (g_dupe && (g_state.frame & 1u)) g_video(NULL, FB_W, FB_H, 0);
            else g_video(g_fb, FB_W, FB_H, FB_W * sizeof(uint32_t));
        }
        for (int i = 0; i < SAMPLES_PER_FRAME; ++i) {
            /* the click: a 1 kHz square wave for the whole flash frame */
            int16_t v = flash ? (((i / 24) & 1) ? 20000 : -20000) : 0;
            g_pcm[i * 2] = v;
            g_pcm[i * 2 + 1] = v;
        }
        send_sound();
        return;
    }

    /* Animated gradient + player box */
    for (int y = 0; y < FB_H; ++y) {
        for (int x = 0; x < FB_W; ++x) {
            uint8_t r = (uint8_t)((x + g_state.frame) & 0xFFu);
            uint8_t g = (uint8_t)((y + g_state.disc_index * 80) & 0xFFu);
            uint8_t b = 0x90u;
            if (x >= g_state.box_x - 12 && x <= g_state.box_x + 12 &&
                y >= g_state.box_y - 12 && y <= g_state.box_y + 12) {
                r = 0xFFu; g = 0xFFu; b = 0x20u;
            }
            g_fb[y * FB_W + x] = g_broken ? 0 : ((uint32_t)r << 16) | ((uint32_t)g << 8) | (uint32_t)b;
        }
    }
    if (g_video) {
        if (g_dupe && (g_state.frame & 1u)) g_video(NULL, FB_W, FB_H, 0);
        else g_video(g_fb, FB_W, FB_H, FB_W * sizeof(uint32_t));
    }

    /* 440 Hz stereo sine wave */
    const double step = 2.0 * 3.141592653589793 * 440.0 / AUDIO_RATE;
    for (int i = 0; i < SAMPLES_PER_FRAME; ++i) {
        int16_t s = (int16_t)(sin(g_state.phase) * 6000.0);
        g_pcm[i * 2]     = s;
        g_pcm[i * 2 + 1] = g_left ? 0 : s;
        g_state.phase += step;
    }
    send_sound();
}

size_t retro_serialize_size(void) { return sizeof(struct core_state); }
bool retro_serialize(void *data, size_t size) {
    if (!data || size < sizeof(struct core_state)) return false;
    memcpy(data, &g_state, sizeof(struct core_state));
    return true;
}
bool retro_unserialize(const void *data, size_t size) {
    if (!data || size < sizeof(struct core_state)) return false;
    if (g_own_ahead && g_state.frame > 0 && g_state.frame < 60) g_broken = 1;
    memcpy(&g_state, data, sizeof(struct core_state));
    return true;
}

void *retro_get_memory_data(unsigned id) {
    return (id == RETRO_MEMORY_SAVE_RAM) ? g_sram : NULL;
}
size_t retro_get_memory_size(unsigned id) {
    return (id == RETRO_MEMORY_SAVE_RAM) ? sizeof(g_sram) : 0;
}
