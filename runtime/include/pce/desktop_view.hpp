#pragma once
#include "pce/desktop.hpp"
#include "pce/runtime.hpp"
#include <algorithm>
#include <array>
#include <cerrno>
#include <cstring>
#include <cstdlib>
#include <filesystem>
#include <map>
#include <optional>
#include <string>
#include <string_view>

namespace pce {
enum class PortView { four_three, sixteen_nine, twenty_one_nine, adaptive };

// Player-chosen renderer settings (#155). The consumer descriptor declares
// them under [port_renderer]; prepare_launch validates the choice against that
// declaration and passes every declared integer setting (defaults filled in) as
// --port-setting NAME=INTEGER and each chosen file as --port-file NAME=PATH.
// Host-only: settings never reach guest state, checkpoints or identities.
struct PortSettings {
    static constexpr std::size_t max_settings=32, max_files=16;
    std::map<std::string,std::int64_t,std::less<>> values;
    std::map<std::string,std::string,std::less<>> files;

    static bool valid_name(std::string_view name) {
        if(name.empty() || name.size()>32 || name[0]<'a' || name[0]>'z')return false;
        return std::all_of(name.begin(),name.end(),[](char c){return (c>='a' && c<='z') || (c>='0' && c<='9') || c=='_';});
    }
    void add_setting(std::string_view argument) {
        const auto [name,text]=split(argument,"--port-setting requires NAME=INTEGER");
        if(values.size()==max_settings)throw Fault("--port-setting allows at most 32 settings");
        if(text.empty() || text.size()>20 || (text[0]=='+'))throw Fault("--port-setting requires NAME=INTEGER");
        const std::string digits(text);
        char* end=nullptr;errno=0;
        const long long value=std::strtoll(digits.c_str(),&end,10);
        if(errno || end!=digits.c_str()+digits.size() || std::to_string(value)!=digits)
            throw Fault("--port-setting requires a canonical 64-bit integer: "+std::string(name));
        if(!values.emplace(std::string(name),value).second)throw Fault("duplicate --port-setting "+std::string(name));
    }
    void add_file(std::string_view argument) {
        const auto [name,path]=split(argument,"--port-file requires NAME=PATH");
        if(files.size()==max_files)throw Fault("--port-file allows at most 16 files");
        std::error_code error;
        if(path.empty() || !std::filesystem::is_regular_file(std::filesystem::path(std::string(path)),error))
            throw Fault("--port-file "+std::string(name)+" is not an existing file");
        if(!files.emplace(std::string(name),std::string(path)).second)throw Fault("duplicate --port-file "+std::string(name));
    }
    bool empty() const { return values.empty() && files.empty(); }

private:
    static std::pair<std::string_view,std::string_view> split(std::string_view argument, const char* usage) {
        const auto equals=argument.find('=');
        if(equals==std::string_view::npos)throw Fault(usage);
        const auto name=argument.substr(0,equals);
        if(!valid_name(name))throw Fault(std::string(usage)+": NAME is 1-32 of a-z, 0-9, _ starting with a letter");
        return {name,argument.substr(equals+1)};
    }
};

// A completed guest frame kept for display-paced presents (#154): its RGB, the
// video state latched for it, and a copy of every RAM bank as it completed.
// A present between two frames happens while the next frame is emulating, so
// live memory would be ahead of both; the snapshot is what each frame saw.
struct FrameSnapshot {
    VideoFrame guest;
    FrameVideoState state;
    bool has_state=false;
    std::uint64_t sequence=0, completed_ticks=0, epoch=0;
    std::array<std::int16_t,256> ram_slot{};  // RAM copy index per 8 KiB bank, or -1
    std::vector<std::uint8_t> ram;

    void capture(const Bus& bus, std::uint64_t presentation_epoch) {
        const auto& video=bus.vdc.video;
        guest.width=video.completed().width;guest.height=video.completed().height;
        guest.rgb.assign(video.completed().rgb.begin(),video.completed().rgb.end());
        const auto* latched=video.state();
        has_state=latched && latched->sequence==video.sequence();
        if(has_state)state=*latched;
        sequence=video.sequence();completed_ticks=video.completed_ticks();epoch=presentation_epoch;
        std::size_t banks=0;
        for(unsigned bank=0;bank<256;++bank) {
            const std::uint32_t base=bank<<13;
            const bool arcade=bus.arcade_card && base>=0x80000 && base<0x88000;
            const bool ram_bank=bus.kind[bank]==BankKind::ram && !arcade && bus.backing_address(base)+0x2000<=bus.bytes->size();
            ram_slot[bank]=ram_bank ? static_cast<std::int16_t>(banks++):-1;
        }
        ram.resize(banks*0x2000);
        for(unsigned bank=0;bank<256;++bank)
            if(ram_slot[bank]>=0)
                std::memcpy(ram.data()+std::size_t(ram_slot[bank])*0x2000,bus.bytes->data()+bus.backing_address(bank<<13),0x2000);
    }
};

// Valid for the duration of the renderer call. Inspection never clocks a
// device or performs guest I/O, including when an address is unmapped.
class DesktopFrameInput {
public:
    DesktopFrameInput(const Bus& bus, PortView requested_view, DesktopExtent output={}, std::uint64_t epoch=0, std::uint64_t ticks=0,
                      const PortSettings* settings=nullptr)
        : guest(bus.vdc.video.completed()), sequence(bus.vdc.video.sequence()), view(requested_view),
          drawable(output), presentation_epoch(epoch), guest_ticks(ticks),
          completed_ticks(bus.vdc.video.completed_ticks()), bus_(bus), settings_(settings) {}
    // A frame kept for a display-paced present (#154). peek() reads RAM as the
    // frame completed and ROM live; video_state() is the frame's own latch.
    DesktopFrameInput(const Bus& bus, const FrameSnapshot& snapshot, PortView requested_view, DesktopExtent output={},
                      const PortSettings* settings=nullptr)
        : guest(snapshot.guest), sequence(snapshot.sequence), view(requested_view), drawable(output),
          presentation_epoch(snapshot.epoch), guest_ticks(snapshot.completed_ticks), completed_ticks(snapshot.completed_ticks),
          bus_(bus), settings_(settings), snapshot_(&snapshot) {}

    const VideoFrame& guest;
    const std::uint64_t sequence;
    const PortView view;
    const DesktopExtent drawable;
    // Host-only discontinuity identity. Fresh checkpoint imports advance it.
    const std::uint64_t presentation_epoch;
    const std::uint64_t guest_ticks;
    // Timestamp of this completed RGB frame. Unlike current CPU guest_ticks,
    // it remains stable during partial-frame stepping and paused redraws.
    const std::uint64_t completed_ticks;

    // Select a square-pixel camera width at a fixed logical height.
    unsigned camera_width(unsigned height, unsigned minimum, unsigned maximum) const {
        if(!height || !minimum || minimum>maximum)throw Fault("invalid port camera bounds");
        auto aspect=DesktopExtent{4,3};
        switch(view) {
        case PortView::four_three:break;
        case PortView::sixteen_nine:aspect={16,9};break;
        case PortView::twenty_one_nine:aspect={21,9};break;
        case PortView::adaptive:
            if(drawable.width && drawable.height)aspect=drawable;
            break;
        }
        const auto width=std::uint64_t(height)*aspect.width/aspect.height;
        return static_cast<unsigned>(std::clamp<std::uint64_t>(width,minimum,maximum));
    }

    std::optional<std::uint8_t> peek(std::uint32_t physical) const {
        if(snapshot_ && physical<0x200000) {
            const auto slot=snapshot_->ram_slot[physical>>13];
            if(slot>=0)return snapshot_->ram[std::size_t(slot)*0x2000+(physical&0x1FFF)];
            if(bus_.kind[physical>>13]!=BankKind::rom)return std::nullopt;
        }
        return bus_.peek(physical);
    }
    // VRAM, VCE palette/control, VDC registers, SAT and per-line scroll exactly
    // as this completed frame displayed them; nullptr when the host has not
    // latched that frame (for example straight after a checkpoint restore).
    // Return false from the renderer then, to publish the guest frame.
    const FrameVideoState* video_state() const {
        if(snapshot_)return snapshot_->has_state ? &snapshot_->state:nullptr;
        const auto* state=bus_.vdc.video.state();
        return state && state->sequence==sequence ? state:nullptr;
    }

    // A declared integer setting as launched; nullopt when the host was started
    // without it (a direct run that bypassed prepare_launch). Use the declared
    // default then, so a direct run and a launcher run with defaults match.
    std::optional<std::int64_t> setting(std::string_view name) const {
        if(!settings_)return std::nullopt;
        const auto found=settings_->values.find(name);
        return found==settings_->values.end() ? std::nullopt:std::optional<std::int64_t>(found->second);
    }
    // The path of an owner-supplied file chosen at launch, or nullptr when none
    // was chosen. It existed at launch; a renderer that fails to load it should
    // keep working without it. Load once and cache; this is called per frame.
    const std::string* file(std::string_view name) const {
        if(!settings_)return nullptr;
        const auto found=settings_->files.find(name);
        return found==settings_->files.end() ? nullptr:&found->second;
    }

private:
    const Bus& bus_;
    const PortSettings* settings_;
    const FrameSnapshot* snapshot_=nullptr;
};

// Implemented by the PORT_RENDERER source of an opted-in desktop consumer.
// Return false to publish the guest frame (for example during menus or boot).
// Derive the view from the supplied state so checkpoint restore can redraw it.
bool render_desktop_frame(const DesktopFrameInput& input, VideoFrame& output);

// Optional, for display-paced presents (#154, --present-rate display). The
// display runs one guest frame behind, so every refresh falls between two
// consecutive completed frames: `phase` in [0,1) is how far display time has
// moved from `previous` towards `current`. Both inputs are snapshots of what
// each frame saw. Return false to present the image render_desktop_frame made
// for `previous` (or its guest frame). A port opts in once, at namespace scope:
//     static pce::RegisterDesktopBetween between(&my_between);
using DesktopBetweenRenderer=bool(*)(const DesktopFrameInput& previous, const DesktopFrameInput& current,
                                     double phase, VideoFrame& output);
inline DesktopBetweenRenderer& desktop_between_renderer() {
    static DesktopBetweenRenderer renderer=nullptr;
    return renderer;
}
struct RegisterDesktopBetween {
    explicit RegisterDesktopBetween(DesktopBetweenRenderer renderer) {desktop_between_renderer()=renderer;}
};
} // namespace pce
