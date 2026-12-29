// Deterministic one-second browser reports. No network, controller or GPU required.
#include "../../services/emu_host/src/stream_control.hpp"
#include "../../services/remote_bridge/src/bridge_core.hpp"
#include <cstdio>

int main() {
    enum Scenario { clean, growing, loss, severe, spike, route_change, variable_scene, limited };
    const char *names[] = {"clean", "growing", "6% loss", "28% loss", "spike", "route change",
                           "variable scene on new route", "12 Mbps bottleneck"};
    bool passed = true;
    for (auto scenario : {clean, growing, loss, severe, spike, route_change, variable_scene, limited}) {
        soulsync::RateController emu(15000);
        soulsync::VideoRate sender;
        uint64_t bytes = 0;
        soulsync_bridge::NetworkWatch bridge;
        int target = 15000, first_cut = 0, first_step = 0, recovered = 0;
        for (int t = -4; t <= 55; ++t) {
            double lost = 0, rtt = 20, jitter = 2;
            int sent = target;
            int received = target;
            if (t >= 1 && t <= 10) {
                switch (scenario) {
                case clean: break;
                case growing: rtt += 25 * t; jitter = 25; break;
                case loss: lost = 6; break;
                case severe: received = 6500; lost = 28; rtt = 130; jitter = 35; break;
                case spike: if (t == 1) lost = 6; break;
                case route_change: rtt = 160; break;
                case variable_scene:
                    rtt = 160 + t % 2;
                    sent = 12000;
                    received = t % 2 ? 11000 : 13000;
                    break;
                case limited:
                    rtt = 160;
                    received = std::min(12000, sent);
                    break;
                }
            }
            bytes += sent * 125;
            const double kbps = sender.sample(bytes, t + 5);
            int next = emu.on_report(lost, rtt, t + 5, received, target, jitter, {kbps, 5});
            if (next > 0) {
                if (next < target && !first_cut) first_cut = t;
                target = next;
            }
            if (t > 10 && first_cut && !recovered && target >= 14250) recovered = t - 10;
            const int remote_sent = scenario == variable_scene ? sent : 15000;
            const int remote_got = scenario == severe && lost ? 6500
                : scenario == limited || scenario == variable_scene ? received : 15000;
            auto result = bridge.note({lost, remote_got, remote_sent, 0, 0, rtt, jitter});
            if (result.too_much && !first_step) first_step = t;
        }
        std::printf("%s | emu cut %d | emu recovery to 95%% %d | bridge step %d | final %d kbps\n",
                    names[scenario], first_cut, recovered, first_step, target);
        if (target != 15000 || (first_cut && (!recovered || recovered > 15))) passed = false;
        if (scenario == clean || scenario == spike || scenario == route_change || scenario == variable_scene) {
            if (first_step || first_cut) passed = false;
        } else if (scenario == limited) {
            if (first_cut != 4 || first_step) passed = false;
        } else {
            int deadline = scenario == severe ? 2 : scenario == growing ? 3 : 5;
            if (first_cut <= 0 || first_cut > 2 || first_step <= 0 || first_step > deadline) passed = false;
        }
    }
    return passed ? 0 : 1;
}
