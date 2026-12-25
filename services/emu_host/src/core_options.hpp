/* A core's settings (its "core options"), the way a libretro frontend keeps them.
 *
 * A core declares its options one of four ways (SET_VARIABLES, SET_CORE_OPTIONS,
 * the _INTL and the _V2 forms) and reads them back with GET_VARIABLE. Before
 * this the host answered none of it, so every core ran on its own defaults and
 * nothing could be set per game (the PS2 renderer, an N64 core's resolution).
 *
 * The server passes overrides (--options <json file>): {"key": "value"}. An
 * override for a key the core never declares is kept and answered anyway (some
 * cores read keys they don't declare), and --list-options prints what the core
 * declared, so the server sets real keys, not guesses.
 */
#pragma once

#include <algorithm>
#include <cstdlib>
#include <deque>
#include <map>
#include <string>
#include <utility>
#include <vector>

#include <nlohmann/json.hpp>

#include "libretro.h"

namespace soulsync {

struct CoreOption {
    std::string key;
    std::string label;
    std::string default_value;
    std::vector<std::string> values;
};

class CoreOptions {
public:
    void set_overrides(const nlohmann::json &overrides) {
        if (!overrides.is_object()) return;
        for (auto it = overrides.begin(); it != overrides.end(); ++it) {
            if (it.value().is_string()) overrides_[it.key()] = it.value().get<std::string>();
            else if (it.value().is_boolean()) overrides_[it.key()] = it.value().get<bool>() ? "enabled" : "disabled";
            else if (it.value().is_number()) overrides_[it.key()] = it.value().dump();
        }
    }

    // RETRO_ENVIRONMENT_SET_VARIABLES: {key, "Label; first|second|third"}, the first is the default
    void declare_variables(const struct retro_variable *vars) {
        for (; vars && vars->key; ++vars) {
            CoreOption opt;
            opt.key = vars->key;
            std::string spec = vars->value ? vars->value : "";
            auto semi = spec.find(';');
            opt.label = semi == std::string::npos ? spec : spec.substr(0, semi);
            std::string list = semi == std::string::npos ? "" : spec.substr(semi + 1);
            while (!list.empty() && list.front() == ' ') list.erase(list.begin());
            size_t start = 0;
            while (start <= list.size()) {
                auto bar = list.find('|', start);
                std::string v = list.substr(start, bar == std::string::npos ? std::string::npos : bar - start);
                if (!v.empty()) opt.values.push_back(v);
                if (bar == std::string::npos) break;
                start = bar + 1;
            }
            opt.default_value = opt.values.empty() ? "" : opt.values.front();
            add(std::move(opt));
        }
    }

    // RETRO_ENVIRONMENT_SET_CORE_OPTIONS (v1; the _INTL form passes its .us)
    void declare_v1(const struct retro_core_option_definition *defs) {
        for (; defs && defs->key; ++defs) {
            CoreOption opt;
            opt.key = defs->key;
            opt.label = defs->desc ? defs->desc : "";
            for (size_t i = 0; i < RETRO_NUM_CORE_OPTION_VALUES_MAX && defs->values[i].value; ++i) {
                opt.values.push_back(defs->values[i].value);
            }
            opt.default_value = defs->default_value ? defs->default_value
                                                    : (opt.values.empty() ? "" : opt.values.front());
            add(std::move(opt));
        }
    }

    // RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2 (the _INTL form passes its .us)
    void declare_v2(const struct retro_core_options_v2 *opts) {
        if (!opts) return;
        for (const struct retro_core_option_v2_definition *defs = opts->definitions; defs && defs->key; ++defs) {
            CoreOption opt;
            opt.key = defs->key;
            opt.label = defs->desc ? defs->desc : "";
            for (size_t i = 0; i < RETRO_NUM_CORE_OPTION_VALUES_MAX && defs->values[i].value; ++i) {
                opt.values.push_back(defs->values[i].value);
            }
            opt.default_value = defs->default_value ? defs->default_value
                                                    : (opt.values.empty() ? "" : opt.values.front());
            add(std::move(opt));
        }
    }

    // RETRO_ENVIRONMENT_GET_VARIABLE: the override, else the declared default.
    // the returned pointer lives as long as this object (the core may keep it)
    const char *get(const char *key) {
        if (!key) return nullptr;
        auto o = overrides_.find(key);
        if (o != overrides_.end()) return o->second.c_str();
        auto d = index_.find(key);
        if (d != index_.end()) return options_[d->second].default_value.c_str();
        return nullptr;
    }

    // bsnes runs ahead by itself, and has to: its states aren't exact (saving
    // one lets the console run on to its next safe point, loading one restarts
    // it). saved and loaded around every frame its games stayed black, at more
    // than a frame's time each. its own way shows the same pictures, earlier
    bool runs_ahead_itself() const { return index_.count(kOwnRunAhead) > 0; }

    int own_run_ahead() {
        const char *frames = get(kOwnRunAhead);
        return frames ? std::max(0, std::atoi(frames)) : 0;  // "OFF" is none
    }

    // up, down or off (0) while the game runs: the core hears of it at its next frame
    void set_own_run_ahead(int frames) {
        if (own_run_ahead() == std::max(0, frames)) return;
        overrides_[kOwnRunAhead] = frames > 0 ? std::to_string(frames) : "OFF";
        changed_ = true;
    }

    // RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE: once after a change
    bool take_changed() { return std::exchange(changed_, false); }

    nlohmann::json describe() const {
        nlohmann::json out = nlohmann::json::array();
        for (const auto &opt : options_) {
            auto o = overrides_.find(opt.key);
            out.push_back({
                {"key", opt.key},
                {"label", opt.label},
                {"default", opt.default_value},
                {"values", opt.values},
                {"value", o != overrides_.end() ? o->second : opt.default_value},
            });
        }
        return out;
    }

private:
    static constexpr const char *kOwnRunAhead = "bsnes_run_ahead_frames";

    void add(CoreOption opt) {
        auto it = index_.find(opt.key);
        if (it != index_.end()) {
            options_[it->second] = std::move(opt);  // declared again: the newer list wins
            return;
        }
        index_[opt.key] = options_.size();
        options_.push_back(std::move(opt));
    }

    std::deque<CoreOption> options_;  // deque: a pointer get() handed out stays valid as more are declared
    std::map<std::string, size_t> index_;
    std::map<std::string, std::string> overrides_;
    bool changed_ = false;
};

}  // namespace soulsync
