# SoulSync Native Emulator Host Sidecar (docs/design-games.md §6)
# Builds the per-session native binary (`soulsync-emu-host`) that owns:
#   dlopen(libretro core) -> GPU upscale -> zero-copy H.264 encode (2s IDR,
#   no B-frames) -> WebRTC RTP + unreliable DataChannel input/rumble +
#   fMP4/LL-HLS watcher remux (Opus->AAC only while watchers > 0).
# ZERO libretro cores are linked or bundled here (dynamic dlopen only).

CXX      ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -pthread -Iinclude
LDFLAGS  ?= -pthread -ldl

TARGET   := soulsync-emu-host
SRCS     := src/main.cpp

all: $(TARGET)

$(TARGET): $(SRCS) include/libretro_min.h
	$(CXX) $(CXXFLAGS) -o $(TARGET) $(SRCS) $(LDFLAGS)

clean:
	rm -f $(TARGET)

.PHONY: all clean
