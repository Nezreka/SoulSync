// Deterministic one-second browser reports. No network, controller or GPU required.
#include "../../services/emu_host/src/stream_control.hpp"
#include "../../services/remote_bridge/src/bridge_core.hpp"
#include <cstdio>

int main() {
    enum Scenario { clean, growing, loss, severe, spike, route_change };
    const char *names[] = {"clean", "growing", "6% loss", "28% loss", "spike", "route change"};
    bool passed = true;
    for (auto scenario : {clean, growing, loss, severe, spike, route_change}) {
        soulsync::RateController emu(15000);
        soulsync_bridge::NetworkWatch bridge;
        int target = 15000, first_cut = 0, first_step = 0, recovered = 0;
        for (int t = -4; t <= 55; ++t) {
            double lost = 0, rtt = 20, jitter = 2;
            if (t >= 1 && t <= 10) {
                switch (scenario) {
                case clean: break;
                case growing: rtt += 25 * t; jitter = 25; break;
                case loss: lost = 6; break;
                case severe: lost = 28; rtt = 130; jitter = 35; break;
                case spike: if (t == 1) lost = 6; break;
                case route_change: rtt = 160; break;
                }
            }
            int next = emu.on_report(lost, rtt, t + 5, lost == 28 ? 6500 : target, target, jitter);
            if (next > 0) {
                if (next < target && !first_cut) first_cut = t;
                target = next;
            }
            if (t > 10 && first_cut && !recovered && target >= 14250) recovered = t - 10;
            auto result = bridge.note({lost, lost == 28 ? 6500 : 15000, 15000, 0, 0, rtt, jitter});
            if (result.too_much && !first_step) first_step = t;
        }
        std::printf("%s | emu cut %d | emu recovery to 95%% %d | bridge step %d | final %d kbps\n",
                    names[scenario], first_cut, recovered, first_step, target);
        if (target != 15000 || (first_cut && (!recovered || recovered > 15))) passed = false;
        if (scenario == clean || scenario == spike || scenario == route_change) {
            if (first_step || (scenario != route_change && first_cut)) passed = false;
        } else {
            int deadline = scenario == severe ? 2 : scenario == growing ? 3 : 5;
            if (first_cut <= 0 || first_cut > 2 || first_step <= 0 || first_step > deadline) passed = false;
        }
    }
    return passed ? 0 : 1;
}
