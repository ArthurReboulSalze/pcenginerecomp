#pragma once
#include <array>
#include <cstdint>
#include <span>
#include <string>
#include <vector>

namespace pce {
// A boot state (#129): the machine as the real System Card handed over to the
// game, captured once at build time with the BIOS, then the start of every run
// on card data instead of the card. The core is encode_boot_state's (no ROM
// bytes). The header binds the BIOS it booted from, the card data derived from
// that BIOS, and the disc.
struct BootStateHeader {
    std::string bios_sha256, card_data_sha256, disc_sha256;  // Disc empty without one.
    std::uint16_t pc=0;
    std::array<std::uint8_t,8> mpr{};
    std::uint64_t ticks=0;
};
struct BootStateFile {
    BootStateHeader header;
    std::vector<std::uint8_t> core;
};
// Writes a new file (never replaces one); the last 64 bytes are the SHA-256 of
// everything before them.
void write_boot_state(const std::string& new_path,const BootStateHeader&,std::span<const std::uint8_t> core);
BootStateFile read_boot_state(const std::string& path);
// The SHA-256 of the card data (card_data_banks, in order) a 256 KiB BIOS gives.
std::string card_data_sha256(std::span<const std::uint8_t> bios);
} // namespace pce
