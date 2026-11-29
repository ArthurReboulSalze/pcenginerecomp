#include "pce/runtime.hpp"

namespace pce {
void Bus::set_recorder_profile(RecorderProfile profile) {
    if(profile!=RecorderProfile::hardware && profile!=RecorderProfile::pcehawk_2_3_1)
        throw Fault("unsupported recorder profile");
    if(vdc.raster.master_ticks || irq.master_ticks || joypad.reads || recorder_instruction_active)
        throw Fault("recorder profile must be selected before execution");
    if(profile==RecorderProfile::pcehawk_2_3_1) {
        if(!vdc.enabled || !vdc.raster.enabled || vdc.queued_cpu_accesses ||
           !joypad.enabled || !joypad.multitap || joypad.pads[0].buttons!=2 || joypad.pads[0].pressed>255)
            throw Fault("PCEHawk recorder profile requires immediate VDC and a standard P1 multitap");
        for(unsigned slot=1;slot<5;++slot)if(joypad.pads[slot].pressed)
            throw Fault("PCEHawk recorder profile requires unplugged P2..P5");
    }
    recorder_profile=profile;vdc.recorder_profile=profile;joypad.recorder_profile=profile;
}
void Bus::enable_joypad(bool japanese,bool cd) {
    joypad=Joypad{};
    joypad.enabled=true; joypad.japanese=japanese; joypad.cd=cd;
    joypad.reset(); kind[0xFF]=BankKind::io;
}
void Joypad::reset() {
    sel=true; clr=true; extra=false; selected=0;
    for(auto& pad:pads) pad.pressed=0;
    write(255); reads=0; writes=0;
}
void Joypad::set_pressed(unsigned slot,unsigned mask) {
    if(slot>=pads.size() || mask>0xFFF) throw Fault("invalid controller slot or 12-bit button snapshot");
    if(recorder_profile==RecorderProfile::pcehawk_2_3_1 && (mask>255 || (slot && mask)))
        throw Fault("PCEHawk recorder profile supports standard P1 inputs and unplugged P2..P5");
    pads[slot].pressed=static_cast<std::uint16_t>(mask);
}
void Joypad::set_type(unsigned slot,unsigned buttons) {
    if(slot>=pads.size() || (buttons!=2 && buttons!=6)) throw Fault("only two/six-button controllers in slots 0..4 are supported");
    if(recorder_profile==RecorderProfile::pcehawk_2_3_1 && slot==0 && buttons!=2)
        throw Fault("PCEHawk recorder profile requires standard P1");
    pads[slot].buttons=buttons;
}
std::uint8_t Joypad::read() {
    ++reads;
    if(recorder_profile==RecorderProfile::pcehawk_2_3_1) {
        const auto prefix=static_cast<std::uint8_t>(0x30|(japanese?0x40:0)|(cd?0:0x80));
        if(selected)return static_cast<std::uint8_t>(prefix|15);
        if(pads[0].buttons!=2)throw Fault("PCEHawk recorder profile requires standard P1");
        // Original ReadInput samples the current controller and ignores CLR.
        return static_cast<std::uint8_t>(prefix|((~pads[0].pressed>>(sel?4:0))&15));
    }
    return latched;
}
void Joypad::write(std::uint8_t value) {
    ++writes;
    const bool previous_sel=sel, previous_clr=clr;
    sel=(value&1)!=0; clr=(value&2)!=0;
    latched=static_cast<std::uint8_t>(0x30|(japanese ? 0x40:0)|(cd ? 0:0x80));
    if(multitap) {
        if(!clr && !previous_sel && sel && selected<5) ++selected;
        if(sel && !previous_clr && clr) selected=0;
        // Beyond the fifth port, the reference returns pull-ups before
        // handling the shared six-button bank edge, even with CLR asserted.
        if(selected>=5) { latched|=15; return; }
    } else selected=0;
    if(previous_clr && !clr) extra=!extra;
    if(clr) return;
    const auto& pad=pads[selected];
    const auto released=static_cast<unsigned>(~pad.pressed);
    if(pad.buttons==6 && extra) {
        if(!sel) latched|=(released>>8)&15;
    } else latched|=(released>>(sel ? 4:0))&15;
}
} // namespace pce
