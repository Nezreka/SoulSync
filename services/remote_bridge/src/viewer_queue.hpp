// SPDX-License-Identifier: LicenseRef-AGPL-3.0-only-OpenSSL
// Kept identical in both standalone host build contexts (checked in CI).
#pragma once

#include <array>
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
    std::array<uint64_t, 4> seqs{};
};

// One budget per spectator offer, shared by RTCP loss reports and queue
// overruns. The upstream keyframe gate still coalesces across spectators.
class RefreshGate {
    using Clock = std::chrono::steady_clock;
    std::mutex mu_;
    Clock::time_point next_{};
    const std::chrono::milliseconds interval_;
public:
    explicit RefreshGate(std::chrono::milliseconds interval = std::chrono::seconds(2))
        : interval_(interval) {}
    bool allow(Clock::time_point now = Clock::now()) {
        std::lock_guard<std::mutex> lock(mu_);
        if (now < next_) return false;
        next_ = now + interval_;
        return true;
    }
};

// Co-op and spectator queues never continue a broken reference chain.
// Discard dependent pictures until a fresh IDR.
class ViewerQueue {
public:
    using Item = std::shared_ptr<const Frame>;
    static constexpr size_t kBytes = 8u << 20;
    static constexpr size_t kFrames = 3;
    static constexpr auto kMaxAge = std::chrono::milliseconds(50);

    ~ViewerQueue() { stop(); }

    // start/stop run on the control thread. One worker per active secondary peer.
    template <typename Send>
    bool start(Send send, std::function<void()> refresh = {},
               std::shared_ptr<RefreshGate> gate = std::make_shared<RefreshGate>()) {
        stop();
        {
            std::lock_guard<std::mutex> lock(mu_);
            stopped_ = false;
            gate_ = std::move(gate);
        }
        try {
            worker_ = std::thread([this, send, refresh]() mutable {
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
    bool may_ask() { return gate_->allow(); }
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
    std::shared_ptr<RefreshGate> gate_;
};


// A slow Opus send must not block the player or any other viewer.
// Sound stays independent of the video worker. Unlike video, Opus can
// resume at the newest packets without requesting a keyframe.
class ViewerAudio {
public:
    using Clock = std::chrono::steady_clock;
    struct Packet {
        uint32_t pts;
        std::vector<uint8_t> data;
        Clock::time_point queued = Clock::now();
    };
    using Item = std::shared_ptr<const Packet>;
    static constexpr size_t kPackets = 8;
    static constexpr size_t kMaxBytes = 16 * 1024;
    static constexpr auto kMaxAge = std::chrono::milliseconds(40);

    ~ViewerAudio() { stop(); }

    template<class Send>
    bool start(Send send) {
        stop();
        {
            std::lock_guard<std::mutex> lk(mu_);
            stopped_ = false;
        }
        try {
            worker_ = std::thread([this, send] {
                for (;;) {
                    Item packet;
                    {
                        std::unique_lock<std::mutex> lk(mu_);
                        ready_.wait(lk, [this] { return stopped_ || !queue_.empty(); });
                        if (stopped_) return;
                        packet = std::move(queue_.front());
                        queue_.pop_front();
                    }
                    if (Clock::now() - packet->queued <= kMaxAge) send(*packet);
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
            std::lock_guard<std::mutex> lk(mu_);
            stopped_ = true;
            queue_.clear();
        }
        ready_.notify_one();
        if (worker_.joinable()) worker_.join();
    }

    // Share the immutable payload across all spectators of this layout.
    void push(Item &shared, const uint8_t *data, size_t size, uint32_t pts) {
        if (!size || size > kMaxBytes) return;
        if (!shared) shared = std::make_shared<Packet>(Packet{pts, {data, data + size}});
        std::lock_guard<std::mutex> lk(mu_);
        if (stopped_) return;
        if (queue_.size() == kPackets) queue_.pop_front();
        queue_.push_back(shared);
        ready_.notify_one();
    }

private:
    std::mutex mu_;
    std::condition_variable ready_;
    std::thread worker_;
    std::deque<Item> queue_;
    bool stopped_ = true;
};

} // namespace soulsync_stream
