#pragma once
#include "pce/runtime.hpp"
#include <memory>
#include <span>
#include <vector>

namespace pce {
// Versioned developer state, not a portable game-save or emulator-state API.
// Caller must bind the enclosing file to exact binary/module/media identities.
struct MachineCheckpoint {
    Cpu cpu;
    Bus bus;
};
std::vector<std::uint8_t> encode_checkpoint(const Bus&,const Cpu&);
// Configured is an independently initialized machine with the checked source
// media attached. Its read-only provider is reused; no provider state is dumped.
std::unique_ptr<MachineCheckpoint> decode_checkpoint(std::span<const std::uint8_t>,const Bus& configured);
// All decoding, allocation and validation finish before either live object is
// changed. Commit consists only of nonthrowing moves.
void restore_checkpoint(Bus&,Cpu&,std::span<const std::uint8_t>);
// Boot state (#129): the CORE of a machine that booted from the real System
// Card, with every ROM bank zeroed so no card byte is stored. Encoding zeroes
// the ROM banks in place and puts them back before returning.
std::vector<std::uint8_t> encode_boot_state(Bus&,const Cpu&);
// Restores a boot state onto a configured machine whose card banks hold the
// card data (Bus::card_data_only, absent banks unmapped) or the BIOS. ROM bytes
// and the card-bank layout come from the configured machine; the stored ROM
// must be zero. Everything else is validated as for an ordinary restore.
void restore_boot_state(Bus&,Cpu&,std::span<const std::uint8_t>);
} // namespace pce
