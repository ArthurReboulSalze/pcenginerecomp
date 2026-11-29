#pragma once
#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace pce {
struct InputEvent {
    std::uint64_t ticks=0;
    std::array<std::uint16_t,5> buttons{};
};
// Bounded host snapshots, not a save state or a change to guest sampling rules.
// PCE_INPUT 1: 256 events / 16 KiB. PCE_INPUT 2: 65536 events / 4 MiB.
// First meaningful header selects the profile within the first 16 KiB.
// Both contain ticks and five active-high 12-bit masks; no sampling rule changes.
std::vector<InputEvent> read_input_script(const std::string& path);
} // namespace pce
