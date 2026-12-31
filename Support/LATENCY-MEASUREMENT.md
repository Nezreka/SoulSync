# Measuring Game Streaming & PS5 Remote Play Latency

SoulSync exposes both built-in telemetry in the **F9 Telemetry HUD** and a high-contrast **Latency Test** flash marker designed for 240 fps smartphone camera measurement (the gold standard for true end-to-end input-to-photon verification).

---

## 1. Built-in F9 Telemetry HUD

Press **F9** (or click **HUD (F9)**) during any emulator or Remote Play (PS5 / PS4 / PC) session.

| Metric | Source | What it measures |
|---|---|---|
| **Arrival to display** | `requestVideoFrameCallback` (`expectedDisplayTime - receiveTime`) | Rolling median time from when an encoded video frame arrives at the browser over WebRTC until it is scheduled on screen (jitter buffer + decode + browser compositor). |
| **Press to screen** | Input sequence echo + `requestVideoFrameCallback` (`rtpTimestamp`) | Emulator time from sending a changed input to the expected display of a frame that read it. The median uses up to 60 changes. The HUD shows p90 during warmup, then p95 and p99 as samples accumulate. |
| **Compositor fps / callbacks per second** | `presentedFrames` and `expectedDisplayTime` | The number of video frames submitted to the compositor and the number of callbacks observed by the page per second. The two rates can differ. Neither measures physical display refresh. |
| **Frame / readback / scale / encode / pipeline** | `soulsync-emu-host` | Per-frame server timings: emulation time vs frame budget, GPU readback (`glReadPixels` or CUDA/GL zero-copy), scaling/color conversion, hardware encode, and total enqueue-to-RTP-send time. |
| **Decode** | `RTCPeerConnection.getStats()` | Browser video decoder average time per frame. |
| **Buffered: sound · picture** | `jitterBufferDelay / jitterBufferEmittedCount` | Receiver-side WebRTC jitter buffer delay (ms). |
| **RTT · jitter · loss** | WebRTC `candidate-pair` & `inbound-rtp` | Network round-trip time, inter-packet jitter, and post-NACK packet loss. |
| **Mbps** | WebRTC `inbound-rtp` | Live received video bitrate (for PS5 LAN **High**, expect ~30 Mbps; **Standard** ~15 Mbps; **Max** ~50 Mbps). |

---

## 2. 240 fps Camera End-to-End Measurement ("Latency test" mode)

Software telemetry cannot see physical controller switch debounce, Bluetooth/USB polling, or TV/monitor display scanout. To measure true **input-to-photon** latency:

1. Start a game session (emulator or PS5 / PC Remote Play) and press **F9** to open the Telemetry HUD.
2. Click **Latency test** in the HUD bar. A high-contrast black `READY` square appears in the top-right corner of the video stage.
3. Position your controller in front of the screen so both your thumb/button and the screen (including the top-right marker and an in-game reaction such as a menu cursor, jump, or camera snap) are clearly visible in the same frame.
4. Film in **240 fps slow motion** on a smartphone (4.17 ms per camera frame).
5. Press a button firmly several times (5–10 presses, pausing ~1 second between presses). Each press flips the marker from black (`READY`) to bright white (`PRESS #N`) for 80 ms on the exact browser input event.
6. Scrub the 240 fps recording frame by frame and count frames for each press:
   - **Frame A**: physical button reaches bottom-out.
   - **Frame B**: top-right marker first turns white (`PRESS`).
   - **Frame C**: first visible reaction inside the game stream.
7. Convert frame counts to milliseconds (`frames × 1000 / 240 ≈ frames × 4.167 ms`):
   - **Local input + browser/display overhead**: `(B - A) × 4.17 ms`
   - **Stream round-trip (browser input → console/host → encode → network → decode → display)**: `(C - B) × 4.17 ms`
   - **Total input-to-photon latency**: `(C - A) × 4.17 ms`

### Target benchmarks (wired LAN)
- **Emulator (local server, wired LAN)**: ≤ 50–80 ms total input-to-photon.
- **PS5 Remote Play (wired LAN, 1080p60)**: typically 45–75 ms total input-to-photon depending on the game's internal 60 fps vs 30 fps frame pipeline.

---

## 3. A/B Benchmarking Opt-In CUDA Zero-Copy Capture (NVIDIA GPUs)

For OpenGL 3D emulator cores on NVIDIA GPUs (e.g. GTX 1080 / RTX series), `soulsync-emu-host` includes an opt-in zero-copy OpenGL → CUDA → NVENC capture path that eliminates `glReadPixels` CPU readback:

1. Run a 3D OpenGL core with default settings (`SOULSYNC_EMU_ZERO_COPY` unset) and record `readback`, `scale`, `encode`, and `pipeline` in the F9 HUD (plus a 240 fps camera run if desired).
2. Restart SoulSync with `SOULSYNC_EMU_ZERO_COPY=1` in the server environment and relaunch the same 3D game.
3. Confirm `(zero-copy CUDA)` appears next to `NVENC` in the F9 HUD (`zero_copy_active: true`, `zero_copy_frames > 0` in host stats) and compare `readback_ms` and `emu_to_send_ms`.
4. If CUDA/GL interop is unavailable or errors on any host, `soulsync-emu-host` falls back automatically to `glReadPixels`.

---

## 4. PS5 and PC Remote Play Quality & DualSense Notes

- **Settings → Quality → Games → Remote Play quality (LAN)**:
  - **Auto** (default): selects **High (30 Mbps)** on LAN when HEVC is negotiated and **Standard (15 Mbps)** otherwise.
  - **Standard**: 15 Mbps at up to 1080p60.
  - **High**: 30 Mbps at up to 1080p60.
  - **Max**: 50 Mbps at up to 1080p60 (recommended for wired Ethernet only).
  - Remote (WAN) sessions never exceed the server's remote bandwidth cap.
  - Resolution is capped at **1080p60** (the maximum supported by the bundled `chiaki-ng` library). A PC goes up to **4K** and 120 fps: 1440p gets 1.5 times the bitrate above and 4K 2.4 times (36, 72 or 120 Mbps).
- **A network that's too small** for a PC's stream shows as a frozen picture, not as a blocky one: nothing on the way re-encodes it. The player reports its losses once a second, and after about 3 seconds with nothing to see (5 with losses that only disturb) the PC is asked for a smaller stream over the same connection. With 72 Mbps sent into 20, the picture moved again about 5 seconds after the network shrank.
- **HDR** and **surround** (a PC's 5.1 or 7.1) are asked for when the screen and speakers in front of the player take them, and the picture isn't re-encoded on the way. The HUD's codec line says what a stream became, like `HEVC · 3840×2160 HDR · 5.1 sound`.
- **DualSense WebHID (opt-in)**: Click **Connect DualSense for full features** on a PS5 session in Chrome/Edge to enable gyroscope, accelerometer, orientation, the fingers on its touchpad, its light and adaptive triggers over WebHID. The same button is there on a PC session once **Controller** says PlayStation. In any other game it's there for the rumble alone, from the first time the game rumbles: Chrome on Windows can't shake a DualSense by itself. The browser remembers it: the next stream opens the controller by itself, as long as only one is plugged in. When disconnected or on browsers without WebHID, standard W3C Gamepad API controls and dual-rumble continue working unchanged.
- **Controllers on a PC** are Xbox ones to it, unless the player picked PlayStation. Sunshine and Apollo then make a DualShock 4 (their `gamepad` setting has to be on automatic), which games that only know XInput don't see. Motion goes to the PC while a game asks for it, about 100 times a second.

## 5. Interactive streaming regression checks

The native replay in `tests/streaming/replay.cpp` feeds one synthetic report per second to the same controllers as the hosts. A zero means no action. The replay measures decision time, and excludes encoder and network startup time. The separate native suites exercise guest departures, stalled spectators, decoder refresh, audio clocks and the GPU selection rule.

Replay includes 10-second and 120-second loss and bottleneck periods. It also advances 30 minutes of virtual time at each of 60 and 120 Hz, starting just before the RTP timestamp wraps. Each run checks the mapping from delayed packets to submitted controls, counts the stereo samples delivered to the packetizer and reports the largest unfinished audio packet. This runs without any device clocks, encoding or playback. Use the flash and click check below for actual A/V drift.

An input acknowledgement identifies a frame by its 90 kHz RTP timestamp. The callback and the acknowledgement can arrive in either order. If the exact callback is missing, F9 estimates presentation using the first subsequent callback within 4,500 ticks (50 ms of video time). Beyond that window it omits the sample. This prevents a missing callback from making the next button press look like the end of an earlier response. A remote bridge acknowledgement only identifies the next picture forwarded after input.

In F9, compare decode processing and arrival to expected display across the same scene. The browser may omit either timestamp. Each tail metric uses up to 240 recent observations, with at least 20 for p95 and 100 for p99. Decode processing overlaps the arrival-to-display interval, so adding those times would count some work twice. The emulator's audio work line measures the sample flush on the emulation thread. It excludes receiver buffering.

| Check | What to record |
|---|---|
| Local and remote | Run each emulator, PC and PlayStation session on Ethernet, Wi-Fi and a remote connection. Record the F9 path when available. A direct connection can cross the Internet. A relay indicates TURN on at least one side. |
| Controller | Repeat the same action at least 30 times over USB and Bluetooth. Use the camera procedure above for physical response. Compare median and p95. Collect at least 100 trials per client for p99. F9 shows emulator and remote p95 after 20 samples and p99 after 100, over up to 240 recent input changes. The remote bridge can identify the next frame forwarded after receiving the input, which may already have been rendered by the PC or console. |
| Picture | Compare the received and compositor rates with callbacks per second and callback interval p95. A 120 fps stream can submit 120 frames per second with only about 60 callbacks per second. Check actual drops and the physical display separately. Repeat on a high-refresh display with the same stream settings. |
| Sound | Compare a synchronized flash and click at the beginning and end of a 30-minute run. Use recorded audio and video to measure drift. The two WebRTC buffer times alone cannot measure lip sync. After three intervals with at least 1% concealment, supported receivers get a 15 ms audio target. Ten clean intervals restore zero. |
| Recovery | Add a slow co-op guest, disconnect it and repeat with an unresponsive guest. Check the requested encoder bitrate after the next healthy report and after the five-second timeout. Test a spectator separately. A backed-up spectator should resume on a keyframe. Check process memory and frame time across repeated joins and exits. |

At both refresh rates, connect a co-op guest and a spectator at once. Block each in turn, then reconnect the guest in another seat. Check for uninterrupted playback and input acknowledgements on the primary. Only the affected peer should have to resume from a fresh keyframe. Alternate spectator packet loss and queue overflow to check that the two sources share a two-second cooldown per spectator.

With two spectators, stall audio transmission for one. The player and second spectator should keep receiving sound. The stalled listener retains up to eight Opus packets and drops packets older than 40 ms when sending resumes. Keep the stream open across a short lease renewal interruption and check for repeated keyframes or audio from the previous connection after reconnecting.

For a single-player software core using host run-ahead, type a key, close the keyboard and check that run-ahead can resume after the release. A failed checkpoint disables speculation for that session. A failed save can omit one audiovisual frame. A failed restore cannot undo the extra frames already run, so also verify the core continues at normal speed afterward.

For a decoder stall test, keep the player visible and playing, with the data channel connected. After the first presentation, keep receiving video bytes without decoding or presenting new frames. Expect one keyframe request after two consecutive stalled reports and a reconnect after five if presentation has not resumed. With frames decoding but no presentation, only the reconnect should occur. Verify a paused game, a hidden tab and a server-closed channel do not trigger this recovery.

Repeat with the data channel open and incoming video completely blocked. The client asks for the host's frame counter during a quiet interval. Only repeated increases in that counter should advance recovery. A quiet host, an older host that ignores the probe, or a stale reply must leave the session alone. After a paused game resumes, verify that a new presentation cancels any pending recovery.

For PC and PlayStation joins, replay at most six cached pictures including the initial keyframe. This bounds decoder work even in quiet scenes that use few bytes. The separate byte limit uses 120 ms of PC bitrate or 300 ms of PlayStation bitrate and, on a quick reconnect, recent delivery if lower. A single keyframe can exceed that byte budget within the 12 MiB safety limit. A longer chain needs a fresh keyframe, which can delay the first picture when a console is slow to respond.

Join during both a static scene and fast motion. Record time to the first callback and the cumulative drop counter before sending controls. Subtract those initial drops when measuring the steady interval. Block a replay send while a newer live picture arrives. Check that the source continues, that dependent pictures stay suppressed after a gap and that the next keyframe restores playback. Compare time to first picture and time to live video separately, especially when the console is slow to respond.

PC streams can renegotiate a smaller picture mid-session. PlayStation keeps its live console-side congestion feedback. Downstream pressure changes the next automatic launch without forcing a new console login. A minute of clean, active traffic permits a 25% probe on the next launch within the configured limits. Learned limits are separate for LAN and remote sessions and expire after two hours. Decoder overload can also lower the next automatic resolution for ten minutes in the same browser tab.

For an automatic capture comparison set `SOULSYNC_EMU_ZERO_COPY=auto` before launching an OpenGL session with CUDA and NVENC available. The host measures render-thread transfer times for ordinary readback and GPU transfer, discards four warm-up samples for each, and compares the median of the next 21 samples per path. It keeps CUDA when its median is more than 5% faster. Check the host log for both medians, then verify end-to-end performance separately. Unset the variable to retain the default readback path.
