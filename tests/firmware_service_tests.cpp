#include "pce/runtime.hpp"
#include "pce/checkpoint.hpp"
#include "pce/firmware_services.hpp"
#include "pce/sector.hpp"
#include "pce/boot_state.hpp"
#include <filesystem>
#include <fstream>
#include <random>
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
Call run(pce::Bus& b,pce::FirmwareServices& services,pce::Cpu s,bool fast=true) {
    caller(b,s);const auto entry=s;
    b.firmware=&services;
    require(pce::step(b,s,forever,pce::ExecutionPolicy::hybrid)==pce::Exit::executed,"service did not complete");
    b.firmware=nullptr;
    require(s.pc==0x4003 && s.sp==entry.sp+2,"service did not return to its caller");
    require(s.native_steps==0 && s.interpreter_steps==0,"service counted as an instruction step");
    const auto ticks=s.ticks-entry.ticks,cycles=s.cycles-entry.cycles;
    if(fast)require(ticks==cycles*3,"service ticks differ from cycles at fast speed");
    else require(s.clock_divisor==3 && ticks>cycles*3,"slow-speed service did not return at fast speed");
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
// ma_div16u: _cx = _ax / _bx, _dx = remainder, through the same bank 3 wrapper.
void div16u() {
    struct Case {unsigned dividend,divisor,quotient,remainder;};
    for(const auto& c:{Case{1000,7,142,6},Case{0xFFFF,1,0xFFFF,0},Case{0x1234,0x1234,1,0},Case{5,0x8000,0,5},
                       Case{0xFFFF,0xFFFF,1,0},Case{40000,300,133,100}}) {
        auto bus=machine();auto& b=*bus;auto services=all();
        (*b.bytes)[0x1F00F8]=std::uint8_t(c.dividend);(*b.bytes)[0x1F00F9]=std::uint8_t(c.dividend>>8);
        (*b.bytes)[0x1F00FA]=std::uint8_t(c.divisor);(*b.bytes)[0x1F00FB]=std::uint8_t(c.divisor>>8);
        auto s=called(0xE0C9);s.p=pce::I;
        const auto r=run(b,services,s);
        require((ram(b,0x20FC)|ram(b,0x20FD)<<8)==c.quotient && (ram(b,0x20FE)|ram(b,0x20FF)<<8)==c.remainder,
                "quotient or remainder differs");
        require(r.exit.x==0 && r.exit.mpr[6]==0x07 && ram(b,0x22BB)==0x07 && (r.exit.p&(pce::I|pce::Z))==(pce::I|pce::Z),
                "division registers, MPR6 or flags differ");
    }
    // Zero divisor: _cx cleared, _dx kept. JMP 4, bank in 38, JSR 7, test and clear
    // 25 (LDA/ORA 8, BNE 2, two STZ 8, RTS 7), BRA 4 and restore 31.
    auto bus=machine();auto& b=*bus;auto services=all();
    (*b.bytes)[0x1F00F8]=0x34;(*b.bytes)[0x1F00FC]=0x55;(*b.bytes)[0x1F00FE]=0x66;
    auto s=called(0xE0C9);s.p=pce::C;s.a=0x77;
    const auto r=run(b,services,s);
    require(ram(b,0x20FC)==0 && ram(b,0x20FD)==0 && ram(b,0x20FE)==0x66,"zero divisor result differs");
    require(r.exit.cycles==109 && r.exit.a==0 && r.exit.p==(pce::C|pce::Z),"zero divisor cycles or flags differ");
}
// ex_joysns on a five-port multitap: held (pressed = 1), previous, newly pressed.
std::unique_ptr<pce::Bus> pad_machine() {
    auto bus=machine();bus->kind[0xFF]=pce::BankKind::io;bus->joypad.enabled=true;bus->joypad.set_multitap(true);
    return bus;
}
void joysns() {
    {
        auto bus=pad_machine();auto& b=*bus;auto services=all();
        b.joypad.set_pressed(0,0x21);b.joypad.set_pressed(2,0x48);b.joypad.set_pressed(4,0x0C);
        for(unsigned i=0;i<5;++i)(*b.bytes)[0x1F0228+i]=0x01;  // Previously: button I held on every pad.
        (*b.bytes)[0x1F0227]=0x00;  // Soft reset disabled on every pad.
        auto s=called(0xE063);s.y=0x99;
        const auto r=run(b,services,s);
        const std::uint8_t held[]={0x21,0x00,0x48,0x00,0x0C};
        for(unsigned i=0;i<5;++i) {
            require(ram(b,0x2228+i)==held[i] && ram(b,0x2232+i)==0x01,"held or previous pad state differs");
            require(ram(b,0x222D+i)==(held[i]&~0x01),"newly pressed buttons differ");
        }
        require(r.exit.y==5 && b.joypad.selected==4,"pad loop did not read ports 0-4");
        // JMP 4; setup 16 (two LDA/STA, CLY). Per pad 104: select 18 (LDA, STA, PHA/PLA,
        // two NOPs), save 10, directions 18, buttons select 16, combine 19, new 15,
        // INY/CPY/BCC 8. CLY 2; per pad mask test 22 (LDA, AND, BEQ taken, INY/CPY/BCC).
        // The last BCC of each loop falls through (-2). RTS 7.
        require(r.exit.cycles==4+16+(5*104-2)+2+(5*22-2)+7,"ex_joysns cycles differ");
    }
    {   // A host press due inside the call lands at that instruction: ports read
        // before it see the old buttons, ports read after it the new ones.
        struct Press final : pce::ServiceBoundary {
            pce::Bus& bus;unsigned calls=0;
            explicit Press(pce::Bus& b):bus(b) {}
            void before_instruction(pce::Cpu&) override {
                if(++calls==60)for(unsigned slot=0;slot<5;++slot)bus.joypad.set_pressed(slot,0x10);
            }
        };
        auto bus=pad_machine();auto& b=*bus;auto services=all();
        Press press(b);b.service_boundary=&press;
        run(b,services,called(0xE063));
        unsigned first_new=5;
        for(unsigned i=0;i<5;++i)if(ram(b,0x2228+i)==0x10 && first_new==5)first_new=i;
        require(first_new>0 && first_new<5 && press.calls>60,"in-call press did not split the pad reads");
        for(unsigned i=0;i<5;++i)require(ram(b,0x2228+i)==(i<first_new ? 0:0x10),"in-call press landed out of order");
    }
    {   // SELECT+RUN held with SELECT newly pressed on an enabled pad: the reset hook.
        auto bus=pad_machine();auto& b=*bus;auto services=all();
        b.joypad.set_pressed(1,0x0C);
        (*b.bytes)[0x1F0229]=0x08;(*b.bytes)[0x1F0227]=0x02;
        (*b.bytes)[0x1F0284]=0x00;(*b.bytes)[0x1F0285]=0x60;
        auto s=called(0xE063);caller(b,s);const auto sp=s.sp;b.firmware=&services;
        require(pce::step(b,s,forever,pce::ExecutionPolicy::hybrid)==pce::Exit::executed,"soft reset did not complete");
        b.firmware=nullptr;
        require(s.pc==0x6000 && s.sp==sp && ram(b,0x20E7)==0x80,"soft reset did not jump through $2284");
    }
}
// Backup RAM: a 2 KiB volume in bank $F7, formatted by hand here. Entries are
// a 16-bit length, a 16-bit negated checksum of the bytes after it, a 12-byte
// name and the data. Close waits for a VBlank edge, so the VDC raster runs.
std::unique_ptr<pce::Bus> bram_machine(bool formatted) {
    auto bus=machine();bus->kind[0xFF]=pce::BankKind::io;bus->enable_video();bus->enable_cd_control();
    if(formatted) {
        const std::uint8_t header[]={'H','U','B','M',0x00,0x88,0x10,0x80};
        bus->load(0x1EE000,header,8);
    }
    return bus;
}
std::uint8_t bram(pce::Bus& b,unsigned address) {return (*b.bytes)[0x1EE000+(address&0x7FF)];}
void set_args(pce::Bus& b,unsigned ax,unsigned bx,unsigned cx,unsigned dx) {
    const unsigned args[]={ax,bx,cx,dx};
    for(unsigned i=0;i<4;++i) {(*b.bytes)[0x1F00F8+2*i]=std::uint8_t(args[i]);(*b.bytes)[0x1F00F9+2*i]=std::uint8_t(args[i]>>8);}
}
unsigned word(pce::Bus& b,unsigned address) {return ram(b,address)|ram(b,address+1)<<8;}
// cd_read through the clocked CD transport, from an authored eight-sector disc:
// two sectors to CPU memory, then 300 bytes from the middle of a third.
struct AuthoredDisc final:pce::SectorProvider {
    pce::CdToc geometry;
    AuthoredDisc() {geometry.track_count=1;geometry.tracks[0]={0,4};geometry.leadout_lba=8;geometry.image_sha256=std::string(64,'a');}
    static std::uint8_t byte(std::uint32_t lba,unsigned i) {return static_cast<std::uint8_t>(0x5D+i*13+(i>>8)*7+lba*41);}
    const pce::CdToc& toc() const override {return geometry;}
    pce::Sector read(std::uint32_t lba) override {
        require(lba<8,"cd_read asked for a sector outside the authored disc");
        pce::Sector sector{};for(unsigned i=0;i<sector.size();++i)sector[i]=byte(lba,i);return sector;
    }
};
// Boot state (#129): a machine booted on an authored 256 KiB card is encoded
// with its ROM zeroed, restored onto card data derived from that card, and
// carries on with the same CPU, RAM and devices; the file binds both digests.
void boot_state_cycle() {
    std::vector<std::uint8_t> rom(262144);
    for(std::size_t i=0;i<rom.size();++i)rom[i]=static_cast<std::uint8_t>(i*7+i/8192+1);  // Never zero.
    std::vector<std::uint8_t> data;
    for(const auto bank:pce::card_data_banks)data.insert(data.end(),rom.begin()+bank*8192,rom.begin()+(bank+1)*8192);
    const auto machine_on=[](const std::vector<std::uint8_t>& image) {
        auto bus=std::make_unique<pce::Bus>();bus->configure_system_card(pce::SystemCardProfile::super,image);
        bus->enable_interrupts();bus->enable_joypad(true,true);return bus;
    };
    auto booted=machine_on(rom);pce::Cpu s;booted->power_on_cpu(s);
    s.pc=0x4000;s.a=0x12;s.x=0x34;s.mpr[2]=0x80;s.p=pce::I;
    for(unsigned i=0;i<256;++i)(*booted->bytes)[0x100000+i]=static_cast<std::uint8_t>(0xA5^i);  // Game RAM, bank $80.
    const auto core=pce::encode_boot_state(*booted,s);
    require((*booted->bytes)[0x1EDB]==rom[0x1EDB] && (*booted->bytes)[0x3FFFF]==rom[0x3FFFF],
            "encoding the boot state did not put the card ROM back");
    refused([&]{pce::Cpu t;pce::restore_checkpoint(*machine_on(rom),t,core);},
            "a boot state restored as an ordinary checkpoint");  // Its ROM is zero: no card bytes stored.
    auto card=machine_on(std::vector<std::uint8_t>(262144,0));pce::load_card_data(*card,data);
    pce::Cpu t;pce::restore_boot_state(*card,t,core);
    require(t.pc==0x4000 && t.a==0x12 && t.x==0x34 && t.mpr[2]==0x80 && t.ticks==s.ticks,"boot state CPU differs");
    for(unsigned i=0;i<256;++i)require((*card->bytes)[0x100000+i]==(0xA5^i),"boot state RAM differs");
    require(card->card_data_only && card->system_card_powered && card->kind[7]==pce::BankKind::unmapped &&
            card->kind[0x27]==pce::BankKind::unmapped && card->kind[0x21]==pce::BankKind::rom &&
            (*card->bytes)[card->backing_address(0x40000+0x1EDB)]==rom[0x1EDB] &&  // The mirror reads the card data.
            card->kind[0]==pce::BankKind::rom && (*card->bytes)[0x1EDB]==rom[0x1EDB] && (*card->bytes)[0x3E000]==rom[0x3E000],
            "card data layout or bytes lost in the restore");
    // An ordinary checkpoint stores the ROM: refused as a boot state.
    refused([&]{auto other=machine_on(std::vector<std::uint8_t>(262144,0));pce::load_card_data(*other,data);pce::Cpu u;
                pce::restore_boot_state(*other,u,pce::encode_checkpoint(*booted,s));},"a checkpoint with ROM bytes accepted as a boot state");
    // A different device profile is refused.
    refused([&]{auto other=std::make_unique<pce::Bus>();other->configure_system_card(pce::SystemCardProfile::super,std::vector<std::uint8_t>(262144,0));
                other->enable_interrupts();pce::load_card_data(*other,data);pce::Cpu u;pce::restore_boot_state(*other,u,core);},
            "a boot state restored onto another device profile");
    // The file: digests, round trip, damage and an existing name.
    const auto dir=std::filesystem::temp_directory_path()/("pce-boot-state-"+std::to_string(std::random_device{}()));
    std::filesystem::create_directories(dir);
    const auto path=(dir/"boot.pceboot").string();
    pce::BootStateHeader header;header.bios_sha256=std::string(64,'b');header.card_data_sha256=pce::card_data_sha256(rom);
    header.pc=s.pc;header.mpr=s.mpr;header.ticks=s.ticks;
    pce::write_boot_state(path,header,core);
    {
        std::ofstream file((dir/"data.bin"),std::ios::binary);file.write(reinterpret_cast<const char*>(data.data()),std::streamsize(data.size()));
    }
    require(header.card_data_sha256==pce::image_sha256((dir/"data.bin").string()),"card-data digest is not the extracted banks'");
    const auto read=pce::read_boot_state(path);
    require(read.core==core && read.header.pc==0x4000 && read.header.card_data_sha256==header.card_data_sha256 &&
            read.header.disc_sha256.empty() && read.header.ticks==s.ticks,"boot state file round trip differs");
    refused([&]{pce::write_boot_state(path,header,core);},"an existing boot state was replaced");
    {
        std::fstream file(path,std::ios::binary|std::ios::in|std::ios::out);file.seekp(40);file.put('\x7F');
    }
    refused([&]{pce::read_boot_state(path);},"a damaged boot state was read");
    std::filesystem::remove_all(dir);
}
// Card data (#129) in place of the BIOS, from an authored stand-in: the listed
// banks are card ROM (ex_getver reads its version bytes from bank 0), every
// other card bank is unmapped, card code without a replacement stops, and a
// checkpoint restore keeps that.
void card_data_only() {
    std::vector<std::uint8_t> data(pce::card_data_size,0);
    data[0x1EDB]=0x56;data[0x1EDC]=0x78;  // Bank 0 is first: $FEDB/$FEDC.
    {
        std::vector<std::uint8_t> wrong(pce::card_data_size-1);
        pce::Bus b;refused([&]{pce::load_card_data(b,wrong);},"card data of the wrong size accepted");
    }
    auto bus=std::make_unique<pce::Bus>();auto& b=*bus;pce::load_card_data(b,data);
    require(b.card_data_only && b.kind[0]==pce::BankKind::rom && b.kind[2]==pce::BankKind::rom &&
            b.kind[1]==pce::BankKind::rom && b.kind[7]==pce::BankKind::unmapped && b.kind[31]==pce::BankKind::rom,
            "card data banks mapped wrongly");
    b.kind[0xF8]=pce::BankKind::ram;b.kind[3]=pce::BankKind::rom;
    auto services=all();
    const auto r=run(b,services,called(0xE05A));
    require(r.exit.x==0x56 && r.exit.y==0x78,"ex_getver did not read the card data's version bytes");
    pce::Cpu code=called(0xE000);  // Card code with no replacement.
    b.firmware=&services;
    bool stopped=false;
    try {pce::step(b,code,forever,pce::ExecutionPolicy::hybrid);}
    catch(const pce::Fault& fault) {stopped=std::string(fault.what()).find("has no replacement")!=std::string::npos;}
    require(stopped,"card code without a replacement ran on card data");
    pce::Cpu absent=called(0x4000);absent.mpr[2]=0x07;  // Card bank 7 is not part of the card data.
    refused([&]{b.read(absent,0x4000);},"an absent card bank was readable");
    const auto saved=pce::encode_checkpoint(b,r.exit);
    pce::Cpu restored=r.exit;pce::restore_checkpoint(b,restored,saved);
    require(b.card_data_only,"checkpoint restore dropped the card-data-only state");
    b.firmware=nullptr;
}
// Coverage (#89): entries into card routines the run did not declare are
// counted by entry, named when modelled. Only entries count: not other card
// PCs, not other MPR7 identities, not a step the deadline stops, and not a
// slot that holds no JMP (the real card's reset vector is $E0F3, whose NOP
// padding through $E0FF is its own reset code).
void unreplaced_coverage() {
    auto bus=machine();auto& b=*bus;
    const auto handler=pce::firmware_service_info(pce::FirmwareService::irq_vdc).entry;
    for(const unsigned pc:{0xE00Au,0xE0F3u,0xE200u,unsigned(handler)})(*b.bytes)[pc-0xE000]=0xEA;  // NOP
    const std::uint8_t jump[]={0x4C,0x00,0xE2};  // A jump-table slot: JMP $E200.
    b.load(0x0009,jump,3);
    pce::FirmwareServices services;services.enable(pce::FirmwareService::ex_getver);
    b.firmware=&services;
    auto at=[&](std::uint16_t pc,std::uint8_t mpr7=0,std::uint64_t deadline=forever) {
        pce::Cpu s=called(pc);s.mpr[7]=mpr7;pce::step(b,s,deadline,pce::ExecutionPolicy::hybrid);
    };
    at(0xE009);at(0xE009);at(0xE00A);at(0xE0F3);at(0xE200);at(handler);
    at(0xE009,0);  // Same entry again.
    {pce::Cpu s=called(0xE009);s.ticks=10;pce::step(b,s,10,pce::ExecutionPolicy::hybrid);}  // Deadline: not run.
    b.kind[0x10]=pce::BankKind::ram;at(0xE009,0x10);  // Another identity at the same PC.
    b.firmware=nullptr;
    require(services.unreplaced()==std::map<std::uint16_t,std::uint64_t>{{0xE009,3},{handler,1}},
            "unreplaced entries counted wrongly");
    run(b,services,called(0xE05A));
    require(services.calls(pce::FirmwareService::ex_getver)==1 && services.unreplaced().size()==2,
            "a declared service was counted as unreplaced");
    const auto json=services.status_json();
    require(json.find("\"unreplaced\":{")!=std::string::npos && json.find("\"irq_vdc\":1")!=std::string::npos,
            "status does not report unreplaced entries by name");
    pce::FirmwareVerifier verifier(services);
    pce::Cpu s=called(0xE009);verifier.begin(b,s);
    require(services.unreplaced().at(0xE009)==4,"verify mode did not count an unreplaced entry");
    require(verifier.status_json().find("\"unreplaced\":{")!=std::string::npos,"verify status lacks unreplaced entries");
}
// ex_getfnt ($F13D) rejects a code outside Shift-JIS before touching any font
// bank: A = 1, nothing written, the MPRs as they were.
void getfnt_rejects() {
    auto bus=machine();auto& b=*bus;auto services=all();
    (*b.bytes)[0x1F00F8]=0xFF;(*b.bytes)[0x1F00F9]=0xFF;(*b.bytes)[0x1F00FA]=0x00;(*b.bytes)[0x1F00FB]=0x24;
    (*b.bytes)[0x1F0400]=0x77;
    auto s=called(0xE060);
    const auto r=run(b,services,s);
    require(r.exit.a==1 && r.exit.mpr==s.mpr && ram(b,0x2400)==0x77,"ex_getfnt did not reject an invalid code");
}
// psg_bios ($FE25): saves X/Y and MPR6, maps card bank 2, dispatches _dh < 21
// through its 21-entry table into the bank-2 driver, and restores them. An
// out-of-range function returns _dh in A without dispatching.
void psg_dispatch() {
    auto bus=machine();auto& b=*bus;auto services=all();
    b.kind[0xFF]=pce::BankKind::io;b.enable_psg();b.enable_interrupts();  // psg_off stops the timer.
    pce::Cpu clock;
    const auto call=[&](std::uint8_t function,std::uint8_t al) {
        (*b.bytes)[0x1F00F8]=al;(*b.bytes)[0x1F00FF]=function;
        auto s=called(0xE0D8);s.x=0x5A;s.y=0xA5;s.ticks=clock.ticks;s.cycles=clock.cycles;
        const auto r=run(b,services,s);clock=r.exit;return r;
    };
    const auto out=call(0x15,0);
    require(out.exit.a==0x15 && out.exit.x==0x5A && out.exit.y==0xA5 && out.exit.mpr[6]==0x07,
            "psg_bios out-of-range function differs");
    const auto off=call(0x01,0);  // psg_off, in card bank 2.
    require(off.exit.x==0x5A && off.exit.y==0xA5 && off.exit.mpr[6]==0x07 && off.exit.mpr_latch==0x07,
            "psg_bios did not restore X, Y and MPR6 around the bank-2 driver");
    require(services.calls(pce::FirmwareService::psg_bios)==2,"psg_bios calls were not replaced");
}
// The card's timer handler ($E6CC): acknowledge, then (not re-entered, $E6 = 0)
// CLI and, with the PSG driver off ($E7 != 0), clear $E6 and RTI. With $F5 bit 2
// the game's own timer handler at ($2204) takes the whole interrupt instead: a
// call out with no return, which the game ends by its own RTI.
void timer_handler() {
    for(const bool game_hook:{false,true}) {
        auto bus=machine();auto& b=*bus;auto services=all();
        b.kind[0xFF]=pce::BankKind::io;b.enable_interrupts();
        const std::uint8_t vector[]={0xCC,0xE6};b.load(0x1FFA,vector,2);      // Timer -> $E6CC (authored).
        const std::uint8_t spin[]={0x80,0xFE};b.load(0x1F1000,spin,2);         // $3000: BRA $3000
        const std::uint8_t own[]={0xEE,0x00,0x31,0x8D,0x03,0x14,0x40};b.load(0x1F1010,own,7);  // INC $3100; ack; RTI
        (*b.bytes)[0x1F00E7]=1;(*b.bytes)[0x1F0204]=0x10;(*b.bytes)[0x1F0205]=0x30;
        if(game_hook)(*b.bytes)[0x1F00F5]=0x04;
        pce::Cpu s;s.mpr={0xFF,0xF8,0,0,0,0,0x07,0};s.pc=0x3000;s.sp=0xF0;s.p=0;
        b.write(s,0x0C00,0x01);b.write(s,0x0C01,0x01);b.write(s,0x1402,0x03);  // Timer only.
        b.firmware=&services;
        for(unsigned steps=0;s.irq_entries<3;++steps) {
            require(steps<100000,"timer interrupts did not arrive");
            require(pce::step(b,s,forever,pce::ExecutionPolicy::hybrid)==pce::Exit::executed,"timer handler step failed");
        }
        while(s.pc!=0x3000)require(pce::step(b,s,forever,pce::ExecutionPolicy::hybrid)==pce::Exit::executed,"timer handler step failed");
        b.firmware=nullptr;
        require(s.sp==0xF0 && !(s.p&pce::I) && ram(b,0x20E6)==0,"timer handler did not return to the interrupted code cleanly");
        require(services.calls(pce::FirmwareService::irq_timer)==3,"timer handler entries were not replaced");
        if(game_hook)require(services.called_out()==3 && ram(b,0x3100)==3 && services.suspensions().empty(),
                             "the game's own timer handler did not take each interrupt");
        else require(services.called_out()==0 && ram(b,0x3100)==0,"timer handler called out with the PSG driver off");
    }
}
// ex_vsync waits with interrupts on for the frame counter $2241 to change. The
// VBlank interrupt enters the card's VDC handler ($E889, replaced), which bumps
// the counter, calls the game's VSync hook at $2208 (an authored RAM routine,
// so the replacement calls out to it and resumes) and returns by RTI; ex_vsync
// then resumes from its suspension and returns.
void vsync_and_vdc_handler() {
    auto bus=machine();auto& b=*bus;auto services=all();
    b.kind[0xFF]=pce::BankKind::io;b.enable_video();b.enable_interrupts();b.joypad.enabled=true;  // The handler reads the pads.
    const std::uint8_t vector[]={0x89,0xE8};b.load(0x1FF8,vector,2);    // IRQ1 -> $E889 (authored).
    const std::uint8_t hook[]={0xEE,0x00,0x31,0x60};b.load(0x1F1000,hook,4);  // INC $3100; RTS
    (*b.bytes)[0x1F0208]=0x00;(*b.bytes)[0x1F0209]=0x30;(*b.bytes)[0x1F00F5]=0x10;  // Hook on.
    auto s=called(0xE07B);caller(b,s);const auto entry_sp=s.sp;
    b.write(s,0x1402,0x05);  // IRQ1 only.
    b.firmware=&services;
    unsigned steps=0;
    while(s.pc!=0x4003) {
        require(++steps<2000000,"ex_vsync never returned");
        require(pce::step(b,s,forever,pce::ExecutionPolicy::hybrid)==pce::Exit::executed,"ex_vsync step failed");
    }
    b.firmware=nullptr;
    require(s.sp==entry_sp+2 && ram(b,0x2241)==1 && ram(b,0x3100)==1,"one frame was not waited, or the hook did not run once");
    require(services.calls(pce::FirmwareService::irq_vdc)==1 && services.calls(pce::FirmwareService::ex_vsync)==1,
            "the VDC handler or ex_vsync did not run as replacements");
    require(services.suspended()==1 && services.called_out()==1 && services.suspensions().empty(),
            "the interrupt or the hook did not leave and resume the card exactly once");
    require(!(s.p&pce::I) && (b.vdc.reg[5]&0x08),"ex_vsync left interrupts off or VBlank IRQ disabled");
}
// cd_base sets the base sectors without the drive in its LBA and BCD MSF forms
// (the latter through card bank 1 and decimal arithmetic): MSF 00:02:20 is
// LBA 20, as MSF counts the 150-sector lead-in. _cl bit 1 keeps the first base.
void cd_base_modes() {
    auto bus=machine();auto& b=*bus;auto services=all();
    const auto call=[&](unsigned al,unsigned ah,unsigned bl,unsigned bh,unsigned cl) {
        const unsigned regs[]={al,ah,bl,bh,cl,0,0,0};
        for(unsigned i=0;i<8;++i)(*b.bytes)[0x1F00F8+i]=static_cast<std::uint8_t>(regs[i]);
        return run(b,services,called(0xE006));
    };
    const auto base=[&](unsigned address) {return ram(b,address)<<16|ram(b,address+1)<<8|ram(b,address+2);};
    call(0x01,0x23,0x45,0x00,0x00);
    require(base(0x2274)==0x012345 && base(0x2277)==0x012345,"cd_base LBA form differs");
    const auto msf=call(0x00,0x02,0x20,0x40,0x02);
    require(base(0x2274)==0x012345 && base(0x2277)==20,"cd_base BCD MSF form differs");
    require(msf.exit.mpr[6]==0x07,"cd_base did not restore MPR6 after card bank 1");
}
void cd_read_sectors() {
    auto bus=machine();auto& b=*bus;auto services=all();
    b.kind[0xFF]=pce::BankKind::io;b.enable_cd_transport();b.enable_adpcm();
    b.cd.set_sector_provider(std::make_shared<AuthoredDisc>());
    // _ax bytes, _bx destination, _cl:_ch:_dl sector (base 0), _dh type 0.
    const auto read=[&](unsigned sector,unsigned length,unsigned destination,std::uint64_t ticks) {
        (*b.bytes)[0x1F00F8]=std::uint8_t(length);(*b.bytes)[0x1F00F9]=std::uint8_t(length>>8);
        (*b.bytes)[0x1F00FA]=std::uint8_t(destination);(*b.bytes)[0x1F00FB]=std::uint8_t(destination>>8);
        (*b.bytes)[0x1F00FC]=0;(*b.bytes)[0x1F00FD]=0;(*b.bytes)[0x1F00FE]=std::uint8_t(sector);(*b.bytes)[0x1F00FF]=0;
        auto s=called(0xE009);s.ticks=ticks;s.cycles=ticks/3;
        return run(b,services,s);
    };
    const auto first=read(3,0x1000,0x2400,0);
    require(first.exit.a==0 && services.suspended()==0,"cd_read of two sectors failed");
    for(unsigned i=0;i<0x1000;++i)require(ram(b,0x2400+i)==AuthoredDisc::byte(3+i/2048,i%2048),"cd_read sector bytes differ");
    const auto partial=read(6,300,0x3400,first.exit.ticks);
    require(partial.exit.a==0,"cd_read of part of a sector failed");
    for(unsigned i=0;i<300;++i)require(ram(b,0x3400+i)==AuthoredDisc::byte(6,i),"cd_read partial bytes differ");
    require(ram(b,0x3400+300)==0,"cd_read wrote past the requested length");
}
// ad_read is resumable: a timer IRQ due inside it is taken at that card
// instruction (the authored handler at $3000 acknowledges and RTIs), and the
// routine continues where it stopped, ending with the same bytes as a run
// without interrupts.
void resumable_ad_read() {
    const auto device=[] {
        auto bus=machine();bus->kind[0xFF]=pce::BankKind::io;bus->enable_cd_control();bus->enable_adpcm();
        bus->enable_interrupts();
        for(unsigned i=0;i<200;++i)bus->adpcm.ram[0x100+i]=static_cast<std::uint8_t>(i*5+1);
        const std::uint8_t vectors[]={0x00,0x30};  // Timer vector $FFFA -> $3000 (card bank 0, authored).
        bus->load(0x1FFA,vectors,2);
        const std::uint8_t handler[]={0x8D,0x03,0x14,0x40};  // STA $1403 (acknowledge), RTI
        bus->load(0x1F1000,handler,4);
        return bus;
    };
    const auto args=[](pce::Bus& b) {set_args(b,200,0x2400,0x0100,0x0000);};  // 200 bytes, to RAM $2400
    std::vector<std::uint8_t> expected;
    {
        auto bus=device();auto& b=*bus;auto services=all();args(b);
        const auto r=run(b,services,called(0xE036));
        require(r.exit.a==0 && services.suspended()==0,"ad_read without interrupts differs");
        for(unsigned i=0;i<200;++i)expected.push_back(ram(b,0x2400+i));
        for(unsigned i=0;i<200;++i)require(expected[i]==static_cast<std::uint8_t>(i*5+1),"ad_read bytes differ");
    }
    auto bus=device();auto& b=*bus;auto services=all();args(b);
    auto s=called(0xE036);caller(b,s);const auto entry_sp=s.sp;
    b.write(s,0x0C00,0x01);b.write(s,0x0C01,0x01);b.write(s,0x1402,0x03);  // Timer every 2 counts, timer IRQ only.
    b.firmware=&services;
    unsigned steps=0;
    while(s.pc!=0x4003) {
        require(++steps<100000,"interrupted ad_read never returned");
        require(pce::step(b,s,forever,pce::ExecutionPolicy::hybrid)==pce::Exit::executed,"interrupted ad_read step failed");
        if(s.pc==0x3000)require(services.suspensions().size()==1 && (services.suspensions()[0].pc>>8)>=0xF4,
                                "interrupt did not stop ad_read at one of its card instructions");
    }
    b.firmware=nullptr;
    require(s.sp==entry_sp+2 && s.a==0 && services.calls(pce::FirmwareService::ad_read)==1,"interrupted ad_read did not return once");
    require(services.suspended()>=2 && services.suspensions().empty() && s.irq_entries==services.suspended(),
            "interrupts were not taken inside ad_read, or a suspension stayed open");
    for(unsigned i=0;i<200;++i)require(ram(b,0x2400+i)==expected[i],"interrupted ad_read bytes differ");
}
// CD/ADPCM routines that never wait on the drive. Cycles from the instruction
// table: TRB abs 7, and Z after TRB is the result's (the HuC6280 rule).
void cd_adpcm_status() {
    const auto device=[] {
        auto bus=machine();bus->kind[0xFF]=pce::BankKind::io;bus->enable_cd_control();bus->enable_adpcm();return bus;
    };
    {   // cd_fade: JMP 4, AND 2, STA 5, RTS 7.
        auto bus=device();auto& b=*bus;auto services=all();
        auto s=called(0xE02D);s.a=0xFA;
        const auto r=run(b,services,s);
        require(r.exit.a==0x0A && r.exit.cycles==18,"cd_fade result or cycles differ");
    }
    {   // ad_stop: JMP 4, two LDA/TRB 18, five STZ 25, RTS 7.
        auto bus=device();auto& b=*bus;auto services=all();
        for(const unsigned address:{0x22A5U,0x229DU,0x229EU,0x229FU,0x22A0U})(*b.bytes)[0x1F0000+(address&0x1FFF)]=0x77;
        const auto r=run(b,services,called(0xE042));
        for(const unsigned address:{0x22A5U,0x229DU,0x229EU,0x229FU,0x22A0U})require(ram(b,address)==0,"ad_stop state not cleared");
        require(r.exit.a==0x60 && r.exit.cycles==54 && (r.exit.p&pce::Z) && !(b.adpcm.control&0x60),
                "ad_stop register, flags or cycles differ");
    }
    {   // ad_stat idle: both BNEs fall through, 45 cycles; X = busy, A = playing.
        auto bus=device();auto& b=*bus;auto services=all();
        const auto r=run(b,services,called(0xE045));
        require(r.exit.a==0 && r.exit.x==0 && (r.exit.p&pce::Z) && r.exit.cycles==45,"ad_stat idle result differs");
    }
}
void backup_ram() {
    {   // Unformatted: open fails, closes, and returns A=$FF to the caller.
        auto bus=bram_machine(false);auto& b=*bus;auto services=all();
        auto s=called(0xE04B);s.mpr[4]=0x42;
        const auto r=run(b,services,s,false);
        require(r.exit.a==0xFF && r.exit.mpr==s.mpr && !(r.exit.p&pce::I) && r.exit.clock_divisor==3,
                "bm_free on an unformatted volume differs");
        require(ram(b,0x22B5+4)==0x42 && !b.cd.bram_unlocked,"bm open did not save MPRs or lock BRAM again");
    }
    auto bus=bram_machine(true);auto& b=*bus;auto services=all();
    pce::Cpu clock;  // Calls follow each other on one machine: time only moves forward.
    const auto call=[&](std::uint16_t entry) {
        auto s=called(entry);s.ticks=clock.ticks;s.cycles=clock.cycles;
        const auto r=run(b,services,s,false);clock=r.exit;return r;
    };
    const std::uint8_t name[12]={'F','I','L','E','-','O','N','E',' ',' ',' ',' '};
    const std::uint8_t data[5]={0x11,0x22,0x33,0x44,0x55};
    for(unsigned i=0;i<12;++i)(*b.bytes)[0x1F0400+i]=name[i];
    for(unsigned i=0;i<5;++i)(*b.bytes)[0x1F0500+i]=data[i];
    unsigned sum=0;for(auto x:name)sum+=x;for(auto x:data)sum+=x;
    set_args(b,0x2400,0x2500,5,0);
    require(call(0xE051).exit.a==0,"bm_write did not create the entry");
    // Entry at $8010: length 4+12+5, checksum, name, data; the directory ends at $8025.
    require(bram(b,0x8010)==0x15 && bram(b,0x8011)==0 && (bram(b,0x8012)|bram(b,0x8013)<<8)==((0x10000-sum)&0xFFFF),
            "bm_write entry header differs");
    for(unsigned i=0;i<12;++i)require(bram(b,0x8014+i)==name[i],"bm_write name differs");
    for(unsigned i=0;i<5;++i)require(bram(b,0x8020+i)==data[i],"bm_write data differs");
    require(bram(b,0x8006)==0x25 && bram(b,0x8007)==0x80 && bram(b,0x8025)==0 && bram(b,0x8026)==0,
            "bm_write directory end differs");
    set_args(b,0x2400,0x2600,10,0);  // Asking for 10 reads the 5 there are.
    require(call(0xE04E).exit.a==0 && word(b,0x20FC)==5,"bm_read result differs");
    for(unsigned i=0;i<5;++i)require(ram(b,0x2600+i)==data[i],"bm_read data differs");
    set_args(b,1,0x2700,0,0);
    require(call(0xE057).exit.a==0 && ram(b,0x20F8)==1,"bm_files result differs");
    for(unsigned i=0;i<12;++i)require(ram(b,0x2700+i)==name[i],"bm_files name differs");
    require(ram(b,0x270C)==5 && ram(b,0x270D)==0,"bm_files data length differs");
    set_args(b,2,0x2700,0,0);
    require(call(0xE057).exit.a==1,"bm_files past the last entry differs");
    set_args(b,0,0,0,0);  // $0800 - $25 used - $12 for the next header.
    require(call(0xE04B).exit.a==0 && word(b,0x20FC)==0x07C9,"bm_free result differs");
    (*b.bytes)[0x1EE000+0x22]^=0xFF;  // Corrupt one data byte.
    set_args(b,0x2400,0x2600,5,0);
    require(call(0xE04E).exit.a==2,"bm_read did not report the bad checksum");
    (*b.bytes)[0x1F0400]='X';  // Unknown name.
    require(call(0xE04E).exit.a==1,"bm_read of a missing name differs");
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
    require(pce::firmware_service_named("ma_mul8u")==pce::FirmwareService::ma_mul8u && !pce::firmware_service_named("no_such_service"),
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
        display();getver();setvec();binbcd();mul8u();vdc_routines();sprite_routines();screen_mode();palette_command();div16u();joysns();backup_ram();cd_adpcm_status();resumable_ad_read();cd_read_sectors();cd_base_modes();vsync_and_vdc_handler();timer_handler();psg_dispatch();getfnt_rejects();card_data_only();unreplaced_coverage();boot_state_cycle();restore_keeps_services();refusals();verifier();
        std::cout<<"firmware service checks: "<<checks<<'\n';
        return 0;
    } catch(const std::exception& error) {
        std::cerr<<"firmware service tests failed: "<<error.what()<<" after "<<checks<<" checks\n";
        return 1;
    }
}
