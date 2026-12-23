// the saves on disk (save_files.hpp): written whole, written in time, in order.
//   make test   (builds and runs it, no FFmpeg or libretro needed)
#include "../src/save_files.hpp"

#include <chrono>
#include <cstdio>
#include <iterator>

using namespace soulsync;
namespace fs = std::filesystem;

static int failures = 0;
#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #cond);    \
            ++failures;                                                        \
        }                                                                      \
    } while (0)

static std::vector<uint8_t> read_all(const fs::path &p) {
    std::ifstream f(p, std::ios::binary);
    return {std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>()};
}

static fs::path scratch() {
    const auto stamp = std::chrono::steady_clock::now().time_since_epoch().count();
    fs::path dir = fs::temp_directory_path() / ("soulsync-saves-" + std::to_string(stamp));
    fs::create_directories(dir);
    return dir;
}

static void a_save_is_written_whole(const fs::path &dir) {
    const std::vector<uint8_t> first(1000, 1), second(2000, 2);
    // a folder that isn't there yet, and a name no code page holds
    const fs::path target = dir / "new" / fs::u8path(u8"Pok\u00e9mon \u30dd\u30b1.srm");
    CHECK(write_file_whole(target.u8string(), first.data(), first.size()));
    CHECK(read_all(target) == first);
    CHECK(write_file_whole(target.u8string(), second.data(), second.size()));
    CHECK(read_all(target) == second);
    fs::path tmp = target;
    tmp += ".tmp";
    CHECK(!fs::exists(tmp));
}

static void a_failed_write_leaves_the_old_save(const fs::path &dir) {
    const std::vector<uint8_t> good(64, 7), next(64, 8);
    const fs::path target = dir / "kept.srm";
    CHECK(write_file_whole(target.u8string(), good.data(), good.size()));
    // the temporary file can't be opened (a folder has its name)
    fs::create_directories(dir / "kept.srm.tmp" / "in the way");
    std::string why;
    CHECK(!write_file_whole(target.u8string(), next.data(), next.size(), &why));
    CHECK(!why.empty());
    CHECK(read_all(target) == good);
#ifdef __linux__
    // a full disk: /dev/full takes the open and refuses the bytes
    const fs::path full = dir / "full.srm";
    CHECK(write_file_whole(full.u8string(), good.data(), good.size()));
    fs::create_symlink("/dev/full", dir / "full.srm.tmp");
    CHECK(!write_file_whole(full.u8string(), next.data(), next.size(), &why));
    CHECK(read_all(full) == good);
#endif
}

static void a_change_is_written_once_it_settles() {
    std::vector<uint8_t> ram(256, 0);
    SaveWatch w(2.0, 30.0);
    w.saved(ram.data(), ram.size());
    CHECK(!w.due(ram.data(), ram.size(), 0.0));
    CHECK(!w.due(ram.data(), ram.size(), 100.0));  // nothing changed: nothing to write
    ram[3] = 9;
    CHECK(!w.due(ram.data(), ram.size(), 101.0));  // the game may be half way through
    ram[4] = 9;
    CHECK(!w.due(ram.data(), ram.size(), 102.5));  // it was
    CHECK(!w.due(ram.data(), ram.size(), 104.0));
    CHECK(w.due(ram.data(), ram.size(), 104.6));   // still for 2 s: out it goes
    w.saved(ram.data(), ram.size());
    CHECK(!w.due(ram.data(), ram.size(), 105.0));
    CHECK(!w.due(ram.data(), ram.size(), 500.0));
}

static void a_save_that_never_holds_still_still_goes_out() {
    std::vector<uint8_t> ram(256, 0);
    SaveWatch w(2.0, 30.0);
    w.saved(ram.data(), ram.size());
    int written = 0;
    for (int t = 1; t <= 90; ++t) {  // a clock in the save memory, once a second
        ram[0] = static_cast<uint8_t>(t);
        if (w.due(ram.data(), ram.size(), t)) {
            written++;
            w.saved(ram.data(), ram.size());
        }
    }
    CHECK(written >= 2 && written <= 3);
}

static void a_change_back_is_nothing_to_write() {
    std::vector<uint8_t> ram(16, 0);
    SaveWatch w(2.0, 30.0);
    w.saved(ram.data(), ram.size());
    ram[0] = 1;
    CHECK(!w.due(ram.data(), ram.size(), 1.0));
    ram[0] = 0;
    CHECK(!w.due(ram.data(), ram.size(), 2.0));
    CHECK(!w.due(ram.data(), ram.size(), 60.0));
    // and the wait starts over with the next change, not from the first one
    ram[0] = 2;
    CHECK(!w.due(ram.data(), ram.size(), 61.0));
}

static void the_newest_save_wins(const fs::path &dir) {
    SaveWriter writer;
    const fs::path target = dir / "order.srm";
    for (int i = 1; i <= 50; ++i)
        writer.write(target.u8string(), std::vector<uint8_t>(4096, static_cast<uint8_t>(i)));
    writer.flush();
    CHECK(read_all(target) == std::vector<uint8_t>(4096, 50));
    CHECK(writer.error().empty());
    fs::create_directories(dir / "order.srm.tmp" / "in the way");
    writer.write(target.u8string(), std::vector<uint8_t>(4096, 51));
    writer.flush();
    CHECK(!writer.error().empty());
    CHECK(read_all(target) == std::vector<uint8_t>(4096, 50));
    fs::remove_all(dir / "order.srm.tmp");
    writer.write(target.u8string(), std::vector<uint8_t>(4096, 52));
    writer.stop();  // stopping writes what it was given first
    CHECK(read_all(target) == std::vector<uint8_t>(4096, 52));
}

int main() {
    const fs::path dir = scratch();
    a_save_is_written_whole(dir);
    a_failed_write_leaves_the_old_save(dir);
    a_change_is_written_once_it_settles();
    a_save_that_never_holds_still_still_goes_out();
    a_change_back_is_nothing_to_write();
    the_newest_save_wins(dir);
    std::error_code ec;
    fs::remove_all(dir, ec);
    if (failures) {
        std::fprintf(stderr, "%d check(s) failed\n", failures);
        return 1;
    }
    std::printf("save_files: all checks passed\n");
    return 0;
}
