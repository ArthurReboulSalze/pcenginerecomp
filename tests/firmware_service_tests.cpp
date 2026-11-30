#include "pce/runtime.hpp"
#include "pce/checkpoint.hpp"
#include "pce/firmware_services.hpp"
#include <iostream>
#include <limits>
#include <memory>
#include <stdexcept>
#include <vector>

// Expected values are derived by hand from the documented routine contracts and
// the HuC6280 instruction cycle table, not from this runtime's replacements.
// Comparator fixtures are short authored routines, not System Card excerpts.
namespace {
unsigned checks=0;
void require(bool ok,const char* why) {++checks;if(!ok)throw std::runtime_error(why);}
template<class F> void refused(F action,const char* why) {
    bool failed=false;try {action();}catch(const pce::Fault&){failed=true;}require(failed,why);
}
constexpr auto forever=std::numeric_limits<std::uint64_t>::max();
std::unique_ptr<pce::Bus> machine() {
    auto bus=std::make_unique<pce::Bus>();
    bus->kind[0]=pce::BankKind::rom;bus->kind[3]=pce::BankKind::rom;bus->kind[0xF8]=pce::BankKind::ram;
    const std::uint8_t version[]={0x12,0x34}; // Authored card version bytes at $FEDB.
    bus->load(0x1EDB,version,2);
    return bus;
}
// A caller's JSR at $4000 pushed $4002; the service must resume at $4003.
pce::Cpu called(std::uint16_t entry) {
    pce::Cpu s;s.mpr={0xFF,0xF8,0,0,0,0,0x07,0};s.pc=entry;s.sp=0xF0;s.p=0;
    return s;
}
void caller(pce::Bus& b,pce::Cpu& s) {
    (*b.bytes)[0x1F0000+0x100+s.sp]=0x40;(*b.bytes)[0x1F0000+0x100+s.sp-1]=0x02;s.sp-=2;
}
std::uint8_t ram(pce::Bus& b,unsigned address) {return (*b.bytes)[0x1F0000+(address&0x1FFF)];}
pce::FirmwareServices all() {
    pce::FirmwareServices services;
    for(unsigned i=0;i<pce::firmware_service_count;++i)services.enable(static_cast<pce::FirmwareService>(i));
    return services;
}
struct Call {pce::Cpu entry,exit;};
Call run(pce::Bus& b,pce::FirmwareServices& services,pce::Cpu s) {
    caller(b,s);const auto entry=s;
    b.firmware=&services;
    require(pce::step(b,s,forever,pce::ExecutionPolicy::hybrid)==pce::Exit::executed,"service did not complete");
    b.firmware=nullptr;
    require(s.pc==0x4003 && s.sp==entry.sp+2,"service did not return to its caller");
    require(s.native_steps==0 && s.interpreter_steps==0,"service counted as an instruction step");
    require(s.ticks==s.cycles*3,"service ticks differ from cycles at fast speed");
    return {entry,s};
}

void display() {
    struct Case {std::uint16_t entry;std::uint8_t before,after;unsigned cycles;};
    for(const auto& c:{Case{0xE08D,0xC5,0x45,18},Case{0xE090,0x05,0x45,18},Case{0xE096,0x05,0xC5,25},Case{0xE099,0xC5,0x05,25}}) {
        auto bus=machine();auto& b=*bus;auto services=all();
        (*b.bytes)[0x1F00F3]=c.before;
        auto s=called(c.entry);s.p=pce::C|pce::N;s.a=0x5A;
        const auto r=run(b,services,s);
        require(ram(b,0x20F3)==c.after,"CR shadow bits differ");
        require(r.exit.cycles==c.cycles,"display service cycles differ");
        require(r.exit.p==(pce::C|pce::N) && r.exit.a==0x5A,"display service changed flags or A");
    }
}
void getver() {
    auto bus=machine();auto& b=*bus;auto services=all();
    const auto r=run(b,services,called(0xE05A));
    require(r.exit.x==0x12 && r.exit.y==0x34 && r.exit.cycles==21,"version bytes or cycles differ");
    require(!(r.exit.p&(pce::N|pce::Z)),"version flags differ");
    require(services.calls(pce::FirmwareService::ex_getver)==1,"call count differs");
}
void setvec() {
    {
        auto bus=machine();auto& b=*bus;auto services=all();
        auto s=called(0xE05D);s.a=2;s.x=0x34;s.y=0x12;s.p=pce::C;
        const auto r=run(b,services,s);
        require(ram(b,0x2204)==0x34 && ram(b,0x2205)==0x12,"vector 2 differs");
        require(r.exit.a==2 && r.exit.x==5 && r.exit.y==0x12 && r.exit.p==pce::C,"vector registers or flags differ");
        require(r.exit.cycles==63,"vector cycles differ");
        // PHP (B set), then A, Y, X below the caller's return address.
        require(ram(b,0x2100+r.entry.sp)==(pce::C|pce::B) && ram(b,0x2100+r.entry.sp-1)==2 &&
                ram(b,0x2100+r.entry.sp-2)==0x12 && ram(b,0x2100+r.entry.sp-3)==0x34,"vector stack bytes differ");
    }
    {
        auto bus=machine();auto& b=*bus;auto services=all();
        auto s=called(0xE05D);s.a=6;s.x=0x78;s.y=0x56;s.p=0;
        const auto r=run(b,services,s);
        require(ram(b,0x2284)==0x78 && ram(b,0x2285)==0x56,"reset hook differs");
        require(r.exit.a==6 && r.exit.x==0x78 && r.exit.p==0 && r.exit.cycles==38,"reset hook registers or cycles differ");
    }
}
void binbcd() {
    {
        auto bus=machine();auto& b=*bus;auto services=all();
        auto s=called(0xE0B4);s.a=47;s.x=0x80;s.p=pce::V;
        const auto r=run(b,services,s);
        require(r.exit.a==0x47 && r.exit.x==0x80 && ram(b,0x20EC)==7,"BCD value or scratch differs");
        require(r.exit.p==pce::N && r.exit.cycles==87,"BCD flags or cycles differ");
    }
    {
        auto bus=machine();auto& b=*bus;auto services=all();
        auto s=called(0xE0B4);s.a=150;s.p=0;
        const auto r=run(b,services,s);
        require(r.exit.a==150 && r.exit.p==pce::C && r.exit.cycles==17,"out-of-range BCD differs");
    }
}
void mul8u() {
    auto bus=machine();auto& b=*bus;auto services=all();
    (*b.bytes)[0x1F00F8]=13;(*b.bytes)[0x1F00FA]=17;
    auto s=called(0xE0BD);s.p=pce::I;s.a=0x99;s.mpr_latch=0x44;
    const auto r=run(b,services,s);
    require(ram(b,0x20FC)==221 && ram(b,0x20FD)==0,"product differs");
    require(r.exit.a==221 && r.exit.x==0 && r.exit.y==0,"product registers differ");
    require(r.exit.p==(pce::I|pce::Z) && r.exit.cycles==289,"product flags or cycles differ");
    require(r.exit.mpr[6]==0x07 && r.exit.mpr_latch==0x07 && ram(b,0x22BB)==0x07,"MPR6 save/restore differs");
}
// VDC register routines: register values, RAM shadows and cycles derived by hand
// from the instruction table plus the HuC6280's one extra cycle per VDC port access.
void vdc_routines() {
    const auto vdc_machine=[] {auto bus=machine();bus->kind[0xFF]=pce::BankKind::io;bus->enable_vdc();return bus;};
    {
        auto bus=vdc_machine();auto& b=*bus;auto services=all();
        auto s=called(0xE0A8);s.a=0x34;s.x=0x12;s.p=0;
        const auto r=run(b,services,s);
        require(b.vdc.reg[6]==(0x1234&1023) && ram(b,0x20F7)==0x06,"ex_setrcr register differs"); // RCR has 10 bits.
        require(r.exit.a==0x34 && r.exit.x==0x12 && r.exit.cycles==39+3,"ex_setrcr registers or cycles differ");
    }
    {
        auto bus=vdc_machine();auto& b=*bus;auto services=all();
        auto s=called(0xE0AE);s.a=0x00;s.x=0x40;
        const auto r=run(b,services,s);
        require(b.vdc.reg[0]==0x4000 && ram(b,0x20F7)==0x02 && r.exit.a==0x02 && r.exit.cycles==50+4,
                "ex_setwrt must set MAWR and leave VRAM data selected");
    }
    {
        auto bus=vdc_machine();auto& b=*bus;auto services=all();
        (*b.bytes)[0x1F0242]=0x8F;  // MWR shadow with every non-size bit set.
        auto s=called(0xE069);s.a=0x05;
        const auto r=run(b,services,s);
        // Size bits 4-6 = 5, other bits kept: $8F | $50.
        require(ram(b,0x2242)==0xDF && (b.vdc.reg[9]&0xFF)==0xDF && ram(b,0x20F7)==0x09,"ex_scrsiz MWR differs");
        require(r.exit.a==0xDF && r.exit.y==0x50 && r.exit.cycles==72+2,"ex_scrsiz registers or cycles differ");
    }
    {
        auto bus=vdc_machine();auto& b=*bus;auto services=all();
        (*b.bytes)[0x1F00F3]=0x80;
        const auto r=run(b,services,called(0xE084));
        require(ram(b,0x20F3)==0x88 && (b.vdc.reg[5]&0xFF)==0x88 && r.exit.cycles==42+2,"ex_irqon CR differs");
    }
}
// Sprite-table routines on a functional VDC: one entry written at satb_addr + 4*slot.
void sprite_routines() {
    auto bus=machine();auto& b=*bus;b.kind[0xFF]=pce::BankKind::io;b.enable_vdc();auto services=all();
    (*b.bytes)[0x1F0214]=0x00;(*b.bytes)[0x1F0215]=0x08;(*b.bytes)[0x1F0216]=3;  // Table at $0800, slot 3.
    for(unsigned i=0;i<8;++i)(*b.bytes)[0x1F0217+i]=static_cast<std::uint8_t>(0x10+i);
    auto s=called(0xE0A5);s.y=0x5A;
    run(b,services,s);
    require((*b.vdc.vram)[0x080C]==0x1110 && (*b.vdc.vram)[0x080F]==0x1716 && ram(b,0x2216)==4,"ex_sprput entry or slot differs");
    (*b.bytes)[0x1F0216]=0x40;  // Full table: C set, nothing written.
    auto full=called(0xE0A5);full.p=0;
    const auto r=run(b,services,full);
    require((r.exit.p&pce::C) && r.exit.cycles==22 && ram(b,0x2216)==0x40,"ex_sprput full-table path differs");
}
// ex_scrmod: VDC timing registers and the VCE dot clock from mode/width/height.
// Register values are worked by hand from the card's arithmetic (comments).
std::unique_ptr<pce::Bus> video_machine() {
    auto bus=machine();bus->kind[0xFF]=pce::BankKind::io;bus->enable_video();return bus;
}
void screen_mode() {
    struct Case {std::uint8_t a,x,y;std::uint16_t r10,r11,r12,r13,r14;std::uint8_t vce,mwr,exit_a,exit_y;bool error;unsigned cycles;};
    const Case cases[]={
        // 32x30 tiles: HDW = 32-1, VDW = 30*8-1; VCR = (240+2)/2 + $7D + carry.
        {0x00,0x20,0x1E,0x0202,0x041F,0x0F02,0x00EF,0x00F6,0x04,0x50,0x50,0x00,false,349},
        // Wide (bit 0): HSR 3, HDS from $19, HDE from $35; MWR dot width $0A.
        {0x01,0x20,0x1C,0x0803,0x0C1F,0x1702,0x00DF,0x00EE,0x05,0x5A,0x5A,0x0A,false,351},
        // Width 9 is out of range: mode 0, 32x30, then A=1 and C set.
        {0x00,0x09,0x1E,0x0202,0x041F,0x0F02,0x00EF,0x00F6,0x04,0x50,0x01,0x00,true,430},
        // Height 31 is out of range (Y is checked first).
        {0x01,0x20,0x1F,0x0202,0x041F,0x0F02,0x00EF,0x00F6,0x04,0x50,0x01,0x00,true,411},
    };
    for(const auto& c:cases) {
        auto bus=video_machine();auto& b=*bus;auto services=all();
        (*b.bytes)[0x1F0242]=0x5A;  // MWR shadow: ex_dotmod keeps bits 4-6.
        auto s=called(0xE06F);s.a=c.a;s.x=c.x;s.y=c.y;s.p=c.error ? 0:pce::C;
        const auto r=run(b,services,s);
        require(r.exit.cycles==c.cycles,"ex_scrmod cycles differ");
        require(b.vdc.reg[10]==c.r10 && b.vdc.reg[11]==c.r11,"ex_scrmod horizontal registers differ");
        require(b.vdc.reg[12]==c.r12 && b.vdc.reg[13]==c.r13 && b.vdc.reg[14]==c.r14,"ex_scrmod vertical registers differ");
        require(b.vce.control==c.vce && (b.vdc.reg[9]&0xFF)==c.mwr && ram(b,0x2242)==c.mwr,"ex_scrmod VCE clock or MWR differs");
        require(r.exit.a==c.exit_a && r.exit.y==c.exit_y && ((r.exit.p&pce::C)!=0)==c.error,"ex_scrmod result differs");
        const std::uint8_t stored_a=c.error ? 0:c.a&5, stored_x=c.error ? 0x20:c.x, stored_y=c.error ? 0x1E:c.y;
        require(ram(b,0x2244)==stored_a && ram(b,0x2245)==stored_x && ram(b,0x2246)==stored_y,"ex_scrmod mode bytes differ");
        if(c.error)  // The fallback's BSR return address stays below SP.
            require(ram(b,0x2100+r.entry.sp)==0xE2 && ram(b,0x2100+r.entry.sp-1)==0xB1,"ex_scrmod fallback stack differs");
    }
}
// ex_colorcmd: the request at $221F moves 16-colour sets between RAM and the VCE
// through a TIA/TAI stub it builds at $2286.
void palette_command() {
    {   // Nothing requested: JMP, LDA, BNE not taken, RTS.
        auto bus=video_machine();auto& b=*bus;auto services=all();
        const auto r=run(b,services,called(0xE0E4));
        require(r.exit.cycles==4+5+2+7 && r.exit.a==0 && (r.exit.p&pce::Z),"ex_colorcmd idle path differs");
    }
    {   // Write one background and one sprite set.
        auto bus=video_machine();auto& b=*bus;auto services=all();
        for(unsigned i=0;i<64;++i)(*b.bytes)[0x1F0300+i]=static_cast<std::uint8_t>(i*7+1);
        const std::uint8_t request[]={0x00,0x23,0x01,0x20,0x23,0x01};  // $2220-$2225
        for(unsigned i=0;i<6;++i)(*b.bytes)[0x1F0220+i]=request[i];
        (*b.bytes)[0x1F021F]=0x02;
        auto s=called(0xE0E4);s.x=0x11;s.y=0x22;
        const auto r=run(b,services,s);
        // 19 entry + 26 stub setup; per set 41 length + 29 TII + 12 or 14 VCE address
        // + JSR 7 + TIA 17+7*32 (VCE accesses take one extra cycle) + RTS 7; 12 exit.
        require(r.exit.cycles==19+26+(41+29+12+7+241+7)+(41+29+14+7+241+7)+12,"ex_colorcmd write cycles differ");
        for(unsigned i=0;i<16;++i) {
            const auto color=[&](unsigned offset) {
                return static_cast<std::uint16_t>((((offset+1)*7+1)&1)<<8|((offset*7+1)&0xFF));
            };
            require(b.vce.palette[i]==color(2*i) && b.vce.palette[256+i]==color(32+2*i),"ex_colorcmd written colours differ");
        }
        require(b.vce.palette[16]==0 && b.vce.palette[272]==0,"ex_colorcmd wrote past the sets");
        require(ram(b,0x221F)==0 && ram(b,0x2286)==0xE3 && ram(b,0x2289)==0x04 && ram(b,0x228A)==0x04 &&
                ram(b,0x228B)==0x20 && ram(b,0x228C)==0x00 && ram(b,0x228D)==0x60,"ex_colorcmd stub differs");
        require(r.exit.x==0x11 && r.exit.y==0x22,"block transfers did not restore X/Y");
    }
    {   // Read one background set back: TAI alternates the VCE data ports.
        auto bus=video_machine();auto& b=*bus;auto services=all();
        const std::uint8_t stub[]={0xF3,0x04,0x04};  // Authored: TAI $0404, the card's read template at $E5F0.
        b.load(0x05F0,stub,3);
        for(unsigned i=0;i<16;++i)b.vce.palette[i]=static_cast<std::uint16_t>(0x100*(i&1)|i*9);
        const std::uint8_t request[]={0x00,0x24,0x01,0x00,0x00,0x00};
        for(unsigned i=0;i<6;++i)(*b.bytes)[0x1F0220+i]=request[i];
        (*b.bytes)[0x1F021F]=0x01;
        // 21 entry + TII 17+3*6 + 7; one set 41+29+12+7+(17+7*32)+7; no sprites 9; 12 exit.
        require(run(b,services,called(0xE0E4)).exit.cycles==21+35+7+337+9+12,"ex_colorcmd read cycles differ");
        for(unsigned i=0;i<16;++i)
            require(ram(b,0x2400+2*i)==((i*9)&0xFF) && ram(b,0x2401+2*i)==(0xFE|(i&1)),"ex_colorcmd read colours differ");
        require(ram(b,0x2286)==0xF3 && ram(b,0x2287)==0x04 && ram(b,0x2288)==0x04 && ram(b,0x221F)==0,"ex_colorcmd read stub differs");
    }
}
// Host configuration survives checkpoint restore: services keep replacing.
void restore_keeps_services() {
    auto bus=machine();auto& b=*bus;auto services=all();b.firmware=&services;
    pce::Cpu s=called(0xE096);
    const auto saved=pce::encode_checkpoint(b,s);
    pce::restore_checkpoint(b,s,saved);
    require(b.firmware==&services,"checkpoint restore dropped the firmware services");
    caller(b,s);
    require(pce::step(b,s,forever,pce::ExecutionPolicy::hybrid)==pce::Exit::executed &&
            services.calls(pce::FirmwareService::ex_dspon)==1 && s.interpreter_steps==0,"restored host did not replace");
    b.firmware=nullptr;
}
void refusals() {
    auto bus=machine();auto& b=*bus;auto services=all();
    auto s=called(0xE0BD);s.mpr[1]=0xF9;b.firmware=&services;
    refused([&]{pce::step(b,s,forever,pce::ExecutionPolicy::hybrid);},"wrong zero-page mapping accepted");
    s=called(0xE0BD);s.p=pce::D;
    refused([&]{pce::step(b,s,forever,pce::ExecutionPolicy::hybrid);},"decimal mode accepted");
    pce::FirmwareServices none;
    require(!none.entered(called(0xE0BD)),"disabled service intercepted");
    auto other=called(0xE0BD);other.mpr[7]=1;
    require(!services.entered(other),"service matched another MPR7");
    require(pce::firmware_service_named("ma_mul8u")==pce::FirmwareService::ma_mul8u && !pce::firmware_service_named("cd_read"),
            "service names differ");
    s=called(0xE0BD);
    require(pce::step(b,s,0,pce::ExecutionPolicy::hybrid)==pce::Exit::budget,"service ran past its deadline");
    b.firmware=nullptr;
}
// Authored stand-ins at $E400: ex_dspon as documented, a wrong ex_bgoff and a
// routine that never returns, then compared call by call.
void verifier() {
    auto bus=machine();auto& b=*bus;auto services=all();
    const std::uint8_t table[]={0x4C,0x00,0xE4, 0x4C,0x10,0xE4, 0x4C,0x20,0xE4};
    b.load(0x0096,table,3);b.load(0x008D,table+3,3);b.load(0x0090,table+6,3);
    const std::uint8_t dspon[]={0xE7,0xF3,0xF7,0xF3,0x60};            // SMB6 $F3; SMB7 $F3; RTS
    const std::uint8_t bgoff[]={0xA5,0xF3,0x29,0x7F,0x85,0xF3,0x60}; // LDA; AND #$7F; STA; RTS
    const std::uint8_t stuck[]={0x80,0xFE};                          // BRA *
    b.load(0x0400,dspon,sizeof dspon);b.load(0x0410,bgoff,sizeof bgoff);b.load(0x0420,stuck,sizeof stuck);
    const auto compare=[&](std::uint16_t entry,std::uint64_t limit) {
        pce::FirmwareVerifier verify(services,limit);
        auto s=called(entry);caller(b,s);(*b.bytes)[0x1F00F3]=0x81;
        const auto before=pce::encode_checkpoint(b,s);
        for(;;) {
            verify.begin(b,s);
            require(verify.active(),"verifier did not open the call");
            require(pce::step(b,s,forever,pce::ExecutionPolicy::interpreter_only)==pce::Exit::executed,"real routine stopped");
            if(auto out=verify.after(b,s)) {
                require(out->sequence==1,"comparison sequence differs");
                return std::make_pair(*out,std::make_pair(before,s));
            }
        }
    };
    {
        const auto [c,state]=compare(0xE096,100);
        require(c.result=="matched",c.difference.c_str());
        require(c.real_steps==4 && c.real.pc==0x4003 && ram(b,0x20F3)==0xC1,"real routine did not drive the run");
        require(state.second.interpreter_steps==4 && services.calls(pce::FirmwareService::ex_dspon)==1,
                "run did not continue on the real routine");
        require(pce::firmware_comparison_json(c).find("\"result\":\"matched\"")!=std::string::npos,"comparison JSON differs");
    }
    {
        const auto [c,state]=compare(0xE08D,100);
        require(c.result=="mismatched" && c.difference=="a real 1 replaced 0","wrong routine not reported");
        require(ram(b,0x20F3)==0x01,"run did not keep the real routine's effect");
        require(pce::firmware_comparison_json(c).find("\"replaced_accesses\":[")!=std::string::npos,"mismatch JSON lacks accesses");
    }
    {
        const auto [c,state]=compare(0xE090,10);
        require(c.result=="unreturned" && c.real_steps==10,"unreturned routine not reported");
    }
    pce::FirmwareVerifier idle(services);
    auto s=called(0xE096);s.mpr[7]=2;idle.begin(b,s);
    require(!idle.active(),"verifier opened a call at another MPR7");
}
}

int main() {
    try {
        display();getver();setvec();binbcd();mul8u();vdc_routines();sprite_routines();screen_mode();palette_command();restore_keeps_services();refusals();verifier();
        std::cout<<"firmware service checks: "<<checks<<'\n';
        return 0;
    } catch(const std::exception& error) {
        std::cerr<<"firmware service tests failed: "<<error.what()<<" after "<<checks<<" checks\n";
        return 1;
    }
}
