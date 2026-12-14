CXX ?= g++
CC  ?= gcc
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Iinclude
LDFLAGS ?= -ldl -lpthread -lm

# Detect FFmpeg + libopus development libraries via pkg-config
FFMPEG_PKGS := libavcodec libavformat libavutil libswscale libswresample opus
HAS_FFMPEG := $(shell pkg-config --exists $(FFMPEG_PKGS) 2>/dev/null && echo 1 || echo 0)
ifeq ($(HAS_FFMPEG),1)
  CXXFLAGS += -DSOULSYNC_WITH_FFMPEG=1 $(shell pkg-config --cflags $(FFMPEG_PKGS))
  LDFLAGS  += $(shell pkg-config --libs $(FFMPEG_PKGS))
endif

# Detect libdatachannel (installed in /usr/local or system prefix)
HAS_WEBRTC := $(shell (test -f /usr/local/include/rtc/rtc.hpp || test -f /usr/include/rtc/rtc.hpp) && echo 1 || echo 0)
ifeq ($(HAS_WEBRTC),1)
  CXXFLAGS += -DSOULSYNC_WITH_WEBRTC=1 -I/usr/local/include
  LDFLAGS  += -L/usr/local/lib -Wl,-rpath,/usr/local/lib -ldatachannel
endif

TARGET := soulsync-emu-host
TEST_CORE := test_core/libtest_retro.so

.PHONY: all clean test-core info

all: $(TARGET)

info:
	@echo "HAS_FFMPEG=$(HAS_FFMPEG) HAS_WEBRTC=$(HAS_WEBRTC)"

$(TARGET): src/main.cpp include/libretro_min.h
	$(CXX) $(CXXFLAGS) -o $@ src/main.cpp $(LDFLAGS)

test-core: $(TEST_CORE)

$(TEST_CORE): test_core/test_core.c include/libretro_min.h
	$(CC) -O2 -fPIC -shared -Iinclude -o $@ test_core/test_core.c -lm

clean:
	rm -f $(TARGET) $(TEST_CORE)
