/* The libretro API as the host uses it: the official header (libretro.h, MIT,
 * from libretro-common) plus the entry points' function types the host loads
 * from a core. libretro_min.h stays for the small test core. */
#ifndef SOULSYNC_LIBRETRO_HOST_H
#define SOULSYNC_LIBRETRO_HOST_H

#include "libretro.h"

#ifdef __cplusplus
extern "C" {
#endif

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
typedef void (*retro_set_controller_port_device_fn)(unsigned port, unsigned device);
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

#endif /* SOULSYNC_LIBRETRO_HOST_H */
