#pragma once
#include "pce/video.hpp"
#include <array>
#include <cstdint>
#include <memory>

namespace pce {
struct Vdc;
struct Vce;
struct CheckpointAccess;

// Read-only video state as the VDC/VCE displayed one completed frame, for port
// renderers and development checks. Host diagnostics, never guest state: it is
// not serialized, and after a checkpoint restore it is absent until the next
// complete frame. line_scroll holds the BXR/BYR each displayed line used.
//
// VRAM, registers and SAT are latched as the frame's first displayed line
// begins, palette and VCE control at that line's first dot: the VBlank before
// completion already holds the next frame's uploads. A frame with no displayed
// line keeps the completion values. The two change counts cover the first
// displayed line through the end of the last one; zero means every displayed
// line used exactly the latched VRAM (or colours).
struct FrameVideoState {
    bool valid=false; // Set only when a completed frame is latched.
    std::uint64_t sequence=0;
    std::array<std::uint16_t,32768> vram{};
    std::array<std::uint16_t,512> palette{};
    std::uint8_t vce_control=0;
    std::array<std::uint16_t,20> vdc_registers{};
    std::array<std::uint16_t,256> satb{};
    std::array<std::uint16_t,512> line_scroll_x{}, line_scroll_y{};
    std::array<bool,512> line_displayed{};
    std::uint64_t vram_changes_displayed=0;   // VRAM words changed (CPU and DMA)
    std::uint64_t color_changes_displayed=0;  // Palette entries or VCE control changed
};

// Guest-clock video output. Publication never advances the guest and host reads
// never consume a frame. A returned reference stays valid until next publication.
// Two bounded RGB buffers and a single index line; no retained frame history.
class VideoOutput {
public:
    bool enabled=false;
    void enable(const Vdc&);
    void reset_latches(const Vdc&);
    const VideoFrame& completed() const { return front_; }
    std::uint64_t sequence() const { return sequence_; }
    std::uint64_t completed_ticks() const { return completed_ticks_; }
    std::uint64_t lines_rendered() const { return lines_rendered_; }
    std::uint64_t pixels_rendered() const { return pixels_rendered_; }
    // Opt-in frame-state latch (port renderers); off by default and free when off.
    void capture_state(bool on);
    bool capturing() const { return state_back_!=nullptr; }
    // The state of the latest completed frame, or nullptr before one completes.
    const FrameVideoState* state() const {
        return state_front_ && state_front_->valid && state_front_->sequence==sequence_ ? state_front_.get():nullptr;
    }
    // Raster/VDC integration, not host presentation entry points.
    void register_write(const Vdc&, unsigned index, bool high);
    void latch_y(const Vdc&);
    void latch_x(const Vdc&);
    void latch_mode(const Vdc&);
    void increment_y();
    void horizontal_start(const Vdc&);
    void begin_line(Vdc&);
    void pixel(const Vdc&, const Vce&);
    void end_line(const Vdc&, const Vce*);
    void frame_boundary(const Vdc&, const Vce* palette=nullptr);
private:
    friend struct CheckpointAccess;
    VideoFrame front_, back_;
    std::array<std::uint16_t,1024> indices_{};
    std::uint64_t sequence_=0, completed_ticks_=0, lines_rendered_=0, pixels_rendered_=0;
    unsigned x_=0, row_=0, line_width_=0;
    std::uint16_t scroll_x_=0, scroll_y_=0, counter_y_=0, control_=0, mode_=0;
    bool y_pending_=false, increment_=false, burst_=true, active_=false;
    // Guest latch history, retained even when framebuffer output is disabled.
    int latch_x_clock_=-1, latch_y_clock_=-1, byr_lsb_write_clock_=-1;
    bool bxr_written_before_latch_=false;
    std::unique_ptr<FrameVideoState> state_front_, state_back_;
    // This frame's first-displayed-line latch, and the change counters'
    // values there and at the end of the latest displayed line.
    bool latched_=false, colors_pending_=false;
    std::uint64_t vram_mark_=0, vram_last_=0, color_mark_=0, color_last_=0;
    bool in_latch_window(const Vdc&, int clock) const;
    void reload_y(const Vdc&);
    void prepare_frame(const Vdc&);
};
} // namespace pce
