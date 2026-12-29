# Game streaming benchmarks

Measure at the same picture quality. Run the same action, display mode, game scene, controller, connection, resolution, frame rate, bitrate, HDR mode and codec for each client. Record the actual negotiated profile and any quality changes. Separate runs where a client downshifted. Record the F9 path if known. Repeat for wired LAN, Wi-Fi, remote direct and relay paths where available.

## Camera comparison

Use a high-speed camera showing the controller and display together. Follow the [latency measurement guide](LATENCY-MEASUREMENT.md). Film several alternating blocks of at least 30 presses per client in total. Score the first frame of physical button bottom-out and the first frame of the same visible game response. A local button indicator, a frame arriving at the bridge and an in-game response are different events.

Save the following columns as CSV. These rows illustrate the format with invented frame numbers.

```csv
setup,source,client,camera_fps,press_frame,response_frame
wired-1080p60-usb,pc,soulsync,240,10,23
wired-1080p60-usb,pc,moonlight,240,70,81
wifi-1080p60-bt,playstation,soulsync,240,20,34
wifi-1080p60-bt,playstation,chiaki,240,100,112
local-60-usb,emulator,soulsync,240,10,22
local-60-usb,emulator,direct,240,10,19
```

Run `python -m scripts.benchmark_game_latency trials.csv`. Use the camera's actual capture rate even if slow-motion playback uses a different rate. Give each setup its own identifier. The tool groups by setup, source and camera fps, rejects unmatched groups, and reports median, p95 and p99 in milliseconds. Collect at least 100 trials per client for p99. The report flags smaller samples separately because their p99 is the single slowest observation. Positive differences mean SoulSync took longer. Differences within one camera frame need higher-speed capture or repeated trials to interpret. Results with fewer than 30 observations on either side are flagged. Use a direct display of the same core for the emulator baseline.

## Emulator clock under load

Build `make -C services/emu_host all test-core` on Linux. Run the following command from the repository root.

```sh
python3 tests/streaming/host_pacing.py services/emu_host/soulsync-emu-host services/emu_host/test_core/libtest_retro.so --check
```

The probe uses the built-in 60.0988 Hz synthetic core. It measures two seconds with no control tasks, then two seconds of repeated core option queries, and checks pause and resume. This deliberately stresses a scheduling edge case. An increased frame count here means the game ran too fast. The check tolerates scheduler stalls on shared CI hardware. It does not certify smooth presentation.

## Capture and pixel parity on Windows

From a Visual Studio x64 developer shell with the Khronos GL extension headers on the include path, run the following from the repository root.

```powershell
cl.exe /nologo /EHsc /std:c++17 /utf-8 /O2 /DNOMINMAX /Iservices/emu_host/include services/emu_host/tests/cuda_capture_test.cpp opengl32.lib gdi32.lib user32.lib
.\cuda_capture_test.exe
```

The test uses a hidden GL context and the host's runtime CUDA interop. It alternates transfer order, drops the first eight pairs, and measures 100 pairs at each output size. It downloads three frames per size outside the timed section and compares every pixel against the ordinary readback after accounting for channel order. It checks two scaler resizes. Exit 77 indicates unavailable hardware or driver support. Other nonzero codes indicate an error.

These times end at the capture buffer. They exclude encoding, the network, decoding, display and physical input. Keep the same encoder settings during any subsequent full-session comparisons.
