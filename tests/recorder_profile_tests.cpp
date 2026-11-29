#include "pce/runtime.hpp"
#include "pce/checkpoint.hpp"
#include "pce/checkpoint_archive.hpp"
#include <iostream>
#include <algorithm>
#include <limits>
#include <memory>
#include <stdexcept>
#include <vector>

namespace {
unsigned checks=0;
void require(bool ok,const char* why) {++checks;if(!ok)throw std::runtime_error(why);}
std::unique_ptr<pce::Bus> configured(pce::RecorderProfile profile) {
    auto bus=std::make_unique<pce::Bus>();
    bus->kind[0]=pce::BankKind::rom;bus->kind[0xF8]=pce::BankKind::ram;
    bus->enable_video_timing();bus->vdc.queued_cpu_accesses=false;
    bus->enable_joypad(false,false);bus->joypad.set_multitap(true);
    bus->set_recorder_profile(profile);
    return bus;
}
void transfer(bool read,pce::RecorderProfile profile,unsigned speed) {
    auto bus=configured(profile);auto& b=*bus;
    pce::Cpu cpu;cpu.mpr={255,248,0,0,0,0,0,0};cpu.pc=0x4000;
    cpu.clock_divisor=speed;cpu.p=pce::I;cpu.a=0x57;cpu.x=0x83;cpu.y=0xA1;
    // Authored TIA RAM -> VDC low/high, or TIN VDC status -> RAM.
    const unsigned source=read?0:0x2300,destination=read?0x2400:2;
    const std::uint8_t program[]={std::uint8_t(read?0xD3:0xE3),
        std::uint8_t(source),std::uint8_t(source>>8),std::uint8_t(destination),
        std::uint8_t(destination>>8),4,0};
    b.load(0,program,sizeof(program));
    (*b.bytes)[0x1F0300]=0x12;(*b.bytes)[0x1F0301]=0x34;
    (*b.bytes)[0x1F0302]=0x56;(*b.bytes)[0x1F0303]=0x78;
    b.vdc.write(0,2);
    const auto exit=pce::interpret_step(b,cpu,std::numeric_limits<std::uint64_t>::max());
    require(exit==pce::Exit::executed,"authored block did not retire");
    // Independent source expectations: default Gear-derived block VDC wait=2;
    // pinned PCEHawk2.3.1 VDC.cs deducts exactly one cycle per port access.
    const unsigned per_byte=profile==pce::RecorderProfile::hardware?8:7;
    require(cpu.cycles==17+4*per_byte && cpu.ticks==cpu.cycles*speed,"recorder block wait differs");
    require(cpu.pc==0x4007&&cpu.a==0x57&&cpu.x==0x83&&cpu.y==0xA1,"block changed registers");
    require(cpu.interpreter_steps==1&&cpu.native_steps==0&&cpu.block_bytes==4,"block accounting differs");
    if(!read)require((*b.vdc.vram)[0]==0x3412&&(*b.vdc.vram)[1]==0x7856,"block VDC payload differs");
}
template<class F> void refused(F action,const char* why) {
    bool failed=false;try {action();}catch(const pce::Fault&){failed=true;}require(failed,why);
}
void checkpoint() {
    auto hardware=configured(pce::RecorderProfile::hardware);
    auto recorder=configured(pce::RecorderProfile::pcehawk_2_3_1);pce::Cpu cpu;
    const auto a=pce::encode_checkpoint(*hardware,cpu),b=pce::encode_checkpoint(*recorder,cpu);
    require(a[8]==1&&b[8]==3&&b.size()==a.size()+12,"profile CORE schemas differ");
    require(std::equal(a.begin()+12,a.end(),b.begin()+12),"default guest body changed for recorder config");
    auto restored=pce::decode_checkpoint(b,*recorder);
    require(restored->bus.recorder_profile==pce::RecorderProfile::pcehawk_2_3_1&&
            restored->bus.vdc.recorder_profile==pce::RecorderProfile::pcehawk_2_3_1&&
            restored->bus.joypad.recorder_profile==pce::RecorderProfile::pcehawk_2_3_1,"decode discarded configured profile");
    pce::restore_checkpoint(*recorder,cpu,b);
    require(pce::encode_checkpoint(*recorder,cpu)==b,"recorder CORE repeat differs");
    refused([&]{pce::decode_checkpoint(a,*recorder);},"hardware CORE accepted as recorder state");
    refused([&]{pce::decode_checkpoint(b,*hardware);},"recorder CORE accepted as hardware state");
    auto bad=b;bad[bad.size()-12]=2;
    refused([&]{pce::decode_checkpoint(bad,*recorder);},"unknown recorder extension accepted");
    bad=b;std::fill(bad.end()-8,bad.end()-4,255);
    refused([&]{pce::decode_checkpoint(bad,*recorder);},"invalid recorder latch accepted");
    bad=b;std::fill(bad.end()-4,bad.end(),255);
    refused([&]{pce::decode_checkpoint(bad,*recorder);},"invalid recorder DMA request accepted");
    // A schema-2 recorder CORE lacks the raster counter; it must not load.
    bad=b;bad[8]=2;bad.resize(bad.size()-4);
    refused([&]{pce::decode_checkpoint(bad,*recorder);},"recorder CORE schema 2 accepted");
    recorder->joypad.set_pressed(0,0xAB);
    const auto pressed=pce::encode_checkpoint(*recorder,cpu);
    // Find an independently encoded, unique authored five-pad tuple. This
    // avoids depending on offsets of unrelated checkpoint fields.
    pce::checkpoint::Writer marker;
    for(unsigned slot=0;slot<5;++slot)marker(std::uint32_t(2),std::uint16_t(slot?0:0xAB));
    const auto found=std::search(pressed.begin(),pressed.end(),marker.data.begin(),marker.data.end());
    require(found!=pressed.end()&&std::search(found+1,pressed.end(),marker.data.begin(),marker.data.end())==pressed.end(),
            "authored pad tuple is not unique");
    const auto offset=static_cast<std::size_t>(found-pressed.begin());
    bad=pressed;bad[offset+4]=0;bad[offset+5]=1;
    refused([&]{pce::decode_checkpoint(bad,*recorder);},"forged six-button recorder mask accepted");
    bad=pressed;bad[offset+6+4]=1;
    refused([&]{pce::decode_checkpoint(bad,*recorder);},"forged unplugged-pad input accepted");
    bad=pressed;bad[offset]=6;
    refused([&]{pce::decode_checkpoint(bad,*recorder);},"forged recorder controller type accepted");
    recorder->begin_instruction(cpu);
    refused([&]{pce::encode_checkpoint(*recorder,cpu);},"unfinished recorder instruction checkpointed");
}
void live_pad() {
    auto b=configured(pce::RecorderProfile::pcehawk_2_3_1);auto& p=b->joypad;
    p.set_pressed(0,1);p.write(0);p.set_pressed(0,2);
    require(p.read()==0xBD,"recorder read did not sample current button state");
    p.write(3);require(p.read()==0xBF,"recorder CLR incorrectly suppressed live input");
    p.set_pressed(0,0x10);require(p.read()==0xBE,"recorder direction nibble differs");
    refused([&]{p.set_pressed(1,1);},"unplugged recorder pad accepted input");
    refused([&]{p.set_pressed(0,256);},"recorder accepted six-button input");
    auto h=configured(pce::RecorderProfile::hardware);h->joypad.set_pressed(0,1);h->joypad.write(0);
    h->joypad.set_pressed(0,2);require(h->joypad.read()==0xBE,"default write latch changed");
}
void irq_subset() {
    for(auto profile:{pce::RecorderProfile::hardware,pce::RecorderProfile::pcehawk_2_3_1}) {
        auto b=configured(profile);b->enable_interrupts();pce::Cpu c;c.mpr={255,248,0,0,0,0,0,0};c.p=pce::D|pce::T;
        (*b->bytes)[0x1FF8]=0;(*b->bytes)[0x1FF9]=0xE1;(*b->bytes)[0x100]=0x48;
        (*b->bytes)[0x1FFA]=0;(*b->bytes)[0x1FFB]=0xE2;(*b->bytes)[0x200]=0xDA;
        b->vdc.irq1=true;b->irq.timer_pending=true;c.irq_sampled=6;b->service_interrupt(c);
        require(c.pc==(profile==pce::RecorderProfile::hardware?0xE200:0xE100),"recorder IRQ priority differs");
        require((c.p&pce::T)==(profile==pce::RecorderProfile::hardware?0:pce::T)&&!(c.p&pce::D),"recorder IRQ flags differ");
    }
    auto b=configured(pce::RecorderProfile::pcehawk_2_3_1);b->enable_interrupts();pce::Cpu c;
    c.mpr={255,248,0,0,0,0,0,0};c.p=pce::I;c.pc=0x4000;
    const std::uint8_t code[]={0x58,0xEA};b->load(0,code,2);
    (*b->bytes)[0x1FF8]=0;(*b->bytes)[0x1FF9]=0xE1;(*b->bytes)[0x100]=0x48;b->vdc.irq1=true;
    pce::interpret_step(*b,c,1000);require(c.pc==0x4001&&!c.irq_entries,"recorder CLI lost its one-instruction lag");
    pce::interpret_step(*b,c,1000);require(c.pc==0xE100&&c.irq_entries==1&&!b->recorder_instruction_active,"recorder post-retirement poll differs");
    auto unsafe=configured(pce::RecorderProfile::pcehawk_2_3_1);unsafe->enable_interrupts();c={};c.mpr={255,248,0,0,0,0,0,0};c.p=0;
    (*unsafe->bytes)[0x1FF8]=0;(*unsafe->bytes)[0x1FF9]=0xE1;(*unsafe->bytes)[0x100]=0xAD;
    c.irq_sampled=2;unsafe->vdc.irq1=true;
    refused([&]{unsafe->service_interrupt(c);},"recorder accepted an unmodeled first-opcode MMIO prologue");
    require(c.irq_entries==0&&c.sp==255,"unsupported recorder IRQ partially entered");
    refused([&]{unsafe->write_block_timed(c,0x1402,0,6);},"recorder accepted block IRQ-mask mutation");
    refused([&]{unsafe->read_block(c,0x1000);},"recorder accepted unmodeled block input read");
}
void vblank_checkpoint() {
    auto b=configured(pce::RecorderProfile::pcehawk_2_3_1);b->enable_interrupts();pce::Cpu c;c.p=pce::I;
    // Authored register setup, then one genuine full raster field establishes
    // the frame-start latch. No title addresses or game data are involved.
    b->vdc.write(0,12);b->vdc.write(2,0);b->vdc.write(3,0);
    b->vdc.write(0,13);b->vdc.write(2,0);b->vdc.write(3,0);
    b->clock_cpu(c,262*455);require(b->vdc.recorder_display_start==0,"frame-start display latch differs");
    b->vdc.write(0,5);b->vdc.write(2,8);b->clock_cpu(c,455+79);
    require(b->vdc.raster.hclock==237&&(b->vdc.status&32)&&!b->vdc.irq1,"recorder VBlank status/IRQ split differs");
    const auto pending=pce::encode_checkpoint(*b,c);auto restored=pce::decode_checkpoint(pending,*b);
    b->clock_cpu(c,2);restored->bus.clock_cpu(restored->cpu,2);
    require(b->vdc.raster.hclock==243&&b->vdc.irq1,"recorder VBlank IRQ phase differs");
    require(pce::encode_checkpoint(*b,c)==pce::encode_checkpoint(restored->bus,restored->cpu),"pending VBlank checkpoint continuation differs");
    // A mid-field VPR write is visible only after the next frame boundary.
    b->vdc.write(0,12);b->vdc.write(2,3);
    require(b->vdc.recorder_display_start==0,"mid-field VPR changed recorder latch early");
    const auto mid=pce::encode_checkpoint(*b,c);auto next=pce::decode_checkpoint(mid,*b);
    const unsigned remaining=(262*1365-b->vdc.raster.line*1365-b->vdc.raster.hclock)/3;
    b->clock_cpu(c,remaining);next->bus.clock_cpu(next->cpu,remaining);
    require(b->vdc.recorder_display_start==3,"next-field VPR latch did not update");
    require(pce::encode_checkpoint(*b,c)==pce::encode_checkpoint(next->bus,next->cpu),"mid-field VPR checkpoint continuation differs");
}
void recorder_dma() {
    // Pinned PCEHawk 2.3.1 VDC.RunDmaForScanline: a VRAM-VRAM DMA requested in
    // active display waits for the end of the next non-active line, then copies
    // LENR+1 words at once, leaves LENR=$FFFF and raises DV/IRQ1 when enabled.
    auto b=configured(pce::RecorderProfile::pcehawk_2_3_1);b->enable_interrupts();b->vdc.dma_enabled=true;
    pce::Cpu c;c.p=pce::I;
    const auto set=[&](unsigned r,unsigned v){b->vdc.write(0,r);b->vdc.write(2,v&255);b->vdc.write(3,v>>8);};
    set(12,20);set(13,200);                     // active display: lines 20..220
    const unsigned lines=b->vdc.raster.total_lines;
    b->clock_cpu(c,lines*455+30*455);require(b->vdc.raster.line==30,"recorder DMA fixture did not reach line 30");
    for(unsigned i=0;i<4;++i)(*b->vdc.vram)[0x100+i]=static_cast<std::uint16_t>(0x1111*(i+1));
    set(15,2);set(16,0x100);set(17,0x200);b->vdc.status=0;b->vdc.irq1=false;
    set(18,3);                                   // LENR high byte requests 4 words
    require(b->vdc.recorder_dma_requested==1&&b->vdc.vram_dma_pending==0,"recorder DMA started as hardware DMA");
    b->clock_cpu(c,(221-30)*455);                // end of line 220: still active display
    require(b->vdc.raster.line==221&&(*b->vdc.vram)[0x200]==0&&!(b->vdc.status&16),"recorder DMA ran during active display");
    const auto pending=pce::encode_checkpoint(*b,c);auto restored=pce::decode_checkpoint(pending,*b);
    b->clock_cpu(c,455);restored->bus.clock_cpu(restored->cpu,455);  // end of line 221: first non-active line
    require(b->vdc.raster.line==222&&(b->vdc.status&16)&&b->vdc.irq1&&!b->vdc.recorder_dma_requested,
            "recorder DMA did not complete at the end of the first non-active line");
    for(unsigned i=0;i<4;++i)require((*b->vdc.vram)[0x200+i]==0x1111*(i+1),"recorder DMA payload differs");
    require(b->vdc.reg[18]==0xFFFF&&b->vdc.reg[16]==0x104&&b->vdc.reg[17]==0x204,"recorder DMA registers differ");
    require(pce::encode_checkpoint(*b,c)==pce::encode_checkpoint(restored->bus,restored->cpu),
            "pending recorder DMA checkpoint continuation differs");
}
void sprite_status() {
    for(auto profile:{pce::RecorderProfile::hardware,pce::RecorderProfile::pcehawk_2_3_1}) {
        auto b=configured(profile);pce::Cpu c;auto& v=b->vdc;auto& r=v.raster;
        v.reg[5]=2;v.sprite_overflow=true;r.event=3;r.event_remaining=1;
        r.h_remaining=100;r.v_state=0;r.blank_consumed=true;r.divider=3;
        b->clock_cpu(c,1);
        require((v.status&2)==(profile==pce::RecorderProfile::hardware?2:0),"recorder overflow status differs");
        auto hit=configured(profile);pce::Cpu d;auto& w=hit->vdc;auto& t=w.raster;
        w.reg[5]=1;w.sprite_active=true;w.sprite_burst=false;w.sprite_control=64;
        w.sprite_count=2;w.sprite_rows[0].index=0;w.sprite_rows[1].index=1;
        w.sprite_rows[0].planes[0]=w.sprite_rows[1].planes[0]=0xFFFF;
        t.horizontal={8,256,8,8};t.h_state=0;t.h_remaining=1;t.divider=3;t.v_state=0;
        hit->clock_cpu(d,1);
        require((w.status&1)==(profile==pce::RecorderProfile::hardware?1:0),"recorder collision status differs");
    }
}
void block_subset() {
    for(unsigned opcode:{0x73U,0xC3U,0xD3U,0xE3U,0xF3U})for(unsigned length:{0U,3U})
    for(unsigned speed:{3U,12U})for(unsigned context=0;context<5;++context) {
        auto b=configured(pce::RecorderProfile::pcehawk_2_3_1);pce::Cpu c;
        c.mpr={255,248,0,0,0,0,0,0};c.pc=context==3?0x21FF:0xE000;c.p=pce::I|pce::T;
        c.a=0x57;c.x=0x83;c.y=0xA1;c.clock_divisor=speed;
        if(context==4) {b->enable_work_ram_mirrors();c.mpr[2]=0xF9;}
        unsigned source=context==1?0x21FE:context==4?0x41FF:0x2300;
        unsigned destination=context==2?0x21FE:0x2400;
        for(unsigned i=0;i<8192;++i)(*b->bytes)[0x1F0000+i]=std::uint8_t(i*37+11);
        const std::uint8_t code[]={std::uint8_t(opcode),std::uint8_t(source),std::uint8_t(source>>8),
            std::uint8_t(destination),std::uint8_t(destination>>8),std::uint8_t(length),0};
        for(unsigned i=0;i<7;++i)(*b->bytes)[b->backing_address(pce::Bus::physical(c,std::uint16_t(c.pc+i)))]=code[i];
        std::vector<std::uint8_t> expected(b->bytes->begin()+0x1F0000,b->bytes->begin()+0x1F2000);
        // Independent byte-array oracle, with NO stack save. Direction and
        // alternating endpoints follow the recorder source's five variants.
        for(unsigned n=0;n<length;++n) {
            const unsigned from=(source+(opcode==0xC3?65536-n:opcode==0xF3?n%2:n))%65536;
            const unsigned to=(destination+(opcode==0xC3?65536-n:opcode==0xD3?0:opcode==0xE3?n%2:n))%65536;
            expected[to%8192]=expected[from%8192];
        }
        const auto pc=c.pc;pce::interpret_step(*b,c,std::numeric_limits<std::uint64_t>::max());
        require(std::equal(expected.begin(),expected.end(),b->bytes->begin()+0x1F0000),"recorder no-stack block payload differs");
        require(c.a==0x57&&c.x==0x83&&c.y==0xA1&&c.sp==255&&c.pc==pc+7&&c.p==pce::I,"recorder no-stack block registers differ");
        require(c.cycles==17+6*length&&c.ticks==std::uint64_t(17+6*length)*speed,"recorder zero/nonzero block clock differs");
        require(c.interpreter_steps==1&&c.interpreter_block_steps==1&&c.block_bytes==length,"recorder block accounting differs");
    }
    const auto attempt=[](unsigned opcode,unsigned source,unsigned destination,unsigned length,unsigned pc=0xE000,bool mirror=false) {
        auto b=configured(pce::RecorderProfile::pcehawk_2_3_1);pce::Cpu c;
        c.mpr={255,248,0,0,0,0,0,0};c.pc=static_cast<std::uint16_t>(pc);c.p=pce::I|pce::T;
        if(mirror) {b->enable_work_ram_mirrors();c.mpr[2]=0xF9;}
        const std::uint8_t code[]={std::uint8_t(opcode),std::uint8_t(source),std::uint8_t(source>>8),
            std::uint8_t(destination),std::uint8_t(destination>>8),std::uint8_t(length),std::uint8_t(length>>8)};
        for(unsigned i=0;i<7;++i)(*b->bytes)[b->backing_address(pce::Bus::physical(c,std::uint16_t(pc+i)))]=code[i];
        const std::vector<std::uint8_t> old(b->bytes->begin(),b->bytes->end());const auto old_p=c.p;
        refused([&]{pce::interpret_step(*b,c,std::numeric_limits<std::uint64_t>::max());},"unsupported recorder block accepted");
        require(std::equal(old.begin(),old.end(),b->bytes->begin())&&c.sp==255&&c.pc==pc&&c.p==old_p&&!c.ticks&&!c.interpreter_steps&&!b->recorder_instruction_active,
                "common recorder block guard ran after payload/clock mutation");
    };
    for(unsigned opcode:{0x73U,0xC3U,0xD3U,0xE3U,0xF3U})attempt(opcode,0x2300,0x2400,1,0x2400);
    attempt(0x73,0x2300,0x4400,1,0x2400,true); // Mirrored destination overwrites opcode.
    attempt(0x73,0x1000,0x2400,1);
    attempt(0xE3,0x2300,0x1401,2);
    attempt(0xC3,0x2300,0x1403,2);
}

}
int main() {
    try {
        for(auto profile:{pce::RecorderProfile::hardware,pce::RecorderProfile::pcehawk_2_3_1})
            for(bool read:{false,true})for(unsigned speed:{3U,12U})transfer(read,profile,speed);
        checkpoint();live_pad();irq_subset();vblank_checkpoint();recorder_dma();sprite_status();block_subset();std::cout<<checks<<" recorder profile checks passed\n";return 0;
    }catch(const std::exception& error){std::cerr<<error.what()<<'\n';return 1;}
}
