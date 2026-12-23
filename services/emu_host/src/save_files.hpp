/* A game's saves on disk: written whole or not at all, and written while the
 * game is played, not only when it ends.
 *
 * No libretro, FFmpeg or WebRTC here: tests/save_files_test.cpp builds it alone.
 */
#pragma once

#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <string>
#include <system_error>
#include <thread>
#include <utility>
#include <vector>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <fcntl.h>
#include <unistd.h>
#endif

namespace soulsync {

// what a write puts on the disk is on the disk: a power cut right after a
// rename otherwise leaves the new name with none of the new bytes
inline bool sync_file(const std::filesystem::path &path) {
#ifdef _WIN32
    HANDLE h = CreateFileW(path.wstring().c_str(), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                           nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    const bool ok = FlushFileBuffers(h) != 0;
    CloseHandle(h);
    return ok;
#else
    int fd = ::open(path.c_str(), O_WRONLY | O_CLOEXEC);
    if (fd < 0) return false;
    const bool ok = ::fsync(fd) == 0;
    ::close(fd);
    return ok;
#endif
}

// `path` holds either all of the new bytes or exactly what it held before: a
// full disk used to leave the first half of a save under the good save's name
inline bool write_file_whole(const std::string &path, const void *data, size_t size, std::string *error = nullptr) {
    namespace fs = std::filesystem;
    auto fail = [&](const std::string &why) {
        if (error) *error = why;
        return false;
    };
    if (path.empty()) return fail("no path");
    const fs::path target = fs::u8path(path);
    const fs::path tmp = fs::u8path(path + ".tmp");
    std::error_code ec;
    if (target.has_parent_path()) fs::create_directories(target.parent_path(), ec);
    {
        std::ofstream f(tmp, std::ios::binary | std::ios::trunc);
        if (!f) return fail("can't open the file to write");
        f.write(static_cast<const char *>(data), static_cast<std::streamsize>(size));
        f.flush();
        const bool wrote = static_cast<bool>(f);
        f.close();
        if (!wrote || f.fail()) {
            fs::remove(tmp, ec);
            return fail("the disk didn't take the whole file (is it full?)");
        }
    }
    const auto on_disk = fs::file_size(tmp, ec);
    if (ec || on_disk != size) {
        std::error_code ignored;
        fs::remove(tmp, ignored);
        return fail("the disk didn't take the whole file (is it full?)");
    }
    sync_file(tmp);  // not every file system can: the size check above still holds
    fs::rename(tmp, target, ec);
    if (ec) {
        const std::string why = ec.message();
        fs::remove(tmp, ec);
        return fail(why);
    }
    return true;
}

/**
 * When a game's battery save is worth writing. It was only written on a pause
 * or at the end, so a crash, a power cut or a server restart lost every
 * in-game save of the session.
 *
 * A game writes its save over several frames: a change waits until the bytes
 * hold still for `settle` seconds, so half a save never goes out. A game that
 * keeps a clock in its save memory never holds still: that one is written
 * every `longest` seconds.
 */
class SaveWatch {
public:
    explicit SaveWatch(double settle = 2.0, double longest = 30.0) : settle_(settle), longest_(longest) {}

    // what's on the disk now (the save just loaded, or just written)
    void saved(const uint8_t *data, size_t size) {
        saved_.assign(data, data + size);
        seen_ = saved_;
        waiting_ = false;
    }

    // `now` in seconds. true: write it (the caller says saved() once it has)
    bool due(const uint8_t *data, size_t size, double now) {
        if (!data || size == 0) return false;
        const bool same_as_seen = seen_.size() == size && std::memcmp(seen_.data(), data, size) == 0;
        if (!same_as_seen) {
            seen_.assign(data, data + size);
            changed_at_ = now;
        }
        if (saved_.size() == size && std::memcmp(saved_.data(), data, size) == 0) {
            waiting_ = false;
            return false;
        }
        if (!waiting_) {
            waiting_ = true;
            since_ = now;
        }
        return now - changed_at_ >= settle_ || now - since_ >= longest_;
    }

private:
    double settle_;
    double longest_;
    std::vector<uint8_t> saved_;
    std::vector<uint8_t> seen_;
    double changed_at_ = 0.0;
    double since_ = 0.0;
    bool waiting_ = false;
};

/**
 * Writes save files off the emulation thread (a disk can take 100 ms; a frame
 * has 16). Files go out in the order they're given. flush() waits for all of
 * them, so the last save of a session is never overtaken by an older one.
 */
class SaveWriter {
public:
    ~SaveWriter() { stop(); }

    void write(std::string path, std::vector<uint8_t> bytes) {
        std::lock_guard<std::mutex> lk(mu_);
        // one still waiting for the same file is out of date
        for (auto &j : jobs_) {
            if (j.path == path) {
                j.bytes = std::move(bytes);
                return;
            }
        }
        jobs_.push_back({std::move(path), std::move(bytes)});
        if (!worker_.joinable()) {
            stopping_ = false;
            worker_ = std::thread([this]() { run(); });
        }
        cv_.notify_all();
    }

    // everything given so far is on the disk, or has failed (failures())
    void flush() {
        std::unique_lock<std::mutex> lk(mu_);
        idle_.wait(lk, [this]() { return jobs_.empty() && !busy_; });
    }

    void stop() {
        {
            std::lock_guard<std::mutex> lk(mu_);
            stopping_ = true;
        }
        cv_.notify_all();
        if (worker_.joinable()) worker_.join();
    }

    uint64_t written() const {
        std::lock_guard<std::mutex> lk(mu_);
        return written_;
    }
    // the last write that failed, in words; empty once one works again
    std::string error() const {
        std::lock_guard<std::mutex> lk(mu_);
        return error_;
    }

private:
    struct Job {
        std::string path;
        std::vector<uint8_t> bytes;
    };

    void run() {
        std::unique_lock<std::mutex> lk(mu_);
        while (true) {
            cv_.wait(lk, [this]() { return stopping_ || !jobs_.empty(); });
            if (jobs_.empty()) return;  // stopping, and everything's written
            Job job = std::move(jobs_.front());
            jobs_.pop_front();
            busy_ = true;
            lk.unlock();
            std::string why;
            const bool ok = write_file_whole(job.path, job.bytes.data(), job.bytes.size(), &why);
            if (!ok) std::fprintf(stderr, "emu-host: couldn't write a save (%s): %s\n", job.path.c_str(), why.c_str());
            lk.lock();
            busy_ = false;
            if (ok) {
                written_++;
                error_.clear();
            } else {
                error_ = why;
            }
            if (jobs_.empty()) idle_.notify_all();
        }
    }

    mutable std::mutex mu_;
    std::condition_variable cv_;
    std::condition_variable idle_;
    std::deque<Job> jobs_;
    std::thread worker_;
    bool stopping_ = false;
    bool busy_ = false;
    uint64_t written_ = 0;
    std::string error_;
};

}  // namespace soulsync
