#pragma once
#include "pce/runtime.hpp"
#include <cstdint>
#include <functional>
#include <optional>
#include <span>
#include <string>
#include <vector>

namespace pce {
// Consumer-declared cheats (#148): RAM writes at frame boundaries, applied by
// the host between completed guest frames. Cheats are presentation-side
// choices of a player, never qualification evidence: a run with cheats says so
// in its report, and its checkpoints bind the cheat set, so a run without the
// same cheats refuses them.
//
// A cheat is "NAME,MODE,ADDRESS,VALUE":
//   NAME     1-32 of A-Z a-z 0-9 _ -
//   MODE     freeze (every frame boundary) or once (the first boundary after
//            boot or a checkpoint restore)
//   ADDRESS  physical address, hex
//   VALUE    1-4 bytes in memory order as hex digits (2D07 writes $2D then $07),
//            or from:SOURCE:N to copy N (1-4) bytes from another physical
//            address (for example HP from max HP)
// Every target and source byte must be in RAM: ROM, I/O, BRAM and unmapped
// banks are refused when the cheats are bound to the machine.
struct CheatSpec {
    std::string name;
    bool freeze=true;
    std::uint32_t address=0;
    std::vector<std::uint8_t> bytes;        // Empty when copying.
    std::optional<std::uint32_t> source;    // Copy source, if any.
    unsigned size=0;
};
CheatSpec parse_cheat(const std::string& text);

// Writes guest RAM the way the development server does: RAM banks only, all
// bytes checked before any is written, and every changed bank's (and alias's)
// generation advanced so native code guards see the change. Returns the
// number of bytes that changed.
std::uint64_t write_guest_ram(Bus&,std::uint32_t address,std::span<const std::uint8_t> data);

class Cheats {
public:
    static constexpr unsigned max_cheats=32;
    void add(CheatSpec);
    bool empty() const {return cheats_.empty();}
    // Check every target and source against the configured machine.
    void bind(const Bus&) const;
    // At a completed frame boundary: apply freeze cheats, and once cheats not
    // yet applied since boot or restore. `write` performs one guest write and
    // returns the bytes it changed.
    void frame_boundary(Bus&,const std::function<std::uint64_t(std::uint32_t,std::span<const std::uint8_t>)>& write);
    void restored() {for(auto& c:cheats_)c.applied=false;}
    // A stable text of the whole set, for the checkpoint identity.
    std::string identity() const;
    // {"name":{"mode":...,"writes":N,"bytes_changed":M},...}
    std::string status_json() const;
private:
    struct Entry {CheatSpec spec;std::uint64_t writes=0,changed=0;bool applied=false;};
    std::vector<Entry> cheats_;
};
} // namespace pce
