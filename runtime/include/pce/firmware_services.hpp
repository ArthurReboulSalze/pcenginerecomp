#pragma once
#include "pce/runtime.hpp"
#include <array>
#include <map>
#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace pce {
// Opt-in System Card routine replacements. Each service reproduces the
// observable effect of one jump-table entry of the Super System Card 3.0 as the
// guest sees it: registers, flags, MPRs and the MPR latch, every bus write in
// order (stack bytes included), and the cycles the routine retires.
//
// A service is selected only at logical PC $E000-$E0FF with MPR7 = $00. Its
// entry requires MPR0 = $FF and MPR1 = $F8, the System Card's own zero-page and
// stack mapping; any other entry state stops with a Fault instead of guessing.
// Unlisted entry points are never intercepted. Services are host-selected
// package configuration, like the execution policy; they are not guest state.
enum class FirmwareService : std::uint8_t {
    ex_getver, ex_setvec, ex_bgoff, ex_spron, ex_dspon, ex_dspoff, ex_binbcd, ma_mul8u,
    ex_scrsiz, ex_dotmod, ex_imode, ex_vmode, ex_hmode, ex_rcron, ex_rcroff, ex_irqon,
    ex_setrcr, ex_setred, ex_setwrt, ex_sprdma, ex_satclr, ex_sprput, ex_scrmod, ex_colorcmd, ma_div16u, ex_joysns, bm_free, bm_read, bm_write, bm_files, cd_fade, ad_stop, ad_stat, ad_read, cd_read, ad_trans, ad_cplay, cd_base, cd_play, ex_vsync, irq_vdc, irq_timer, irq_cd, psg_bios, ex_getfnt,
};
inline constexpr unsigned firmware_service_count=45;

// Card data (#129): the Super System Card 3.0 banks the replacements still read
// as data, so a run needs the BIOS only at build time. Bank 0 holds the
// interrupt vectors and the small tables (pad masks $E51D, the ex_getfnt row
// table $F297, ex_colorcmd's read stub $E5F0, the version bytes $FEDB); bank 2
// the PSG driver's tables; banks 8-31 the 16x16 (from bank 8) and 12x12 (from
// bank 24) fonts. The highest glyphs run past the 256 KiB card into its mirror
// at banks $20-$26, which reads banks 0-6, so those are included too; only
// bank 7 is never read as data. The asset is these banks in this order,
// extracted from the player's own BIOS (pcerecomp.card_data); no card byte is
// part of the toolkit.
inline constexpr std::array<std::uint8_t,31> card_data_banks{
    0,1,2,3,4,5,6,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31};
inline constexpr std::size_t card_data_size=card_data_banks.size()*8192;
// Maps card data in place of the BIOS: the listed banks as card ROM, every
// other card bank unmapped, and card code refused (Bus::card_data_only).
void load_card_data(Bus&,const std::vector<std::uint8_t>& data);
struct FirmwareServiceInfo { const char* name; std::uint16_t entry; };
const FirmwareServiceInfo& firmware_service_info(FirmwareService);
std::optional<FirmwareService> firmware_service_named(std::string_view);

// One software data access while a log is attached (opcode fetches excluded).
struct FirmwareAccess {
    std::uint64_t ticks=0;
    bool write=false, fixed_vdc=false;
    std::uint16_t logical=0;
    std::uint32_t physical=0;
    std::uint8_t value=0;
    bool operator==(const FirmwareAccess&) const=default;
};
// One active log per execution thread; host peeks are never recorded.
void attach_firmware_log(Bus&,Cpu&,std::vector<FirmwareAccess>*) noexcept;
void detach_firmware_log() noexcept;

// A resumable routine that stopped at an instruction boundary to take an
// interrupt, exactly where the real card would. The handler's RTI returns to
// this card PC with this stack pointer, and the replacement continues there.
struct FirmwareSuspension {
    FirmwareService service{};
    std::uint16_t pc=0;
    std::uint8_t sp=0;
    std::uint8_t depth=0;  // Card subroutine calls still open (JSR/BSR not yet returned).
    bool operator==(const FirmwareSuspension&) const=default;
};

class FirmwareServices {
public:
    void enable(FirmwareService service) {enabled_[index(service)]=true;}
    bool enabled(FirmwareService service) const {return enabled_[index(service)];}
    bool any() const;
    // The enabled service whose jump-table entry this CPU state is at, or a
    // suspended resumable routine whose handler has just returned here.
    std::optional<FirmwareService> entered(const Cpu&) const;
    // Perform one call in place of the real routine, ending at its caller, or
    // at a suspension when a resumable routine must take an interrupt.
    // Each run is one service retirement: no native or interpreted step.
    void replace(FirmwareService,Bus&,Cpu&);
    std::uint64_t calls(FirmwareService service) const {return calls_[index(service)];}
    // Host state, not serialized: after a checkpoint restore mid-suspension the
    // RTI lands on the card PC and the real routine (BIOS present) finishes.
    const std::vector<FirmwareSuspension>& suspensions() const {return suspensions_;}
    void drop_suspensions(std::size_t keep) {if(suspensions_.size()>keep)suspensions_.resize(keep);}
    std::uint64_t suspended() const {return suspended_;}
    std::uint64_t called_out() const {return called_out_;}
    // Coverage (#89): count an entry into a System Card routine that this run
    // did not declare. That means a jump-table slot ($E000-$E0FF, every three
    // bytes, holding JMP abs) or a modelled routine or handler entry, under
    // MPR7 = $00. With the BIOS present the real routine runs; with card data
    // it stops. Either way the report names what the declared set misses.
    void note_unreplaced(const Bus&,const Cpu&);
    const std::map<std::uint16_t,std::uint64_t>& unreplaced() const {return unreplaced_;}
    std::string unreplaced_json() const;
    std::string status_json() const;
private:
    static unsigned index(FirmwareService service) {return static_cast<unsigned>(service);}
    std::array<bool,firmware_service_count> enabled_{};
    std::array<std::uint64_t,firmware_service_count> calls_{};
    std::vector<FirmwareSuspension> suspensions_;
    std::uint64_t suspended_=0, called_out_=0;
    std::map<std::uint16_t,std::uint64_t> unreplaced_;
};

// Call-by-call comparison against the real System Card. begin() is called at an
// instruction boundary before the step, after() after it. Between them the real
// routine runs through the ordinary host loop, so every host boundary hook still
// fires. When the routine returns to its caller, after() rewinds to the entry,
// runs the replacement, compares, and restores the real end state, so the run
// always continues on what the real firmware did.
struct FirmwareComparison {
    FirmwareService service{};
    std::string result; // matched, mismatched, interrupted, unreturned, called_out
    std::string difference;
    Cpu entry, real, replaced;
    std::vector<FirmwareAccess> real_accesses, replaced_accesses;
    std::uint64_t real_steps=0, sequence=0;
};
class FirmwareVerifier {
public:
    // A CD routine can wait through a multi-second seek: 20M steps covers that.
    explicit FirmwareVerifier(FirmwareServices& services,std::uint64_t max_steps=20000000)
        : services_(services),max_steps_(max_steps) {}
    ~FirmwareVerifier();
    FirmwareVerifier(const FirmwareVerifier&)=delete;
    FirmwareVerifier& operator=(const FirmwareVerifier&)=delete;
    void begin(Bus&,Cpu&);
    std::optional<FirmwareComparison> after(Bus&,Cpu&);
    bool active() const {return active_.has_value();}
    std::string status_json() const;
private:
    struct Active {
        FirmwareComparison comparison;
        std::vector<std::uint8_t> start;
        std::uint16_t return_pc=0;
        std::uint8_t return_sp=0;
        std::uint64_t irq_entries=0;
    };
    FirmwareServices& services_;
    std::uint64_t max_steps_=0, sequence_=0;
    std::optional<Active> active_;
    std::array<std::array<std::uint64_t,5>,firmware_service_count> outcomes_{};
};
std::string firmware_comparison_json(const FirmwareComparison&);
}
