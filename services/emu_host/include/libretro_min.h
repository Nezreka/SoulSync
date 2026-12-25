/* Minimal libretro C ABI surface for dynamic dlopen() loading in soulsync-emu-host.
 * No emulator core is ever statically linked or bundled (docs/design-games.md §2, §12).
 */
#ifndef SOULSYNC_LIBRETRO_MIN_H
#define SOULSYNC_LIBRETRO_MIN_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define RETRO_API_VERSION 1

#define RETRO_DEVICE_NONE    0
#define RETRO_DEVICE_JOYPAD  1
#define RETRO_DEVICE_KEYBOARD 3
#define RETRO_DEVICE_ANALOG  5

#define RETRO_DEVICE_ID_JOYPAD_B      0
#define RETRO_DEVICE_ID_JOYPAD_Y      1
#define RETRO_DEVICE_ID_JOYPAD_SELECT 2
#define RETRO_DEVICE_ID_JOYPAD_START  3
#define RETRO_DEVICE_ID_JOYPAD_UP     4
#define RETRO_DEVICE_ID_JOYPAD_DOWN   5
#define RETRO_DEVICE_ID_JOYPAD_LEFT   6
#define RETRO_DEVICE_ID_JOYPAD_RIGHT  7
#define RETRO_DEVICE_ID_JOYPAD_A      8
#define RETRO_DEVICE_ID_JOYPAD_X      9
#define RETRO_DEVICE_ID_JOYPAD_L      10
#define RETRO_DEVICE_ID_JOYPAD_R      11
#define RETRO_DEVICE_ID_JOYPAD_L2     12
#define RETRO_DEVICE_ID_JOYPAD_R2     13
#define RETRO_DEVICE_ID_JOYPAD_L3     14
#define RETRO_DEVICE_ID_JOYPAD_R3     15

#define RETRO_DEVICE_INDEX_ANALOG_LEFT  0
#define RETRO_DEVICE_INDEX_ANALOG_RIGHT 1
#define RETRO_DEVICE_INDEX_ANALOG_BUTTON 2
#define RETRO_DEVICE_ID_ANALOG_X        0
#define RETRO_DEVICE_ID_ANALOG_Y        1

#define RETRO_MEMORY_SAVE_RAM 0

#define RETRO_ENVIRONMENT_SET_ROTATION                   1
#define RETRO_ENVIRONMENT_GET_OVERSCAN                   2
#define RETRO_ENVIRONMENT_GET_CAN_DUPE                   3
#define RETRO_ENVIRONMENT_SET_MESSAGE                    6
#define RETRO_ENVIRONMENT_SHUTDOWN                       7
#define RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY           9
#define RETRO_ENVIRONMENT_SET_PIXEL_FORMAT               10
#define RETRO_ENVIRONMENT_SET_KEYBOARD_CALLBACK          12
#define RETRO_ENVIRONMENT_SET_DISK_CONTROL_INTERFACE     13
#define RETRO_ENVIRONMENT_GET_VARIABLE                   15
#define RETRO_ENVIRONMENT_SET_VARIABLES                  16
#define RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE            17
#define RETRO_ENVIRONMENT_GET_RUMBLE_INTERFACE           23
#define RETRO_ENVIRONMENT_GET_LOG_INTERFACE              27
#define RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY             31
#define RETRO_ENVIRONMENT_SET_CONTROLLER_INFO            35
#define RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE         47
#define RETRO_ENVIRONMENT_SET_DISK_CONTROL_EXT_INTERFACE 58

enum retro_pixel_format {
    RETRO_PIXEL_FORMAT_0RGB1555 = 0,
    RETRO_PIXEL_FORMAT_XRGB8888 = 1,
    RETRO_PIXEL_FORMAT_RGB565   = 2,
};

struct retro_keyboard_callback {
    void (*callback)(bool down, unsigned keycode, uint32_t character, uint16_t key_modifiers);
};

enum retro_rumble_effect {
    RETRO_RUMBLE_STRONG = 0,
    RETRO_RUMBLE_WEAK   = 1,
};

enum retro_log_level {
    RETRO_LOG_DEBUG = 0,
    RETRO_LOG_INFO  = 1,
    RETRO_LOG_WARN  = 2,
    RETRO_LOG_ERROR = 3,
};

struct retro_system_info {
    const char *library_name;
    const char *library_version;
    const char *valid_extensions;
    bool        need_fullpath;
    bool        block_extract;
};

struct retro_game_info {
    const char *path;
    const void *data;
    size_t      size;
    const char *meta;
};

struct retro_system_timing {
    double fps;
    double sample_rate;
};

struct retro_game_geometry {
    unsigned base_width;
    unsigned base_height;
    unsigned max_width;
    unsigned max_height;
    float    aspect_ratio;
};

struct retro_system_av_info {
    struct retro_game_geometry geometry;
    struct retro_system_timing timing;
};

struct retro_message {
    const char *msg;
    unsigned frames;
};

struct retro_variable {
    const char *key;
    const char *value;
};

typedef bool (*retro_environment_t)(unsigned cmd, void *data);
typedef void (*retro_video_refresh_t)(const void *data, unsigned width, unsigned height, size_t pitch);
typedef void (*retro_audio_sample_t)(int16_t left, int16_t right);
typedef size_t (*retro_audio_sample_batch_t)(const int16_t *data, size_t frames);
typedef void (*retro_input_poll_t)(void);
typedef int16_t (*retro_input_state_t)(unsigned port, unsigned device, unsigned index, unsigned id);
typedef bool (*retro_set_rumble_state_t)(unsigned port, enum retro_rumble_effect effect, uint16_t strength);
typedef void (*retro_log_printf_t)(enum retro_log_level level, const char *fmt, ...);

struct retro_rumble_interface {
    retro_set_rumble_state_t set_rumble_state;
};

struct retro_log_callback {
    retro_log_printf_t log;
};

typedef bool (*retro_set_eject_state_t)(bool ejected);
typedef bool (*retro_get_eject_state_t)(void);
typedef unsigned (*retro_get_image_index_t)(void);
typedef bool (*retro_set_image_index_t)(unsigned index);
typedef unsigned (*retro_get_num_images_t)(void);
typedef bool (*retro_replace_image_index_t)(unsigned index, const struct retro_game_info *info);
typedef bool (*retro_add_image_index_t)(void);

struct retro_disk_control_callback {
    retro_set_eject_state_t     set_eject_state;
    retro_get_eject_state_t     get_eject_state;
    retro_get_image_index_t     get_image_index;
    retro_set_image_index_t     set_image_index;
    retro_get_num_images_t      get_num_images;
    retro_replace_image_index_t replace_image_index;
    retro_add_image_index_t     add_image_index;
};

typedef void (*retro_init_fn)(void);
typedef void (*retro_deinit_fn)(void);
typedef unsigned (*retro_api_version_fn)(void);
typedef void (*retro_get_system_info_fn)(struct retro_system_info *info);
typedef void (*retro_set_environment_fn)(retro_environment_t);
typedef void (*retro_set_video_refresh_fn)(retro_video_refresh_t);
typedef void (*retro_set_audio_sample_fn)(retro_audio_sample_t);
typedef void (*retro_set_audio_sample_batch_fn)(retro_audio_sample_batch_t);
typedef void (*retro_set_input_poll_fn)(retro_input_poll_t);
typedef void (*retro_set_input_state_fn)(retro_input_state_t);
typedef bool (*retro_load_game_fn)(const struct retro_game_info *);
typedef void (*retro_unload_game_fn)(void);
typedef void (*retro_run_fn)(void);
typedef size_t (*retro_serialize_size_fn)(void);
typedef bool (*retro_serialize_fn)(void *data, size_t size);
typedef bool (*retro_unserialize_fn)(const void *data, size_t size);
typedef void (*retro_get_system_av_info_fn)(struct retro_system_av_info *info);
typedef void *(*retro_get_memory_data_fn)(unsigned id);
typedef size_t (*retro_get_memory_size_fn)(unsigned id);

#ifdef __cplusplus
}
#endif

#endif /* SOULSYNC_LIBRETRO_MIN_H */
