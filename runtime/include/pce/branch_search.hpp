#pragma once
#include "pce/checkpoint.hpp"
#include <functional>
#include <chrono>
#include <string>
#include <unordered_set>

namespace pce {
// Input-only, process-local diagnostic evaluation. This does not adopt a clone
// into the live host or qualify a route as native/whole-game coverage.
// One executed source identity: logical PC, all eight MPR bytes and the exact
// encoded instruction bytes, as code capture records them.
struct BranchIdentity {
    std::uint16_t pc=0; std::array<std::uint8_t,8> mpr{}; std::array<std::uint8_t,7> data{}; std::uint8_t length=0;
    bool operator==(const BranchIdentity&) const = default;
};
struct BranchIdentityHash {
    std::size_t operator()(const BranchIdentity& key) const noexcept {
        std::size_t value=key.pc^(std::size_t(key.length)<<16);
        for(auto byte:key.mpr)value=value*1099511628211ULL^byte;
        for(unsigned i=0;i<key.length;++i)value=value*1099511628211ULL^key.data[i];
        return value;
    }
};
using BranchIdentitySet = std::unordered_set<BranchIdentity,BranchIdentityHash>;
inline constexpr std::size_t max_branch_candidate_identities=65536;
struct BranchRun { std::uint32_t frames=0; std::array<std::uint16_t,5> buttons{}; };
struct BranchCandidate {
    std::vector<BranchRun> runs;
    // Zero inherits the whole operation wall bound for direct C++ callers.
    std::uint32_t max_wall_ms=0;
};
struct BranchObservation { std::uint32_t address=0; std::uint8_t width=1; };
enum class BranchCompare : std::uint8_t { equal, not_equal, less, less_equal, greater, greater_equal };
struct BranchPredicate { std::uint16_t observation=0; BranchCompare comparison=BranchCompare::equal; std::uint64_t value=0; };
struct BranchRequest {
    ExecutionPolicy policy=ExecutionPolicy::hybrid;
    std::vector<BranchCandidate> candidates;
    std::vector<BranchObservation> observations;
    // Each set is all-of; an empty goal never succeeds. Initial state is checked.
    std::vector<BranchPredicate> invariants, reject, terminal, goal;
    std::uint64_t max_steps=10000000, max_ticks=500000000;
    std::uint32_t max_frames=600, max_wall_ms=30000;
    std::uint32_t max_report_bytes=1048576;
    // Opt-in (PBR2): record each candidate's executed identities and count
    // those absent from the caller's known set.
    bool novelty=false;
};
enum class BranchStop { complete, goal, invariant, rejected, terminal, step_limit, tick_limit, wall_limit,
                        report_limit, skipped_frame, execution_failure, fault };
const char* branch_stop_name(BranchStop);
struct BranchSample {
    std::uint64_t frame=0, ticks=0;
    std::vector<std::uint64_t> values;
};
struct BranchOutcome {
    BranchStop stop=BranchStop::fault;
    std::string detail;
    std::uint64_t imported_native=0, imported_interpreted=0;
    std::uint64_t fresh_native=0, fresh_interpreted=0, fresh_guard_misses=0;
    std::uint64_t initial_ticks=0,initial_frame=0,fresh_ticks=0,advanced_frames=0;
    // Clone-only PCM drain at entry and each >=20000 guest ticks, at settled
    // instruction boundaries. Signed little-endian sample hash includes entry
    // pending PCM. Final pending PCM remains encoded in endpoint_core.
    std::uint64_t drained_pcm_frames=0, drained_pcm_hash=14695981039346656037ULL;
    std::vector<BranchSample> samples;
    std::vector<std::uint8_t> endpoint_core;
    // Novelty (only when requested): distinct identities this candidate retired,
    // how many were absent from the known set, and whether either count was
    // truncated at max_branch_candidate_identities. Unreadable fetches count
    // separately and never become identities.
    bool novelty_complete=true;
    std::uint64_t distinct_identities=0, novel_identities=0, unreadable_identities=0;
    std::vector<BranchIdentity> novel;
};
using BranchStep = std::function<Exit(Bus&,Cpu&,std::uint64_t,ExecutionPolicy)>;
// Dependency injection for deterministic clock-boundary tests. TCP always uses
// the default monotonic host clock and never accepts client-defined clocks.
using BranchClock = std::function<std::chrono::steady_clock::time_point()>;
BranchRequest decode_branch_request(std::span<const std::uint8_t>);
// Rejects malformed requests before running. Each candidate independently
// decodes the identical base; the configured Bus and original CORE are const.
std::vector<BranchOutcome> evaluate_branches(std::span<const std::uint8_t> base,
    const Bus& configured, const BranchRequest&, BranchStep step={},BranchClock clock={},
    const BranchIdentitySet* known=nullptr);
} // namespace pce
