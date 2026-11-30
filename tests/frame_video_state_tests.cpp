#include "pce/runtime.hpp"
#include "pce/checkpoint.hpp"
#include "pce/desktop_view.hpp"
#include <iostream>
#include <memory>
#include <stdexcept>

// Frame-latched video state for port renderers: per-line scroll as displayed,
// VRAM/palette/registers/SAT as the first displayed line saw them, change
// counts for the displayed lines, and checkpoint behaviour.
namespace {
unsigned checks=0;
void require(bool ok,const char* why) {++checks;if(!ok)throw std::runtime_error(why);}
void reg(pce::Vdc& v,unsigned index,unsigned value) {
    v.write(0,std::uint8_t(index));v.write(2,std::uint8_t(value));v.write(3,std::uint8_t(value>>8));
}
struct Machine {pce::Bus bus;pce::Cpu cpu;};
std::unique_ptr<Machine> machine() {
    auto m=std::make_unique<Machine>();auto& b=m->bus;
    b.kind[0xF8]=pce::BankKind::ram;b.enable_continuous_video();
    // Authored display timing: background on, 256x224-ish active area.
    reg(b.vdc,5,0x0080);reg(b.vdc,9,0);reg(b.vdc,10,0x0202);reg(b.vdc,11,0x1F04);
    reg(b.vdc,12,0x0F02);reg(b.vdc,13,223);reg(b.vdc,14,3);reg(b.vdc,7,0x12);reg(b.vdc,8,0);
    for(unsigned i=0;i<512;++i)b.vce.palette[i]=static_cast<std::uint16_t>(i*3&511);
    for(unsigned i=0;i<32768;++i)(*b.vdc.vram)[i]=static_cast<std::uint16_t>(i^0x5A5A);
    return m;
}
constexpr std::uint64_t line=1365, frame=262*line;
void advance(Machine& m,std::uint64_t ticks) {m.cpu.ticks+=ticks;m.bus.sync(m.cpu);}
void complete_frame(Machine& m) {
    const auto before=m.bus.vdc.video.sequence();
    while(m.bus.vdc.video.sequence()==before)advance(m,line);
}

void latch() {
    auto m=machine();auto& b=m->bus;
    require(!b.vdc.video.capturing() && !b.vdc.video.state(),"capture is on by default");
    b.vdc.video.capture_state(true);
    require(!b.vdc.video.state(),"capture reported a frame before one was latched");
    complete_frame(*m);  // Align to a frame start.
    advance(*m,100*line);reg(b.vdc,7,0x34);  // Mid-frame BXR change, as a raster split does.
    complete_frame(*m);
    const auto* state=b.vdc.video.state();
    require(state && state->sequence==b.vdc.video.sequence(),"no state for the completed frame");
    unsigned first=512,last=0;
    for(unsigned row=0;row<512;++row)if(state->line_displayed[row]) {first=std::min(first,row);last=row;}
    require(first<last,"no displayed lines recorded");
    require(state->line_scroll_x[first]==0x12 && state->line_scroll_x[last]==0x34,"per-line scroll is not what each line used");
    auto first_line_registers=b.vdc.reg;first_line_registers[7]=0x12;
    require(state->vram==*b.vdc.vram && state->palette==b.vce.palette && state->vdc_registers==first_line_registers,
            "VRAM/palette/registers not latched at the first displayed line");
    require(state->vram_changes_displayed==0 && state->color_changes_displayed==0,"changes counted on a static frame");
    (*b.vdc.vram)[0]=0xFFFF;b.vce.palette[0]=0x1FF;  // Next frame's writes never leak into this one.
    require(state->vram[0]==(0^0x5A5A) && state->palette[0]==0,"latched state changed after completion");
    pce::VideoFrame unused;
    const pce::DesktopFrameInput input(b,pce::PortView::four_three);
    require(input.video_state()==state,"renderer input does not expose the latched state");
}
// The latched SAT is the table the frame displayed, not the one the end-of-frame
// SATB DMA has already loaded for the next frame (#116).
void displayed_satb() {
    auto m=machine();auto& b=m->bus;b.vdc.video.capture_state(true);
    b.vdc.satb.fill(0x1111);complete_frame(*m);
    advance(*m,100*line);b.vdc.satb.fill(0x2222);  // As a VBlank DMA would, after display began.
    complete_frame(*m);
    require(b.vdc.video.state()->satb[0]==0x1111,"latched SAT is not the one this frame displayed");
    complete_frame(*m);
    require(b.vdc.video.state()->satb[0]==0x2222,"next frame did not latch the new SAT");
}
// VRAM and colours are the ones the frame displayed, not the next frame's
// VBlank uploads, and changes made during display are counted (#118).
void vram_word(pce::Vdc& v,unsigned address,unsigned value) {
    reg(v,0,address);v.write(0,2);v.write(2,std::uint8_t(value));v.write(3,std::uint8_t(value>>8));
}
void color(pce::Vce& v,unsigned index,unsigned value) {
    v.write(2,std::uint8_t(index));v.write(3,std::uint8_t(index>>8));
    v.write(4,std::uint8_t(value));v.write(5,std::uint8_t(value>>8));
}
void displayed_vram_palette() {
    auto m=machine();auto& b=m->bus;b.vdc.video.capture_state(true);
    complete_frame(*m);
    advance(*m,100*line);vram_word(b.vdc,0x100,0xAAAA);color(b.vce,5,0x0AA);  // During display.
    advance(*m,150*line);vram_word(b.vdc,0x100,0xBBBB);color(b.vce,5,0x0BB);  // VBlank, next frame's.
    color(b.vce,6,6*3);  // Rewriting a colour unchanged is not a change.
    complete_frame(*m);
    const auto* state=b.vdc.video.state();
    require(state->vram[0x100]==(0x100^0x5A5A) && state->palette[5]==5*3,
            "latched VRAM/palette are the next frame's uploads");
    require(state->vram_changes_displayed==1 && state->color_changes_displayed==1,
            "changes during display not counted exactly");
    complete_frame(*m);
    state=b.vdc.video.state();
    require(state->vram[0x100]==0xBBBB && state->palette[5]==0x0BB,"next frame did not latch the uploads");
    require(state->vram_changes_displayed==0 && state->color_changes_displayed==0,"a static frame counted changes");
    // Turning capture off and on mid-frame never publishes a half-latched frame's flags.
    advance(*m,100*line);b.vdc.video.capture_state(false);b.vdc.video.capture_state(true);
    complete_frame(*m);complete_frame(*m);
    require(b.vdc.video.state() && b.vdc.video.state()->palette[5]==0x0BB,"capture toggle broke the latch");
}
void checkpoint() {
    auto m=machine();auto& b=m->bus;b.vdc.video.capture_state(true);
    complete_frame(*m);complete_frame(*m);
    require(b.vdc.video.state(),"state missing before checkpoint");
    const auto saved=pce::encode_checkpoint(b,m->cpu);
    pce::restore_checkpoint(b,m->cpu,saved);
    require(b.vdc.video.capturing(),"checkpoint restore turned capture off");
    require(!b.vdc.video.state(),"restored machine reports a frame it never displayed");
    complete_frame(*m);
    require(b.vdc.video.state() && b.vdc.video.state()->sequence==b.vdc.video.sequence(),"state did not return after restore");
    // The latch is host state: the checkpoint encoding is identical with it off.
    auto plain=machine();complete_frame(*plain);complete_frame(*plain);
    auto latched=machine();latched->bus.vdc.video.capture_state(true);complete_frame(*latched);complete_frame(*latched);
    require(pce::encode_checkpoint(plain->bus,plain->cpu)==pce::encode_checkpoint(latched->bus,latched->cpu),
            "the latch changed guest checkpoint state");
}
}

int main() {
    try {
        latch();displayed_satb();displayed_vram_palette();checkpoint();
        std::cout<<"frame video state checks: "<<checks<<'\n';
        return 0;
    } catch(const std::exception& error) {
        std::cerr<<"frame video state tests failed: "<<error.what()<<" after "<<checks<<" checks\n";
        return 1;
    }
}
