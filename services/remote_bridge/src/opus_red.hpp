/* Each sound packet with the one before it, for a network that drops some.
 *
 * Sound has no time for a resend: by the time a lost packet is asked for and
 * sent again, it should have been heard. So every packet carries the previous
 * one too (RFC 2198, "red"), which every browser that offers it plays from by
 * itself. A lost packet is then only heard when two in a row are. It costs
 * about 100 kbps, next to a picture of 10 Mbps and more; a link too slow for
 * that (`twice` false) gets each packet once.
 *
 * The same file is in services/emu_host/src and services/remote_bridge/src
 * (tests/games/test_games_host_install.py holds them equal): each is built
 * from its own folder alone.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

namespace soulsync {

class OpusRed {
public:
    /** one packet to send: `stamp` is its place on the 48 kHz clock */
    const std::vector<uint8_t> &pack(const uint8_t *data, size_t size, uint32_t stamp, uint8_t opus_pt,
                                     bool twice = true) {
        out_.clear();
        const uint32_t back = stamp - last_stamp_;
        // the header has 14 bits for how far back it was and 10 for its size
        if (twice && !last_.empty() && back > 0 && back < (1u << 14) && last_.size() < (1u << 10)) {
            out_.push_back(static_cast<uint8_t>(0x80u | opus_pt));
            out_.push_back(static_cast<uint8_t>(back >> 6));
            out_.push_back(static_cast<uint8_t>((back & 0x3Fu) << 2 | last_.size() >> 8));
            out_.push_back(static_cast<uint8_t>(last_.size() & 0xFFu));
            out_.push_back(static_cast<uint8_t>(opus_pt & 0x7Fu));
            out_.insert(out_.end(), last_.begin(), last_.end());
        } else {
            out_.push_back(static_cast<uint8_t>(opus_pt & 0x7Fu));
        }
        out_.insert(out_.end(), data, data + size);
        last_.assign(data, data + size);
        last_stamp_ = stamp;
        return out_;
    }

    void reset() { last_.clear(); }

private:
    std::vector<uint8_t> out_;
    std::vector<uint8_t> last_;
    uint32_t last_stamp_ = 0;
};

}  // namespace soulsync
