CXX ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra

ifeq ($(OS),Windows_NT)
  WINDOWS := 1
  EXE := .exe
  LDFLAGS ?= -lpthread -lm -static-libgcc -static-libstdc++
  PREFIX_INC := $(MINGW_PREFIX)/include
else
  EXE :=
  LDFLAGS ?= -lpthread -lm
  PREFIX_INC := /usr/local/include
endif

HAS_WEBRTC := $(shell (test -f $(PREFIX_INC)/rtc/rtc.hpp || test -f /usr/local/include/rtc/rtc.hpp || test -f /usr/include/rtc/rtc.hpp) && echo 1 || echo 0)
ifeq ($(HAS_WEBRTC),1)
  CXXFLAGS += -DSOULSYNC_WITH_WEBRTC=1 -I/usr/local/include
  ifeq ($(WINDOWS),1)
    LDFLAGS += -ldatachannel -lws2_32
  else
    LDFLAGS += -L/usr/local/lib -Wl,-rpath,/usr/local/lib -ldatachannel
  endif
endif

HAS_MOONLIGHT := $(shell (test -f $(PREFIX_INC)/Limelight.h || test -f /usr/local/include/Limelight.h || test -f /usr/include/Limelight.h) && echo 1 || echo 0)
ifeq ($(HAS_MOONLIGHT),1)
  CXXFLAGS += -DSOULSYNC_WITH_MOONLIGHT=1
  LDFLAGS += -lmoonlight-common-c -lssl -lcrypto
endif

HAS_CHIAKI := $(shell (test -f $(PREFIX_INC)/chiaki/session.h || test -f /usr/local/include/chiaki/session.h || test -f /usr/include/chiaki/session.h) && echo 1 || echo 0)
ifeq ($(HAS_CHIAKI),1)
  CXXFLAGS += -DSOULSYNC_WITH_CHIAKI=1
  LDFLAGS += -lchiaki
endif

# surround sound mixed to stereo for a viewer who can't play it
HAS_OPUS := $(shell (test -f $(PREFIX_INC)/opus/opus.h || test -f /usr/local/include/opus/opus.h || test -f /usr/include/opus/opus.h) && echo 1 || echo 0)
ifeq ($(HAS_OPUS),1)
  CXXFLAGS += -DSOULSYNC_WITH_OPUS=1
  LDFLAGS += -lopus
endif

TARGET := soulsync-remote-bridge$(EXE)

UNIT_TEST := tests/bridge_core_test$(EXE)

.PHONY: all clean info test

all: $(TARGET)

info:
	@echo "WINDOWS=$(WINDOWS) HAS_WEBRTC=$(HAS_WEBRTC) HAS_MOONLIGHT=$(HAS_MOONLIGHT) HAS_CHIAKI=$(HAS_CHIAKI) HAS_OPUS=$(HAS_OPUS) TARGET=$(TARGET)"

$(TARGET): src/main.cpp src/bridge_core.hpp src/opus_red.hpp src/viewer_queue.hpp src/stereo_mix.hpp
	$(CXX) $(CXXFLAGS) -o $@ src/main.cpp $(LDFLAGS)

# the parts that need no streaming library
test: $(UNIT_TEST)
	./$(UNIT_TEST)

$(UNIT_TEST): tests/bridge_core_test.cpp src/bridge_core.hpp src/opus_red.hpp src/viewer_queue.hpp src/stereo_mix.hpp
	$(CXX) -std=c++17 -O2 -Wall -Wextra -o $@ tests/bridge_core_test.cpp -lpthread

clean:
	rm -f $(TARGET) $(UNIT_TEST)
