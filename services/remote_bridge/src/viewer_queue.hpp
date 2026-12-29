// SPDX-License-Identifier: LicenseRef-AGPL-3.0-only-OpenSSL
// Kept identical in both standalone host build contexts (checked in CI).
#pragma once

#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <functional>
#include <memory>
#include <mutex>
#include <system_error>
#include <thread>
#include <vector>

namespace soulsync_stream {

struct Frame {
    uint64_t number;
    uint32_t pts;
    bool hevc;
    bool whole;
    std::vector<uint8_t> data;
    std::chrono::steady_clock::time_point queued = std::chrono::steady_clock::now();
};

// Only a viewer has this queue. Never drop a reference picture and continue
// sending dependent frames. Resume at the next IDR. The upstream keyframe
// gate coalesces requests from multiple viewers.
class ViewerQueue {
public:
    using Item = std::shared_ptr<const Frame>;
    static constexpr size_t kBytes = 8u << 20;
    static constexpr size_t kFrames = 3;
    static constexpr auto kMaxAge = std::chrono::milliseconds(50);
    // each fresh keyframe is one big picture for the player too. a spectator
    // whose link never keeps up may cost them one every two seconds, no more
    static constexpr auto kAskEvery = std::chrono::seconds(2);

    ~ViewerQueue() { stop(); }

    // start/stop run on the control thread. One worker per active spectator.
    template <typename Send>
    bool start(Send send, std::function<void()> refresh = {}) {
        stop();
        {
            std::lock_guard<std::mutex> lock(mu_);
            stopped_ = asked_ = false;
        }
        try {
            worker_ = std::thread([this, send, refresh] {
                for (;;) {
                    Item item;
                    bool ask = false;
                    {
                        std::unique_lock<std::mutex> lock(mu_);
                        ready_.wait(lock, [this] { return stopped_ || !queue_.empty(); });
                        if (stopped_) return;
                        // A blocked send can age the remaining pictures
                        // even if nothing else arrived to trigger push().
                        if (std::chrono::steady_clock::now() - queue_.front()->queued > kMaxAge) {
                            clear();
                            waiting_ = true;
                            ask = may_ask();
                        } else {
                            item = std::move(queue_.front());
                            queue_.pop_front();
                            bytes_ -= item->data.size();
                        }
                    }
                    if (item) send(*item);
                    else if (ask && refresh) refresh();
                }
            });
        } catch (const std::system_error &) {
            stop();
            return false;
        }
        return true;
    }

    void stop() {
        {
            std::lock_guard<std::mutex> lock(mu_);
            stopped_ = true;
            clear();
        }
        ready_.notify_one();
        if (worker_.joinable()) worker_.join();
    }

    // true asks the producer for one fresh keyframe.
    bool push(const Item &frame) {
        std::lock_guard<std::mutex> lock(mu_);
        if (stopped_) return false;
        if (frame->whole) {
            clear();
        } else if (waiting_) {
            return may_ask();
        }
        if (queue_.size() >= kFrames || frame->data.size() > kBytes - bytes_ ||
            (!queue_.empty() && frame->queued - queue_.front()->queued > kMaxAge)) {
            clear();
            waiting_ = true;
            return may_ask();
        }
        queue_.push_back(frame);
        bytes_ += frame->data.size();
        ready_.notify_one();
        return false;
    }

private:
    bool may_ask() {
        const auto now = std::chrono::steady_clock::now();
        if (asked_ && now - asked_at_ < kAskEvery) return false;
        asked_ = true;
        asked_at_ = now;
        return true;
    }
    void clear() {
        queue_.clear();
        bytes_ = 0;
        waiting_ = false;
    }
    std::mutex mu_;
    std::condition_variable ready_;
    std::thread worker_;
    std::deque<Item> queue_;
    size_t bytes_ = 0;
    bool stopped_ = true;
    bool waiting_ = false;
    bool asked_ = false;
    std::chrono::steady_clock::time_point asked_at_{};
};

} // namespace soulsync_stream
