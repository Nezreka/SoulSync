CXX ?= g++
CC  ?= gcc
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Iinclude
PKG_CONFIG ?= pkg-config

# Linux, or Windows through MSYS2's UCRT64 shell (build-windows.ps1 runs it):
# the same source, a .exe and .dll cores on Windows, no libdl there
ifeq ($(OS),Windows_NT)
  WINDOWS := 1
endif

ifeq ($(WINDOWS),1)
  EXE := .exe
  CORE_EXT := .dll
  LDFLAGS ?= -lpthread -lm
  # the gcc runtime linked in: no libstdc++ / libgcc DLLs to ship beside it
  LDFLAGS += -static-libgcc -static-libstdc++
  PREFIX_INC := $(MINGW_PREFIX)/include
  WIN_RES := src/utf8.res.o
else
  EXE :=
  CORE_EXT := .so
  LDFLAGS ?= -ldl -lpthread -lm
  PREFIX_INC := /usr/local/include
endif

# Detect FFmpeg + libopus development libraries via pkg-config
FFMPEG_PKGS := libavcodec libavformat libavutil libswscale libswresample opus
HAS_FFMPEG := $(shell $(PKG_CONFIG) --exists $(FFMPEG_PKGS) 2>/dev/null && echo 1 || echo 0)
ifeq ($(HAS_FFMPEG),1)
  CXXFLAGS += -DSOULSYNC_WITH_FFMPEG=1 $(shell $(PKG_CONFIG) --cflags $(FFMPEG_PKGS))
  LDFLAGS  += $(shell $(PKG_CONFIG) --libs $(FFMPEG_PKGS))
endif

# Detect libdatachannel (/usr/local or the system prefix; MSYS2's prefix on Windows)
HAS_WEBRTC := $(shell (test -f $(PREFIX_INC)/rtc/rtc.hpp || test -f /usr/local/include/rtc/rtc.hpp || test -f /usr/include/rtc/rtc.hpp) && echo 1 || echo 0)
ifeq ($(HAS_WEBRTC),1)
  ifeq ($(WINDOWS),1)
    CXXFLAGS += -DSOULSYNC_WITH_WEBRTC=1
    LDFLAGS  += -ldatachannel -lws2_32
  else
    CXXFLAGS += -DSOULSYNC_WITH_WEBRTC=1 -I/usr/local/include
    LDFLAGS  += -L/usr/local/lib -Wl,-rpath,/usr/local/lib -ldatachannel
  endif
endif

# 3D rendering (cores that draw through OpenGL: N64, PS2, Dreamcast, GameCube,
# PSP). Windows: the driver's OpenGL through WGL, always there. Linux: EGL, when
# its development files are (libegl-dev libgl-dev); without them the host
# builds and runs 2D cores, and says it has no 3D
ifeq ($(WINDOWS),1)
  LDFLAGS += -lopengl32 -lgdi32 -lwinmm -lshell32
  HAS_GL := 1
else
  HAS_GL := $(shell $(PKG_CONFIG) --exists egl gl 2>/dev/null && echo 1 || echo 0)
  ifeq ($(HAS_GL),1)
    CXXFLAGS += -DSOULSYNC_WITH_EGL=1 $(shell $(PKG_CONFIG) --cflags egl gl)
    LDFLAGS  += $(shell $(PKG_CONFIG) --libs egl gl)
  endif
endif

ifeq ($(shell $(PKG_CONFIG) --exists vulkan && echo yes),yes)
  CXXFLAGS += -DSOULSYNC_VK $(shell $(PKG_CONFIG) --cflags vulkan)
  LDFLAGS += $(shell $(PKG_CONFIG) --libs vulkan)
endif

TARGET := soulsync-emu-host$(EXE)
TEST_CORE := test_core/libtest_retro$(CORE_EXT)

.PHONY: all clean test-core test info

all: $(TARGET)

info:
	@echo "WINDOWS=$(WINDOWS) HAS_FFMPEG=$(HAS_FFMPEG) HAS_WEBRTC=$(HAS_WEBRTC) HAS_GL=$(HAS_GL) TARGET=$(TARGET)"

$(TARGET): src/main.cpp src/hw_gl.hpp src/cuda_gl_interop.hpp src/hw_vulkan.hpp include/libretro_vulkan.h src/core_options.hpp src/controller_ports.hpp src/game_keyboard.hpp src/opus_red.hpp src/viewer_queue.hpp src/pixel_scale.hpp src/save_files.hpp src/stream_control.hpp include/libretro_host.h include/libretro.h $(WIN_RES)
	$(CXX) $(CXXFLAGS) -o $@ src/main.cpp $(WIN_RES) $(LDFLAGS)

# Windows: the whole process speaks UTF-8 (src/utf8.manifest), a core's own
# fopen included
src/utf8.res.o: src/utf8.rc src/utf8.manifest
	windres -O coff -o $@ src/utf8.rc

test-core: $(TEST_CORE)

$(TEST_CORE): test_core/test_core.c include/libretro_min.h
	$(CC) -O2 -fPIC -shared -Iinclude -o $@ test_core/test_core.c -lm

# the stream's decisions (audio clock, keyframe gate, rate control), no FFmpeg needed
UNIT_TEST := tests/stream_control_test$(EXE)
KEYBOARD_TEST := tests/game_keyboard_test$(EXE)
PORTS_TEST := tests/controller_ports_test$(EXE)
SAVES_TEST := tests/save_files_test$(EXE)
PIXELS_TEST := tests/pixel_scale_test$(EXE)
OPTIONS_TEST := tests/core_options_test$(EXE)

.PHONY: test-vulkan
test-vulkan:
	$(PKG_CONFIG) --exists vulkan
	$(CXX) $(CXXFLAGS) -o tests/test_vulkan$(EXE) tests/test_vulkan.cpp $(LDFLAGS)
	./tests/test_vulkan$(EXE)

test: $(UNIT_TEST) $(KEYBOARD_TEST) $(PORTS_TEST) $(SAVES_TEST) $(PIXELS_TEST) $(OPTIONS_TEST)
	./$(UNIT_TEST)
	./$(KEYBOARD_TEST)
	./$(PORTS_TEST)
	./$(SAVES_TEST)
	./$(PIXELS_TEST)
	./$(OPTIONS_TEST)

$(PIXELS_TEST): tests/pixel_scale_test.cpp src/pixel_scale.hpp
	$(CXX) -std=c++17 -O2 -Wall -Wextra -o $@ tests/pixel_scale_test.cpp

$(OPTIONS_TEST): tests/core_options_test.cpp src/core_options.hpp include/libretro_host.h include/libretro.h
	$(CXX) -std=c++17 -O1 -Wall -Wextra -Iinclude -o $@ tests/core_options_test.cpp

$(SAVES_TEST): tests/save_files_test.cpp src/save_files.hpp
	$(CXX) -std=c++17 -O1 -Wall -Wextra -pthread -o $@ tests/save_files_test.cpp

$(UNIT_TEST): tests/stream_control_test.cpp src/stream_control.hpp
	$(CXX) -std=c++17 -O1 -Wall -Wextra -pthread -o $@ tests/stream_control_test.cpp

$(KEYBOARD_TEST): tests/game_keyboard_test.cpp src/game_keyboard.hpp include/libretro_host.h include/libretro.h
	$(CXX) -std=c++17 -O1 -Wall -Wextra -Iinclude -pthread -o $@ tests/game_keyboard_test.cpp

$(PORTS_TEST): tests/controller_ports_test.cpp src/controller_ports.hpp include/libretro_host.h include/libretro.h
	$(CXX) -std=c++17 -O1 -Wall -Wextra -Iinclude -o $@ tests/controller_ports_test.cpp

clean:
	rm -f $(TARGET) $(TEST_CORE) $(WIN_RES) $(UNIT_TEST) $(KEYBOARD_TEST) $(PORTS_TEST) $(SAVES_TEST) $(PIXELS_TEST) $(OPTIONS_TEST) tests/test_vulkan$(EXE)
