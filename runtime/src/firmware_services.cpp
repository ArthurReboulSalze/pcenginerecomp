#include "pce/firmware_services.hpp"
#include "pce/checkpoint.hpp"
#include <algorithm>
#include <sstream>

namespace pce {
namespace {
constexpr std::array<FirmwareServiceInfo,firmware_service_count> table{{
    {"ex_getver",0xE05A},{"ex_setvec",0xE05D},{"ex_bgoff",0xE08D},{"ex_spron",0xE090},
    {"ex_dspon",0xE096},{"ex_dspoff",0xE099},{"ex_binbcd",0xE0B4},{"ma_mul8u",0xE0BD},
    {"ex_scrsiz",0xE069},{"ex_dotmod",0xE06C},{"ex_imode",0xE072},{"ex_vmode",0xE075},
    {"ex_hmode",0xE078},{"ex_rcron",0xE07E},{"ex_rcroff",0xE081},{"ex_irqon",0xE084},
    {"ex_setrcr",0xE0A8},{"ex_setred",0xE0AB},{"ex_setwrt",0xE0AE},{"ex_sprdma",0xE09F},
    {"ex_satclr",0xE0A2},{"ex_sprput",0xE0A5},{"ex_scrmod",0xE06F},{"ex_colorcmd",0xE0E4},
    {"ma_div16u",0xE0C9},{"ex_joysns",0xE063},
    {"bm_free",0xE04B},{"bm_read",0xE04E},{"bm_write",0xE051},{"bm_files",0xE057},
    {"cd_fade",0xE02D},{"ad_stop",0xE042},{"ad_stat",0xE045},{"ad_read",0xE036},{"cd_read",0xE009},{"ad_trans",0xE033},{"ad_cplay",0xE03F},{"cd_base",0xE006},{"cd_play",0xE012},
    {"ex_vsync",0xE07B},{"irq_vdc",0xE889},{"irq_timer",0xE6CC},{"irq_cd",0xE74F},
}};

// Guest-visible primitives with the interpreter's own operation semantics.
// Each charge() closes one modeled instruction: its accesses already happened
// at that instruction's start tick, its documented cycles advance the clock,
// and the next instruction starts (devices synced, interrupts sampled), so
// device time moves per instruction exactly as in the real routine. Nothing
// retires until the routine has returned; an interrupt sampled at its final
// RTS is serviced at the return address.
struct Routine {
    Bus& bus;
    Cpu& s;
    unsigned cycles=0;
    // A resumable routine's dispatcher handles every instruction boundary
    // itself (it may stop there for an interrupt), so charge() only counts.
    bool resumable=false;
    std::uint8_t read(std::uint16_t address) {return bus.read(s,address);}
    void write(std::uint16_t address,std::uint8_t value) {bus.write(s,address,value);}
    std::uint8_t zp(std::uint8_t address) {return read(static_cast<std::uint16_t>(0x2000|address));}
    void zp(std::uint8_t address,std::uint8_t value) {write(static_cast<std::uint16_t>(0x2000|address),value);}
    void charge(unsigned count,bool last=false) {
        cycles+=count;s.cycles+=count;s.ticks+=static_cast<std::uint64_t>(count)*s.clock_divisor;
        if(last || resumable)return;
        boundary();
    }
    void boundary() {
        if(bus.service_boundary)bus.service_boundary->before_instruction(s);
        bus.begin_instruction(s);
    }
    // ST0/ST1/ST2: the interpreter's fixed-port VDC write and its remaining cycles.
    void st(unsigned port,std::uint8_t value) {
        const auto before=s.cycles;const auto remaining=bus.write_vdc(s,port,value);
        cycles+=static_cast<unsigned>(s.cycles-before);charge(remaining);
    }
    // A store instruction: the interpreter's timed write (PSG flushes its base clocks).
    void store(std::uint16_t address,std::uint8_t value,unsigned base) {
        const auto before=s.cycles;const auto remaining=bus.write_timed(s,address,value,base);
        cycles+=static_cast<unsigned>(s.cycles-before);charge(remaining);
    }
    void push(std::uint8_t value) {pce::push(bus,s,value);}
    std::uint8_t pull() {return pce::pop(bus,s);}
    void push_word(std::uint16_t value) {push(static_cast<std::uint8_t>(value>>8));push(static_cast<std::uint8_t>(value));}
    void flag(std::uint8_t mask,bool on) {s.p=static_cast<std::uint8_t>(on ? s.p|mask:s.p&~mask);}
    // Binary-mode arithmetic only; services refuse an entry with D set.
    void adc(std::uint8_t value) {
        const unsigned sum=s.a+value+(s.p&C ? 1U:0U);
        flag(V,(~(s.a^value)&(s.a^sum)&0x80)!=0);flag(C,sum>0xFF);
        s.a=static_cast<std::uint8_t>(sum);s.nz(s.a);
    }
    void sbc(std::uint8_t value) {adc(static_cast<std::uint8_t>(~value));}
    void compare(std::uint8_t reg,std::uint8_t value) {
        flag(C,reg>=value);s.nz(static_cast<std::uint8_t>(reg-value));
    }
    void asl_a() {flag(C,(s.a&0x80)!=0);s.a=static_cast<std::uint8_t>(s.a<<1);s.nz(s.a);charge(2);}
    void rol_a() {
        const bool carry=(s.p&C)!=0;flag(C,(s.a&0x80)!=0);
        s.a=static_cast<std::uint8_t>((s.a<<1)|(carry ? 1:0));s.nz(s.a);charge(2);
    }
    void sax() {std::swap(s.a,s.x);charge(3);}
    void bit(std::uint8_t address,unsigned bit,bool set) { // RMBn/SMBn zero page
        const auto value=zp(address);const auto mask=static_cast<std::uint8_t>(1U<<bit);
        zp(address,static_cast<std::uint8_t>(set ? value|mask:value&~mask));charge(7);
    }
    void php() {push(static_cast<std::uint8_t>((s.p|B)&~T));charge(3);}
    void plp() {s.p=static_cast<std::uint8_t>(pull()&~B);charge(4);}
    void tma(unsigned index) {s.mpr_latch=s.mpr[index];s.a=s.mpr_latch;charge(4);}  // TMA #(1 << index)
    void tam(unsigned index) {s.mpr[index]=s.a;s.mpr_latch=s.a;charge(5);}
    void tma6() {tma(6);}
    void tam6() {tam(6);}
    // CSL/CSH: two cycles at the entry speed, the last at the selected one.
    void speed(unsigned divisor) {
        s.ticks+=2ULL*s.clock_divisor;s.cycles+=2;cycles+=2;s.clock_divisor=divisor;charge(1);
    }
    // RTS; the routine's own last one closes it, a subroutine's returns inside it.
    void rts(bool last=true) {
        const auto low=pull(),high=pull();
        s.pc=static_cast<std::uint16_t>((low|(unsigned(high)<<8))+1);charge(7,last);
    }
    void branch(bool taken) {charge(taken ? 4:2);}
    // JSR (7 cycles) or BSR (8) within the card: the return address minus one.
    void call(std::uint16_t return_pc,unsigned count) {push_word(return_pc);charge(count);}
    void lsr_a() {flag(C,(s.a&1)!=0);s.a=static_cast<std::uint8_t>(s.a>>1);s.nz(s.a);charge(2);}
    void eor(std::uint8_t value) {s.a^=value;s.nz(s.a);charge(2);}
    void adc_imm(std::uint8_t value) {adc(value);charge(2);}
    void lda(std::uint8_t value) {s.a=value;s.nz(s.a);charge(2);}
    void cla() {s.a=0;charge(2);}  // No flags.
    void clc() {flag(C,false);charge(2);}
    void tax() {s.x=s.a;s.nz(s.x);charge(2);}
    void tay() {s.y=s.a;s.nz(s.y);charge(2);}
    void txa() {s.a=s.x;s.nz(s.a);charge(2);}
    void tya() {s.a=s.y;s.nz(s.a);charge(2);}
    void dex() {--s.x;s.nz(s.x);charge(2);}
    void ina() {++s.a;s.nz(s.a);charge(2);}
    void rol(std::uint16_t address,unsigned count=7) {  // ROL abs (7) or zp (6) on work RAM.
        const auto value=read(address);const bool carry=(s.p&C)!=0;flag(C,(value&0x80)!=0);
        const auto result=static_cast<std::uint8_t>((value<<1)|(carry ? 1:0));
        write(address,result);s.nz(result);charge(count);
    }
    std::uint8_t lda_zp(std::uint8_t address) {s.a=zp(address);s.nz(s.a);charge(4);return s.a;}
    void sta_zp(std::uint8_t address,std::uint8_t value) {zp(address,value);charge(4);}
    // A block-transfer instruction (TII/TIA/TAI/...): the interpreter's stack
    // pushes, transfer and pops, with its own per-byte device timing.
    void block(std::uint8_t opcode,std::uint16_t source,std::uint16_t destination,std::uint16_t length) {
        const auto before=s.cycles;
        push(s.y);push(s.a);push(s.x);
        block_copy(bus,s,opcode,source,destination,length ? length:65536U);
        s.x=pull();s.a=pull();s.y=pull();
        bus.clock_cpu(s,3);
        cycles+=static_cast<unsigned>(s.cycles-before);charge(0);
    }
};

void require_entry(const Cpu& s,FirmwareService service,bool arithmetic) {
    const auto* name=firmware_service_info(service).name;
    if(s.mpr[0]!=0xFF || s.mpr[1]!=0xF8)
        throw Fault(std::string("firmware service ")+name+" requires MPR0=$FF and MPR1=$F8 at entry");
    if(s.p&T)throw Fault(std::string("firmware service ")+name+" entered with T set");
    if(arithmetic && (s.p&D))throw Fault(std::string("firmware service ")+name+" requires binary mode (D clear)");
}

void getver(Routine& r) {
    // The card's own version bytes, read through its mapped bank.
    r.charge(4);r.s.x=r.read(0xFEDB);r.s.nz(r.s.x);r.charge(5);
    r.s.y=r.read(0xFEDC);r.s.nz(r.s.y);r.charge(5);r.rts();
}
void setvec(Routine& r) {
    auto& s=r.s;
    r.charge(4);r.php();r.flag(I,true);r.charge(2);r.compare(s.a,6);r.charge(2);
    if(s.a==6) {
        // Reset hook: $2284/$2285 = X/Y.
        r.branch(false);r.write(0x2284,s.x);r.charge(5);r.write(0x2285,s.y);r.charge(5);r.branch(true);
    } else {
        // Vector A at $2200+2A; leaves X = 2A+1 and stack bytes below SP.
        r.branch(true);r.push(s.a);r.charge(3);r.push(s.y);r.charge(3);r.push(s.x);r.charge(3);
        r.asl_a();s.x=s.a;s.nz(s.x);r.charge(2);
        s.a=r.pull();s.nz(s.a);r.charge(4);r.write(static_cast<std::uint16_t>(0x2200+s.x),s.a);r.charge(5);
        ++s.x;s.nz(s.x);r.charge(2);
        s.a=r.pull();s.nz(s.a);r.charge(4);r.write(static_cast<std::uint16_t>(0x2200+s.x),s.a);r.charge(5);
        s.a=r.pull();s.nz(s.a);r.charge(4);
    }
    r.plp();r.rts();
}
// CR shadow at $20F3: bit 6 sprites, bit 7 background; applied at VBlank.
void display(Routine& r,FirmwareService service) {
    r.charge(4);
    switch(service) {
    case FirmwareService::ex_bgoff: r.bit(0xF3,7,false);break;
    case FirmwareService::ex_spron: r.bit(0xF3,6,true);break;
    case FirmwareService::ex_dspon: r.bit(0xF3,6,true);r.bit(0xF3,7,true);break;
    default: r.bit(0xF3,6,false);r.bit(0xF3,7,false);break;
    }
    r.rts();
}
void binbcd(Routine& r) {
    auto& s=r.s;
    r.charge(4);r.compare(s.a,0x64);r.charge(2);
    if(s.p&C) {r.branch(true);r.rts();return;} // 100 or more: C set, A unchanged.
    r.branch(false);r.push(s.x);r.charge(3);s.x=0xFF;s.nz(s.x);r.charge(2);r.flag(C,true);r.charge(2);
    for(;;) { // Tens by repeated subtraction.
        ++s.x;s.nz(s.x);r.charge(2);r.sbc(0x0A);r.charge(2);
        if(!(s.p&C)) {r.branch(false);break;}
        r.branch(true);
    }
    r.adc(0x0A);r.charge(2);r.sax();
    for(unsigned shift=0;shift<4;++shift)r.asl_a();
    r.zp(0xEC,s.x);r.charge(4);r.adc(r.zp(0xEC));r.charge(4);
    s.x=r.pull();s.nz(s.x);r.charge(4);r.flag(C,false);r.charge(2);r.rts();
}
// The card's arithmetic lives in bank 3: a BSR to $FDC2 maps it at MPR6, saving
// the caller's bank at $22BB; the routine's BRA to $FDCE restores it, keeping A
// and the result flags.
void bank_in(Routine& r,std::uint16_t return_pc) {
    auto& s=r.s;
    r.call(return_pc,8);
    r.push(s.a);r.charge(3);r.tma6();r.write(0x22BB,s.a);r.charge(5);
    s.a=3;s.nz(s.a);r.charge(2);r.tam6();s.a=r.pull();s.nz(s.a);r.charge(4);r.rts(false);
}
void bank_out(Routine& r) {
    auto& s=r.s;
    r.branch(true);r.php();r.push(s.a);r.charge(3);s.a=r.read(0x22BB);s.nz(s.a);r.charge(5);
    r.tam6();s.a=r.pull();s.nz(s.a);r.charge(4);r.plp();r.rts();
}
void mul8u(Routine& r) {
    auto& s=r.s;
    r.charge(4);bank_in(r,0xFDE0);
    // _cx = _al * _bl by 16-bit shift-and-add over X:A.
    r.push_word(0xFDE3);r.charge(7);
    s.a=r.zp(0xF8);s.nz(s.a);r.charge(4);s.x=r.zp(0xFA);s.nz(s.x);r.charge(4);
    r.zp(0xFC,s.a);r.charge(4);s.a=0;r.charge(2);s.y=8;s.nz(s.y);r.charge(2);
    const auto multiplicand=r.zp(0xFC);
    do {
        r.asl_a();r.sax();r.rol_a();r.sax();
        if(!(s.p&C)) r.branch(true);
        else {
            r.branch(false);r.flag(C,false);r.charge(2);r.adc(multiplicand);r.charge(4);
            if(!(s.p&C)) r.branch(true);
            else {r.branch(false);++s.x;s.nz(s.x);r.charge(2);}
        }
        --s.y;s.nz(s.y);r.charge(2);r.branch(s.y!=0);
    } while(s.y);
    r.zp(0xFD,s.x);r.charge(4);r.zp(0xFC,s.a);r.charge(4);r.rts(false);
    bank_out(r);
}
// _cx = _ax / _bx, remainder in _dx, by 16 restoring shift-subtract steps.
// A zero divisor clears _cx and leaves _dx.
void div16u(Routine& r) {
    auto& s=r.s;
    r.charge(4);bank_in(r,0xFE03);r.call(0xFE06,7);
    r.lda_zp(0xFA);s.a|=r.zp(0xFB);s.nz(s.a);r.charge(4);
    if(!s.a) {
        r.branch(false);r.sta_zp(0xFC,0);r.sta_zp(0xFD,0);
    } else {
        r.branch(true);
        r.sta_zp(0xEC,r.lda_zp(0xFA));r.sta_zp(0xED,r.lda_zp(0xFB));
        r.lda_zp(0xF8);r.asl_a();r.sta_zp(0xFC,s.a);r.lda_zp(0xF9);r.rol_a();r.sta_zp(0xFD,s.a);
        r.sta_zp(0xFE,0);r.sta_zp(0xFF,0);s.x=0x10;s.nz(s.x);r.charge(2);
        do {
            r.rol(0x20FE,6);r.rol(0x20FF,6);
            r.lda_zp(0xFF);r.compare(s.a,r.zp(0xED));r.charge(4);
            if(s.a!=r.zp(0xED)) r.branch(true);
            else {r.branch(false);r.lda_zp(0xFE);r.compare(s.a,r.zp(0xEC));r.charge(4);}
            if(!(s.p&C)) r.branch(true);
            else {
                r.branch(false);
                r.lda_zp(0xFE);r.sbc(r.zp(0xEC));r.charge(4);r.sta_zp(0xFE,s.a);
                r.lda_zp(0xFF);r.sbc(r.zp(0xED));r.charge(4);r.sta_zp(0xFF,s.a);
            }
            r.rol(0x20FC,6);r.rol(0x20FD,6);r.dex();r.branch(s.x!=0);
        } while(s.x);
    }
    r.rts(false);bank_out(r);
}

// VDC register helpers. $20F7 shadows the selected VDC register; $0000 selects
// it, $0002/$0003 write its low/high data byte (MPR0 = $FF maps them to I/O).
void select(Routine& r,std::uint8_t reg) {
    r.s.a=reg;r.s.nz(r.s.a);r.charge(2);r.zp(0xF7,r.s.a);r.charge(4);r.store(0x0000,r.s.a,5);
}
void load_abs(Routine& r,std::uint16_t address) {r.s.a=r.read(address);r.s.nz(r.s.a);r.charge(5);}
void and_abs(Routine& r,std::uint16_t address) {r.s.a&=r.read(address);r.s.nz(r.s.a);r.charge(5);}
void ora_abs(Routine& r,std::uint16_t address) {r.s.a|=r.read(address);r.s.nz(r.s.a);r.charge(5);}
void and_imm(Routine& r,std::uint8_t value) {r.s.a&=value;r.s.nz(r.s.a);r.charge(2);}

// MWR shadow $2242: ex_scrsiz sets the map-size bits 4-6, ex_dotmod the rest.
void mwr_body(Routine& r,FirmwareService service,bool last) {
    auto& s=r.s;
    if(service==FirmwareService::ex_scrsiz) {
        and_imm(r,0x07);for(unsigned shift=0;shift<4;++shift)r.asl_a();
        s.y=s.a;s.nz(s.y);r.charge(2);s.a=0x8F;s.nz(s.a);r.charge(2);r.branch(true);
    } else {
        and_imm(r,0x8F);s.y=s.a;s.nz(s.y);r.charge(2);s.a=0x70;s.nz(s.a);r.charge(2);
    }
    and_abs(r,0x2242);r.write(0x2242,s.a);r.charge(5);s.a=s.y;s.nz(s.a);r.charge(2);
    ora_abs(r,0x2242);r.write(0x2242,s.a);r.charge(5);
    select(r,0x09);load_abs(r,0x2242);r.store(0x0002,s.a,5);r.rts(last);
}
void mwr(Routine& r,FirmwareService service) {r.charge(4);mwr_body(r,service,true);}
// CR high-byte shadow $20F4 (increment bits 3-4), then VDC R5 high.
void increment(Routine& r,FirmwareService service) {
    auto& s=r.s;r.charge(4);
    if(service==FirmwareService::ex_imode) {
        r.bit(0xF4,3,false);r.bit(0xF4,4,false);for(unsigned shift=0;shift<3;++shift)r.asl_a();
        and_imm(r,0x18);s.a|=r.zp(0xF4);s.nz(s.a);r.charge(4);r.zp(0xF4,s.a);r.charge(4);r.branch(true);
    } else if(service==FirmwareService::ex_vmode) {
        r.bit(0xF4,3,true);load_abs(r,0x2242);and_imm(r,0x30);
        if(!s.a) {r.branch(true);r.bit(0xF4,4,false);}
        else {
            r.branch(false);r.bit(0xF4,4,true);and_imm(r,0x01);
            if(s.a)r.branch(true);
            else {r.branch(false);r.bit(0xF4,3,false);r.branch(true);}
        }
    } else {
        r.bit(0xF4,3,false);r.bit(0xF4,4,false);
    }
    select(r,0x05);s.a=r.zp(0xF4);s.nz(s.a);r.charge(4);r.store(0x0003,s.a,5);r.rts();
}
// CR low-byte shadow $20F3 (bit 2 raster IRQ, bit 3 VBlank IRQ), then VDC R5 low.
void control(Routine& r,FirmwareService service) {
    auto& s=r.s;r.charge(4);
    if(service==FirmwareService::ex_rcron)r.bit(0xF3,2,true);
    else if(service==FirmwareService::ex_rcroff)r.bit(0xF3,2,false);
    else r.bit(0xF3,3,true);
    r.branch(true);
    select(r,0x05);s.a=r.zp(0xF3);s.nz(s.a);r.charge(4);r.store(0x0002,s.a,5);r.rts();
}
// X:A to one VDC register; RCR, BXR or MAWR (the last two leave VRAM data selected).
void set_register(Routine& r,FirmwareService service) {
    auto& s=r.s;r.charge(4);r.push(s.a);r.charge(3);
    select(r,service==FirmwareService::ex_setrcr ? 0x06:service==FirmwareService::ex_setred ? 0x01:0x00);
    s.a=r.pull();s.nz(s.a);r.charge(4);r.store(0x0002,s.a,5);r.store(0x0003,s.x,5);
    if(service!=FirmwareService::ex_setrcr)select(r,0x02);
    r.rts();
}
// SATB DMA source (VDC R19) from satb_addr at $2214/$2215.
void sprdma(Routine& r) {
    auto& s=r.s;r.charge(4);select(r,0x13);load_abs(r,0x2214);r.store(0x0002,s.a,5);
    load_abs(r,0x2215);r.store(0x0003,s.a,5);r.rts();
}

// The sprite table at satb_addr ($2214/$2215): cleared, or one entry written.
void satclr(Routine& r) {
    auto& s=r.s;r.charge(4);
    select(r,0x00);load_abs(r,0x2214);r.store(0x0002,s.a,5);load_abs(r,0x2215);r.store(0x0003,s.a,5);
    select(r,0x02);s.x=0;r.charge(2);
    do {r.st(2,0);r.st(3,0);--s.x;s.nz(s.x);r.charge(2);r.branch(s.x!=0);} while(s.x);
    r.write(0x2216,0);r.charge(5);r.rts();  // Next sprite slot = 0.
}
void sprput(Routine& r) {
    auto& s=r.s;r.charge(4);load_abs(r,0x2216);r.compare(s.a,0x40);r.charge(2);
    if(s.p&C) {r.branch(true);r.rts();return;}  // Table full: C set.
    r.branch(false);r.push(s.y);r.charge(3);
    select(r,0x00);load_abs(r,0x2216);r.asl_a();r.asl_a();r.flag(C,false);r.charge(2);
    r.adc(r.read(0x2214));r.charge(5);r.store(0x0002,s.a,5);
    load_abs(r,0x2215);r.adc(0);r.charge(2);r.store(0x0003,s.a,5);
    select(r,0x02);s.y=0;r.charge(2);
    do {
        s.a=r.read(static_cast<std::uint16_t>(0x2217+s.y));s.nz(s.a);r.charge(5);r.store(0x0002,s.a,5);++s.y;s.nz(s.y);r.charge(2);
        s.a=r.read(static_cast<std::uint16_t>(0x2217+s.y));s.nz(s.a);r.charge(5);r.store(0x0003,s.a,5);++s.y;s.nz(s.y);r.charge(2);
        r.compare(s.y,8);r.charge(2);r.branch(s.y!=8);
    } while(s.y!=8);
    {   // INC $2216: read-modify-write, the next slot.
        const auto value=static_cast<std::uint8_t>(r.read(0x2216)+1);s.nz(value);r.store(0x2216,value,7);
    }
    s.y=r.pull();s.nz(s.y);r.charge(4);r.rts();
}

// ex_joysns: reads the five multitap ports. $2228+n = buttons held (directions
// high nibble, I/II/SELECT/RUN low), $2232+n the previous value, $222D+n newly
// pressed. A pad whose $2227 bit is set and that newly presses SELECT while holding
// SELECT+RUN (soft reset) sets $E7 bit 7 and jumps through the hook at $2284.
void joysns(Routine& r) {
    auto& s=r.s;
    const auto nibble_delay=[&] {r.push(s.a);r.charge(3);s.a=r.pull();s.nz(s.a);r.charge(4);r.charge(2);r.charge(2);};
    r.charge(4);
    r.lda(0x01);r.store(0x1000,s.a,5);r.lda(0x03);r.store(0x1000,s.a,5);s.y=0;r.charge(2);
    do {
        const auto pad=static_cast<std::uint16_t>(s.y);
        r.lda(0x01);r.store(0x1000,s.a,5);nibble_delay();
        load_abs(r,0x2228+pad);r.write(0x2232+pad,s.a);r.charge(5);
        load_abs(r,0x1000);for(unsigned shift=0;shift<4;++shift)r.asl_a();r.write(0x2228+pad,s.a);r.charge(5);
        r.store(0x1000,0,5);nibble_delay();
        load_abs(r,0x1000);and_imm(r,0x0F);ora_abs(r,0x2228+pad);r.eor(0xFF);r.write(0x2228+pad,s.a);r.charge(5);
        s.a^=r.read(0x2232+pad);s.nz(s.a);r.charge(5);and_abs(r,0x2228+pad);r.write(0x222D+pad,s.a);r.charge(5);
        ++s.y;s.nz(s.y);r.charge(2);r.compare(s.y,5);r.charge(2);r.branch(s.y<5);
    } while(s.y<5);
    s.y=0;r.charge(2);
    do {
        const auto pad=static_cast<std::uint16_t>(s.y);
        load_abs(r,0x2227);s.a&=static_cast<std::uint8_t>(1U<<s.y);s.nz(s.a);r.charge(5);  // The card's pad-bit table.
        if(s.a) {
            r.branch(false);load_abs(r,0x222D+pad);r.compare(s.a,0x04);r.charge(2);
            if(s.a==0x04) {
                r.branch(false);load_abs(r,0x2228+pad);r.compare(s.a,0x0C);r.charge(2);
                if(s.a==0x0C) {  // JMP ($2284): the game's reset hook; never returns here.
                    r.branch(false);r.lda(0x80);r.sta_zp(0xE7,s.a);
                    s.pc=static_cast<std::uint16_t>(r.read(0x2284)|(unsigned(r.read(0x2285))<<8));r.charge(7,true);
                    return;
                }
            }
            r.branch(true);
        } else r.branch(true);
        ++s.y;s.nz(s.y);r.charge(2);r.compare(s.y,5);r.charge(2);r.branch(s.y<5);
    } while(s.y<5);
    r.rts();
}

// CD and ADPCM routines that complete without waiting on the drive.
// TRB abs (7 cycles) on a device register: N/V from the old value, Z from the
// result. That is the HuC6280's rule (MAME h6280, Geargrafx), not the 65C02's A & M.
void trb(Routine& r,std::uint16_t address) {
    auto& s=r.s;const auto value=r.read(address);const auto result=static_cast<std::uint8_t>(value&~s.a);
    s.p=static_cast<std::uint8_t>((s.p&~(N|V|Z))|(value&0xC0)|(result==0 ? Z:0));
    r.store(address,result,7);
}
void cd_fade(Routine& r) {  // $F392: the fade command, A bits 0-3, to $180F.
    auto& s=r.s;r.charge(4);and_imm(r,0x0F);r.store(0x180F,s.a,5);r.rts();
}
void ad_stop(Routine& r) {  // $F6DA: stop ADPCM playback and clear its state at $229D-$22A0, $22A5.
    r.charge(4);
    r.lda(0x0C);trb(r,0x1802);r.lda(0x60);trb(r,0x180D);
    for(const std::uint16_t address:{0x22A5,0x229D,0x229E,0x229F,0x22A0})r.store(address,0,5);
    r.rts();
}
// $F6F4: X = busy (ADPCM $180C bit 0, else CD $1803 bit 2), A = playing
// ($180D bit 5, else $180C bit 3); Z follows A.
void ad_stat(Routine& r) {
    auto& s=r.s;r.charge(4);
    load_abs(r,0x180C);and_imm(r,0x01);
    if(s.a)r.branch(true); else {r.branch(false);load_abs(r,0x1803);and_imm(r,0x04);}
    r.tax();load_abs(r,0x180D);and_imm(r,0x20);
    if(s.a)r.branch(true); else {r.branch(false);load_abs(r,0x180C);and_imm(r,0x08);}
    r.rts();
}

// ex_scrmod: the screen mode at $2244-$2246 (A: mode bits 0 and 2; X: display
// width in tiles; Y: height). Bit 0 selects the wide (10 MHz dot clock) table.
// Out-of-range values fall back to mode 0, 32x30, and return A=1 with C set.
void scrmod_vertical(Routine& r) {  // $E35A: VSR/VDS, VDW, VCR and the VCE clock.
    auto& s=r.s;
    select(r,0x0C);r.st(2,0x02);
    load_abs(r,0x2246);r.asl_a();r.asl_a();r.asl_a();r.tax();r.dex();r.lsr_a();r.eor(0xFF);r.clc();r.adc_imm(0x88);
    r.store(0x0003,s.a,5);
    select(r,0x0D);r.store(0x0002,s.x,5);r.st(3,0x00);
    select(r,0x0E);r.txa();r.ina();r.ina();r.lsr_a();r.adc_imm(0x7D);r.store(0x0002,s.a,5);r.st(3,0x00);
    load_abs(r,0x2244);r.eor(0x04);r.store(0x0400,s.a,5);r.rts(false);
}
void scrmod_body(Routine& r,bool last);
void scrmod_default(Routine& r,bool last) {  // $E2AB
    auto& s=r.s;
    r.cla();s.x=0x20;s.nz(s.x);r.charge(2);s.y=0x1E;s.nz(s.y);r.charge(2);
    r.call(0xE2B1,8);scrmod_body(r,false);
    r.lda(0x01);r.flag(C,true);r.charge(2);r.rts(last);
}
void scrmod_body(Routine& r,bool last) {  // $E2B6
    auto& s=r.s;
    r.write(0x2244,s.a);r.charge(5);and_imm(r,0x05);r.write(0x2244,s.a);r.charge(5);
    r.write(0x2245,s.x);r.charge(5);r.write(0x2246,s.y);r.charge(5);
    const auto in_range=[&](std::uint8_t low,std::uint8_t high) {  // CMP/BCC, CMP/BCS
        r.compare(s.a,low);r.charge(2);
        if(!(s.p&C)) {r.branch(true);return false;}
        r.branch(false);r.compare(s.a,high);r.charge(2);
        if(s.p&C) {r.branch(true);return false;}
        r.branch(false);return true;
    };
    load_abs(r,0x2246);
    if(!in_range(0x0A,0x1F)) {scrmod_default(r,last);return;}
    const auto mode=r.read(0x2244);  // TST #$01,$2244
    const bool wide=(mode&1)!=0;
    s.p=static_cast<std::uint8_t>((s.p&~(N|V|Z))|(mode&0xC0)|(wide ? 0:Z));r.charge(8);r.branch(wide);
    load_abs(r,0x2245);
    if(!(wide ? in_range(0x10,0x2D):in_range(0x0A,0x23))) {scrmod_default(r,last);return;}
    r.call(wide ? 0xE323:0xE2E1,8);scrmod_vertical(r);
    // HSR/HDS, then HDW/HDE from the width.
    select(r,0x0A);r.st(2,wide ? 0x03:0x02);
    load_abs(r,0x2245);r.tax();r.dex();r.lsr_a();r.eor(0xFF);r.clc();r.adc_imm(wide ? 0x19:0x13);r.store(0x0003,s.a,5);
    r.clc();r.adc(r.read(0x2245));r.charge(5);r.eor(0xFF);r.tay();
    select(r,0x0B);r.store(0x0002,s.x,5);r.tya();r.clc();r.adc_imm(wide ? 0x35:0x27);r.store(0x0003,s.a,5);
    if(wide)r.lda(0x0A); else r.cla();  // The MWR dot width for ex_dotmod's body.
    r.call(wide ? 0xE357:0xE314,7);mwr_body(r,FirmwareService::ex_dotmod,false);
    r.clc();r.rts(last);
}
void scrmod(Routine& r) {r.charge(4);scrmod_body(r,true);}

// ex_colorcmd: the palette request at $221F (0 none, bit 0 clear write, set
// read). It builds a block-transfer stub at $2286-$228D, JSRs it for the
// background ($2220 pointer, $2222 count of 16-colour sets) and then the sprite
// palettes ($2223, $2225), and clears the request.
void palette_transfer(Routine& r,std::uint16_t count,std::uint16_t pointer,std::uint16_t slot,
                      bool sprites,std::uint16_t return_pc) {
    auto& s=r.s;
    load_abs(r,count);
    if(!s.a) {r.branch(true);return;}
    r.branch(false);
    // Length = count*32 bytes, built in $228B/$228C (count bits 0-4).
    r.write(0x228C,0);r.charge(5);for(unsigned shift=0;shift<4;++shift)r.asl_a();
    r.rol(0x228C);r.asl_a();r.rol(0x228C);r.write(0x228B,s.a);r.charge(5);
    r.block(0x73,pointer,slot,2);  // TII: the RAM pointer into the stub.
    r.store(0x0402,0,5);
    if(sprites) {r.lda(0x01);r.store(0x0403,s.a,5);} else r.store(0x0403,0,5);
    r.call(return_pc,7);
    // The stub as RAM now holds it: one block instruction, then RTS.
    const auto word=[&](std::uint16_t address) {
        return static_cast<std::uint16_t>(r.read(address)|(unsigned(r.read(static_cast<std::uint16_t>(address+1)))<<8));
    };
    const auto opcode=r.read(0x2286);
    if((opcode!=0xE3 && opcode!=0xF3) || r.read(0x228D)!=0x60)
        throw Fault("ex_colorcmd stub at $2286 is not a TIA/TAI transfer");
    r.block(opcode,word(0x2287),word(0x2289),word(0x228B));
    r.rts(false);
}
void colorcmd(Routine& r) {
    auto& s=r.s;r.charge(4);
    load_abs(r,0x221F);
    if(!s.a) {r.branch(false);r.rts();return;}
    r.branch(true);and_imm(r,0x01);
    const bool read=s.a!=0;
    if(read) {r.branch(false);r.branch(true);} else r.branch(true);  // BEQ, then BNE
    if(read) {
        r.block(0x73,0xE5F0,0x2286,3);  // TAI $0404 from the card: VCE data to RAM.
    } else {
        r.lda(0xE3);r.write(0x2286,s.a);r.charge(5);  // TIA to VCE data $0404.
        r.lda(0x04);r.write(0x2289,s.a);r.charge(5);r.write(0x228A,s.a);r.charge(5);
    }
    r.lda(0x60);r.write(0x228D,s.a);r.charge(5);
    const std::uint16_t slot=read ? 0x2289:0x2287;
    palette_transfer(r,0x2222,0x2220,slot,false,read ? 0xE5C3:0xE565);
    palette_transfer(r,0x2225,0x2223,slot,true,read ? 0xE5EB:0xE58D);
    r.write(0x221F,0);r.charge(5);r.rts();
}

// One card instruction per call, by mnemonic and addressing mode, with the
// interpreter's semantics and cycles: zp 4, zp,X 4, abs/abs,X/abs,Y 5,
// (zp)/(zp),Y 7, #imm 2; INC/DEC zp 6, abs 7; TSB/TRB abs 7.
struct Ops {
    Routine& r;
    Cpu& s;
    explicit Ops(Routine& routine):r(routine),s(routine.s) {}
    std::uint16_t zp_addr(std::uint8_t z) const {return static_cast<std::uint16_t>(0x2000|z);}
    std::uint16_t ptr(std::uint8_t z) {
        return static_cast<std::uint16_t>(r.read(zp_addr(z))|(unsigned(r.read(zp_addr(static_cast<std::uint8_t>(z+1))))<<8));
    }
    std::uint16_t idy(std::uint8_t z) {return static_cast<std::uint16_t>(ptr(z)+s.y);}
    void load(std::uint16_t address,unsigned cycles) {s.a=r.read(address);s.nz(s.a);r.charge(cycles);}
    void store(std::uint16_t address,std::uint8_t value,unsigned cycles) {r.store(address,value,cycles);}
    // LDA/STA/ADC/SBC/ORA/CMP by mode: zp 4, abs and abs,X 5, (zp) and (zp),Y 7, #imm 2.
    void lda_imm(std::uint8_t v) {r.lda(v);}
    void lda_zp(std::uint8_t z) {load(zp_addr(z),4);}
    void lda_abs(std::uint16_t a) {load(a,5);}
    void lda_idy(std::uint8_t z) {load(idy(z),7);}
    void lda_zpi(std::uint8_t z) {load(ptr(z),7);}
    void sta_zp(std::uint8_t z) {store(zp_addr(z),s.a,4);}
    void sta_abs(std::uint16_t a) {store(a,s.a,5);}
    void sta_idy(std::uint8_t z) {store(idy(z),s.a,7);}
    void sta_zpi(std::uint8_t z) {store(ptr(z),s.a,7);}
    void stz_zp(std::uint8_t z) {store(zp_addr(z),0,4);}
    // ADC/SBC as the interpreter: in decimal mode (D) one more cycle, a BCD
    // adjusted sum, C from it and V left unchanged.
    void arith(std::uint8_t operand,bool subtract,unsigned cycles) {
        const unsigned left=s.a,right=subtract ? operand^255U:operand,carry=(s.p&C) ? 1:0;
        int sum=static_cast<int>(left+right+carry);
        if(s.p&D) {
            ++cycles;
            int low=static_cast<int>((left%16)+(right%16)+carry);
            if(subtract) {if(low<16)low-=6;}
            else if(low>9)low+=6;
            sum=static_cast<int>((left&0xF0)+(right&0xF0))+(low>15 ? 16:0)+(low&15);
            if(subtract) {if(sum<256)sum-=96;}
            else if(sum>159)sum+=96;
        } else {
            r.flag(V,(~(left^right)&(left^static_cast<unsigned>(sum))&0x80)!=0);
        }
        r.flag(C,sum>255);s.a=static_cast<std::uint8_t>(sum);s.nz(s.a);r.charge(cycles);
    }
    void adc_imm(std::uint8_t v) {arith(v,false,2);}
    void adc_zp(std::uint8_t z) {arith(r.read(zp_addr(z)),false,4);}
    void adc_abs(std::uint16_t a) {arith(r.read(a),false,5);}
    void adc_idy(std::uint8_t z) {arith(r.read(idy(z)),false,7);}
    void adc_zpi(std::uint8_t z) {arith(r.read(ptr(z)),false,7);}
    void sbc_imm(std::uint8_t v) {arith(v,true,2);}
    void sbc_zp(std::uint8_t z) {arith(r.read(zp_addr(z)),true,4);}
    void sbc_abs(std::uint16_t a) {arith(r.read(a),true,5);}
    void sbc_idy(std::uint8_t z) {arith(r.read(idy(z)),true,7);}
    void sbc_zpi(std::uint8_t z) {arith(r.read(ptr(z)),true,7);}
    void ora_zp(std::uint8_t z) {s.a|=r.read(zp_addr(z));s.nz(s.a);r.charge(4);}
    void ora_abs(std::uint16_t a) {s.a|=r.read(a);s.nz(s.a);r.charge(5);}
    void ora_idy(std::uint8_t z) {s.a|=r.read(idy(z));s.nz(s.a);r.charge(7);}
    void ora_imm(std::uint8_t v) {s.a|=v;s.nz(s.a);r.charge(2);}
    void and_imm(std::uint8_t v) {s.a&=v;s.nz(s.a);r.charge(2);}
    void cmp_imm(std::uint8_t v) {r.compare(s.a,v);r.charge(2);}
    void cmp_zp(std::uint8_t z) {r.compare(s.a,r.read(zp_addr(z)));r.charge(4);}
    void cmp_abs(std::uint16_t a) {r.compare(s.a,r.read(a));r.charge(5);}
    void cmp_idy(std::uint8_t z) {r.compare(s.a,r.read(idy(z)));r.charge(7);}
    void cmp_zpi(std::uint8_t z) {r.compare(s.a,r.read(ptr(z)));r.charge(7);}
    void cpy_imm(std::uint8_t v) {r.compare(s.y,v);r.charge(2);}
    void rmw(std::uint16_t address,int delta,unsigned cycles) {  // INC/DEC
        const auto value=static_cast<std::uint8_t>(r.read(address)+delta);s.nz(value);store(address,value,cycles);
    }
    void inc_zp(std::uint8_t z) {rmw(zp_addr(z),1,6);}
    void dec_zp(std::uint8_t z) {rmw(zp_addr(z),-1,6);}
    void inc_abs(std::uint16_t a) {rmw(a,1,7);}
    void dec_abs(std::uint16_t a) {rmw(a,-1,7);}
    void ldx_imm(std::uint8_t v) {s.x=v;s.nz(s.x);r.charge(2);}
    void ldy_imm(std::uint8_t v) {s.y=v;s.nz(s.y);r.charge(2);}
    void cly() {s.y=0;r.charge(2);}
    void cla() {r.cla();}
    void iny() {++s.y;s.nz(s.y);r.charge(2);}
    void dey() {--s.y;s.nz(s.y);r.charge(2);}
    void dex() {r.dex();}
    void tax() {r.tax();}
    void txa() {r.txa();}
    void tya() {r.tya();}
    void sec() {r.flag(C,true);r.charge(2);}
    void clc() {r.clc();}
    void pha() {r.push(s.a);r.charge(3);}
    void phx() {r.push(s.x);r.charge(3);}
    void pla() {s.a=r.pull();s.nz(s.a);r.charge(4);}
    void rol_a() {r.rol_a();}
    void asl_a() {r.asl_a();}
    void lsr_a() {r.lsr_a();}
    void ldx_zp(std::uint8_t z) {s.x=r.read(zp_addr(z));s.nz(s.x);r.charge(4);}
    void ldy_zp(std::uint8_t z) {s.y=r.read(zp_addr(z));s.nz(s.y);r.charge(4);}
    void stx_abs(std::uint16_t a) {store(a,s.x,5);}
    void sty_abs(std::uint16_t a) {store(a,s.y,5);}
    void stz_abs(std::uint16_t a) {store(a,0,5);}
    void eor_imm(std::uint8_t v) {s.a^=v;s.nz(s.a);r.charge(2);}
    void dea() {--s.a;s.nz(s.a);r.charge(2);}
    // TSB/TRB abs: N/V from the old value, Z from the result (the HuC6280 rule).
    void test_bits(std::uint16_t address,bool set,unsigned cycles=7) {
        const auto value=r.read(address);
        const auto result=static_cast<std::uint8_t>(set ? value|s.a:value&~s.a);
        s.p=static_cast<std::uint8_t>((s.p&~(N|V|Z))|(value&0xC0)|(result==0 ? Z:0));
        store(address,result,cycles);
    }
    void tsb_abs(std::uint16_t a) {test_bits(a,true);}
    void trb_abs(std::uint16_t a) {test_bits(a,false);}
    // TMA/TAM with any selector mask, as the interpreter: TMA ORs the selected MPRs.
    void tma_mask(std::uint8_t mask) {
        if(mask) {
            unsigned combined=0;
            for(unsigned bit=0;bit<8;++bit)if(mask&(1U<<bit))combined|=s.mpr[bit];
            s.mpr_latch=static_cast<std::uint8_t>(combined);
        }
        s.a=s.mpr_latch;r.charge(4);
    }
    void tam_mask(std::uint8_t mask) {
        for(unsigned bit=0;bit<8;++bit)if(mask&(1U<<bit))s.mpr[bit]=s.a;
        if(mask)s.mpr_latch=s.a;
        r.charge(5);
    }
    std::uint16_t zpx_addr(std::uint8_t z) const {return zp_addr(static_cast<std::uint8_t>(z+s.x));}
    std::uint16_t abx(std::uint16_t a) const {return static_cast<std::uint16_t>(a+s.x);}
    std::uint16_t aby(std::uint16_t a) const {return static_cast<std::uint16_t>(a+s.y);}
    void lda_zpx(std::uint8_t z) {load(zpx_addr(z),4);}
    void lda_abx(std::uint16_t a) {load(abx(a),5);}
    void lda_aby(std::uint16_t a) {load(aby(a),5);}
    void sta_zpx(std::uint8_t z) {store(zpx_addr(z),s.a,4);}
    void sta_abx(std::uint16_t a) {store(abx(a),s.a,5);}
    void sta_aby(std::uint16_t a) {store(aby(a),s.a,5);}
    void stz_abx(std::uint16_t a) {store(abx(a),0,5);}
    void adc_aby(std::uint16_t a) {arith(r.read(aby(a)),false,5);}
    void ldx_abs(std::uint16_t a) {s.x=r.read(a);s.nz(s.x);r.charge(5);}
    // BIT #imm: N/V from the operand, Z from operand & A (2 cycles).
    void bit_imm(std::uint8_t v) {
        s.p=static_cast<std::uint8_t>((s.p&~(N|V|Z))|(v&0xC0)|((v&s.a)==0 ? Z:0));r.charge(2);
    }
    // TST #imm,abs: N/V from memory, Z from imm & memory (8 cycles).
    void tst_abs(std::uint8_t v,std::uint16_t a) {
        const auto value=r.read(a);
        s.p=static_cast<std::uint8_t>((s.p&~(N|V|Z))|(value&0xC0)|((value&v)==0 ? Z:0));r.charge(8);
    }
    void clx() {s.x=0;r.charge(2);}
    void ina() {++s.a;s.nz(s.a);r.charge(2);}
    void inx() {++s.x;s.nz(s.x);r.charge(2);}
    void nop() {r.charge(2);}
    void tay() {r.tay();}
    void plx() {s.x=r.pull();s.nz(s.x);r.charge(4);}
    void sed() {r.flag(D,true);r.charge(2);}
    void cld() {r.flag(D,false);r.charge(2);}
    void shift(std::uint16_t address,bool rotate,unsigned cycles) {  // ASL/ROL memory
        const auto value=r.read(address);const bool carry=(s.p&C)!=0;
        const auto result=static_cast<std::uint8_t>((value<<1)|(rotate && carry ? 1:0));
        r.flag(C,(value&0x80)!=0);s.nz(result);store(address,result,cycles);
    }
    void asl_zp(std::uint8_t z) {shift(zp_addr(z),false,6);}
    void rol_zp(std::uint8_t z) {shift(zp_addr(z),true,6);}
    bool z() const {return (s.p&Z)!=0;}
    bool c() const {return (s.p&C)!=0;}
    bool n() const {return (s.p&N)!=0;}
};

// Backup RAM: the card's file system in bank $F7 (mapped at $8000 while open).
// Header: "HUBM", $8004/$8005 end of BRAM, $8006/$8007 end of used space; the
// directory starts at $8010. An entry is a 16-bit length, a 16-bit checksum
// and a 12-byte name, followed by its data. Every routine opens BRAM (saving
// all eight MPRs at $22B5, slow speed, interrupts off, $1807 unlock) and
// closes it, which waits for a VBlank edge on the VDC status. Each operation
// below is one card instruction, in order, with its documented cycles.
struct Bram : Ops {
    using Ops::Ops;
    void jsr(std::uint16_t at) {r.call(static_cast<std::uint16_t>(at+2),7);}
    void rts() {r.rts(false);}

    // $FC62: save MPRs, map BRAM at MPR4, slow speed, SEI, unlock.
    void map_in() {
        pha();
        for(unsigned i=0;i<8;++i) {r.tma(i);sta_abs(static_cast<std::uint16_t>(0x22B5+i));}
        lda_imm(0xF7);r.tam(4);r.speed(12);r.flag(I,true);r.charge(2);
        lda_imm(0x80);sta_abs(0x1807);pla();rts();
    }
    // $FC98: restore MPRs, lock, fast speed, wait for a VBlank edge, CLI.
    void close(bool last) {
        pha();
        for(unsigned i=0;i<8;++i) {lda_abs(static_cast<std::uint16_t>(0x22B5+i));r.tam(i);}
        lda_abs(0x1803);r.speed(3);
        lda_imm(0x05);sta_abs(0x0000);lda_zp(0xF3);ora_imm(0x08);sta_abs(0x0002);
        do {lda_abs(0x0000);and_imm(0x20);r.branch(!z());} while(!z());
        do {lda_abs(0x0000);and_imm(0x20);r.branch(z());} while(z());
        lda_zp(0xF3);sta_abs(0x0002);lda_zp(0xF7);sta_abs(0x0000);pla();
        r.flag(I,false);r.charge(2);r.rts(last);
    }
    // $FC4B: open and check "HUBM"; without it, close and return A=$FF to the
    // routine's caller (the PLAs drop this JSR's return address).
    bool open(std::uint16_t at) {
        jsr(at);r.call(0xFC4C,8);map_in();
        static constexpr std::uint8_t signature[]={'H','U','B','M'};
        ldx_imm(3);
        for(;;) {
            // CMP $F8C2,X: the card's own copy of the signature.
            lda_abs(static_cast<std::uint16_t>(0x8000+s.x));r.compare(s.a,signature[s.x]);r.charge(5);
            if(!z()) {r.branch(true);break;}
            r.branch(false);dex();r.branch(!n());
            if(n()) {rts();return true;}
        }
        r.call(0xFC5C,8);close(false);pla();pla();lda_imm(0xFF);r.rts();
        return false;
    }
    // $FD94: map the pointer at $EE through the saved MPRs into MPR5/6 at $A000.
    void map_pointer(std::uint16_t at) {
        jsr(at);
        lda_zp(0xEF);rol_a();rol_a();rol_a();rol_a();and_imm(0x07);tax();
        lda_abs(static_cast<std::uint16_t>(0x22B5+s.x));r.tam(5);
        lda_abs(static_cast<std::uint16_t>(0x22B6+s.x));r.tam(6);
        lda_zp(0xEF);and_imm(0x1F);ora_imm(0xA0);sta_zp(0xEF);rts();
    }
    // $FDB0: decrement the count at $22B3; Z when it reaches zero.
    void count_down(std::uint16_t at) {
        jsr(at);lda_abs(0x22B3);
        if(!z()) r.branch(true); else {r.branch(false);dec_abs(0x22B4);}
        dec_abs(0x22B3);lda_abs(0x22B3);ora_abs(0x22B4);rts();
    }
    // $FD30 (from $EC to $EE) and $FD45 (from $EE to $EC): copy $22B3 bytes.
    void copy(std::uint16_t at,bool to_user) {
        const std::uint16_t base=to_user ? 0xFD30:0xFD45;
        jsr(at);map_pointer(base);cly();
        do {
            if(to_user) {lda_idy(0xEC);sta_idy(0xEE);} else {lda_idy(0xEE);sta_idy(0xEC);}
            iny();
            if(s.y) r.branch(true); else {r.branch(false);inc_zp(0xED);inc_zp(0xEF);}
            count_down(static_cast<std::uint16_t>(base+0x0F));r.branch(!z());
        } while(!z());
        rts();
    }
    // $FD5A: direction for an overlapping move; a backward move starts at the end.
    void direction(std::uint16_t at) {
        jsr(at);
        lda_zp(0xEC);sec();sbc_zp(0xEE);lda_zp(0xED);sbc_zp(0xEF);
        if(c()) {r.branch(true);ldx_imm(0x02);rts();return;}
        r.branch(false);count_down(0xFD65);
        lda_zp(0xEC);clc();adc_abs(0x22B3);sta_zp(0xEC);lda_zp(0xED);adc_abs(0x22B4);sta_zp(0xED);
        lda_zp(0xEE);clc();adc_abs(0x22B3);sta_zp(0xEE);lda_zp(0xEF);adc_abs(0x22B4);sta_zp(0xEF);
        inc_abs(0x22B3);
        if(!z()) r.branch(true); else {r.branch(false);inc_abs(0x22B4);}
        ldx_imm(0x00);rts();
    }
    // $FCEC: move $22B3 bytes from $EC to $EE inside BRAM, then terminate the directory.
    void move(std::uint16_t at) {
        jsr(at);lda_abs(0x22B3);ora_abs(0x22B4);
        if(z()) r.branch(true);
        else {
            r.branch(false);direction(0xFCF4);cly();txa();
            if(z()) {
                r.branch(false);
                do {
                    lda_idy(0xEC);sta_idy(0xEE);tya();
                    if(!z()) r.branch(true); else {r.branch(false);dec_zp(0xED);dec_zp(0xEF);}
                    dey();count_down(0xFD07);r.branch(!z());
                } while(!z());
                r.branch(true);  // BEQ to the terminator.
            } else {
                r.branch(true);
                do {
                    lda_idy(0xEC);sta_idy(0xEE);iny();
                    if(s.y) r.branch(true); else {r.branch(false);inc_zp(0xED);inc_zp(0xEF);}
                    count_down(0xFD19);r.branch(!z());
                } while(!z());
            }
        }
        lda_abs(0x8006);sta_zp(0xEC);lda_abs(0x8007);sta_zp(0xED);ldy_imm(0x01);cla();sta_zpi(0xEC);sta_idy(0xEC);rts();
    }
    // $FC15: sum of the entry's bytes after its header into $EE/$EF.
    void checksum(std::uint16_t at) {
        jsr(at);
        lda_zp(0xF0);sta_zp(0xEC);lda_zp(0xF1);sta_zp(0xED);ldy_imm(0x01);
        lda_zpi(0xEC);sec();sbc_imm(0x04);sta_abs(0x22B3);lda_idy(0xEC);sbc_imm(0x00);sta_abs(0x22B4);
        stz_zp(0xEE);stz_zp(0xEF);ldy_imm(0x04);
        do {
            lda_idy(0xEC);clc();adc_zp(0xEE);sta_zp(0xEE);cla();adc_zp(0xEF);sta_zp(0xEF);iny();
            if(s.y) r.branch(true); else {r.branch(false);inc_zp(0xED);}
            count_down(0xFC45);r.branch(!z());
        } while(!z());
        rts();
    }
    // $FB5F: the requested span ($FE offset, $FC length) against the entry's
    // data; $EC = first byte, $22B3 = length, N = past the end.
    void span(std::uint16_t at) {
        jsr(at);
        lda_zp(0xFE);clc();adc_zp(0xFC);sta_zp(0xEE);lda_zp(0xFF);adc_zp(0xFD);sta_zp(0xEF);
        lda_zp(0xEE);clc();adc_imm(0x10);sta_zp(0xEE);lda_zp(0xEF);adc_imm(0x00);sta_zp(0xEF);
        ldy_imm(0x01);lda_zp(0xEE);sec();sbc_zpi(0xF0);sta_zp(0xEE);lda_zp(0xEF);sbc_idy(0xF0);sta_zp(0xEF);
        lda_zp(0xF0);clc();adc_imm(0x10);sta_zp(0xEC);lda_zp(0xF1);adc_imm(0x00);sta_zp(0xED);
        lda_zp(0xFE);clc();adc_zp(0xEC);sta_zp(0xEC);lda_zp(0xFF);adc_zp(0xED);sta_zp(0xED);
        lda_zp(0xFC);sta_abs(0x22B3);lda_zp(0xFD);sta_abs(0x22B4);lda_zp(0xEF);rts();
    }
    void step_back_header() {  // $F0 -= 4
        lda_zp(0xF0);sec();sbc_imm(0x04);sta_zp(0xF0);lda_zp(0xF1);sbc_imm(0x00);sta_zp(0xF1);
    }
    // $FBAF: find the entry named at $F8 (12 bytes); C clear and $F0 = entry, or C set.
    void find(std::uint16_t at) {
        jsr(at);lda_zp(0xF8);sta_zp(0xEE);lda_zp(0xF9);sta_zp(0xEF);map_pointer(0xFBB7);
        lda_imm(0x10);sta_zp(0xF0);lda_imm(0x80);sta_zp(0xF1);
        for(;;) {
            ldy_imm(0x01);lda_zpi(0xF0);ora_idy(0xF0);
            if(z()) {r.branch(true);sec();rts();return;}
            r.branch(false);
            lda_zp(0xF0);clc();adc_imm(0x04);sta_zp(0xF0);lda_zp(0xF1);adc_imm(0x00);sta_zp(0xF1);cly();
            bool same=true;
            do {
                lda_idy(0xEE);cmp_idy(0xF0);
                if(!z()) {r.branch(true);same=false;break;}
                r.branch(false);iny();cpy_imm(0x0C);r.branch(!c());
            } while(!c());
            step_back_header();
            if(same) {clc();rts();return;}
            ldy_imm(0x01);lda_idy(0xF0);pha();lda_zpi(0xF0);clc();adc_zp(0xF0);sta_zp(0xF0);
            pla();adc_zp(0xF1);sta_zp(0xF1);r.charge(4);  // JMP $FBC2
        }
    }
    // $FAFB: append an empty entry named at $F8 at the end of the used space.
    void create(std::uint16_t at) {
        jsr(at);
        lda_abs(0x8006);sta_zp(0xF0);lda_abs(0x8007);sta_zp(0xF1);
        lda_abs(0x8004);sec();sbc_zp(0xF0);sta_zp(0xEC);lda_abs(0x8005);sbc_zp(0xF1);sta_zp(0xED);
        lda_zp(0xEE);cmp_imm(0x10);lda_zp(0xEF);sbc_imm(0x00);
        if(!c()) {r.branch(true);sec();rts();return;}
        r.branch(false);
        lda_zp(0xF0);clc();adc_imm(0x04);sta_zp(0xEC);lda_zp(0xF1);adc_imm(0x00);sta_zp(0xED);
        lda_zp(0xF8);sta_zp(0xEE);lda_zp(0xF9);sta_zp(0xEF);map_pointer(0xFB33);cly();
        do {lda_idy(0xEE);sta_idy(0xEC);iny();cpy_imm(0x0C);r.branch(!z());} while(!z());
        lda_abs(0x8006);clc();adc_imm(0x10);sta_abs(0x8006);lda_abs(0x8007);adc_imm(0x00);sta_abs(0x8007);
        ldy_imm(0x01);lda_imm(0x10);sta_zpi(0xF0);lda_imm(0x00);sta_idy(0xF0);clc();rts();
    }
    void finish(std::uint8_t result) {lda_imm(result);r.charge(4);close(true);}  // LDA #n; JMP $FC98
};
void bm_free(Routine& r) {  // $F8D1: free bytes in _cx ($FC), less an entry header, floor 0.
    Bram b(r);r.charge(4);
    if(!b.open(0xF8D1))return;
    b.lda_abs(0x8004);b.sec();b.sbc_abs(0x8006);b.sta_zp(0xFC);b.lda_abs(0x8005);b.sbc_abs(0x8007);b.sta_zp(0xFD);
    b.lda_zp(0xFC);b.sec();b.sbc_imm(0x12);b.sta_zp(0xFC);b.lda_zp(0xFD);b.sbc_imm(0x00);b.sta_zp(0xFD);
    if(!b.n()) r.branch(true); else {r.branch(false);b.stz_zp(0xFC);b.stz_zp(0xFD);}
    b.cla();r.charge(4);b.close(true);
}
// $F8FC: read _cx bytes at offset _dx of the entry named at _ax into _bx.
// A = 0 done, 1 not found, 2 bad checksum; _cx = bytes read.
void bm_read(Routine& r) {
    Bram b(r);auto& s=r.s;r.charge(4);
    if(!b.open(0xF8FC))return;
    b.find(0xF8FF);
    if(b.c()) {r.branch(true);b.finish(0x01);return;}
    r.branch(false);b.ldy_imm(0x01);b.lda_zp(0xFF);b.cmp_idy(0xF0);
    if(!b.z()) r.branch(true); else {r.branch(false);b.lda_zp(0xFE);b.cmp_zpi(0xF0);}
    if(b.c()) {r.branch(true);b.stz_zp(0xFD);b.stz_zp(0xFC);b.cla();r.charge(4);b.close(true);return;}
    r.branch(false);b.checksum(0xF912);
    b.ldy_imm(0x02);b.lda_idy(0xF0);b.iny();b.clc();b.adc_zp(0xEE);b.sta_zp(0xEE);
    b.lda_idy(0xF0);b.adc_zp(0xEF);b.ora_zp(0xEE);b.pha();
    b.span(0xF926);
    if(b.n()) r.branch(true);
    else {
        r.branch(false);
        b.lda_abs(0x22B3);b.sec();b.sbc_zp(0xEE);b.sta_abs(0x22B3);b.lda_abs(0x22B4);b.sbc_zp(0xEF);b.sta_abs(0x22B4);
    }
    b.lda_abs(0x22B3);b.sta_zp(0xFC);b.lda_abs(0x22B4);b.sta_zp(0xFD);b.ora_abs(0x22B3);
    if(b.z()) r.branch(true);
    else {r.branch(false);b.lda_zp(0xFA);b.sta_zp(0xEE);b.lda_zp(0xFB);b.sta_zp(0xEF);b.copy(0xF953,true);}
    b.pla();
    if(s.a) {r.branch(true);b.finish(0x02);return;}
    r.branch(false);r.charge(4);b.close(true);
}
// $F96E: write _cx bytes from _bx at offset _dx of the entry named at _ax,
// creating it (and growing it) as needed. A = 0 done, 1 no room.
void bm_write(Routine& r) {
    Bram b(r);r.charge(4);
    if(!b.open(0xF96E))return;
    b.find(0xF971);
    if(!b.c()) r.branch(true);
    else {
        r.branch(false);b.create(0xF976);
        if(!b.c()) r.branch(true); else {r.branch(false);r.charge(4);b.finish(0x01);return;}
    }
    b.span(0xF97E);
    if(b.n()) {r.branch(false);r.charge(4);}  // BPL not taken; JMP $FA0E
    else {
        r.branch(true);
        b.lda_zp(0xEE);b.sta_abs(0x22B3);b.lda_zp(0xEF);b.sta_abs(0x22B4);
        b.lda_abs(0x8006);b.clc();b.adc_abs(0x22B3);b.sta_zp(0xEE);b.lda_abs(0x8007);b.adc_abs(0x22B4);b.sta_zp(0xEF);
        b.lda_zp(0xEE);b.clc();b.adc_imm(0x02);b.sta_zp(0xEC);b.lda_zp(0xEF);b.adc_imm(0x00);b.sta_zp(0xED);
        b.lda_abs(0x8004);b.cmp_zp(0xEC);b.lda_abs(0x8005);b.sbc_zp(0xED);
        if(!b.c()) {r.branch(true);b.finish(0x01);return;}
        r.branch(false);
        b.lda_zp(0xEE);b.sta_abs(0x8006);b.lda_zp(0xEF);b.sta_abs(0x8007);
        b.ldy_imm(0x01);b.lda_zpi(0xF0);b.clc();b.adc_zp(0xF0);b.sta_zp(0xEE);b.sta_zp(0xEC);
        b.lda_idy(0xF0);b.adc_zp(0xF1);b.sta_zp(0xEF);b.sta_zp(0xED);
        b.ldy_imm(0x01);b.lda_abs(0x22B3);b.clc();b.adc_zpi(0xF0);b.sta_zpi(0xF0);
        b.lda_abs(0x22B4);b.adc_idy(0xF0);b.sta_idy(0xF0);
        b.lda_abs(0x22B3);b.clc();b.adc_zp(0xEE);b.sta_zp(0xEE);b.lda_abs(0x22B4);b.adc_zp(0xEF);b.sta_zp(0xEF);
        b.lda_abs(0x8006);b.sec();b.sbc_zp(0xEC);b.sta_abs(0x22B3);b.lda_abs(0x8007);b.sbc_zp(0xED);b.sta_abs(0x22B4);
        b.move(0xFA08);b.span(0xFA0B);
    }
    b.lda_zp(0xFA);b.sta_zp(0xEE);b.lda_zp(0xFB);b.sta_zp(0xEF);b.copy(0xFA16,false);b.checksum(0xFA19);
    b.ldy_imm(0x02);b.cla();b.sec();b.sbc_zp(0xEE);b.sta_idy(0xF0);b.iny();b.cla();b.sbc_zp(0xEF);b.sta_idy(0xF0);
    b.cla();r.charge(4);b.close(true);
}
// $FA8B: the name of entry _al (1-based) into _bx; 12 name bytes and the data
// length minus 16. A = 0, or 1 past the last entry; _al = index reached.
void bm_files(Routine& r) {
    Bram b(r);r.charge(4);
    if(!b.open(0xFA8B))return;
    b.lda_imm(0x10);b.sta_zp(0xF0);b.lda_imm(0x80);b.sta_zp(0xF1);
    b.lda_zp(0xF8);b.sta_abs(0x22B3);b.stz_zp(0xF8);b.ldy_imm(0x01);
    for(;;) {  // The BRA returns past the LDY: Y stays 1.
        b.lda_zpi(0xF0);b.ora_idy(0xF0);
        if(b.z()) {r.branch(true);b.finish(0x01);return;}
        r.branch(false);b.inc_zp(0xF8);b.dec_abs(0x22B3);
        if(b.z()) {r.branch(true);break;}
        r.branch(false);
        b.lda_idy(0xF0);b.pha();b.lda_zpi(0xF0);b.clc();b.adc_zp(0xF0);b.sta_zp(0xF0);b.pla();b.adc_zp(0xF1);b.sta_zp(0xF1);
        r.branch(true);  // BRA
    }
    b.lda_zpi(0xF0);b.sec();b.sbc_imm(0x10);b.tax();b.lda_idy(0xF0);b.sbc_imm(0x00);b.pha();b.phx();
    b.lda_zp(0xF0);b.clc();b.adc_imm(0x04);b.sta_zp(0xF0);b.lda_zp(0xF1);b.adc_imm(0x00);b.sta_zp(0xF1);
    b.lda_zp(0xFA);b.sta_zp(0xEE);b.lda_zp(0xFB);b.sta_zp(0xEF);b.map_pointer(0xFADE);b.cly();
    do {b.lda_idy(0xF0);b.sta_idy(0xEE);b.iny();b.cpy_imm(0x0C);r.branch(!b.c());} while(!b.c());
    b.pla();b.sta_idy(0xEE);b.iny();b.pla();b.sta_idy(0xEE);
    b.cla();r.charge(4);b.close(true);
}

// A resumable routine: one switch case per card instruction, keyed by its card
// PC, each returning the next PC (or nothing once the routine has returned to
// its caller). The dispatcher checks every boundary for a due interrupt and, if
// one is due, stops there with the CPU at that card PC; the handler's RTI comes
// back to it and the routine resumes. depth counts the card's own open JSR/BSR
// calls, so the RTS that leaves the routine is the one at depth 0.
bool card_modeled(std::uint16_t pc,const Cpu& s);
struct Card : Ops {
    using Ops::Ops;
    unsigned depth=0;
    using Next=std::optional<std::uint16_t>;
    // How the run ended when step() returned nothing.
    enum class End {returned,called_out};
    End end=End::returned;
    bool by_rti=false;                       // The routine ended with RTI (an interrupt handler).
    std::uint16_t target=0;                  // A call out: the code it went to.
    std::optional<FirmwareSuspension> resume;  // ...and where the card continues when it returns.
    Next branch(bool taken,std::uint16_t target_pc,std::uint16_t next) {r.branch(taken);return taken ? target_pc:next;}
    Next bne(std::uint16_t t,std::uint16_t f) {return branch(!z(),t,f);}
    Next beq(std::uint16_t t,std::uint16_t f) {return branch(z(),t,f);}
    Next bcc(std::uint16_t t,std::uint16_t f) {return branch(!c(),t,f);}
    Next bcs(std::uint16_t t,std::uint16_t f) {return branch(c(),t,f);}
    Next bmi(std::uint16_t t,std::uint16_t f) {return branch(n(),t,f);}
    Next bpl(std::uint16_t t,std::uint16_t f) {return branch(!n(),t,f);}
    Next bra(std::uint16_t t) {r.branch(true);return t;}
    // BBSn/BBRn zp,rel: 8 cycles taken, 6 not.
    Next bbs(unsigned bit,std::uint8_t z,std::uint16_t t,std::uint16_t f) {
        const bool take=((r.read(zp_addr(z))>>bit)&1)!=0;r.charge(take ? 8:6);return take ? t:f;
    }
    Next bbr(unsigned bit,std::uint8_t z,std::uint16_t t,std::uint16_t f) {
        const bool take=((r.read(zp_addr(z))>>bit)&1)==0;r.charge(take ? 8:6);return take ? t:f;
    }
    // Leave the card for code this table does not model (a game hook, or card
    // code another milestone covers). With a return address on the stack, the
    // routine resumes when that code returns to it, at this call depth.
    Next call_out(std::uint16_t to,bool returns,unsigned at_depth) {
        end=End::called_out;target=to;
        if(returns) {
            const auto low=r.read(static_cast<std::uint16_t>(0x2100|static_cast<std::uint8_t>(s.sp+1)));
            const auto high=r.read(static_cast<std::uint16_t>(0x2100|static_cast<std::uint8_t>(s.sp+2)));
            resume=FirmwareSuspension{{},static_cast<std::uint16_t>((low|(unsigned(high)<<8))+1),
                                      static_cast<std::uint8_t>(s.sp+2),static_cast<std::uint8_t>(at_depth)};
        }
        return std::nullopt;
    }
    Next jmp(std::uint16_t t) {r.charge(4);return t;}
    Next jsr(std::uint16_t at,std::uint16_t t) {
        r.call(static_cast<std::uint16_t>(at+2),7);
        if(!card_modeled(t,s))return call_out(t,true,depth);
        ++depth;return t;
    }
    Next bsr(std::uint16_t at,std::uint16_t t) {
        r.call(static_cast<std::uint16_t>(at+1),8);
        if(!card_modeled(t,s))return call_out(t,true,depth);
        ++depth;return t;
    }
    // JMP (abs), 7 cycles. Reached through a BSR it is that call's body, so a
    // target outside the table returns to the BSR's caller.
    Next jmp_ind(std::uint16_t pointer) {
        const auto t=static_cast<std::uint16_t>(r.read(pointer)|(unsigned(r.read(static_cast<std::uint16_t>(pointer+1)))<<8));
        r.charge(7);
        if(card_modeled(t,s))return t;
        if(!depth)return call_out(t,false,0);
        return call_out(t,true,depth-1);
    }
    Next rts() {
        r.rts(depth==0);
        if(!depth)return std::nullopt;
        --depth;return s.pc;
    }
    // RTI ends an interrupt handler: flags (T included) and PC from the stack.
    Next rti() {
        if(depth)throw Fault("card RTI inside a card subroutine");
        s.p=static_cast<std::uint8_t>(r.pull()&~B);
        const auto low=r.pull(),high=r.pull();
        s.pc=static_cast<std::uint16_t>(low|(unsigned(high)<<8));r.charge(7,true);
        by_rti=true;return std::nullopt;
    }
    void cli() {r.flag(I,false);r.charge(2);}
    void phy() {r.push(s.y);r.charge(3);}
    void ply() {s.y=r.pull();s.nz(s.y);r.charge(4);}
    void smb(unsigned bit,std::uint8_t z) {r.bit(z,bit,true);}
    void rmb(unsigned bit,std::uint8_t z) {r.bit(z,bit,false);}
    void st0(std::uint8_t v) {r.st(0,v);}
    void st1(std::uint8_t v) {r.st(2,v);}
    void st2(std::uint8_t v) {r.st(3,v);}
    void block(std::uint8_t opcode,std::uint16_t source,std::uint16_t destination,std::uint16_t length) {
        r.block(opcode,source,destination,length);
    }
    void rol_abs(std::uint16_t a) {shift(a,true,7);}
    void ldy_abs(std::uint16_t a) {s.y=r.read(a);s.nz(s.y);r.charge(5);}
    void and_abs(std::uint16_t a) {s.a&=r.read(a);s.nz(s.a);r.charge(5);}
    void trb_zp(std::uint8_t z) {test_bits(zp_addr(z),false,6);}
    void and_aby(std::uint16_t a) {s.a&=r.read(aby(a));s.nz(s.a);r.charge(5);}
    void ora_aby(std::uint16_t a) {s.a|=r.read(aby(a));s.nz(s.a);r.charge(5);}
    void eor_aby(std::uint16_t a) {s.a^=r.read(aby(a));s.nz(s.a);r.charge(5);}
    // The card's self-written RAM stub at $228E: TMA or TAM with the selector
    // at $228F, then RTS at $2290 (written by the routine before its first call).
    Next stub_mpr() {
        const auto opcode=r.read(0x228E),mask=r.read(0x228F);
        if(opcode==0x43)tma_mask(mask);
        else if(opcode==0x53)tam_mask(mask);
        else throw Fault("card MPR stub at $228E is not TMA/TAM");
        return 0x2290;
    }
    Next stub_return() {
        if(r.read(0x2290)!=0x60)throw Fault("card MPR stub at $2290 is not RTS");
        return rts();
    }
};
// How one run of card code ended.
enum class CardExit {returned,interrupted,called_out};
// Runs from pc until the routine returns (by RTS or RTI), stops at the boundary
// before s.pc to take an interrupt, or calls out to code the table does not model.
template<class Step> CardExit run_card(Card& c,std::uint16_t pc,Step step) {
    auto& bus=c.r.bus;auto& s=c.s;
    for(bool first=true;;first=false) {
        if(!first) {
            bus.sync(s);
            if(bus.interrupt_vector(s)) {s.pc=pc;return CardExit::interrupted;}
            c.r.boundary();
        }
        const auto next=step(c,pc);
        if(!next)return c.end==Card::End::called_out ? CardExit::called_out:CardExit::returned;
        pc=*next;
    }
}

// The resumable CD/ADPCM routines, one table for all of them: card PCs are
// unique in bank 0, and the routines share their SCSI, ADPCM and $228E stub
// helpers. Register arguments (_al=$F8 ... _dh=$FF):
//   cd_read ($EC1E): sector _cl:_ch:_dl plus the cd_base base, by type _dh:
//     0 _ax bytes to CPU memory at _bx; 2-6 _al sectors to bank _bl mapped at
//     MPR _dh; $FE _ax bytes / $FF _al sectors to VRAM at _bx. A = 0 or the
//     drive's error status.
//   ad_trans ($F3AC): _al sectors from _cl:_ch:_dl into ADPCM RAM at _bx
//     (_dh nonzero continues at the current address); A = 4 while ADPCM is busy.
//   ad_read ($F420): _ax bytes of ADPCM RAM at _cx to _bx; _dh 0 CPU memory,
//     $FF VRAM, 1-6 bank _bl mapped at MPR _dh; other _dh returns A = $22.
//   cd_base ($EBA8): the base sectors at $2274 (_cl bit 1 clear) and $2277
//     (_cl bit 0 clear). _bh 0: LBA _al:_ah:_bl; _bh bit 6: BCD MSF in
//     _al:_ah:_bl, converted in card bank 1; other _bh: the start of track _al
//     from the drive's TOC, then converted the same way.
//   cd_play ($EE29): CD-DA from _al:_ah:_bl to _cl:_ch:_dl, each in the mode
//     its bits 6-7 select (_bh for the start, _dh for the end): $00 LBA, $40
//     MSF, $80 track. A start of $C0 keeps the current position (returning at
//     once when _bh bit 0 is set); an end of $C0 is derived from the position
//     the card recorded at $226C. _dh bits 0-2 are the play mode.
//   ad_cplay ($F638): streams _al:_ah:_bl sectors from _cl:_ch:_dl (plus the
//     base) at rate _dh: the first 32 through ad_trans, then playback starts and
//     the card's interrupt handler continues the stream.
// Every wait on the drive ($1800-$1803) or ADPCM ($180B/$180C) runs with
// interrupts enabled.
Card::Next card_step(Card& c,std::uint16_t pc) {
    // $C000-$DFFF is card bank 1, which cd_base maps at MPR6 before calling it.
    if(pc>=0xC000 && pc<0xE000 && c.s.mpr[6]!=1)throw Fault("card bank 1 code reached without card bank 1 at MPR6");
    switch(pc) {
    case 0xCBA9: c.lda_abs(0x2256); return 0xCBAC;
    case 0xCBAC: return c.jsr(0xCBAC,0xE619);
    case 0xCBAF: c.sta_abs(0x2256); return 0xCBB2;
    case 0xCBB2: c.lda_abs(0x2257); return 0xCBB5;
    case 0xCBB5: return c.jsr(0xCBB5,0xE619);
    case 0xCBB8: c.sta_abs(0x2257); return 0xCBBB;
    case 0xCBBB: c.lda_abs(0x2258); return 0xCBBE;
    case 0xCBBE: return c.jsr(0xCBBE,0xE619);
    case 0xCBC1: c.sta_abs(0x2258); return 0xCBC4;
    case 0xCBC4: c.stz_zp(0xF8); return 0xCBC6;
    case 0xCBC6: c.stz_zp(0xF9); return 0xCBC8;
    case 0xCBC8: c.stz_zp(0xFA); return 0xCBCA;
    case 0xCBCA: c.lda_abs(0x2256); return 0xCBCD;
    case 0xCBCD: return c.bsr(0xCBCD,0xCC29);
    case 0xCBCF: return c.bsr(0xCBCF,0xCC0C);
    case 0xCBD1: return c.bsr(0xCBD1,0xCC13);
    case 0xCBD3: return c.bsr(0xCBD3,0xCC13);
    case 0xCBD5: return c.bsr(0xCBD5,0xCC13);
    case 0xCBD7: return c.bsr(0xCBD7,0xCC13);
    case 0xCBD9: c.lda_abs(0x2257); return 0xCBDC;
    case 0xCBDC: return c.bsr(0xCBDC,0xCC29);
    case 0xCBDE: return c.bsr(0xCBDE,0xCC15);
    case 0xCBE0: c.lda_zp(0xF8); return 0xCBE2;
    case 0xCBE2: c.sta_zp(0xEC); return 0xCBE4;
    case 0xCBE4: c.lda_zp(0xF9); return 0xCBE6;
    case 0xCBE6: c.sta_zp(0xED); return 0xCBE8;
    case 0xCBE8: c.lda_zp(0xFA); return 0xCBEA;
    case 0xCBEA: c.sta_zp(0xEE); return 0xCBEC;
    case 0xCBEC: return c.bsr(0xCBEC,0xCC13);
    case 0xCBEE: return c.bsr(0xCBEE,0xCC0C);
    case 0xCBF0: return c.bsr(0xCBF0,0xCC13);
    case 0xCBF2: return c.bsr(0xCBF2,0xCC0C);
    case 0xCBF4: return c.bsr(0xCBF4,0xCC0C);
    case 0xCBF6: return c.bsr(0xCBF6,0xCC13);
    case 0xCBF8: c.lda_abs(0x2258); return 0xCBFB;
    case 0xCBFB: c.sec(); return 0xCBFC;
    case 0xCBFC: c.sbc_imm(0x96); return 0xCBFE;
    case 0xCBFE: c.sta_zp(0xEE); return 0xCC00;
    case 0xCC00: c.cla(); return 0xCC01;
    case 0xCC01: c.sbc_imm(0x00); return 0xCC03;
    case 0xCC03: c.sta_zp(0xED); return 0xCC05;
    case 0xCC05: c.cla(); return 0xCC06;
    case 0xCC06: c.sbc_imm(0x00); return 0xCC08;
    case 0xCC08: c.sta_zp(0xEC); return 0xCC0A;
    case 0xCC0A: return c.bra(0xCC15);
    case 0xCC0C: c.asl_zp(0xEE); return 0xCC0E;
    case 0xCC0E: c.rol_zp(0xED); return 0xCC10;
    case 0xCC10: c.rol_zp(0xEC); return 0xCC12;
    case 0xCC12: return c.rts();
    case 0xCC13: return c.bsr(0xCC13,0xCC0C);
    case 0xCC15: c.lda_zp(0xFA); return 0xCC17;
    case 0xCC17: c.clc(); return 0xCC18;
    case 0xCC18: c.adc_zp(0xEE); return 0xCC1A;
    case 0xCC1A: c.sta_zp(0xFA); return 0xCC1C;
    case 0xCC1C: c.lda_zp(0xF9); return 0xCC1E;
    case 0xCC1E: c.adc_zp(0xED); return 0xCC20;
    case 0xCC20: c.sta_zp(0xF9); return 0xCC22;
    case 0xCC22: c.lda_zp(0xF8); return 0xCC24;
    case 0xCC24: c.adc_zp(0xEC); return 0xCC26;
    case 0xCC26: c.sta_zp(0xF8); return 0xCC28;
    case 0xCC28: return c.rts();
    case 0xCC29: c.sta_zp(0xEE); return 0xCC2B;
    case 0xCC2B: c.stz_zp(0xED); return 0xCC2D;
    case 0xCC2D: c.stz_zp(0xEC); return 0xCC2F;
    case 0xCC2F: return c.rts();
    case 0xE006: return c.jmp(0xEBA8);
    case 0xE009: return c.jmp(0xEC1E);
    case 0xE012: return c.jmp(0xEE29);
    case 0xE033: return c.jmp(0xF3AC);
    case 0xE036: return c.jmp(0xF420);
    case 0xE03F: return c.jmp(0xF638);
    case 0xE07B: return c.jmp(0xE3CE);
    case 0xE224: c.cmp_imm(0x06); return 0xE226;
    case 0xE226: return c.beq(0xE27C,0xE228);
    case 0xE228: c.cmp_imm(0x02); return 0xE22A;
    case 0xE22A: return c.bne(0xE27C,0xE22C);
    case 0xE22C: c.ldy_imm(0x09); return 0xE22E;
    case 0xE22E: c.lda_aby(0x224C); return 0xE231;
    case 0xE231: c.sta_aby(0x2291); return 0xE234;
    case 0xE234: c.dey(); return 0xE235;
    case 0xE235: return c.bpl(0xE22E,0xE237);
    case 0xE237: return c.jsr(0xE237,0xF06C);
    case 0xE23A: c.lda_abs(0x227C); return 0xE23D;
    case 0xE23D: return c.beq(0xE27C,0xE23F);
    case 0xE23F: c.cmp_imm(0x04); return 0xE241;
    case 0xE241: return c.bne(0xE248,0xE243);
    case 0xE243: c.sta_abs(0x2247); return 0xE246;
    case 0xE246: return c.bra(0xE27C);
    case 0xE248: c.cmp_imm(0x0B); return 0xE24A;
    case 0xE24A: return c.beq(0xE27E,0xE24C);
    case 0xE24C: c.cmp_imm(0x0D); return 0xE24E;
    case 0xE24E: return c.beq(0xE27E,0xE250);
    case 0xE250: c.cmp_imm(0x11); return 0xE252;
    case 0xE252: return c.beq(0xE27C,0xE254);
    case 0xE254: c.cmp_imm(0x15); return 0xE256;
    case 0xE256: return c.beq(0xE27C,0xE258);
    case 0xE258: c.cmp_imm(0x16); return 0xE25A;
    case 0xE25A: return c.beq(0xE27C,0xE25C);
    case 0xE25C: c.cmp_imm(0x1C); return 0xE25E;
    case 0xE25E: return c.beq(0xE27E,0xE260);
    case 0xE260: c.cmp_imm(0x1D); return 0xE262;
    case 0xE262: return c.beq(0xE27E,0xE264);
    case 0xE264: c.cmp_imm(0x20); return 0xE266;
    case 0xE266: return c.beq(0xE27E,0xE268);
    case 0xE268: c.cmp_imm(0x21); return 0xE26A;
    case 0xE26A: return c.beq(0xE27E,0xE26C);
    case 0xE26C: c.cmp_imm(0x22); return 0xE26E;
    case 0xE26E: return c.beq(0xE27E,0xE270);
    case 0xE270: c.cmp_imm(0x25); return 0xE272;
    case 0xE272: return c.beq(0xE27E,0xE274);
    case 0xE274: c.cmp_imm(0x2A); return 0xE276;
    case 0xE276: return c.beq(0xE27E,0xE278);
    case 0xE278: c.cmp_imm(0x2C); return 0xE27A;
    case 0xE27A: return c.beq(0xE27E,0xE27C);
    case 0xE27C: c.clc(); return 0xE27D;
    case 0xE27D: return c.rts();
    case 0xE27E: c.sec(); return 0xE27F;
    case 0xE27F: return c.rts();
    case 0xE3CE: return c.bbs(1,0xF5,0xE3DF,0xE3D1);
    case 0xE3D1: c.cli(); return 0xE3D2;
    case 0xE3D2: return c.bbs(3,0xF3,0xE3D7,0xE3D5);
    case 0xE3D5: return c.bsr(0xE3D5,0xE3E8);
    case 0xE3D7: c.lda_abs(0x2241); return 0xE3DA;
    case 0xE3DA: c.cmp_abs(0x2241); return 0xE3DD;
    case 0xE3DD: return c.beq(0xE3DA,0xE3DF);
    case 0xE3DF: return c.rts();
    case 0xE3E8: c.smb(3,0xF3); return 0xE3EA;
    case 0xE3EA: return c.bra(0xE3EE);
    case 0xE3EE: c.lda_imm(0x05); return 0xE3F0;
    case 0xE3F0: c.sta_zp(0xF7); return 0xE3F2;
    case 0xE3F2: c.sta_abs(0x0000); return 0xE3F5;
    case 0xE3F5: c.lda_zp(0xF3); return 0xE3F7;
    case 0xE3F7: c.sta_abs(0x0002); return 0xE3FA;
    case 0xE3FA: return c.rts();
    case 0xE4B3: c.lda_imm(0x01); return 0xE4B5;
    case 0xE4B5: c.sta_abs(0x1000); return 0xE4B8;
    case 0xE4B8: c.lda_imm(0x03); return 0xE4BA;
    case 0xE4BA: c.sta_abs(0x1000); return 0xE4BD;
    case 0xE4BD: c.cly(); return 0xE4BE;
    case 0xE4BE: c.lda_imm(0x01); return 0xE4C0;
    case 0xE4C0: c.sta_abs(0x1000); return 0xE4C3;
    case 0xE4C3: c.pha(); return 0xE4C4;
    case 0xE4C4: c.pla(); return 0xE4C5;
    case 0xE4C5: c.nop(); return 0xE4C6;
    case 0xE4C6: c.nop(); return 0xE4C7;
    case 0xE4C7: c.lda_aby(0x2228); return 0xE4CA;
    case 0xE4CA: c.sta_aby(0x2232); return 0xE4CD;
    case 0xE4CD: c.lda_abs(0x1000); return 0xE4D0;
    case 0xE4D0: c.asl_a(); return 0xE4D1;
    case 0xE4D1: c.asl_a(); return 0xE4D2;
    case 0xE4D2: c.asl_a(); return 0xE4D3;
    case 0xE4D3: c.asl_a(); return 0xE4D4;
    case 0xE4D4: c.sta_aby(0x2228); return 0xE4D7;
    case 0xE4D7: c.stz_abs(0x1000); return 0xE4DA;
    case 0xE4DA: c.pha(); return 0xE4DB;
    case 0xE4DB: c.pla(); return 0xE4DC;
    case 0xE4DC: c.nop(); return 0xE4DD;
    case 0xE4DD: c.nop(); return 0xE4DE;
    case 0xE4DE: c.lda_abs(0x1000); return 0xE4E1;
    case 0xE4E1: c.and_imm(0x0F); return 0xE4E3;
    case 0xE4E3: c.ora_aby(0x2228); return 0xE4E6;
    case 0xE4E6: c.eor_imm(0xFF); return 0xE4E8;
    case 0xE4E8: c.sta_aby(0x2228); return 0xE4EB;
    case 0xE4EB: c.eor_aby(0x2232); return 0xE4EE;
    case 0xE4EE: c.and_aby(0x2228); return 0xE4F1;
    case 0xE4F1: c.sta_aby(0x222D); return 0xE4F4;
    case 0xE4F4: c.iny(); return 0xE4F5;
    case 0xE4F5: c.cpy_imm(0x05); return 0xE4F7;
    case 0xE4F7: return c.bcc(0xE4BE,0xE4F9);
    case 0xE4F9: c.cly(); return 0xE4FA;
    case 0xE4FA: c.lda_abs(0x2227); return 0xE4FD;
    case 0xE4FD: c.and_aby(0xE51D); return 0xE500;
    case 0xE500: return c.beq(0xE517,0xE502);
    case 0xE502: c.lda_aby(0x222D); return 0xE505;
    case 0xE505: c.cmp_imm(0x04); return 0xE507;
    case 0xE507: return c.bne(0xE517,0xE509);
    case 0xE509: c.lda_aby(0x2228); return 0xE50C;
    case 0xE50C: c.cmp_imm(0x0C); return 0xE50E;
    case 0xE50E: return c.bne(0xE517,0xE510);
    case 0xE510: c.lda_imm(0x80); return 0xE512;
    case 0xE512: c.sta_zp(0xE7); return 0xE514;
    case 0xE514: return c.jmp_ind(0x2284);
    case 0xE517: c.iny(); return 0xE518;
    case 0xE518: c.cpy_imm(0x05); return 0xE51A;
    case 0xE51A: return c.bcc(0xE4FA,0xE51C);
    case 0xE51C: return c.rts();
    case 0xE522: c.lda_abs(0x221F); return 0xE525;
    case 0xE525: return c.bne(0xE528,0xE527);
    case 0xE527: return c.rts();
    case 0xE528: c.and_imm(0x01); return 0xE52A;
    case 0xE52A: return c.beq(0xE52E,0xE52C);
    case 0xE52C: return c.bne(0xE592,0xE52E);
    case 0xE52E: c.lda_imm(0xE3); return 0xE530;
    case 0xE530: c.sta_abs(0x2286); return 0xE533;
    case 0xE533: c.lda_imm(0x04); return 0xE535;
    case 0xE535: c.sta_abs(0x2289); return 0xE538;
    case 0xE538: c.sta_abs(0x228A); return 0xE53B;
    case 0xE53B: c.lda_imm(0x60); return 0xE53D;
    case 0xE53D: c.sta_abs(0x228D); return 0xE540;
    case 0xE540: c.lda_abs(0x2222); return 0xE543;
    case 0xE543: return c.beq(0xE566,0xE545);
    case 0xE545: c.stz_abs(0x228C); return 0xE548;
    case 0xE548: c.asl_a(); return 0xE549;
    case 0xE549: c.asl_a(); return 0xE54A;
    case 0xE54A: c.asl_a(); return 0xE54B;
    case 0xE54B: c.asl_a(); return 0xE54C;
    case 0xE54C: c.rol_abs(0x228C); return 0xE54F;
    case 0xE54F: c.asl_a(); return 0xE550;
    case 0xE550: c.rol_abs(0x228C); return 0xE553;
    case 0xE553: c.sta_abs(0x228B); return 0xE556;
    case 0xE556: c.block(0x73,0x2220,0x2287,0x0002); return 0xE55D;
    case 0xE55D: c.stz_abs(0x0402); return 0xE560;
    case 0xE560: c.stz_abs(0x0403); return 0xE563;
    case 0xE563: return c.jsr(0xE563,0x2286);
    case 0xE566: c.lda_abs(0x2225); return 0xE569;
    case 0xE569: return c.beq(0xE58E,0xE56B);
    case 0xE56B: c.stz_abs(0x228C); return 0xE56E;
    case 0xE56E: c.asl_a(); return 0xE56F;
    case 0xE56F: c.asl_a(); return 0xE570;
    case 0xE570: c.asl_a(); return 0xE571;
    case 0xE571: c.asl_a(); return 0xE572;
    case 0xE572: c.rol_abs(0x228C); return 0xE575;
    case 0xE575: c.asl_a(); return 0xE576;
    case 0xE576: c.rol_abs(0x228C); return 0xE579;
    case 0xE579: c.sta_abs(0x228B); return 0xE57C;
    case 0xE57C: c.block(0x73,0x2223,0x2287,0x0002); return 0xE583;
    case 0xE583: c.stz_abs(0x0402); return 0xE586;
    case 0xE586: c.lda_imm(0x01); return 0xE588;
    case 0xE588: c.sta_abs(0x0403); return 0xE58B;
    case 0xE58B: return c.jsr(0xE58B,0x2286);
    case 0xE58E: c.stz_abs(0x221F); return 0xE591;
    case 0xE591: return c.rts();
    case 0xE592: c.block(0x73,0xE5F0,0x2286,0x0003); return 0xE599;
    case 0xE599: c.lda_imm(0x60); return 0xE59B;
    case 0xE59B: c.sta_abs(0x228D); return 0xE59E;
    case 0xE59E: c.lda_abs(0x2222); return 0xE5A1;
    case 0xE5A1: return c.beq(0xE5C4,0xE5A3);
    case 0xE5A3: c.stz_abs(0x228C); return 0xE5A6;
    case 0xE5A6: c.asl_a(); return 0xE5A7;
    case 0xE5A7: c.asl_a(); return 0xE5A8;
    case 0xE5A8: c.asl_a(); return 0xE5A9;
    case 0xE5A9: c.asl_a(); return 0xE5AA;
    case 0xE5AA: c.rol_abs(0x228C); return 0xE5AD;
    case 0xE5AD: c.asl_a(); return 0xE5AE;
    case 0xE5AE: c.rol_abs(0x228C); return 0xE5B1;
    case 0xE5B1: c.sta_abs(0x228B); return 0xE5B4;
    case 0xE5B4: c.block(0x73,0x2220,0x2289,0x0002); return 0xE5BB;
    case 0xE5BB: c.stz_abs(0x0402); return 0xE5BE;
    case 0xE5BE: c.stz_abs(0x0403); return 0xE5C1;
    case 0xE5C1: return c.jsr(0xE5C1,0x2286);
    case 0xE5C4: c.lda_abs(0x2225); return 0xE5C7;
    case 0xE5C7: return c.beq(0xE5EC,0xE5C9);
    case 0xE5C9: c.stz_abs(0x228C); return 0xE5CC;
    case 0xE5CC: c.asl_a(); return 0xE5CD;
    case 0xE5CD: c.asl_a(); return 0xE5CE;
    case 0xE5CE: c.asl_a(); return 0xE5CF;
    case 0xE5CF: c.asl_a(); return 0xE5D0;
    case 0xE5D0: c.rol_abs(0x228C); return 0xE5D3;
    case 0xE5D3: c.asl_a(); return 0xE5D4;
    case 0xE5D4: c.rol_abs(0x228C); return 0xE5D7;
    case 0xE5D7: c.sta_abs(0x228B); return 0xE5DA;
    case 0xE5DA: c.block(0x73,0x2223,0x2289,0x0002); return 0xE5E1;
    case 0xE5E1: c.stz_abs(0x0402); return 0xE5E4;
    case 0xE5E4: c.lda_imm(0x01); return 0xE5E6;
    case 0xE5E6: c.sta_abs(0x0403); return 0xE5E9;
    case 0xE5E9: return c.jsr(0xE5E9,0x2286);
    case 0xE5EC: c.stz_abs(0x221F); return 0xE5EF;
    case 0xE5EF: return c.rts();
    case 0xE619: c.phx(); return 0xE61A;
    case 0xE61A: c.tax(); return 0xE61B;
    case 0xE61B: c.and_imm(0xF0); return 0xE61D;
    case 0xE61D: c.cmp_imm(0xA0); return 0xE61F;
    case 0xE61F: return c.bcs(0xE637,0xE621);
    case 0xE621: c.lsr_a(); return 0xE622;
    case 0xE622: c.sta_zp(0xEC); return 0xE624;
    case 0xE624: c.lsr_a(); return 0xE625;
    case 0xE625: c.lsr_a(); return 0xE626;
    case 0xE626: c.clc(); return 0xE627;
    case 0xE627: c.adc_zp(0xEC); return 0xE629;
    case 0xE629: c.sta_zp(0xEC); return 0xE62B;
    case 0xE62B: c.txa(); return 0xE62C;
    case 0xE62C: c.and_imm(0x0F); return 0xE62E;
    case 0xE62E: c.cmp_imm(0x0A); return 0xE630;
    case 0xE630: return c.bcs(0xE637,0xE632);
    case 0xE632: c.clc(); return 0xE633;
    case 0xE633: c.adc_zp(0xEC); return 0xE635;
    case 0xE635: c.tax(); return 0xE636;
    case 0xE636: c.clc(); return 0xE637;
    case 0xE637: c.txa(); return 0xE638;
    case 0xE638: c.plx(); return 0xE639;
    case 0xE639: return c.rts();
    case 0xE6C9: return c.jmp_ind(0x2204);
    case 0xE6CC: return c.bbs(2,0xF5,0xE6C9,0xE6CF);
    case 0xE6CF: c.pha(); return 0xE6D0;
    case 0xE6D0: c.phx(); return 0xE6D1;
    case 0xE6D1: c.phy(); return 0xE6D2;
    case 0xE6D2: c.sta_abs(0x1403); return 0xE6D5;
    case 0xE6D5: c.lda_zp(0xE6); return 0xE6D7;
    case 0xE6D7: return c.bne(0xE6E4,0xE6D9);
    case 0xE6D9: c.inc_zp(0xE6); return 0xE6DB;
    case 0xE6DB: c.cli(); return 0xE6DC;
    case 0xE6DC: c.lda_zp(0xE7); return 0xE6DE;
    case 0xE6DE: return c.bne(0xE6E2,0xE6E0);
    case 0xE6E0: return c.bsr(0xE6E0,0xE6E8);
    case 0xE6E2: c.stz_zp(0xE6); return 0xE6E4;
    case 0xE6E4: c.ply(); return 0xE6E5;
    case 0xE6E5: c.plx(); return 0xE6E6;
    case 0xE6E6: c.pla(); return 0xE6E7;
    case 0xE6E7: return c.rti();
    case 0xE74C: return c.jmp_ind(0x2200);
    case 0xE74F: return c.bbs(0,0xF5,0xE74C,0xE752);
    case 0xE752: c.pha(); return 0xE753;
    case 0xE753: c.phx(); return 0xE754;
    case 0xE754: c.phy(); return 0xE755;
    case 0xE755: return c.bsr(0xE755,0xE75B);
    case 0xE757: c.ply(); return 0xE758;
    case 0xE758: c.plx(); return 0xE759;
    case 0xE759: c.pla(); return 0xE75A;
    case 0xE75A: return c.rti();
    case 0xE75B: c.lda_abs(0x1802); return 0xE75E;
    case 0xE75E: c.and_abs(0x1803); return 0xE761;
    case 0xE761: c.ora_zp(0xF2); return 0xE763;
    case 0xE763: c.sta_zp(0xF2); return 0xE765;
    case 0xE765: return c.bbr(2,0xF2,0xE7CC,0xE768);
    case 0xE768: c.lda_imm(0x04); return 0xE76A;
    case 0xE76A: c.trb_abs(0x1802); return 0xE76D;
    case 0xE76D: c.lda_imm(0x04); return 0xE76F;
    case 0xE76F: c.trb_zp(0xF2); return 0xE771;
    case 0xE771: c.cli(); return 0xE772;
    case 0xE772: c.lda_abs(0x229E); return 0xE775;
    case 0xE775: c.ora_abs(0x229F); return 0xE778;
    case 0xE778: c.ora_abs(0x22A0); return 0xE77B;
    case 0xE77B: return c.beq(0xE7CC,0xE77D);
    case 0xE77D: c.lda_abs(0x1800); return 0xE780;
    case 0xE780: c.and_imm(0x80); return 0xE782;
    case 0xE782: return c.beq(0xE78C,0xE784);
    case 0xE784: c.stz_abs(0x22A4); return 0xE787;
    case 0xE787: return c.jsr(0xE787,0xF6E7);
    case 0xE78A: return c.bra(0xE7CC);
    case 0xE78C: return c.jsr(0xE78C,0xF107);
    case 0xE78F: c.lda_imm(0x08); return 0xE791;
    case 0xE791: c.sta_abs(0x224C); return 0xE794;
    case 0xE794: c.lda_abs(0x22A1); return 0xE797;
    case 0xE797: c.sta_abs(0x224D); return 0xE79A;
    case 0xE79A: c.lda_abs(0x22A2); return 0xE79D;
    case 0xE79D: c.sta_abs(0x224E); return 0xE7A0;
    case 0xE7A0: c.lda_abs(0x22A3); return 0xE7A3;
    case 0xE7A3: c.sta_abs(0x224F); return 0xE7A6;
    case 0xE7A6: c.ldx_imm(0x10); return 0xE7A8;
    case 0xE7A8: c.lda_abs(0x229F); return 0xE7AB;
    case 0xE7AB: c.ora_abs(0x22A0); return 0xE7AE;
    case 0xE7AE: return c.bne(0xE7B8,0xE7B0);
    case 0xE7B0: c.lda_abs(0x229E); return 0xE7B3;
    case 0xE7B3: c.cmp_imm(0x10); return 0xE7B5;
    case 0xE7B5: return c.bcs(0xE7B8,0xE7B7);
    case 0xE7B7: c.tax(); return 0xE7B8;
    case 0xE7B8: c.txa(); return 0xE7B9;
    case 0xE7B9: c.sta_abs(0x229D); return 0xE7BC;
    case 0xE7BC: c.sta_abs(0x2250); return 0xE7BF;
    case 0xE7BF: c.lda_imm(0x01); return 0xE7C1;
    case 0xE7C1: c.sta_abs(0x22A4); return 0xE7C4;
    case 0xE7C4: return c.jsr(0xE7C4,0xE91E);
    case 0xE7C7: c.lda_imm(0x60); return 0xE7C9;
    case 0xE7C9: c.tsb_abs(0x1802); return 0xE7CC;
    case 0xE7CC: return c.bbr(6,0xF2,0xE7DE,0xE7CF);
    case 0xE7CF: c.lda_imm(0x40); return 0xE7D1;
    case 0xE7D1: c.trb_abs(0x1802); return 0xE7D4;
    case 0xE7D4: c.lda_imm(0x40); return 0xE7D6;
    case 0xE7D6: c.trb_zp(0xF2); return 0xE7D8;
    case 0xE7D8: c.cli(); return 0xE7D9;
    case 0xE7D9: c.lda_imm(0x02); return 0xE7DB;
    case 0xE7DB: c.sta_abs(0x180B); return 0xE7DE;
    case 0xE7DE: return c.bbr(5,0xF2,0xE846,0xE7E1);
    case 0xE7E1: c.lda_imm(0x20); return 0xE7E3;
    case 0xE7E3: c.trb_abs(0x1802); return 0xE7E6;
    case 0xE7E6: c.lda_imm(0x20); return 0xE7E8;
    case 0xE7E8: c.trb_zp(0xF2); return 0xE7EA;
    case 0xE7EA: c.cli(); return 0xE7EB;
    case 0xE7EB: c.lda_abs(0x22A4); return 0xE7EE;
    case 0xE7EE: return c.beq(0xE7F3,0xE7F0);
    case 0xE7F0: c.stz_abs(0x180B); return 0xE7F3;
    case 0xE7F3: c.lda_abs(0x1801); return 0xE7F6;
    case 0xE7F6: c.sta_abs(0x227B); return 0xE7F9;
    case 0xE7F9: return c.beq(0xE801,0xE7FB);
    case 0xE7FB: c.stz_abs(0x22A4); return 0xE7FE;
    case 0xE7FE: return c.jsr(0xE7FE,0xF6E7);
    case 0xE801: c.lda_imm(0x80); return 0xE803;
    case 0xE803: c.tsb_abs(0x1802); return 0xE806;
    case 0xE806: c.tst_abs(0x40,0x1800); return 0xE80A;
    case 0xE80A: return c.bne(0xE806,0xE80C);
    case 0xE80C: c.lda_imm(0x80); return 0xE80E;
    case 0xE80E: c.trb_abs(0x1802); return 0xE811;
    case 0xE811: c.lda_abs(0x1800); return 0xE814;
    case 0xE814: c.and_imm(0xF8); return 0xE816;
    case 0xE816: c.cmp_imm(0xF8); return 0xE818;
    case 0xE818: return c.bne(0xE811,0xE81A);
    case 0xE81A: c.lda_abs(0x1801); return 0xE81D;
    case 0xE81D: c.lda_imm(0x80); return 0xE81F;
    case 0xE81F: c.tsb_abs(0x1802); return 0xE822;
    case 0xE822: c.tst_abs(0x40,0x1800); return 0xE826;
    case 0xE826: return c.bne(0xE822,0xE828);
    case 0xE828: c.lda_imm(0x80); return 0xE82A;
    case 0xE82A: c.trb_abs(0x1802); return 0xE82D;
    case 0xE82D: c.tst_abs(0x80,0x1800); return 0xE831;
    case 0xE831: return c.bne(0xE82D,0xE833);
    case 0xE833: c.lda_abs(0x22A4); return 0xE836;
    case 0xE836: return c.beq(0xE846,0xE838);
    case 0xE838: c.stz_abs(0x22A4); return 0xE83B;
    case 0xE83B: return c.jsr(0xE83B,0xF6A5);
    case 0xE83E: c.stz_abs(0x229D); return 0xE841;
    case 0xE841: c.lda_imm(0x04); return 0xE843;
    case 0xE843: c.tsb_abs(0x1802); return 0xE846;
    case 0xE846: return c.bbr(4,0xF2,0xE85B,0xE849);
    case 0xE849: c.lda_imm(0x10); return 0xE84B;
    case 0xE84B: c.trb_abs(0x1802); return 0xE84E;
    case 0xE84E: c.lda_imm(0x10); return 0xE850;
    case 0xE850: c.trb_zp(0xF2); return 0xE852;
    case 0xE852: c.cli(); return 0xE853;
    case 0xE853: return c.jsr(0xE853,0xF373);
    case 0xE856: c.lda_imm(0x10); return 0xE858;
    case 0xE858: c.tsb_abs(0x1802); return 0xE85B;
    case 0xE85B: return c.bbr(3,0xF2,0xE87F,0xE85E);
    case 0xE85E: c.lda_imm(0x0C); return 0xE860;
    case 0xE860: c.trb_abs(0x1802); return 0xE863;
    case 0xE863: c.lda_imm(0x08); return 0xE865;
    case 0xE865: c.trb_zp(0xF2); return 0xE867;
    case 0xE867: c.lda_imm(0x60); return 0xE869;
    case 0xE869: c.trb_abs(0x180D); return 0xE86C;
    case 0xE86C: return c.jsr(0xE86C,0xF6E7);
    case 0xE86F: c.cli(); return 0xE870;
    case 0xE870: c.lda_abs(0x22A5); return 0xE873;
    case 0xE873: return c.beq(0xE87F,0xE875);
    case 0xE875: c.lda_abs(0x180C); return 0xE878;
    case 0xE878: c.and_imm(0x08); return 0xE87A;
    case 0xE87A: return c.bne(0xE875,0xE87C);
    case 0xE87C: return c.jsr(0xE87C,0xF60E);
    case 0xE87F: return c.rts();
    case 0xE880: return c.jmp_ind(0x220A);
    case 0xE883: return c.jmp_ind(0x2208);
    case 0xE886: return c.jmp_ind(0x2202);
    case 0xE889: return c.bbs(1,0xF5,0xE886,0xE88C);
    case 0xE88C: c.pha(); return 0xE88D;
    case 0xE88D: c.phx(); return 0xE88E;
    case 0xE88E: c.phy(); return 0xE88F;
    case 0xE88F: c.lda_abs(0x0000); return 0xE892;
    case 0xE892: c.sta_zp(0xF6); return 0xE894;
    case 0xE894: return c.bbr(5,0xF6,0xE8D2,0xE897);
    case 0xE897: c.st0(0x05); return 0xE899;
    case 0xE899: c.lda_zp(0xF3); return 0xE89B;
    case 0xE89B: c.sta_abs(0x0002); return 0xE89E;
    case 0xE89E: c.lda_zp(0xF4); return 0xE8A0;
    case 0xE8A0: c.sta_abs(0x0003); return 0xE8A3;
    case 0xE8A3: c.inc_abs(0x2241); return 0xE8A6;
    case 0xE8A6: return c.bbs(5,0xF5,0xE8CD,0xE8A9);
    case 0xE8A9: c.st0(0x07); return 0xE8AB;
    case 0xE8AB: c.block(0x73,0x220C,0x0002,0x0002); return 0xE8B2;
    case 0xE8B2: c.st0(0x08); return 0xE8B4;
    case 0xE8B4: c.block(0x73,0x2210,0x0002,0x0002); return 0xE8BB;
    case 0xE8BB: return c.jsr(0xE8BB,0xE522);
    case 0xE8BE: c.inc_abs(0x2249); return 0xE8C1;
    case 0xE8C1: c.lda_zp(0xE7); return 0xE8C3;
    case 0xE8C3: c.cmp_imm(0x01); return 0xE8C5;
    case 0xE8C5: return c.bne(0xE8CA,0xE8C7);
    case 0xE8C7: return c.jsr(0xE8C7,0xE6E8);
    case 0xE8CA: return c.jsr(0xE8CA,0xE4B3);
    case 0xE8CD: return c.bbr(4,0xF5,0xE8D2,0xE8D0);
    case 0xE8D0: return c.bsr(0xE8D0,0xE883);
    case 0xE8D2: return c.bbr(2,0xF6,0xE8F3,0xE8D5);
    case 0xE8D5: return c.bbs(7,0xF5,0xE8EE,0xE8D8);
    case 0xE8D8: return c.bsr(0xE8D8,0xE87F);
    case 0xE8DA: return c.bsr(0xE8DA,0xE87F);
    case 0xE8DC: c.st0(0x07); return 0xE8DE;
    case 0xE8DE: c.block(0x73,0x220E,0x0002,0x0002); return 0xE8E5;
    case 0xE8E5: c.st0(0x08); return 0xE8E7;
    case 0xE8E7: c.block(0x73,0x2212,0x0002,0x0002); return 0xE8EE;
    case 0xE8EE: return c.bbr(6,0xF5,0xE8F3,0xE8F1);
    case 0xE8F1: return c.bsr(0xE8F1,0xE880);
    case 0xE8F3: c.lda_zp(0xF7); return 0xE8F5;
    case 0xE8F5: c.sta_abs(0x0000); return 0xE8F8;
    case 0xE8F8: c.ply(); return 0xE8F9;
    case 0xE8F9: c.plx(); return 0xE8FA;
    case 0xE8FA: c.pla(); return 0xE8FB;
    case 0xE8FB: return c.rti();
    case 0xE8FC: c.lda_imm(0x02); return 0xE8FE;
    case 0xE8FE: c.tsb_abs(0x1804); return 0xE901;
    case 0xE901: c.ldy_imm(0x0A); return 0xE903;
    case 0xE903: c.ldx_imm(0x3B); return 0xE905;
    case 0xE905: c.dex(); return 0xE906;
    case 0xE906: return c.bne(0xE905,0xE908);
    case 0xE908: c.dey(); return 0xE909;
    case 0xE909: return c.bne(0xE903,0xE90B);
    case 0xE90B: c.lda_abs(0x1804); return 0xE90E;
    case 0xE90E: c.and_imm(0xFD); return 0xE910;
    case 0xE910: c.sta_abs(0x1804); return 0xE913;
    case 0xE913: c.ldx_imm(0x77); return 0xE915;
    case 0xE915: c.dex(); return 0xE916;
    case 0xE916: return c.bne(0xE915,0xE918);
    case 0xE918: return c.rts();
    case 0xE919: c.lda_abs(0x22A4); return 0xE91C;
    case 0xE91C: return c.bne(0xE919,0xE91E);
    case 0xE91E: c.stz_abs(0x229B); return 0xE921;
    case 0xE921: c.lda_imm(0x81); return 0xE923;
    case 0xE923: c.sta_abs(0x1801); return 0xE926;
    case 0xE926: c.tst_abs(0x80,0x1800); return 0xE92A;
    case 0xE92A: return c.beq(0xE95D,0xE92C);
    case 0xE92C: c.lda_imm(0x60); return 0xE92E;
    case 0xE92E: c.trb_abs(0x1802); return 0xE931;
    case 0xE931: c.sta_abs(0x1800); return 0xE934;
    case 0xE934: c.ldx_imm(0x95); return 0xE936;
    case 0xE936: c.lda_imm(0xED); return 0xE938;
    case 0xE938: c.dea(); return 0xE939;
    case 0xE939: return c.bne(0xE938,0xE93B);
    case 0xE93B: c.nop(); return 0xE93C;
    case 0xE93C: c.nop(); return 0xE93D;
    case 0xE93D: c.nop(); return 0xE93E;
    case 0xE93E: c.dex(); return 0xE93F;
    case 0xE93F: return c.bne(0xE936,0xE941);
    case 0xE941: c.lda_imm(0xFF); return 0xE943;
    case 0xE943: c.sta_abs(0x1801); return 0xE946;
    case 0xE946: c.tst_abs(0x40,0x1800); return 0xE94A;
    case 0xE94A: return c.beq(0xE921,0xE94C);
    case 0xE94C: return c.jsr(0xE94C,0xEA40);
    case 0xE94F: c.tst_abs(0x40,0x1800); return 0xE953;
    case 0xE953: return c.bne(0xE94C,0xE955);
    case 0xE955: c.tst_abs(0x80,0x1800); return 0xE959;
    case 0xE959: return c.bne(0xE94F,0xE95B);
    case 0xE95B: return c.bra(0xE921);
    case 0xE95D: c.sta_abs(0x1800); return 0xE960;
    case 0xE960: c.clx(); return 0xE961;
    case 0xE961: c.lda_abs(0x1800); return 0xE964;
    case 0xE964: c.and_imm(0x40); return 0xE966;
    case 0xE966: return c.bne(0xE973,0xE968);
    case 0xE968: c.lda_imm(0x5A); return 0xE96A;
    case 0xE96A: c.dea(); return 0xE96B;
    case 0xE96B: return c.bne(0xE96A,0xE96D);
    case 0xE96D: c.nop(); return 0xE96E;
    case 0xE96E: c.dex(); return 0xE96F;
    case 0xE96F: return c.bne(0xE961,0xE971);
    case 0xE971: return c.bra(0xE921);
    case 0xE973: c.stz_abs(0x227A); return 0xE976;
    case 0xE976: c.clx(); return 0xE977;
    case 0xE977: c.lda_abs(0x1800); return 0xE97A;
    case 0xE97A: c.and_imm(0xF8); return 0xE97C;
    case 0xE97C: c.sta_abs(0x227A); return 0xE97F;
    case 0xE97F: c.cmp_imm(0xD0); return 0xE981;
    case 0xE981: return c.beq(0xE993,0xE983);
    case 0xE983: c.and_imm(0xB8); return 0xE985;
    case 0xE985: c.cmp_imm(0x98); return 0xE987;
    case 0xE987: return c.beq(0xE9A3,0xE989);
    case 0xE989: c.cmp_imm(0x88); return 0xE98B;
    case 0xE98B: return c.beq(0xE9A3,0xE98D);
    case 0xE98D: c.cmp_imm(0x80); return 0xE98F;
    case 0xE98F: return c.beq(0xE9A3,0xE991);
    case 0xE991: return c.bra(0xE977);
    case 0xE993: c.lda_abx(0x224C); return 0xE996;
    case 0xE996: c.inx(); return 0xE997;
    case 0xE997: c.sta_abs(0x1801); return 0xE99A;
    case 0xE99A: c.nop(); return 0xE99B;
    case 0xE99B: c.nop(); return 0xE99C;
    case 0xE99C: c.nop(); return 0xE99D;
    case 0xE99D: c.nop(); return 0xE99E;
    case 0xE99E: return c.jsr(0xE99E,0xEA40);
    case 0xE9A1: return c.bra(0xE977);
    case 0xE9A3: c.lda_abs(0x22A4); return 0xE9A6;
    case 0xE9A6: c.ora_abs(0x2248); return 0xE9A9;
    case 0xE9A9: return c.bne(0xE9DD,0xE9AB);
    case 0xE9AB: c.lda_abs(0x224C); return 0xE9AE;
    case 0xE9AE: c.cmp_imm(0xD9); return 0xE9B0;
    case 0xE9B0: return c.bne(0xE9BD,0xE9B2);
    case 0xE9B2: c.lda_abs(0x224D); return 0xE9B5;
    case 0xE9B5: c.cmp_imm(0x01); return 0xE9B7;
    case 0xE9B7: return c.beq(0xE9DD,0xE9B9);
    case 0xE9B9: c.cmp_imm(0x02); return 0xE9BB;
    case 0xE9BB: return c.beq(0xE9DD,0xE9BD);
    case 0xE9BD: c.ldx_abs(0x2241); return 0xE9C0;
    case 0xE9C0: c.lda_abs(0x1800); return 0xE9C3;
    case 0xE9C3: c.and_imm(0xF8); return 0xE9C5;
    case 0xE9C5: c.sta_abs(0x227A); return 0xE9C8;
    case 0xE9C8: c.bit_imm(0x40); return 0xE9CA;
    case 0xE9CA: return c.bne(0xE9DD,0xE9CC);
    case 0xE9CC: c.txa(); return 0xE9CD;
    case 0xE9CD: c.sec(); return 0xE9CE;
    case 0xE9CE: c.sbc_abs(0x2241); return 0xE9D1;
    case 0xE9D1: c.eor_imm(0xFF); return 0xE9D3;
    case 0xE9D3: c.ina(); return 0xE9D4;
    case 0xE9D4: c.cmp_imm(0xFE); return 0xE9D6;
    case 0xE9D6: return c.bcc(0xE9C0,0xE9D8);
    case 0xE9D8: c.lda_imm(0x01); return 0xE9DA;
    case 0xE9DA: c.sta_abs(0x229B); return 0xE9DD;
    case 0xE9DD: return c.rts();
    case 0xE9DE: c.lda_abs(0x229B); return 0xE9E1;
    case 0xE9E1: return c.beq(0xE9EC,0xE9E3);
    case 0xE9E3: c.stz_abs(0x229B); return 0xE9E6;
    case 0xE9E6: return c.jsr(0xE9E6,0xE8FC);
    case 0xE9E9: c.lda_imm(0x06); return 0xE9EB;
    case 0xE9EB: return c.rts();
    case 0xE9EC: return c.jsr(0xE9EC,0xE9F5);
    case 0xE9EF: return c.bne(0xE9F4,0xE9F1);
    case 0xE9F1: c.stz_abs(0x227C); return 0xE9F4;
    case 0xE9F4: return c.rts();
    case 0xE9F5: c.stz_abs(0x227B); return 0xE9F8;
    case 0xE9F8: c.lda_abs(0x1800); return 0xE9FB;
    case 0xE9FB: c.and_imm(0xF8); return 0xE9FD;
    case 0xE9FD: c.sta_abs(0x227A); return 0xEA00;
    case 0xEA00: c.cmp_imm(0xD8); return 0xEA02;
    case 0xEA02: return c.bne(0xE9F8,0xEA04);
    case 0xEA04: c.lda_abs(0x1801); return 0xEA07;
    case 0xEA07: c.sta_abs(0x227B); return 0xEA0A;
    case 0xEA0A: return c.bsr(0xEA0A,0xEA4E);
    case 0xEA0C: c.tst_abs(0x40,0x1800); return 0xEA10;
    case 0xEA10: return c.bne(0xEA0C,0xEA12);
    case 0xEA12: return c.bsr(0xEA12,0xEA48);
    case 0xEA14: c.lda_abs(0x1800); return 0xEA17;
    case 0xEA17: c.and_imm(0xF8); return 0xEA19;
    case 0xEA19: c.sta_abs(0x227A); return 0xEA1C;
    case 0xEA1C: c.cmp_imm(0xF8); return 0xEA1E;
    case 0xEA1E: return c.beq(0xEA26,0xEA20);
    case 0xEA20: c.cmp_imm(0xD8); return 0xEA22;
    case 0xEA22: return c.bne(0xEA14,0xEA24);
    case 0xEA24: return c.bra(0xE9F8);
    case 0xEA26: c.lda_abs(0x1801); return 0xEA29;
    case 0xEA29: c.sta_abs(0x227A); return 0xEA2C;
    case 0xEA2C: return c.bsr(0xEA2C,0xEA4E);
    case 0xEA2E: c.tst_abs(0x40,0x1800); return 0xEA32;
    case 0xEA32: return c.bne(0xEA2E,0xEA34);
    case 0xEA34: return c.bsr(0xEA34,0xEA48);
    case 0xEA36: c.tst_abs(0x80,0x1800); return 0xEA3A;
    case 0xEA3A: return c.bne(0xEA36,0xEA3C);
    case 0xEA3C: c.lda_abs(0x227B); return 0xEA3F;
    case 0xEA3F: return c.rts();
    case 0xEA40: return c.bsr(0xEA40,0xEA4E);
    case 0xEA42: c.tst_abs(0x40,0x1800); return 0xEA46;
    case 0xEA46: return c.bne(0xEA42,0xEA48);
    case 0xEA48: c.lda_imm(0x80); return 0xEA4A;
    case 0xEA4A: c.trb_abs(0x1802); return 0xEA4D;
    case 0xEA4D: return c.rts();
    case 0xEA4E: c.lda_imm(0x80); return 0xEA50;
    case 0xEA50: c.tsb_abs(0x1802); return 0xEA53;
    case 0xEA53: return c.rts();
    case 0xEA54: c.lda_abs(0x1800); return 0xEA57;
    case 0xEA57: c.and_imm(0xF8); return 0xEA59;
    case 0xEA59: c.sta_abs(0x227A); return 0xEA5C;
    case 0xEA5C: c.cmp_imm(0xC8); return 0xEA5E;
    case 0xEA5E: return c.beq(0xEA66,0xEA60);
    case 0xEA60: c.cmp_imm(0xD8); return 0xEA62;
    case 0xEA62: return c.beq(0xEA80,0xEA64);
    case 0xEA64: return c.bra(0xEA54);
    case 0xEA66: c.lda_abs(0x1801); return 0xEA69;
    case 0xEA69: c.sta_zpi(0xFA); return 0xEA6B;
    case 0xEA6B: return c.bsr(0xEA6B,0xEA40);
    case 0xEA6D: c.inc_zp(0xFA); return 0xEA6F;
    case 0xEA6F: return c.bne(0xEA73,0xEA71);
    case 0xEA71: c.inc_zp(0xFB); return 0xEA73;
    case 0xEA73: c.lda_zp(0xF8); return 0xEA75;
    case 0xEA75: return c.bne(0xEA79,0xEA77);
    case 0xEA77: c.dec_zp(0xF9); return 0xEA79;
    case 0xEA79: c.dea(); return 0xEA7A;
    case 0xEA7A: c.sta_zp(0xF8); return 0xEA7C;
    case 0xEA7C: c.ora_zp(0xF9); return 0xEA7E;
    case 0xEA7E: return c.bne(0xEA54,0xEA80);
    case 0xEA80: c.lda_abs(0x1800); return 0xEA83;
    case 0xEA83: c.and_imm(0xF8); return 0xEA85;
    case 0xEA85: c.sta_abs(0x227A); return 0xEA88;
    case 0xEA88: c.and_imm(0xB8); return 0xEA8A;
    case 0xEA8A: c.cmp_imm(0x88); return 0xEA8C;
    case 0xEA8C: return c.bne(0xEA91,0xEA8E);
    case 0xEA8E: return c.jmp(0xEB77);
    case 0xEA91: return c.rts();
    case 0xEA92: c.lda_abs(0x1800); return 0xEA95;
    case 0xEA95: c.and_imm(0xF8); return 0xEA97;
    case 0xEA97: c.sta_abs(0x227A); return 0xEA9A;
    case 0xEA9A: c.cmp_imm(0xC8); return 0xEA9C;
    case 0xEA9C: return c.beq(0xEAA4,0xEA9E);
    case 0xEA9E: c.cmp_imm(0xD8); return 0xEAA0;
    case 0xEAA0: return c.beq(0xEAD6,0xEAA2);
    case 0xEAA2: return c.bra(0xEA92);
    case 0xEAA4: c.lda_zp(0xF8); return 0xEAA6;
    case 0xEAA6: c.ora_zp(0xF9); return 0xEAA8;
    case 0xEAA8: return c.beq(0xEACE,0xEAAA);
    case 0xEAAA: c.ldx_imm(0x03); return 0xEAAC;
    case 0xEAAC: c.dex(); return 0xEAAD;
    case 0xEAAD: return c.bne(0xEAAC,0xEAAF);
    case 0xEAAF: c.cly(); return 0xEAB0;
    case 0xEAB0: c.ldx_imm(0x08); return 0xEAB2;
    case 0xEAB2: c.lda_abs(0x1808); return 0xEAB5;
    case 0xEAB5: c.sta_idy(0xFA); return 0xEAB7;
    case 0xEAB7: c.lda_zp(0xF8); return 0xEAB9;
    case 0xEAB9: return c.bne(0xEABD,0xEABB);
    case 0xEABB: c.dec_zp(0xF9); return 0xEABD;
    case 0xEABD: c.dea(); return 0xEABE;
    case 0xEABE: c.sta_zp(0xF8); return 0xEAC0;
    case 0xEAC0: c.ora_zp(0xF9); return 0xEAC2;
    case 0xEAC2: return c.beq(0xEACE,0xEAC4);
    case 0xEAC4: c.iny(); return 0xEAC5;
    case 0xEAC5: return c.bne(0xEAB2,0xEAC7);
    case 0xEAC7: c.inc_zp(0xFB); return 0xEAC9;
    case 0xEAC9: c.dex(); return 0xEACA;
    case 0xEACA: return c.bne(0xEAB2,0xEACC);
    case 0xEACC: return c.bra(0xEA92);
    case 0xEACE: c.lda_abs(0x1800); return 0xEAD1;
    case 0xEAD1: c.and_imm(0xF8); return 0xEAD3;
    case 0xEAD3: c.sta_abs(0x227A); return 0xEAD6;
    case 0xEAD6: return c.rts();
    case 0xEAD7: c.lda_abs(0x1800); return 0xEADA;
    case 0xEADA: c.and_imm(0xF8); return 0xEADC;
    case 0xEADC: c.sta_abs(0x227A); return 0xEADF;
    case 0xEADF: c.cmp_imm(0xC8); return 0xEAE1;
    case 0xEAE1: return c.beq(0xEAE9,0xEAE3);
    case 0xEAE3: c.cmp_imm(0xD8); return 0xEAE5;
    case 0xEAE5: return c.beq(0xEB1E,0xEAE7);
    case 0xEAE7: return c.bra(0xEAD7);
    case 0xEAE9: c.ldx_imm(0x03); return 0xEAEB;
    case 0xEAEB: c.dex(); return 0xEAEC;
    case 0xEAEC: return c.bne(0xEAEB,0xEAEE);
    case 0xEAEE: c.cly(); return 0xEAEF;
    case 0xEAEF: c.ldx_imm(0x04); return 0xEAF1;
    case 0xEAF1: c.lda_abs(0x1808); return 0xEAF4;
    case 0xEAF4: c.sta_abs(0x0002); return 0xEAF7;
    case 0xEAF7: c.nop(); return 0xEAF8;
    case 0xEAF8: c.nop(); return 0xEAF9;
    case 0xEAF9: c.nop(); return 0xEAFA;
    case 0xEAFA: c.nop(); return 0xEAFB;
    case 0xEAFB: c.nop(); return 0xEAFC;
    case 0xEAFC: c.nop(); return 0xEAFD;
    case 0xEAFD: c.nop(); return 0xEAFE;
    case 0xEAFE: c.nop(); return 0xEAFF;
    case 0xEAFF: c.lda_abs(0x1808); return 0xEB02;
    case 0xEB02: c.sta_abs(0x0003); return 0xEB05;
    case 0xEB05: c.lda_zp(0xF8); return 0xEB07;
    case 0xEB07: c.sec(); return 0xEB08;
    case 0xEB08: c.sbc_imm(0x02); return 0xEB0A;
    case 0xEB0A: c.sta_zp(0xF8); return 0xEB0C;
    case 0xEB0C: c.lda_zp(0xF9); return 0xEB0E;
    case 0xEB0E: c.sbc_imm(0x00); return 0xEB10;
    case 0xEB10: c.sta_zp(0xF9); return 0xEB12;
    case 0xEB12: c.ora_zp(0xF8); return 0xEB14;
    case 0xEB14: return c.beq(0xEB1E,0xEB16);
    case 0xEB16: c.dey(); return 0xEB17;
    case 0xEB17: return c.bne(0xEAF1,0xEB19);
    case 0xEB19: c.dex(); return 0xEB1A;
    case 0xEB1A: return c.bne(0xEAF1,0xEB1C);
    case 0xEB1C: return c.bra(0xEAD7);
    case 0xEB1E: c.lda_abs(0x1800); return 0xEB21;
    case 0xEB21: c.and_imm(0xF8); return 0xEB23;
    case 0xEB23: c.sta_abs(0x227A); return 0xEB26;
    case 0xEB26: c.and_imm(0xB8); return 0xEB28;
    case 0xEB28: c.cmp_imm(0x88); return 0xEB2A;
    case 0xEB2A: return c.bne(0xEB2E,0xEB2C);
    case 0xEB2C: return c.bra(0xEB77);
    case 0xEB2E: return c.rts();
    case 0xEB2F: c.lda_imm(0x02); return 0xEB31;
    case 0xEB31: c.sta_zp(0xFA); return 0xEB33;
    case 0xEB33: c.lda_imm(0x00); return 0xEB35;
    case 0xEB35: c.sta_zp(0xFB); return 0xEB37;
    case 0xEB37: c.lda_abs(0x1800); return 0xEB3A;
    case 0xEB3A: c.and_imm(0xF8); return 0xEB3C;
    case 0xEB3C: c.sta_abs(0x227A); return 0xEB3F;
    case 0xEB3F: c.cmp_imm(0xC8); return 0xEB41;
    case 0xEB41: return c.beq(0xEB49,0xEB43);
    case 0xEB43: c.cmp_imm(0xD8); return 0xEB45;
    case 0xEB45: return c.beq(0xEB76,0xEB47);
    case 0xEB47: return c.bra(0xEB37);
    case 0xEB49: c.lda_abs(0x1801); return 0xEB4C;
    case 0xEB4C: c.sta_zpi(0xFA); return 0xEB4E;
    case 0xEB4E: return c.jsr(0xEB4E,0xEA40);
    case 0xEB51: c.lda_zp(0xFA); return 0xEB53;
    case 0xEB53: c.eor_imm(0x01); return 0xEB55;
    case 0xEB55: c.sta_zp(0xFA); return 0xEB57;
    case 0xEB57: c.lda_zp(0xF8); return 0xEB59;
    case 0xEB59: c.sec(); return 0xEB5A;
    case 0xEB5A: c.sbc_imm(0x01); return 0xEB5C;
    case 0xEB5C: c.sta_zp(0xF8); return 0xEB5E;
    case 0xEB5E: c.lda_zp(0xF9); return 0xEB60;
    case 0xEB60: c.sbc_imm(0x00); return 0xEB62;
    case 0xEB62: c.sta_zp(0xF9); return 0xEB64;
    case 0xEB64: c.ora_zp(0xF8); return 0xEB66;
    case 0xEB66: return c.bne(0xEB37,0xEB68);
    case 0xEB68: c.lda_abs(0x1800); return 0xEB6B;
    case 0xEB6B: c.and_imm(0xF8); return 0xEB6D;
    case 0xEB6D: c.sta_abs(0x227A); return 0xEB70;
    case 0xEB70: c.and_imm(0xB8); return 0xEB72;
    case 0xEB72: c.cmp_imm(0x88); return 0xEB74;
    case 0xEB74: return c.beq(0xEB77,0xEB76);
    case 0xEB76: return c.rts();
    case 0xEB77: c.lda_abs(0x1800); return 0xEB7A;
    case 0xEB7A: c.and_imm(0xF8); return 0xEB7C;
    case 0xEB7C: c.sta_abs(0x227A); return 0xEB7F;
    case 0xEB7F: c.cmp_imm(0xC8); return 0xEB81;
    case 0xEB81: return c.beq(0xEB89,0xEB83);
    case 0xEB83: c.cmp_imm(0xD8); return 0xEB85;
    case 0xEB85: return c.beq(0xEBA4,0xEB87);
    case 0xEB87: return c.bra(0xEB77);
    case 0xEB89: c.ldx_imm(0x05); return 0xEB8B;
    case 0xEB8B: c.dex(); return 0xEB8C;
    case 0xEB8C: return c.bne(0xEB8B,0xEB8E);
    case 0xEB8E: c.cly(); return 0xEB8F;
    case 0xEB8F: c.ldx_imm(0x08); return 0xEB91;
    case 0xEB91: c.lda_abs(0x1808); return 0xEB94;
    case 0xEB94: c.nop(); return 0xEB95;
    case 0xEB95: c.nop(); return 0xEB96;
    case 0xEB96: c.nop(); return 0xEB97;
    case 0xEB97: c.nop(); return 0xEB98;
    case 0xEB98: c.nop(); return 0xEB99;
    case 0xEB99: c.nop(); return 0xEB9A;
    case 0xEB9A: c.nop(); return 0xEB9B;
    case 0xEB9B: c.nop(); return 0xEB9C;
    case 0xEB9C: c.iny(); return 0xEB9D;
    case 0xEB9D: return c.bne(0xEB91,0xEB9F);
    case 0xEB9F: c.dex(); return 0xEBA0;
    case 0xEBA0: return c.bne(0xEB91,0xEBA2);
    case 0xEBA2: return c.bra(0xEB77);
    case 0xEBA4: c.lda_abs(0x227A); return 0xEBA7;
    case 0xEBA7: return c.rts();
    case 0xEBA8: c.lda_zp(0xFB); return 0xEBAA;
    case 0xEBAA: return c.beq(0xEBE0,0xEBAC);
    case 0xEBAC: return c.bbs(6,0xFB,0xEBC4,0xEBAF);
    case 0xEBAF: c.lda_zp(0xF8); return 0xEBB1;
    case 0xEBB1: c.sta_zp(0xF9); return 0xEBB3;
    case 0xEBB3: c.lda_imm(0x02); return 0xEBB5;
    case 0xEBB5: c.sta_zp(0xF8); return 0xEBB7;
    case 0xEBB7: c.lda_imm(0x56); return 0xEBB9;
    case 0xEBB9: c.sta_zp(0xFA); return 0xEBBB;
    case 0xEBBB: c.lda_imm(0x22); return 0xEBBD;
    case 0xEBBD: c.sta_zp(0xFB); return 0xEBBF;
    case 0xEBBF: return c.jsr(0xEBBF,0xF00A);
    case 0xEBC2: return c.bra(0xEBD3);
    case 0xEBC4: c.lda_zp(0xF8); return 0xEBC6;
    case 0xEBC6: c.sta_abs(0x2256); return 0xEBC9;
    case 0xEBC9: c.lda_zp(0xF9); return 0xEBCB;
    case 0xEBCB: c.sta_abs(0x2257); return 0xEBCE;
    case 0xEBCE: c.lda_zp(0xFA); return 0xEBD0;
    case 0xEBD0: c.sta_abs(0x2258); return 0xEBD3;
    case 0xEBD3: c.tma_mask(0x40); return 0xEBD5;
    case 0xEBD5: c.pha(); return 0xEBD6;
    case 0xEBD6: c.lda_imm(0x01); return 0xEBD8;
    case 0xEBD8: c.tam_mask(0x40); return 0xEBDA;
    case 0xEBDA: return c.jsr(0xEBDA,0xCBA9);
    case 0xEBDD: c.pla(); return 0xEBDE;
    case 0xEBDE: c.tam_mask(0x40); return 0xEBE0;
    case 0xEBE0: return c.bbs(1,0xFC,0xEBF2,0xEBE3);
    case 0xEBE3: c.lda_zp(0xF8); return 0xEBE5;
    case 0xEBE5: c.sta_abs(0x2274); return 0xEBE8;
    case 0xEBE8: c.lda_zp(0xF9); return 0xEBEA;
    case 0xEBEA: c.sta_abs(0x2275); return 0xEBED;
    case 0xEBED: c.lda_zp(0xFA); return 0xEBEF;
    case 0xEBEF: c.sta_abs(0x2276); return 0xEBF2;
    case 0xEBF2: return c.bbs(0,0xFC,0xEC04,0xEBF5);
    case 0xEBF5: c.lda_zp(0xF8); return 0xEBF7;
    case 0xEBF7: c.sta_abs(0x2277); return 0xEBFA;
    case 0xEBFA: c.lda_zp(0xF9); return 0xEBFC;
    case 0xEBFC: c.sta_abs(0x2278); return 0xEBFF;
    case 0xEBFF: c.lda_zp(0xFA); return 0xEC01;
    case 0xEC01: c.sta_abs(0x2279); return 0xEC04;
    case 0xEC04: return c.rts();
    case 0xEC1E: c.stz_abs(0x2273); return 0xEC21;
    case 0xEC21: return c.jsr(0xEC21,0xF322);
    case 0xEC24: return c.jsr(0xEC24,0xF107);
    case 0xEC27: c.lda_imm(0x08); return 0xEC29;
    case 0xEC29: c.sta_abs(0x224C); return 0xEC2C;
    case 0xEC2C: return c.jsr(0xEC2C,0xF11D);
    case 0xEC2F: c.ldx_imm(0x04); return 0xEC31;
    case 0xEC31: c.ldy_imm(0x01); return 0xEC33;
    case 0xEC33: return c.jsr(0xEC33,0xF340);
    case 0xEC36: c.lda_zp(0xFF); return 0xEC38;
    case 0xEC38: c.cmp_imm(0x02); return 0xEC3A;
    case 0xEC3A: return c.bcc(0xEC4A,0xEC3C);
    case 0xEC3C: c.cmp_imm(0xFF); return 0xEC3E;
    case 0xEC3E: return c.beq(0xEC92,0xEC40);
    case 0xEC40: c.cmp_imm(0xFE); return 0xEC42;
    case 0xEC42: return c.bne(0xEC47,0xEC44);
    case 0xEC44: return c.jmp(0xECD4);
    case 0xEC47: return c.jmp(0xED1C);
    case 0xEC4A: c.lda_zp(0xFF); return 0xEC4C;
    case 0xEC4C: return c.beq(0xEC5C,0xEC4E);
    case 0xEC4E: c.lda_zp(0xF8); return 0xEC50;
    case 0xEC50: c.sta_abs(0x2280); return 0xEC53;
    case 0xEC53: c.asl_a(); return 0xEC54;
    case 0xEC54: c.asl_a(); return 0xEC55;
    case 0xEC55: c.asl_a(); return 0xEC56;
    case 0xEC56: c.sta_zp(0xF9); return 0xEC58;
    case 0xEC58: c.stz_zp(0xF8); return 0xEC5A;
    case 0xEC5A: return c.bra(0xEC5F);
    case 0xEC5C: return c.jsr(0xEC5C,0xEDB8);
    case 0xEC5F: c.lda_abs(0x2280); return 0xEC62;
    case 0xEC62: return c.beq(0xEC8F,0xEC64);
    case 0xEC64: c.sta_abs(0x2250); return 0xEC67;
    case 0xEC67: return c.jsr(0xEC67,0xE919);
    case 0xEC6A: c.cmp_imm(0xC8); return 0xEC6C;
    case 0xEC6C: return c.bne(0xEC78,0xEC6E);
    case 0xEC6E: return c.jsr(0xEC6E,0xEA92);
    case 0xEC71: c.cmp_imm(0xC8); return 0xEC73;
    case 0xEC73: return c.bne(0xEC78,0xEC75);
    case 0xEC75: return c.jsr(0xEC75,0xEB77);
    case 0xEC78: return c.jsr(0xEC78,0xE9DE);
    case 0xEC7B: c.cmp_imm(0x00); return 0xEC7D;
    case 0xEC7D: return c.beq(0xEC85,0xEC7F);
    case 0xEC7F: return c.jsr(0xEC7F,0xE224);
    case 0xEC82: return c.bcc(0xEC8C,0xEC84);
    case 0xEC84: return c.rts();
    case 0xEC85: c.lda_zp(0xF8); return 0xEC87;
    case 0xEC87: c.ora_zp(0xF9); return 0xEC89;
    case 0xEC89: return c.bne(0xEC8C,0xEC8B);
    case 0xEC8B: return c.rts();
    case 0xEC8C: return c.jmp(0xED0A);
    case 0xEC8F: c.lda_imm(0x22); return 0xEC91;
    case 0xEC91: return c.rts();
    case 0xEC92: c.lda_zp(0xF8); return 0xEC94;
    case 0xEC94: return c.beq(0xEC8F,0xEC96);
    case 0xEC96: c.sta_abs(0x2250); return 0xEC99;
    case 0xEC99: return c.jsr(0xEC99,0xE919);
    case 0xEC9C: c.cmp_imm(0xC8); return 0xEC9E;
    case 0xEC9E: return c.bne(0xECC0,0xECA0);
    case 0xECA0: c.lda_zp(0xF8); return 0xECA2;
    case 0xECA2: c.asl_a(); return 0xECA3;
    case 0xECA3: c.asl_a(); return 0xECA4;
    case 0xECA4: c.asl_a(); return 0xECA5;
    case 0xECA5: c.sta_zp(0xF9); return 0xECA7;
    case 0xECA7: c.stz_zp(0xF8); return 0xECA9;
    case 0xECA9: c.lda_imm(0x00); return 0xECAB;
    case 0xECAB: c.sta_zp(0xF7); return 0xECAD;
    case 0xECAD: c.sta_abs(0x0000); return 0xECB0;
    case 0xECB0: return c.jsr(0xECB0,0xF350);
    case 0xECB3: c.lda_imm(0x02); return 0xECB5;
    case 0xECB5: c.sta_zp(0xF7); return 0xECB7;
    case 0xECB7: c.sta_abs(0x0000); return 0xECBA;
    case 0xECBA: return c.jsr(0xECBA,0xEAD7);
    case 0xECBD: c.stz_abs(0x2272); return 0xECC0;
    case 0xECC0: return c.jsr(0xECC0,0xE9DE);
    case 0xECC3: c.cmp_imm(0x00); return 0xECC5;
    case 0xECC5: return c.beq(0xECCD,0xECC7);
    case 0xECC7: return c.jsr(0xECC7,0xE224);
    case 0xECCA: return c.bcc(0xED0A,0xECCC);
    case 0xECCC: return c.rts();
    case 0xECCD: c.lda_zp(0xF8); return 0xECCF;
    case 0xECCF: c.ora_zp(0xF9); return 0xECD1;
    case 0xECD1: return c.bne(0xED0A,0xECD3);
    case 0xECD3: return c.rts();
    case 0xECD4: return c.jsr(0xECD4,0xEDB8);
    case 0xECD7: c.lda_abs(0x2280); return 0xECDA;
    case 0xECDA: return c.beq(0xEC8F,0xECDC);
    case 0xECDC: c.sta_abs(0x2250); return 0xECDF;
    case 0xECDF: return c.jsr(0xECDF,0xE919);
    case 0xECE2: c.cmp_imm(0xC8); return 0xECE4;
    case 0xECE4: return c.bne(0xECFD,0xECE6);
    case 0xECE6: c.lda_imm(0x00); return 0xECE8;
    case 0xECE8: c.sta_zp(0xF7); return 0xECEA;
    case 0xECEA: c.sta_abs(0x0000); return 0xECED;
    case 0xECED: return c.jsr(0xECED,0xF350);
    case 0xECF0: c.lda_imm(0x02); return 0xECF2;
    case 0xECF2: c.sta_zp(0xF7); return 0xECF4;
    case 0xECF4: c.sta_abs(0x0000); return 0xECF7;
    case 0xECF7: return c.jsr(0xECF7,0xEB2F);
    case 0xECFA: c.stz_abs(0x2272); return 0xECFD;
    case 0xECFD: return c.jsr(0xECFD,0xE9DE);
    case 0xED00: c.cmp_imm(0x00); return 0xED02;
    case 0xED02: return c.beq(0xECCD,0xED04);
    case 0xED04: return c.jsr(0xED04,0xE224);
    case 0xED07: return c.bcc(0xED0A,0xED09);
    case 0xED09: return c.rts();
    case 0xED0A: return c.jsr(0xED0A,0xF331);
    case 0xED0D: c.lda_abs(0x227C); return 0xED10;
    case 0xED10: c.cmp_imm(0x10); return 0xED12;
    case 0xED12: return c.bcc(0xED19,0xED14);
    case 0xED14: c.lda_imm(0x01); return 0xED16;
    case 0xED16: c.sta_abs(0x2273); return 0xED19;
    case 0xED19: return c.jmp(0xEC24);
    case 0xED1C: c.ldx_zp(0xF8); return 0xED1E;
    case 0xED1E: return c.beq(0xED24,0xED20);
    case 0xED20: c.cmp_imm(0x07); return 0xED22;
    case 0xED22: return c.bmi(0xED27,0xED24);
    case 0xED24: c.lda_imm(0x22); return 0xED26;
    case 0xED26: return c.rts();
    case 0xED27: c.tax(); return 0xED28;
    case 0xED28: c.lda_imm(0x01); return 0xED2A;
    case 0xED2A: c.asl_a(); return 0xED2B;
    case 0xED2B: c.dex(); return 0xED2C;
    case 0xED2C: return c.bne(0xED2A,0xED2E);
    case 0xED2E: c.sta_abs(0x228F); return 0xED31;
    case 0xED31: c.lda_imm(0x43); return 0xED33;
    case 0xED33: c.sta_abs(0x228E); return 0xED36;
    case 0xED36: c.lda_imm(0x60); return 0xED38;
    case 0xED38: c.sta_abs(0x2290); return 0xED3B;
    case 0xED3B: return c.jsr(0xED3B,0x228E);
    case 0xED3E: c.sta_abs(0x2268); return 0xED41;
    case 0xED41: c.lda_zp(0xFA); return 0xED43;
    case 0xED43: c.sta_zp(0xFE); return 0xED45;
    case 0xED45: c.lda_zp(0xF8); return 0xED47;
    case 0xED47: c.sta_abs(0x2250); return 0xED4A;
    case 0xED4A: c.lsr_a(); return 0xED4B;
    case 0xED4B: c.lsr_a(); return 0xED4C;
    case 0xED4C: c.sta_abs(0x2280); return 0xED4F;
    case 0xED4F: c.lda_zp(0xF8); return 0xED51;
    case 0xED51: c.and_imm(0x03); return 0xED53;
    case 0xED53: c.sta_abs(0x2281); return 0xED56;
    case 0xED56: return c.jsr(0xED56,0xE919);
    case 0xED59: c.ora_imm(0x40); return 0xED5B;
    case 0xED5B: c.cmp_imm(0xC8); return 0xED5D;
    case 0xED5D: return c.bne(0xED9B,0xED5F);
    case 0xED5F: c.lda_abs(0x2280); return 0xED62;
    case 0xED62: return c.beq(0xED6A,0xED64);
    case 0xED64: c.lda_imm(0x20); return 0xED66;
    case 0xED66: c.sta_zp(0xF9); return 0xED68;
    case 0xED68: return c.bra(0xED74);
    case 0xED6A: c.lda_abs(0x2281); return 0xED6D;
    case 0xED6D: return c.beq(0xED9B,0xED6F);
    case 0xED6F: c.asl_a(); return 0xED70;
    case 0xED70: c.asl_a(); return 0xED71;
    case 0xED71: c.asl_a(); return 0xED72;
    case 0xED72: c.sta_zp(0xF9); return 0xED74;
    case 0xED74: c.stz_zp(0xF8); return 0xED76;
    case 0xED76: c.lda_zp(0xFF); return 0xED78;
    case 0xED78: c.asl_a(); return 0xED79;
    case 0xED79: c.asl_a(); return 0xED7A;
    case 0xED7A: c.asl_a(); return 0xED7B;
    case 0xED7B: c.asl_a(); return 0xED7C;
    case 0xED7C: c.asl_a(); return 0xED7D;
    case 0xED7D: c.sta_zp(0xFB); return 0xED7F;
    case 0xED7F: c.stz_zp(0xFA); return 0xED81;
    case 0xED81: c.lda_imm(0x53); return 0xED83;
    case 0xED83: c.sta_abs(0x228E); return 0xED86;
    case 0xED86: c.lda_zp(0xFE); return 0xED88;
    case 0xED88: return c.jsr(0xED88,0x228E);
    case 0xED8B: return c.jsr(0xED8B,0xEA92);
    case 0xED8E: c.ora_imm(0x40); return 0xED90;
    case 0xED90: c.cmp_imm(0xC8); return 0xED92;
    case 0xED92: return c.bne(0xED9B,0xED94);
    case 0xED94: c.inc_zp(0xFE); return 0xED96;
    case 0xED96: c.dec_abs(0x2280); return 0xED99;
    case 0xED99: return c.bpl(0xED5F,0xED9B);
    case 0xED9B: return c.jsr(0xED9B,0xE9DE);
    case 0xED9E: c.cmp_imm(0x00); return 0xEDA0;
    case 0xEDA0: return c.beq(0xEDAA,0xEDA2);
    case 0xEDA2: return c.jsr(0xEDA2,0xE224);
    case 0xEDA5: return c.bcs(0xEDAA,0xEDA7);
    case 0xEDA7: return c.jmp(0xED0A);
    case 0xEDAA: c.pha(); return 0xEDAB;
    case 0xEDAB: c.lda_imm(0x53); return 0xEDAD;
    case 0xEDAD: c.sta_abs(0x228E); return 0xEDB0;
    case 0xEDB0: c.lda_abs(0x2268); return 0xEDB3;
    case 0xEDB3: return c.jsr(0xEDB3,0x228E);
    case 0xEDB6: c.pla(); return 0xEDB7;
    case 0xEDB7: return c.rts();
    case 0xEDB8: c.lda_imm(0x01); return 0xEDBA;
    case 0xEDBA: c.sta_abs(0x2281); return 0xEDBD;
    case 0xEDBD: c.lda_zp(0xF9); return 0xEDBF;
    case 0xEDBF: c.lsr_a(); return 0xEDC0;
    case 0xEDC0: return c.bcc(0xEDC5,0xEDC2);
    case 0xEDC2: c.stz_abs(0x2281); return 0xEDC5;
    case 0xEDC5: c.lsr_a(); return 0xEDC6;
    case 0xEDC6: return c.bcc(0xEDCB,0xEDC8);
    case 0xEDC8: c.stz_abs(0x2281); return 0xEDCB;
    case 0xEDCB: c.lsr_a(); return 0xEDCC;
    case 0xEDCC: return c.bcc(0xEDD1,0xEDCE);
    case 0xEDCE: c.stz_abs(0x2281); return 0xEDD1;
    case 0xEDD1: c.sta_abs(0x2280); return 0xEDD4;
    case 0xEDD4: c.lda_zp(0xF8); return 0xEDD6;
    case 0xEDD6: return c.beq(0xEDDB,0xEDD8);
    case 0xEDD8: c.stz_abs(0x2281); return 0xEDDB;
    case 0xEDDB: c.lda_abs(0x2281); return 0xEDDE;
    case 0xEDDE: return c.bne(0xEDE3,0xEDE0);
    case 0xEDE0: c.inc_abs(0x2280); return 0xEDE3;
    case 0xEDE3: return c.rts();
    case 0xEE29: return c.jsr(0xEE29,0xF322);
    case 0xEE2C: return c.jsr(0xEE2C,0xF107);
    case 0xEE2F: c.lda_zp(0xFB); return 0xEE31;
    case 0xEE31: c.and_imm(0xC0); return 0xEE33;
    case 0xEE33: c.cmp_imm(0xC0); return 0xEE35;
    case 0xEE35: return c.beq(0xEE6E,0xEE37);
    case 0xEE37: c.cmp_imm(0x80); return 0xEE39;
    case 0xEE39: return c.bne(0xEE3F,0xEE3B);
    case 0xEE3B: c.stz_zp(0xF9); return 0xEE3D;
    case 0xEE3D: c.stz_zp(0xFA); return 0xEE3F;
    case 0xEE3F: c.sta_abs(0x2255); return 0xEE42;
    case 0xEE42: c.lda_imm(0xD8); return 0xEE44;
    case 0xEE44: c.sta_abs(0x224C); return 0xEE47;
    case 0xEE47: c.lda_zp(0xFB); return 0xEE49;
    case 0xEE49: return c.bne(0xEE53,0xEE4B);
    case 0xEE4B: c.clx(); return 0xEE4C;
    case 0xEE4C: c.ldy_imm(0x03); return 0xEE4E;
    case 0xEE4E: return c.jsr(0xEE4E,0xF340);
    case 0xEE51: return c.bra(0xEE59);
    case 0xEE53: c.clx(); return 0xEE54;
    case 0xEE54: c.ldy_imm(0x02); return 0xEE56;
    case 0xEE56: return c.jsr(0xEE56,0xF340);
    case 0xEE59: return c.jsr(0xEE59,0xE919);
    case 0xEE5C: return c.jsr(0xEE5C,0xE9DE);
    case 0xEE5F: c.cmp_imm(0x00); return 0xEE61;
    case 0xEE61: return c.beq(0xEE6E,0xEE63);
    case 0xEE63: return c.jsr(0xEE63,0xE224);
    case 0xEE66: return c.bcc(0xEE69,0xEE68);
    case 0xEE68: return c.rts();
    case 0xEE69: return c.jsr(0xEE69,0xF331);
    case 0xEE6C: return c.bra(0xEE2C);
    case 0xEE6E: c.lda_zp(0xFB); return 0xEE70;
    case 0xEE70: c.and_imm(0x01); return 0xEE72;
    case 0xEE72: return c.beq(0xEE76,0xEE74);
    case 0xEE74: c.cla(); return 0xEE75;
    case 0xEE75: return c.rts();
    case 0xEE76: return c.jsr(0xEE76,0xF107);
    case 0xEE79: c.lda_imm(0xD9); return 0xEE7B;
    case 0xEE7B: c.sta_abs(0x224C); return 0xEE7E;
    case 0xEE7E: c.lda_zp(0xFF); return 0xEE80;
    case 0xEE80: c.and_imm(0x07); return 0xEE82;
    case 0xEE82: c.sta_abs(0x224D); return 0xEE85;
    case 0xEE85: c.lda_zp(0xFF); return 0xEE87;
    case 0xEE87: c.and_imm(0xC0); return 0xEE89;
    case 0xEE89: c.sta_abs(0x2255); return 0xEE8C;
    case 0xEE8C: return c.bne(0xEE97,0xEE8E);
    case 0xEE8E: c.ldx_imm(0x04); return 0xEE90;
    case 0xEE90: c.ldy_imm(0x03); return 0xEE92;
    case 0xEE92: return c.jsr(0xEE92,0xF340);
    case 0xEE95: return c.bra(0xEED7);
    case 0xEE97: c.cmp_imm(0xC0); return 0xEE99;
    case 0xEE99: return c.beq(0xEEAC,0xEE9B);
    case 0xEE9B: c.cmp_imm(0x80); return 0xEE9D;
    case 0xEE9D: return c.bne(0xEEA3,0xEE9F);
    case 0xEE9F: c.stz_zp(0xFD); return 0xEEA1;
    case 0xEEA1: c.stz_zp(0xFE); return 0xEEA3;
    case 0xEEA3: c.ldx_imm(0x04); return 0xEEA5;
    case 0xEEA5: c.ldy_imm(0x02); return 0xEEA7;
    case 0xEEA7: return c.jsr(0xEEA7,0xF340);
    case 0xEEAA: return c.bra(0xEED7);
    case 0xEEAC: c.lda_abs(0x226C); return 0xEEAF;
    case 0xEEAF: c.sta_abs(0x226F); return 0xEEB2;
    case 0xEEB2: c.lda_abs(0x226D); return 0xEEB5;
    case 0xEEB5: c.sta_abs(0x2270); return 0xEEB8;
    case 0xEEB8: c.lda_abs(0x226E); return 0xEEBB;
    case 0xEEBB: c.sta_abs(0x2271); return 0xEEBE;
    case 0xEEBE: return c.bsr(0xEEBE,0xEF1B);
    case 0xEEC0: c.lda_abs(0x226F); return 0xEEC3;
    case 0xEEC3: c.sta_abs(0x224E); return 0xEEC6;
    case 0xEEC6: c.lda_abs(0x2270); return 0xEEC9;
    case 0xEEC9: c.sta_abs(0x224F); return 0xEECC;
    case 0xEECC: c.lda_abs(0x2271); return 0xEECF;
    case 0xEECF: c.sta_abs(0x2250); return 0xEED2;
    case 0xEED2: c.lda_imm(0x40); return 0xEED4;
    case 0xEED4: c.sta_abs(0x2255); return 0xEED7;
    case 0xEED7: return c.jsr(0xEED7,0xE919);
    case 0xEEDA: c.cmp_imm(0xD8); return 0xEEDC;
    case 0xEEDC: return c.beq(0xEEFE,0xEEDE);
    case 0xEEDE: c.lda_abs(0x224D); return 0xEEE1;
    case 0xEEE1: c.cmp_imm(0x04); return 0xEEE3;
    case 0xEEE3: return c.bne(0xEEE8,0xEEE5);
    case 0xEEE5: c.lda_abs(0x229C); return 0xEEE8;
    case 0xEEE8: c.sta_abs(0x229C); return 0xEEEB;
    case 0xEEEB: c.cmp_imm(0x01); return 0xEEED;
    case 0xEEED: return c.beq(0xEE74,0xEEEF);
    case 0xEEEF: c.cmp_imm(0x02); return 0xEEF1;
    case 0xEEF1: return c.bne(0xEEFE,0xEEF3);
    case 0xEEF3: c.stz_abs(0x22A4); return 0xEEF6;
    case 0xEEF6: c.lda_imm(0x20); return 0xEEF8;
    case 0xEEF8: c.tsb_abs(0x1802); return 0xEEFB;
    case 0xEEFB: return c.jmp(0xEE74);
    case 0xEEFE: c.lda_abs(0x224D); return 0xEF01;
    case 0xEF01: c.cmp_imm(0x04); return 0xEF03;
    case 0xEF03: return c.bne(0xEF08,0xEF05);
    case 0xEF05: c.sta_abs(0x229C); return 0xEF08;
    case 0xEF08: return c.jsr(0xEF08,0xE9DE);
    case 0xEF0B: c.cmp_imm(0x00); return 0xEF0D;
    case 0xEF0D: return c.beq(0xEF1A,0xEF0F);
    case 0xEF0F: return c.jsr(0xEF0F,0xE224);
    case 0xEF12: return c.bcs(0xEF1A,0xEF14);
    case 0xEF14: return c.jsr(0xEF14,0xF331);
    case 0xEF17: return c.jmp(0xEE6E);
    case 0xEF1A: return c.rts();
    case 0xEF1B: c.pha(); return 0xEF1C;
    case 0xEF1C: c.sed(); return 0xEF1D;
    case 0xEF1D: c.lda_abs(0x2271); return 0xEF20;
    case 0xEF20: c.sec(); return 0xEF21;
    case 0xEF21: c.sbc_imm(0x01); return 0xEF23;
    case 0xEF23: c.sta_abs(0x2271); return 0xEF26;
    case 0xEF26: c.cmp_imm(0x75); return 0xEF28;
    case 0xEF28: return c.bcc(0xEF4A,0xEF2A);
    case 0xEF2A: c.lda_imm(0x74); return 0xEF2C;
    case 0xEF2C: c.sta_abs(0x2271); return 0xEF2F;
    case 0xEF2F: c.lda_abs(0x2270); return 0xEF32;
    case 0xEF32: c.sec(); return 0xEF33;
    case 0xEF33: c.sbc_imm(0x01); return 0xEF35;
    case 0xEF35: c.sta_abs(0x2270); return 0xEF38;
    case 0xEF38: c.cmp_imm(0x60); return 0xEF3A;
    case 0xEF3A: return c.bcc(0xEF4A,0xEF3C);
    case 0xEF3C: c.lda_imm(0x59); return 0xEF3E;
    case 0xEF3E: c.sta_abs(0x2270); return 0xEF41;
    case 0xEF41: c.lda_abs(0x226F); return 0xEF44;
    case 0xEF44: c.sec(); return 0xEF45;
    case 0xEF45: c.sbc_imm(0x01); return 0xEF47;
    case 0xEF47: c.sta_abs(0x226F); return 0xEF4A;
    case 0xEF4A: c.cld(); return 0xEF4B;
    case 0xEF4B: c.pla(); return 0xEF4C;
    case 0xEF4C: return c.rts();
    case 0xF00A: return c.jsr(0xF00A,0xF322);
    case 0xF00D: return c.jsr(0xF00D,0xF107);
    case 0xF010: c.lda_imm(0xDE); return 0xF012;
    case 0xF012: c.sta_abs(0x224C); return 0xF015;
    case 0xF015: c.lda_zp(0xF8); return 0xF017;
    case 0xF017: c.sta_abs(0x224D); return 0xF01A;
    case 0xF01A: c.lda_zp(0xF9); return 0xF01C;
    case 0xF01C: c.sta_abs(0x224E); return 0xF01F;
    case 0xF01F: return c.jsr(0xF01F,0xE919);
    case 0xF022: c.cmp_imm(0xC8); return 0xF024;
    case 0xF024: return c.bne(0xF02F,0xF026);
    case 0xF026: c.lda_imm(0x04); return 0xF028;
    case 0xF028: c.sta_zp(0xF8); return 0xF02A;
    case 0xF02A: c.stz_zp(0xF9); return 0xF02C;
    case 0xF02C: return c.jsr(0xF02C,0xEA54);
    case 0xF02F: return c.jsr(0xF02F,0xE9DE);
    case 0xF032: c.pha(); return 0xF033;
    case 0xF033: return c.jsr(0xF033,0xF331);
    case 0xF036: c.pla(); return 0xF037;
    case 0xF037: c.cmp_imm(0x00); return 0xF039;
    case 0xF039: return c.beq(0xF045,0xF03B);
    case 0xF03B: return c.jsr(0xF03B,0xE224);
    case 0xF03E: return c.bcs(0xF045,0xF040);
    case 0xF040: return c.jsr(0xF040,0xF331);
    case 0xF043: return c.bra(0xF00D);
    case 0xF045: return c.rts();
    case 0xF06C: return c.jsr(0xF06C,0xF112);
    case 0xF06F: return c.jsr(0xF06F,0xF107);
    case 0xF072: c.lda_imm(0x03); return 0xF074;
    case 0xF074: c.sta_abs(0x224C); return 0xF077;
    case 0xF077: c.lda_imm(0x0A); return 0xF079;
    case 0xF079: c.sta_abs(0x2250); return 0xF07C;
    case 0xF07C: return c.jsr(0xF07C,0xE919);
    case 0xF07F: c.cmp_imm(0xC8); return 0xF081;
    case 0xF081: return c.bne(0xF094,0xF083);
    case 0xF083: c.lda_imm(0x56); return 0xF085;
    case 0xF085: c.sta_zp(0xFA); return 0xF087;
    case 0xF087: c.lda_imm(0x22); return 0xF089;
    case 0xF089: c.sta_zp(0xFB); return 0xF08B;
    case 0xF08B: c.lda_imm(0x0A); return 0xF08D;
    case 0xF08D: c.sta_zp(0xF8); return 0xF08F;
    case 0xF08F: c.stz_zp(0xF9); return 0xF091;
    case 0xF091: return c.jsr(0xF091,0xEA54);
    case 0xF094: return c.jsr(0xF094,0xE9DE);
    case 0xF097: c.pha(); return 0xF098;
    case 0xF098: c.cmp_imm(0x00); return 0xF09A;
    case 0xF09A: return c.bne(0xF0A8,0xF09C);
    case 0xF09C: c.lda_abs(0x2258); return 0xF09F;
    case 0xF09F: c.sta_abs(0x227D); return 0xF0A2;
    case 0xF0A2: c.lda_abs(0x225F); return 0xF0A5;
    case 0xF0A5: c.sta_abs(0x227C); return 0xF0A8;
    case 0xF0A8: c.pla(); return 0xF0A9;
    case 0xF0A9: return c.rts();
    case 0xF107: c.phx(); return 0xF108;
    case 0xF108: c.ldx_imm(0x09); return 0xF10A;
    case 0xF10A: c.stz_abx(0x224C); return 0xF10D;
    case 0xF10D: c.dex(); return 0xF10E;
    case 0xF10E: return c.bne(0xF10A,0xF110);
    case 0xF110: c.plx(); return 0xF111;
    case 0xF111: return c.rts();
    case 0xF112: c.phx(); return 0xF113;
    case 0xF113: c.ldx_imm(0x09); return 0xF115;
    case 0xF115: c.stz_abx(0x2256); return 0xF118;
    case 0xF118: c.dex(); return 0xF119;
    case 0xF119: return c.bpl(0xF115,0xF11B);
    case 0xF11B: c.plx(); return 0xF11C;
    case 0xF11C: return c.rts();
    case 0xF11D: c.lda_abs(0x2273); return 0xF120;
    case 0xF120: c.asl_a(); return 0xF121;
    case 0xF121: c.clc(); return 0xF122;
    case 0xF122: c.adc_abs(0x2273); return 0xF125;
    case 0xF125: c.tay(); return 0xF126;
    case 0xF126: c.lda_zp(0xFE); return 0xF128;
    case 0xF128: c.clc(); return 0xF129;
    case 0xF129: c.adc_aby(0x2276); return 0xF12C;
    case 0xF12C: c.sta_zp(0xFE); return 0xF12E;
    case 0xF12E: c.lda_zp(0xFD); return 0xF130;
    case 0xF130: c.adc_aby(0x2275); return 0xF133;
    case 0xF133: c.sta_zp(0xFD); return 0xF135;
    case 0xF135: c.lda_zp(0xFC); return 0xF137;
    case 0xF137: c.adc_aby(0x2274); return 0xF13A;
    case 0xF13A: c.sta_zp(0xFC); return 0xF13C;
    case 0xF13C: return c.rts();
    case 0xF322: c.phx(); return 0xF323;
    case 0xF323: c.pha(); return 0xF324;
    case 0xF324: c.ldx_imm(0x07); return 0xF326;
    case 0xF326: c.lda_zpx(0xF8); return 0xF328;
    case 0xF328: c.sta_abx(0x2260); return 0xF32B;
    case 0xF32B: c.dex(); return 0xF32C;
    case 0xF32C: return c.bpl(0xF326,0xF32E);
    case 0xF32E: c.pla(); return 0xF32F;
    case 0xF32F: c.plx(); return 0xF330;
    case 0xF330: return c.rts();
    case 0xF331: c.phx(); return 0xF332;
    case 0xF332: c.pha(); return 0xF333;
    case 0xF333: c.ldx_imm(0x07); return 0xF335;
    case 0xF335: c.lda_abx(0x2260); return 0xF338;
    case 0xF338: c.sta_zpx(0xF8); return 0xF33A;
    case 0xF33A: c.dex(); return 0xF33B;
    case 0xF33B: return c.bpl(0xF335,0xF33D);
    case 0xF33D: c.pla(); return 0xF33E;
    case 0xF33E: c.plx(); return 0xF33F;
    case 0xF33F: return c.rts();
    case 0xF340: c.lda_zpx(0xF8); return 0xF342;
    case 0xF342: c.sta_aby(0x224C); return 0xF345;
    case 0xF345: c.lda_zpx(0xF9); return 0xF347;
    case 0xF347: c.sta_aby(0x224D); return 0xF34A;
    case 0xF34A: c.lda_zpx(0xFA); return 0xF34C;
    case 0xF34C: c.sta_aby(0x224E); return 0xF34F;
    case 0xF34F: return c.rts();
    case 0xF350: c.lda_imm(0x01); return 0xF352;
    case 0xF352: c.sta_abs(0x2272); return 0xF355;
    case 0xF355: c.lda_zp(0xFA); return 0xF357;
    case 0xF357: c.sta_abs(0x0002); return 0xF35A;
    case 0xF35A: c.lda_zp(0xFB); return 0xF35C;
    case 0xF35C: c.sta_abs(0x0003); return 0xF35F;
    case 0xF35F: return c.rts();
    case 0xF373: c.lda_abs(0x1807); return 0xF376;
    case 0xF376: c.sta_abs(0x227E); return 0xF379;
    case 0xF379: c.clc(); return 0xF37A;
    case 0xF37A: return c.rts();
    case 0xF398: c.lda_imm(0x80); return 0xF39A;
    case 0xF39A: c.sta_abs(0x180D); return 0xF39D;
    case 0xF39D: c.stz_abs(0x180D); return 0xF3A0;
    case 0xF3A0: c.stz_abs(0x180B); return 0xF3A3;
    case 0xF3A3: c.lda_imm(0x6F); return 0xF3A5;
    case 0xF3A5: c.trb_abs(0x1802); return 0xF3A8;
    case 0xF3A8: c.stz_abs(0x180E); return 0xF3AB;
    case 0xF3AB: return c.rts();
    case 0xF3AC: c.tst_abs(0x03,0x180B); return 0xF3B0;
    case 0xF3B0: return c.beq(0xF3B6,0xF3B2);
    case 0xF3B2: c.lda_imm(0x04); return 0xF3B4;
    case 0xF3B4: return c.bra(0xF416);
    case 0xF3B6: c.stz_abs(0x2273); return 0xF3B9;
    case 0xF3B9: return c.jsr(0xF3B9,0xF322);
    case 0xF3BC: c.lda_zp(0xFF); return 0xF3BE;
    case 0xF3BE: return c.bne(0xF3CA,0xF3C0);
    case 0xF3C0: c.ldx_zp(0xFA); return 0xF3C2;
    case 0xF3C2: c.ldy_zp(0xFB); return 0xF3C4;
    case 0xF3C4: return c.jsr(0xF3C4,0xF742);
    case 0xF3C7: return c.jsr(0xF3C7,0xF729);
    case 0xF3CA: return c.jsr(0xF3CA,0xF107);
    case 0xF3CD: c.lda_imm(0x08); return 0xF3CF;
    case 0xF3CF: c.sta_abs(0x224C); return 0xF3D2;
    case 0xF3D2: return c.jsr(0xF3D2,0xF11D);
    case 0xF3D5: c.ldx_imm(0x04); return 0xF3D7;
    case 0xF3D7: c.ldy_imm(0x01); return 0xF3D9;
    case 0xF3D9: return c.jsr(0xF3D9,0xF340);
    case 0xF3DC: c.lda_zp(0xF8); return 0xF3DE;
    case 0xF3DE: c.sta_abs(0x2250); return 0xF3E1;
    case 0xF3E1: return c.jsr(0xF3E1,0xE919);
    case 0xF3E4: c.lda_imm(0x02); return 0xF3E6;
    case 0xF3E6: c.sta_abs(0x180B); return 0xF3E9;
    case 0xF3E9: c.tst_abs(0x04,0x180C); return 0xF3ED;
    case 0xF3ED: return c.bne(0xF3E9,0xF3EF);
    case 0xF3EF: c.lda_abs(0x1803); return 0xF3F2;
    case 0xF3F2: c.and_imm(0x20); return 0xF3F4;
    case 0xF3F4: return c.beq(0xF3E9,0xF3F6);
    case 0xF3F6: c.stz_abs(0x180B); return 0xF3F9;
    case 0xF3F9: return c.jsr(0xF3F9,0xE9DE);
    case 0xF3FC: c.cmp_imm(0x00); return 0xF3FE;
    case 0xF3FE: return c.beq(0xF416,0xF400);
    case 0xF400: return c.jsr(0xF400,0xE224);
    case 0xF403: return c.bcs(0xF416,0xF405);
    case 0xF405: return c.jsr(0xF405,0xF331);
    case 0xF408: c.lda_abs(0x227C); return 0xF40B;
    case 0xF40B: c.cmp_imm(0x10); return 0xF40D;
    case 0xF40D: return c.bcc(0xF3BC,0xF40F);
    case 0xF40F: c.lda_imm(0x01); return 0xF411;
    case 0xF411: c.sta_abs(0x2273); return 0xF414;
    case 0xF414: return c.bra(0xF3BC);
    case 0xF416: return c.rts();
    case 0xF417: c.lda_abs(0x180C); return 0xF41A;
    case 0xF41A: return c.bmi(0xF417,0xF41C);
    case 0xF41C: c.lda_abs(0x180A); return 0xF41F;
    case 0xF41F: return c.rts();
    case 0xF420: return c.jsr(0xF420,0xF6F4);
    case 0xF423: return c.bne(0xF420,0xF425);
    case 0xF425: c.ldx_zp(0xFC); return 0xF427;
    case 0xF427: c.ldy_zp(0xFD); return 0xF429;
    case 0xF429: return c.jsr(0xF429,0xF742);
    case 0xF42C: return c.jsr(0xF42C,0xF718);
    case 0xF42F: return c.bsr(0xF42F,0xF417);
    case 0xF431: c.lda_zp(0xFF); return 0xF433;
    case 0xF433: return c.beq(0xF43C,0xF435);
    case 0xF435: c.cmp_imm(0xFF); return 0xF437;
    case 0xF437: return c.beq(0xF456,0xF439);
    case 0xF439: return c.jmp(0xF484);
    case 0xF43C: return c.bsr(0xF43C,0xF417);
    case 0xF43E: c.sta_zpi(0xFA); return 0xF440;
    case 0xF440: c.inc_zp(0xFA); return 0xF442;
    case 0xF442: return c.bne(0xF446,0xF444);
    case 0xF444: c.inc_zp(0xFB); return 0xF446;
    case 0xF446: c.lda_zp(0xF8); return 0xF448;
    case 0xF448: return c.bne(0xF44C,0xF44A);
    case 0xF44A: c.dec_zp(0xF9); return 0xF44C;
    case 0xF44C: c.dec_zp(0xF8); return 0xF44E;
    case 0xF44E: c.lda_zp(0xF8); return 0xF450;
    case 0xF450: c.ora_zp(0xF9); return 0xF452;
    case 0xF452: return c.bne(0xF43C,0xF454);
    case 0xF454: c.cla(); return 0xF455;
    case 0xF455: return c.rts();
    case 0xF456: c.lda_imm(0x00); return 0xF458;
    case 0xF458: c.sta_zp(0xF7); return 0xF45A;
    case 0xF45A: c.sta_abs(0x0000); return 0xF45D;
    case 0xF45D: return c.jsr(0xF45D,0xF70E);
    case 0xF460: c.lda_imm(0x02); return 0xF462;
    case 0xF462: c.sta_zp(0xF7); return 0xF464;
    case 0xF464: c.sta_abs(0x0000); return 0xF467;
    case 0xF467: return c.bsr(0xF467,0xF417);
    case 0xF469: c.sta_zpi(0xFA); return 0xF46B;
    case 0xF46B: c.lda_zp(0xFA); return 0xF46D;
    case 0xF46D: c.eor_imm(0x01); return 0xF46F;
    case 0xF46F: c.sta_zp(0xFA); return 0xF471;
    case 0xF471: c.lda_zp(0xF8); return 0xF473;
    case 0xF473: return c.bne(0xF477,0xF475);
    case 0xF475: c.dec_zp(0xF9); return 0xF477;
    case 0xF477: c.dec_zp(0xF8); return 0xF479;
    case 0xF479: c.lda_zp(0xF8); return 0xF47B;
    case 0xF47B: c.ora_zp(0xF9); return 0xF47D;
    case 0xF47D: return c.bne(0xF467,0xF47F);
    case 0xF47F: c.stz_abs(0x2272); return 0xF482;
    case 0xF482: c.cla(); return 0xF483;
    case 0xF483: return c.rts();
    case 0xF484: c.cmp_imm(0x07); return 0xF486;
    case 0xF486: return c.bmi(0xF48B,0xF488);
    case 0xF488: c.lda_imm(0x22); return 0xF48A;
    case 0xF48A: return c.rts();
    case 0xF48B: c.tax(); return 0xF48C;
    case 0xF48C: c.lda_imm(0x01); return 0xF48E;
    case 0xF48E: c.asl_a(); return 0xF48F;
    case 0xF48F: c.dex(); return 0xF490;
    case 0xF490: return c.bne(0xF48E,0xF492);
    case 0xF492: c.sta_abs(0x228F); return 0xF495;
    case 0xF495: c.lda_imm(0x43); return 0xF497;
    case 0xF497: c.sta_abs(0x228E); return 0xF49A;
    case 0xF49A: c.lda_imm(0x60); return 0xF49C;
    case 0xF49C: c.sta_abs(0x2290); return 0xF49F;
    case 0xF49F: return c.jsr(0xF49F,0x228E);
    case 0xF4A2: c.sta_abs(0x2268); return 0xF4A5;
    case 0xF4A5: c.lda_zp(0xFA); return 0xF4A7;
    case 0xF4A7: c.sta_zp(0xFE); return 0xF4A9;
    case 0xF4A9: c.lda_zp(0xFF); return 0xF4AB;
    case 0xF4AB: c.asl_a(); return 0xF4AC;
    case 0xF4AC: c.asl_a(); return 0xF4AD;
    case 0xF4AD: c.asl_a(); return 0xF4AE;
    case 0xF4AE: c.asl_a(); return 0xF4AF;
    case 0xF4AF: c.asl_a(); return 0xF4B0;
    case 0xF4B0: c.sta_zp(0xFB); return 0xF4B2;
    case 0xF4B2: c.stz_zp(0xFA); return 0xF4B4;
    case 0xF4B4: c.lda_imm(0x53); return 0xF4B6;
    case 0xF4B6: c.sta_abs(0x228E); return 0xF4B9;
    case 0xF4B9: c.lda_zp(0xFE); return 0xF4BB;
    case 0xF4BB: return c.jsr(0xF4BB,0x228E);
    case 0xF4BE: c.ldx_imm(0x20); return 0xF4C0;
    case 0xF4C0: c.cly(); return 0xF4C1;
    case 0xF4C1: return c.jsr(0xF4C1,0xF417);
    case 0xF4C4: c.sta_zpi(0xFA); return 0xF4C6;
    case 0xF4C6: c.inc_zp(0xFA); return 0xF4C8;
    case 0xF4C8: return c.bne(0xF4CC,0xF4CA);
    case 0xF4CA: c.inc_zp(0xFB); return 0xF4CC;
    case 0xF4CC: c.lda_zp(0xF8); return 0xF4CE;
    case 0xF4CE: return c.bne(0xF4D2,0xF4D0);
    case 0xF4D0: c.dec_zp(0xF9); return 0xF4D2;
    case 0xF4D2: c.dec_zp(0xF8); return 0xF4D4;
    case 0xF4D4: c.lda_zp(0xF8); return 0xF4D6;
    case 0xF4D6: c.ora_zp(0xF9); return 0xF4D8;
    case 0xF4D8: return c.beq(0xF4E4,0xF4DA);
    case 0xF4DA: c.dey(); return 0xF4DB;
    case 0xF4DB: return c.bne(0xF4C1,0xF4DD);
    case 0xF4DD: c.dex(); return 0xF4DE;
    case 0xF4DE: return c.bne(0xF4C1,0xF4E0);
    case 0xF4E0: c.inc_zp(0xFE); return 0xF4E2;
    case 0xF4E2: return c.bra(0xF4A9);
    case 0xF4E4: c.lda_imm(0x53); return 0xF4E6;
    case 0xF4E6: c.sta_abs(0x228E); return 0xF4E9;
    case 0xF4E9: c.lda_abs(0x2268); return 0xF4EC;
    case 0xF4EC: return c.jsr(0xF4EC,0x228E);
    case 0xF4EF: c.cla(); return 0xF4F0;
    case 0xF4F0: return c.rts();
    case 0xF60E: c.ldx_abs(0x22A8); return 0xF611;
    case 0xF611: c.ldy_abs(0x22A9); return 0xF614;
    case 0xF614: return c.jsr(0xF614,0xF742);
    case 0xF617: return c.jsr(0xF617,0xF718);
    case 0xF61A: c.ldx_abs(0x22A6); return 0xF61D;
    case 0xF61D: c.ldy_abs(0x22A7); return 0xF620;
    case 0xF620: return c.jsr(0xF620,0xF742);
    case 0xF623: return c.jsr(0xF623,0xF737);
    case 0xF626: c.lda_abs(0x22AA); return 0xF629;
    case 0xF629: c.sta_abs(0x180E); return 0xF62C;
    case 0xF62C: c.lda_imm(0x08); return 0xF62E;
    case 0xF62E: c.tsb_abs(0x1802); return 0xF631;
    case 0xF631: c.lda_imm(0x60); return 0xF633;
    case 0xF633: c.sta_abs(0x180D); return 0xF636;
    case 0xF636: c.cla(); return 0xF637;
    case 0xF637: return c.rts();
    case 0xF638: return c.jsr(0xF638,0xF6F4);
    case 0xF63B: return c.bne(0xF6A4,0xF63D);
    case 0xF63D: c.lda_zp(0xF8); return 0xF63F;
    case 0xF63F: c.sta_abs(0x229E); return 0xF642;
    case 0xF642: c.lda_zp(0xF9); return 0xF644;
    case 0xF644: c.sta_abs(0x229F); return 0xF647;
    case 0xF647: c.lda_zp(0xFA); return 0xF649;
    case 0xF649: c.sta_abs(0x22A0); return 0xF64C;
    case 0xF64C: c.lda_zp(0xFE); return 0xF64E;
    case 0xF64E: c.clc(); return 0xF64F;
    case 0xF64F: c.adc_abs(0x2276); return 0xF652;
    case 0xF652: c.sta_abs(0x22A3); return 0xF655;
    case 0xF655: c.lda_zp(0xFD); return 0xF657;
    case 0xF657: c.adc_abs(0x2275); return 0xF65A;
    case 0xF65A: c.sta_abs(0x22A2); return 0xF65D;
    case 0xF65D: c.lda_zp(0xFC); return 0xF65F;
    case 0xF65F: c.adc_abs(0x2274); return 0xF662;
    case 0xF662: c.sta_abs(0x22A1); return 0xF665;
    case 0xF665: return c.jsr(0xF665,0xF398);
    case 0xF668: c.lda_zp(0xFF); return 0xF66A;
    case 0xF66A: c.cmp_imm(0x10); return 0xF66C;
    case 0xF66C: return c.bcs(0xF6A4,0xF66E);
    case 0xF66E: c.sta_abs(0x180E); return 0xF671;
    case 0xF671: c.lda_imm(0x20); return 0xF673;
    case 0xF673: c.sta_zp(0xF8); return 0xF675;
    case 0xF675: c.lda_imm(0x00); return 0xF677;
    case 0xF677: c.sta_zp(0xFF); return 0xF679;
    case 0xF679: c.stz_zp(0xFA); return 0xF67B;
    case 0xF67B: c.stz_zp(0xFB); return 0xF67D;
    case 0xF67D: return c.jsr(0xF67D,0xF3AC);
    case 0xF680: c.cmp_imm(0x00); return 0xF682;
    case 0xF682: return c.bne(0xF6A4,0xF684);
    case 0xF684: c.lda_imm(0x20); return 0xF686;
    case 0xF686: c.sta_abs(0x229D); return 0xF689;
    case 0xF689: return c.bsr(0xF689,0xF6A5);
    case 0xF68B: c.lda_imm(0xFF); return 0xF68D;
    case 0xF68D: c.sta_abs(0x1808); return 0xF690;
    case 0xF690: c.sta_abs(0x1809); return 0xF693;
    case 0xF693: return c.jsr(0xF693,0xF737);
    case 0xF696: c.stz_abs(0x22A5); return 0xF699;
    case 0xF699: c.lda_imm(0x0C); return 0xF69B;
    case 0xF69B: c.tsb_abs(0x1802); return 0xF69E;
    case 0xF69E: c.lda_imm(0x60); return 0xF6A0;
    case 0xF6A0: c.sta_abs(0x180D); return 0xF6A3;
    case 0xF6A3: c.cla(); return 0xF6A4;
    case 0xF6A4: return c.rts();
    case 0xF6A5: c.clc(); return 0xF6A6;
    case 0xF6A6: c.lda_abs(0x22A3); return 0xF6A9;
    case 0xF6A9: c.adc_abs(0x229D); return 0xF6AC;
    case 0xF6AC: c.sta_abs(0x22A3); return 0xF6AF;
    case 0xF6AF: c.lda_abs(0x22A2); return 0xF6B2;
    case 0xF6B2: c.adc_imm(0x00); return 0xF6B4;
    case 0xF6B4: c.sta_abs(0x22A2); return 0xF6B7;
    case 0xF6B7: c.lda_abs(0x22A1); return 0xF6BA;
    case 0xF6BA: c.adc_imm(0x00); return 0xF6BC;
    case 0xF6BC: c.sta_abs(0x22A1); return 0xF6BF;
    case 0xF6BF: c.sec(); return 0xF6C0;
    case 0xF6C0: c.lda_abs(0x229E); return 0xF6C3;
    case 0xF6C3: c.sbc_abs(0x229D); return 0xF6C6;
    case 0xF6C6: c.sta_abs(0x229E); return 0xF6C9;
    case 0xF6C9: c.lda_abs(0x229F); return 0xF6CC;
    case 0xF6CC: c.sbc_imm(0x00); return 0xF6CE;
    case 0xF6CE: c.sta_abs(0x229F); return 0xF6D1;
    case 0xF6D1: c.lda_abs(0x22A0); return 0xF6D4;
    case 0xF6D4: c.sbc_imm(0x00); return 0xF6D6;
    case 0xF6D6: c.sta_abs(0x22A0); return 0xF6D9;
    case 0xF6D9: return c.rts();
    case 0xF6E7: c.stz_abs(0x229D); return 0xF6EA;
    case 0xF6EA: c.stz_abs(0x229E); return 0xF6ED;
    case 0xF6ED: c.stz_abs(0x229F); return 0xF6F0;
    case 0xF6F0: c.stz_abs(0x22A0); return 0xF6F3;
    case 0xF6F3: return c.rts();
    case 0xF6F4: c.lda_abs(0x180C); return 0xF6F7;
    case 0xF6F7: c.and_imm(0x01); return 0xF6F9;
    case 0xF6F9: return c.bne(0xF700,0xF6FB);
    case 0xF6FB: c.lda_abs(0x1803); return 0xF6FE;
    case 0xF6FE: c.and_imm(0x04); return 0xF700;
    case 0xF700: c.tax(); return 0xF701;
    case 0xF701: c.lda_abs(0x180D); return 0xF704;
    case 0xF704: c.and_imm(0x20); return 0xF706;
    case 0xF706: return c.bne(0xF70D,0xF708);
    case 0xF708: c.lda_abs(0x180C); return 0xF70B;
    case 0xF70B: c.and_imm(0x08); return 0xF70D;
    case 0xF70D: return c.rts();
    case 0xF70E: return c.jsr(0xF70E,0xF350);
    case 0xF711: c.lda_imm(0x02); return 0xF713;
    case 0xF713: c.sta_zp(0xFA); return 0xF715;
    case 0xF715: c.stz_zp(0xFB); return 0xF717;
    case 0xF717: return c.rts();
    case 0xF718: c.lda_imm(0x08); return 0xF71A;
    case 0xF71A: c.tsb_abs(0x180D); return 0xF71D;
    case 0xF71D: c.lda_abs(0x180A); return 0xF720;
    case 0xF720: c.lda_imm(0x05); return 0xF722;
    case 0xF722: c.dea(); return 0xF723;
    case 0xF723: return c.bne(0xF722,0xF725);
    case 0xF725: c.lda_imm(0x08); return 0xF727;
    case 0xF727: return c.bra(0xF73E);
    case 0xF729: c.lda_imm(0x03); return 0xF72B;
    case 0xF72B: c.tsb_abs(0x180D); return 0xF72E;
    case 0xF72E: c.lda_imm(0x01); return 0xF730;
    case 0xF730: c.trb_abs(0x180D); return 0xF733;
    case 0xF733: c.lda_imm(0x02); return 0xF735;
    case 0xF735: return c.bra(0xF73E);
    case 0xF737: c.lda_imm(0x10); return 0xF739;
    case 0xF739: c.tsb_abs(0x180D); return 0xF73C;
    case 0xF73C: c.lda_imm(0x10); return 0xF73E;
    case 0xF73E: c.trb_abs(0x180D); return 0xF741;
    case 0xF741: return c.rts();
    case 0xF742: c.stx_abs(0x1808); return 0xF745;
    case 0xF745: c.sty_abs(0x1809); return 0xF748;
    case 0xF748: return c.rts();
    case 0x228E: return c.stub_mpr();
    case 0x2290: return c.stub_return();
    }
    throw Fault("a resumable firmware routine reached a card PC it does not model");
}

// Every card PC card_step models (sorted): what a call may enter without
// leaving the table. $C000-$DFFF entries are card bank 1 and need it at MPR6.
constexpr std::uint16_t card_pcs[]={
    0xCBA9,0xCBAC,0xCBAF,0xCBB2,0xCBB5,0xCBB8,0xCBBB,0xCBBE,0xCBC1,0xCBC4,0xCBC6,0xCBC8,
    0xCBCA,0xCBCD,0xCBCF,0xCBD1,0xCBD3,0xCBD5,0xCBD7,0xCBD9,0xCBDC,0xCBDE,0xCBE0,0xCBE2,
    0xCBE4,0xCBE6,0xCBE8,0xCBEA,0xCBEC,0xCBEE,0xCBF0,0xCBF2,0xCBF4,0xCBF6,0xCBF8,0xCBFB,
    0xCBFC,0xCBFE,0xCC00,0xCC01,0xCC03,0xCC05,0xCC06,0xCC08,0xCC0A,0xCC0C,0xCC0E,0xCC10,
    0xCC12,0xCC13,0xCC15,0xCC17,0xCC18,0xCC1A,0xCC1C,0xCC1E,0xCC20,0xCC22,0xCC24,0xCC26,
    0xCC28,0xCC29,0xCC2B,0xCC2D,0xCC2F,0xE006,0xE009,0xE012,0xE033,0xE036,0xE03F,0xE07B,
    0xE224,0xE226,0xE228,0xE22A,0xE22C,0xE22E,0xE231,0xE234,0xE235,0xE237,0xE23A,0xE23D,
    0xE23F,0xE241,0xE243,0xE246,0xE248,0xE24A,0xE24C,0xE24E,0xE250,0xE252,0xE254,0xE256,
    0xE258,0xE25A,0xE25C,0xE25E,0xE260,0xE262,0xE264,0xE266,0xE268,0xE26A,0xE26C,0xE26E,
    0xE270,0xE272,0xE274,0xE276,0xE278,0xE27A,0xE27C,0xE27D,0xE27E,0xE27F,0xE3CE,0xE3D1,
    0xE3D2,0xE3D5,0xE3D7,0xE3DA,0xE3DD,0xE3DF,0xE3E8,0xE3EA,0xE3EE,0xE3F0,0xE3F2,0xE3F5,
    0xE3F7,0xE3FA,0xE4B3,0xE4B5,0xE4B8,0xE4BA,0xE4BD,0xE4BE,0xE4C0,0xE4C3,0xE4C4,0xE4C5,
    0xE4C6,0xE4C7,0xE4CA,0xE4CD,0xE4D0,0xE4D1,0xE4D2,0xE4D3,0xE4D4,0xE4D7,0xE4DA,0xE4DB,
    0xE4DC,0xE4DD,0xE4DE,0xE4E1,0xE4E3,0xE4E6,0xE4E8,0xE4EB,0xE4EE,0xE4F1,0xE4F4,0xE4F5,
    0xE4F7,0xE4F9,0xE4FA,0xE4FD,0xE500,0xE502,0xE505,0xE507,0xE509,0xE50C,0xE50E,0xE510,
    0xE512,0xE514,0xE517,0xE518,0xE51A,0xE51C,0xE522,0xE525,0xE527,0xE528,0xE52A,0xE52C,
    0xE52E,0xE530,0xE533,0xE535,0xE538,0xE53B,0xE53D,0xE540,0xE543,0xE545,0xE548,0xE549,
    0xE54A,0xE54B,0xE54C,0xE54F,0xE550,0xE553,0xE556,0xE55D,0xE560,0xE563,0xE566,0xE569,
    0xE56B,0xE56E,0xE56F,0xE570,0xE571,0xE572,0xE575,0xE576,0xE579,0xE57C,0xE583,0xE586,
    0xE588,0xE58B,0xE58E,0xE591,0xE592,0xE599,0xE59B,0xE59E,0xE5A1,0xE5A3,0xE5A6,0xE5A7,
    0xE5A8,0xE5A9,0xE5AA,0xE5AD,0xE5AE,0xE5B1,0xE5B4,0xE5BB,0xE5BE,0xE5C1,0xE5C4,0xE5C7,
    0xE5C9,0xE5CC,0xE5CD,0xE5CE,0xE5CF,0xE5D0,0xE5D3,0xE5D4,0xE5D7,0xE5DA,0xE5E1,0xE5E4,
    0xE5E6,0xE5E9,0xE5EC,0xE5EF,0xE619,0xE61A,0xE61B,0xE61D,0xE61F,0xE621,0xE622,0xE624,
    0xE625,0xE626,0xE627,0xE629,0xE62B,0xE62C,0xE62E,0xE630,0xE632,0xE633,0xE635,0xE636,
    0xE637,0xE638,0xE639,0xE6C9,0xE6CC,0xE6CF,0xE6D0,0xE6D1,0xE6D2,0xE6D5,0xE6D7,0xE6D9,
    0xE6DB,0xE6DC,0xE6DE,0xE6E0,0xE6E2,0xE6E4,0xE6E5,0xE6E6,0xE6E7,0xE74C,0xE74F,0xE752,
    0xE753,0xE754,0xE755,0xE757,0xE758,0xE759,0xE75A,0xE75B,0xE75E,0xE761,0xE763,0xE765,
    0xE768,0xE76A,0xE76D,0xE76F,0xE771,0xE772,0xE775,0xE778,0xE77B,0xE77D,0xE780,0xE782,
    0xE784,0xE787,0xE78A,0xE78C,0xE78F,0xE791,0xE794,0xE797,0xE79A,0xE79D,0xE7A0,0xE7A3,
    0xE7A6,0xE7A8,0xE7AB,0xE7AE,0xE7B0,0xE7B3,0xE7B5,0xE7B7,0xE7B8,0xE7B9,0xE7BC,0xE7BF,
    0xE7C1,0xE7C4,0xE7C7,0xE7C9,0xE7CC,0xE7CF,0xE7D1,0xE7D4,0xE7D6,0xE7D8,0xE7D9,0xE7DB,
    0xE7DE,0xE7E1,0xE7E3,0xE7E6,0xE7E8,0xE7EA,0xE7EB,0xE7EE,0xE7F0,0xE7F3,0xE7F6,0xE7F9,
    0xE7FB,0xE7FE,0xE801,0xE803,0xE806,0xE80A,0xE80C,0xE80E,0xE811,0xE814,0xE816,0xE818,
    0xE81A,0xE81D,0xE81F,0xE822,0xE826,0xE828,0xE82A,0xE82D,0xE831,0xE833,0xE836,0xE838,
    0xE83B,0xE83E,0xE841,0xE843,0xE846,0xE849,0xE84B,0xE84E,0xE850,0xE852,0xE853,0xE856,
    0xE858,0xE85B,0xE85E,0xE860,0xE863,0xE865,0xE867,0xE869,0xE86C,0xE86F,0xE870,0xE873,
    0xE875,0xE878,0xE87A,0xE87C,0xE87F,0xE880,0xE883,0xE886,0xE889,0xE88C,0xE88D,0xE88E,
    0xE88F,0xE892,0xE894,0xE897,0xE899,0xE89B,0xE89E,0xE8A0,0xE8A3,0xE8A6,0xE8A9,0xE8AB,
    0xE8B2,0xE8B4,0xE8BB,0xE8BE,0xE8C1,0xE8C3,0xE8C5,0xE8C7,0xE8CA,0xE8CD,0xE8D0,0xE8D2,
    0xE8D5,0xE8D8,0xE8DA,0xE8DC,0xE8DE,0xE8E5,0xE8E7,0xE8EE,0xE8F1,0xE8F3,0xE8F5,0xE8F8,
    0xE8F9,0xE8FA,0xE8FB,0xE8FC,0xE8FE,0xE901,0xE903,0xE905,0xE906,0xE908,0xE909,0xE90B,
    0xE90E,0xE910,0xE913,0xE915,0xE916,0xE918,0xE919,0xE91C,0xE91E,0xE921,0xE923,0xE926,
    0xE92A,0xE92C,0xE92E,0xE931,0xE934,0xE936,0xE938,0xE939,0xE93B,0xE93C,0xE93D,0xE93E,
    0xE93F,0xE941,0xE943,0xE946,0xE94A,0xE94C,0xE94F,0xE953,0xE955,0xE959,0xE95B,0xE95D,
    0xE960,0xE961,0xE964,0xE966,0xE968,0xE96A,0xE96B,0xE96D,0xE96E,0xE96F,0xE971,0xE973,
    0xE976,0xE977,0xE97A,0xE97C,0xE97F,0xE981,0xE983,0xE985,0xE987,0xE989,0xE98B,0xE98D,
    0xE98F,0xE991,0xE993,0xE996,0xE997,0xE99A,0xE99B,0xE99C,0xE99D,0xE99E,0xE9A1,0xE9A3,
    0xE9A6,0xE9A9,0xE9AB,0xE9AE,0xE9B0,0xE9B2,0xE9B5,0xE9B7,0xE9B9,0xE9BB,0xE9BD,0xE9C0,
    0xE9C3,0xE9C5,0xE9C8,0xE9CA,0xE9CC,0xE9CD,0xE9CE,0xE9D1,0xE9D3,0xE9D4,0xE9D6,0xE9D8,
    0xE9DA,0xE9DD,0xE9DE,0xE9E1,0xE9E3,0xE9E6,0xE9E9,0xE9EB,0xE9EC,0xE9EF,0xE9F1,0xE9F4,
    0xE9F5,0xE9F8,0xE9FB,0xE9FD,0xEA00,0xEA02,0xEA04,0xEA07,0xEA0A,0xEA0C,0xEA10,0xEA12,
    0xEA14,0xEA17,0xEA19,0xEA1C,0xEA1E,0xEA20,0xEA22,0xEA24,0xEA26,0xEA29,0xEA2C,0xEA2E,
    0xEA32,0xEA34,0xEA36,0xEA3A,0xEA3C,0xEA3F,0xEA40,0xEA42,0xEA46,0xEA48,0xEA4A,0xEA4D,
    0xEA4E,0xEA50,0xEA53,0xEA54,0xEA57,0xEA59,0xEA5C,0xEA5E,0xEA60,0xEA62,0xEA64,0xEA66,
    0xEA69,0xEA6B,0xEA6D,0xEA6F,0xEA71,0xEA73,0xEA75,0xEA77,0xEA79,0xEA7A,0xEA7C,0xEA7E,
    0xEA80,0xEA83,0xEA85,0xEA88,0xEA8A,0xEA8C,0xEA8E,0xEA91,0xEA92,0xEA95,0xEA97,0xEA9A,
    0xEA9C,0xEA9E,0xEAA0,0xEAA2,0xEAA4,0xEAA6,0xEAA8,0xEAAA,0xEAAC,0xEAAD,0xEAAF,0xEAB0,
    0xEAB2,0xEAB5,0xEAB7,0xEAB9,0xEABB,0xEABD,0xEABE,0xEAC0,0xEAC2,0xEAC4,0xEAC5,0xEAC7,
    0xEAC9,0xEACA,0xEACC,0xEACE,0xEAD1,0xEAD3,0xEAD6,0xEAD7,0xEADA,0xEADC,0xEADF,0xEAE1,
    0xEAE3,0xEAE5,0xEAE7,0xEAE9,0xEAEB,0xEAEC,0xEAEE,0xEAEF,0xEAF1,0xEAF4,0xEAF7,0xEAF8,
    0xEAF9,0xEAFA,0xEAFB,0xEAFC,0xEAFD,0xEAFE,0xEAFF,0xEB02,0xEB05,0xEB07,0xEB08,0xEB0A,
    0xEB0C,0xEB0E,0xEB10,0xEB12,0xEB14,0xEB16,0xEB17,0xEB19,0xEB1A,0xEB1C,0xEB1E,0xEB21,
    0xEB23,0xEB26,0xEB28,0xEB2A,0xEB2C,0xEB2E,0xEB2F,0xEB31,0xEB33,0xEB35,0xEB37,0xEB3A,
    0xEB3C,0xEB3F,0xEB41,0xEB43,0xEB45,0xEB47,0xEB49,0xEB4C,0xEB4E,0xEB51,0xEB53,0xEB55,
    0xEB57,0xEB59,0xEB5A,0xEB5C,0xEB5E,0xEB60,0xEB62,0xEB64,0xEB66,0xEB68,0xEB6B,0xEB6D,
    0xEB70,0xEB72,0xEB74,0xEB76,0xEB77,0xEB7A,0xEB7C,0xEB7F,0xEB81,0xEB83,0xEB85,0xEB87,
    0xEB89,0xEB8B,0xEB8C,0xEB8E,0xEB8F,0xEB91,0xEB94,0xEB95,0xEB96,0xEB97,0xEB98,0xEB99,
    0xEB9A,0xEB9B,0xEB9C,0xEB9D,0xEB9F,0xEBA0,0xEBA2,0xEBA4,0xEBA7,0xEBA8,0xEBAA,0xEBAC,
    0xEBAF,0xEBB1,0xEBB3,0xEBB5,0xEBB7,0xEBB9,0xEBBB,0xEBBD,0xEBBF,0xEBC2,0xEBC4,0xEBC6,
    0xEBC9,0xEBCB,0xEBCE,0xEBD0,0xEBD3,0xEBD5,0xEBD6,0xEBD8,0xEBDA,0xEBDD,0xEBDE,0xEBE0,
    0xEBE3,0xEBE5,0xEBE8,0xEBEA,0xEBED,0xEBEF,0xEBF2,0xEBF5,0xEBF7,0xEBFA,0xEBFC,0xEBFF,
    0xEC01,0xEC04,0xEC1E,0xEC21,0xEC24,0xEC27,0xEC29,0xEC2C,0xEC2F,0xEC31,0xEC33,0xEC36,
    0xEC38,0xEC3A,0xEC3C,0xEC3E,0xEC40,0xEC42,0xEC44,0xEC47,0xEC4A,0xEC4C,0xEC4E,0xEC50,
    0xEC53,0xEC54,0xEC55,0xEC56,0xEC58,0xEC5A,0xEC5C,0xEC5F,0xEC62,0xEC64,0xEC67,0xEC6A,
    0xEC6C,0xEC6E,0xEC71,0xEC73,0xEC75,0xEC78,0xEC7B,0xEC7D,0xEC7F,0xEC82,0xEC84,0xEC85,
    0xEC87,0xEC89,0xEC8B,0xEC8C,0xEC8F,0xEC91,0xEC92,0xEC94,0xEC96,0xEC99,0xEC9C,0xEC9E,
    0xECA0,0xECA2,0xECA3,0xECA4,0xECA5,0xECA7,0xECA9,0xECAB,0xECAD,0xECB0,0xECB3,0xECB5,
    0xECB7,0xECBA,0xECBD,0xECC0,0xECC3,0xECC5,0xECC7,0xECCA,0xECCC,0xECCD,0xECCF,0xECD1,
    0xECD3,0xECD4,0xECD7,0xECDA,0xECDC,0xECDF,0xECE2,0xECE4,0xECE6,0xECE8,0xECEA,0xECED,
    0xECF0,0xECF2,0xECF4,0xECF7,0xECFA,0xECFD,0xED00,0xED02,0xED04,0xED07,0xED09,0xED0A,
    0xED0D,0xED10,0xED12,0xED14,0xED16,0xED19,0xED1C,0xED1E,0xED20,0xED22,0xED24,0xED26,
    0xED27,0xED28,0xED2A,0xED2B,0xED2C,0xED2E,0xED31,0xED33,0xED36,0xED38,0xED3B,0xED3E,
    0xED41,0xED43,0xED45,0xED47,0xED4A,0xED4B,0xED4C,0xED4F,0xED51,0xED53,0xED56,0xED59,
    0xED5B,0xED5D,0xED5F,0xED62,0xED64,0xED66,0xED68,0xED6A,0xED6D,0xED6F,0xED70,0xED71,
    0xED72,0xED74,0xED76,0xED78,0xED79,0xED7A,0xED7B,0xED7C,0xED7D,0xED7F,0xED81,0xED83,
    0xED86,0xED88,0xED8B,0xED8E,0xED90,0xED92,0xED94,0xED96,0xED99,0xED9B,0xED9E,0xEDA0,
    0xEDA2,0xEDA5,0xEDA7,0xEDAA,0xEDAB,0xEDAD,0xEDB0,0xEDB3,0xEDB6,0xEDB7,0xEDB8,0xEDBA,
    0xEDBD,0xEDBF,0xEDC0,0xEDC2,0xEDC5,0xEDC6,0xEDC8,0xEDCB,0xEDCC,0xEDCE,0xEDD1,0xEDD4,
    0xEDD6,0xEDD8,0xEDDB,0xEDDE,0xEDE0,0xEDE3,0xEE29,0xEE2C,0xEE2F,0xEE31,0xEE33,0xEE35,
    0xEE37,0xEE39,0xEE3B,0xEE3D,0xEE3F,0xEE42,0xEE44,0xEE47,0xEE49,0xEE4B,0xEE4C,0xEE4E,
    0xEE51,0xEE53,0xEE54,0xEE56,0xEE59,0xEE5C,0xEE5F,0xEE61,0xEE63,0xEE66,0xEE68,0xEE69,
    0xEE6C,0xEE6E,0xEE70,0xEE72,0xEE74,0xEE75,0xEE76,0xEE79,0xEE7B,0xEE7E,0xEE80,0xEE82,
    0xEE85,0xEE87,0xEE89,0xEE8C,0xEE8E,0xEE90,0xEE92,0xEE95,0xEE97,0xEE99,0xEE9B,0xEE9D,
    0xEE9F,0xEEA1,0xEEA3,0xEEA5,0xEEA7,0xEEAA,0xEEAC,0xEEAF,0xEEB2,0xEEB5,0xEEB8,0xEEBB,
    0xEEBE,0xEEC0,0xEEC3,0xEEC6,0xEEC9,0xEECC,0xEECF,0xEED2,0xEED4,0xEED7,0xEEDA,0xEEDC,
    0xEEDE,0xEEE1,0xEEE3,0xEEE5,0xEEE8,0xEEEB,0xEEED,0xEEEF,0xEEF1,0xEEF3,0xEEF6,0xEEF8,
    0xEEFB,0xEEFE,0xEF01,0xEF03,0xEF05,0xEF08,0xEF0B,0xEF0D,0xEF0F,0xEF12,0xEF14,0xEF17,
    0xEF1A,0xEF1B,0xEF1C,0xEF1D,0xEF20,0xEF21,0xEF23,0xEF26,0xEF28,0xEF2A,0xEF2C,0xEF2F,
    0xEF32,0xEF33,0xEF35,0xEF38,0xEF3A,0xEF3C,0xEF3E,0xEF41,0xEF44,0xEF45,0xEF47,0xEF4A,
    0xEF4B,0xEF4C,0xF00A,0xF00D,0xF010,0xF012,0xF015,0xF017,0xF01A,0xF01C,0xF01F,0xF022,
    0xF024,0xF026,0xF028,0xF02A,0xF02C,0xF02F,0xF032,0xF033,0xF036,0xF037,0xF039,0xF03B,
    0xF03E,0xF040,0xF043,0xF045,0xF06C,0xF06F,0xF072,0xF074,0xF077,0xF079,0xF07C,0xF07F,
    0xF081,0xF083,0xF085,0xF087,0xF089,0xF08B,0xF08D,0xF08F,0xF091,0xF094,0xF097,0xF098,
    0xF09A,0xF09C,0xF09F,0xF0A2,0xF0A5,0xF0A8,0xF0A9,0xF107,0xF108,0xF10A,0xF10D,0xF10E,
    0xF110,0xF111,0xF112,0xF113,0xF115,0xF118,0xF119,0xF11B,0xF11C,0xF11D,0xF120,0xF121,
    0xF122,0xF125,0xF126,0xF128,0xF129,0xF12C,0xF12E,0xF130,0xF133,0xF135,0xF137,0xF13A,
    0xF13C,0xF322,0xF323,0xF324,0xF326,0xF328,0xF32B,0xF32C,0xF32E,0xF32F,0xF330,0xF331,
    0xF332,0xF333,0xF335,0xF338,0xF33A,0xF33B,0xF33D,0xF33E,0xF33F,0xF340,0xF342,0xF345,
    0xF347,0xF34A,0xF34C,0xF34F,0xF350,0xF352,0xF355,0xF357,0xF35A,0xF35C,0xF35F,0xF373,
    0xF376,0xF379,0xF37A,0xF398,0xF39A,0xF39D,0xF3A0,0xF3A3,0xF3A5,0xF3A8,0xF3AB,0xF3AC,
    0xF3B0,0xF3B2,0xF3B4,0xF3B6,0xF3B9,0xF3BC,0xF3BE,0xF3C0,0xF3C2,0xF3C4,0xF3C7,0xF3CA,
    0xF3CD,0xF3CF,0xF3D2,0xF3D5,0xF3D7,0xF3D9,0xF3DC,0xF3DE,0xF3E1,0xF3E4,0xF3E6,0xF3E9,
    0xF3ED,0xF3EF,0xF3F2,0xF3F4,0xF3F6,0xF3F9,0xF3FC,0xF3FE,0xF400,0xF403,0xF405,0xF408,
    0xF40B,0xF40D,0xF40F,0xF411,0xF414,0xF416,0xF417,0xF41A,0xF41C,0xF41F,0xF420,0xF423,
    0xF425,0xF427,0xF429,0xF42C,0xF42F,0xF431,0xF433,0xF435,0xF437,0xF439,0xF43C,0xF43E,
    0xF440,0xF442,0xF444,0xF446,0xF448,0xF44A,0xF44C,0xF44E,0xF450,0xF452,0xF454,0xF455,
    0xF456,0xF458,0xF45A,0xF45D,0xF460,0xF462,0xF464,0xF467,0xF469,0xF46B,0xF46D,0xF46F,
    0xF471,0xF473,0xF475,0xF477,0xF479,0xF47B,0xF47D,0xF47F,0xF482,0xF483,0xF484,0xF486,
    0xF488,0xF48A,0xF48B,0xF48C,0xF48E,0xF48F,0xF490,0xF492,0xF495,0xF497,0xF49A,0xF49C,
    0xF49F,0xF4A2,0xF4A5,0xF4A7,0xF4A9,0xF4AB,0xF4AC,0xF4AD,0xF4AE,0xF4AF,0xF4B0,0xF4B2,
    0xF4B4,0xF4B6,0xF4B9,0xF4BB,0xF4BE,0xF4C0,0xF4C1,0xF4C4,0xF4C6,0xF4C8,0xF4CA,0xF4CC,
    0xF4CE,0xF4D0,0xF4D2,0xF4D4,0xF4D6,0xF4D8,0xF4DA,0xF4DB,0xF4DD,0xF4DE,0xF4E0,0xF4E2,
    0xF4E4,0xF4E6,0xF4E9,0xF4EC,0xF4EF,0xF4F0,0xF60E,0xF611,0xF614,0xF617,0xF61A,0xF61D,
    0xF620,0xF623,0xF626,0xF629,0xF62C,0xF62E,0xF631,0xF633,0xF636,0xF637,0xF638,0xF63B,
    0xF63D,0xF63F,0xF642,0xF644,0xF647,0xF649,0xF64C,0xF64E,0xF64F,0xF652,0xF655,0xF657,
    0xF65A,0xF65D,0xF65F,0xF662,0xF665,0xF668,0xF66A,0xF66C,0xF66E,0xF671,0xF673,0xF675,
    0xF677,0xF679,0xF67B,0xF67D,0xF680,0xF682,0xF684,0xF686,0xF689,0xF68B,0xF68D,0xF690,
    0xF693,0xF696,0xF699,0xF69B,0xF69E,0xF6A0,0xF6A3,0xF6A4,0xF6A5,0xF6A6,0xF6A9,0xF6AC,
    0xF6AF,0xF6B2,0xF6B4,0xF6B7,0xF6BA,0xF6BC,0xF6BF,0xF6C0,0xF6C3,0xF6C6,0xF6C9,0xF6CC,
    0xF6CE,0xF6D1,0xF6D4,0xF6D6,0xF6D9,0xF6E7,0xF6EA,0xF6ED,0xF6F0,0xF6F3,0xF6F4,0xF6F7,
    0xF6F9,0xF6FB,0xF6FE,0xF700,0xF701,0xF704,0xF706,0xF708,0xF70B,0xF70D,0xF70E,0xF711,
    0xF713,0xF715,0xF717,0xF718,0xF71A,0xF71D,0xF720,0xF722,0xF723,0xF725,0xF727,0xF729,
    0xF72B,0xF72E,0xF730,0xF733,0xF735,0xF737,0xF739,0xF73C,0xF73E,0xF741,0xF742,0xF745,
    0xF748,
};
bool card_modeled(std::uint16_t pc,const Cpu& s) {
    if(pc==0x228E || pc==0x2290)return true;  // The card's MPR stub.
    if(pc>=0xC000 && pc<0xE000 && s.mpr[6]!=1)return false;
    return std::binary_search(std::begin(card_pcs),std::end(card_pcs),pc);
}

bool comparable(const FirmwareAccess& access) {
    return access.write || access.fixed_vdc || (access.physical>>13)==0xFF; // RAM/ROM reads have no effect
}
std::vector<FirmwareAccess> effects(const std::vector<FirmwareAccess>& accesses) {
    std::vector<FirmwareAccess> out;
    for(const auto& access:accesses) if(comparable(access)) {auto copy=access;copy.ticks=0;out.push_back(copy);}
    return out;
}
void cpu_json(std::ostringstream& json,const Cpu& s,const Cpu& entry) {
    json<<"{\"pc\":"<<s.pc<<",\"a\":"<<unsigned(s.a)<<",\"x\":"<<unsigned(s.x)<<",\"y\":"<<unsigned(s.y)
        <<",\"sp\":"<<unsigned(s.sp)<<",\"p\":"<<unsigned(s.p)<<",\"mpr\":[";
    for(unsigned i=0;i<8;++i)json<<(i?",":"")<<unsigned(s.mpr[i]);
    json<<"],\"mpr_latch\":"<<unsigned(s.mpr_latch)<<",\"clock_divisor\":"<<s.clock_divisor
        <<",\"cycles\":"<<s.cycles-entry.cycles<<",\"ticks\":"<<s.ticks-entry.ticks<<'}';
}
void accesses_json(std::ostringstream& json,const std::vector<FirmwareAccess>& accesses,const Cpu& entry) {
    json<<'[';
    const auto count=std::min<std::size_t>(accesses.size(),64);
    for(std::size_t i=0;i<count;++i) {
        const auto& a=accesses[i];
        json<<(i?",":"")<<"{\"tick\":"<<(a.ticks>=entry.ticks ? a.ticks-entry.ticks:0)<<",\"write\":"<<(a.write?"true":"false")
            <<",\"space\":\""<<(a.fixed_vdc?"fixed_vdc":"mapped")<<"\",\"logical\":"<<a.logical
            <<",\"physical\":"<<a.physical<<",\"value\":"<<unsigned(a.value)<<'}';
    }
    json<<']';
}
std::string difference(const FirmwareComparison& c) {
    const auto& a=c.real;const auto& b=c.replaced;
    const auto field=[](const char* name,unsigned real,unsigned replaced) {
        std::ostringstream text;text<<name<<" real "<<real<<" replaced "<<replaced;return text.str();
    };
    if(a.pc!=b.pc)return field("pc",a.pc,b.pc);
    if(a.a!=b.a)return field("a",a.a,b.a);
    if(a.x!=b.x)return field("x",a.x,b.x);
    if(a.y!=b.y)return field("y",a.y,b.y);
    if(a.sp!=b.sp)return field("sp",a.sp,b.sp);
    if(a.p!=b.p)return field("p",a.p,b.p);
    for(unsigned i=0;i<8;++i)if(a.mpr[i]!=b.mpr[i])return field(("mpr"+std::to_string(i)).c_str(),a.mpr[i],b.mpr[i]);
    if(a.mpr_latch!=b.mpr_latch)return field("mpr_latch",a.mpr_latch,b.mpr_latch);
    if(a.clock_divisor!=b.clock_divisor)return field("clock_divisor",a.clock_divisor,b.clock_divisor);
    const auto real_cycles=a.cycles-c.entry.cycles,replaced_cycles=b.cycles-c.entry.cycles;
    if(real_cycles!=replaced_cycles)return field("cycles",unsigned(real_cycles),unsigned(replaced_cycles));
    if(a.ticks-c.entry.ticks!=b.ticks-c.entry.ticks)
        return field("ticks",unsigned(a.ticks-c.entry.ticks),unsigned(b.ticks-c.entry.ticks));
    const auto real=effects(c.real_accesses),replaced=effects(c.replaced_accesses);
    for(std::size_t i=0;i<std::min(real.size(),replaced.size());++i)
        if(!(real[i]==replaced[i])) {
            std::ostringstream text;
            text<<"access "<<i<<" real "<<(real[i].write?"write":"read")<<" $"<<std::hex<<real[i].physical<<"="<<unsigned(real[i].value)
                <<" replaced "<<(replaced[i].write?"write":"read")<<" $"<<replaced[i].physical<<"="<<unsigned(replaced[i].value);
            return text.str();
        }
    if(real.size()!=replaced.size())return field("effect count",unsigned(real.size()),unsigned(replaced.size()));
    return {};
}
} // namespace

const FirmwareServiceInfo& firmware_service_info(FirmwareService service) {
    const auto index=static_cast<unsigned>(service);
    if(index>=firmware_service_count)throw Fault("unknown firmware service");
    return table[index];
}
std::optional<FirmwareService> firmware_service_named(std::string_view name) {
    for(unsigned i=0;i<firmware_service_count;++i)if(name==table[i].name)return static_cast<FirmwareService>(i);
    return std::nullopt;
}
bool FirmwareServices::any() const {return std::any_of(enabled_.begin(),enabled_.end(),[](bool on){return on;});}
std::optional<FirmwareService> FirmwareServices::entered(const Cpu& s) const {
    if(s.mpr[7]!=0)return std::nullopt;
    for(const auto& suspension:suspensions_)
        if(suspension.pc==s.pc && suspension.sp==s.sp && enabled(suspension.service))return suspension.service;
    if(s.pc<0xE000)return std::nullopt;
    for(unsigned i=0;i<firmware_service_count;++i)
        if(enabled_[i] && table[i].entry==s.pc)return static_cast<FirmwareService>(i);
    return std::nullopt;
}
namespace {
// The card-PC step function of a resumable service, or nullptr.
Card::Next (*resumable_step(FirmwareService service))(Card&,std::uint16_t) {
    switch(service) {
    case FirmwareService::ad_read: case FirmwareService::cd_read:
    case FirmwareService::ad_trans: case FirmwareService::ad_cplay:
    case FirmwareService::cd_base: case FirmwareService::cd_play:
    case FirmwareService::ex_vsync: case FirmwareService::irq_vdc:
    case FirmwareService::irq_timer: case FirmwareService::irq_cd: return card_step;
    default: return nullptr;
    }
}
}
void FirmwareServices::replace(FirmwareService service,Bus& bus,Cpu& s) {
    if(!enabled(service))throw Fault("firmware service is not enabled");
    if(s.mpr[7]!=0)throw Fault("firmware service entered at another identity");
    const auto resumed=std::find_if(suspensions_.begin(),suspensions_.end(),[&](const FirmwareSuspension& suspension) {
        return suspension.service==service && suspension.pc==s.pc && suspension.sp==s.sp;
    });
    if(resumed==suspensions_.end()) {
        if(s.pc!=firmware_service_info(service).entry)throw Fault("firmware service entered at another identity");
        require_entry(s,service,service==FirmwareService::ex_binbcd || service==FirmwareService::ma_mul8u ||
                      service==FirmwareService::ex_sprput || service==FirmwareService::ex_scrmod ||
                      service==FirmwareService::ma_div16u || service==FirmwareService::bm_free ||
                      service==FirmwareService::bm_read || service==FirmwareService::bm_write ||
                      service==FirmwareService::bm_files);
    }
    bus.begin_instruction(s);
    Routine routine{bus,s};
    if(const auto step=resumable_step(service)) {
        routine.resumable=true;
        Card card(routine);
        if(resumed!=suspensions_.end()) {card.depth=resumed->depth;suspensions_.erase(resumed);}
        else ++calls_[index(service)];
        const auto exit=run_card(card,s.pc,step);
        if(!card.by_rti)s.p&=static_cast<std::uint8_t>(~T);  // RTI restores T from the stack.
        const auto suspend=[&](FirmwareSuspension suspension) {
            if(suspensions_.size()==16)suspensions_.erase(suspensions_.begin());  // Code that never came back.
            suspension.service=service;suspensions_.push_back(suspension);
        };
        if(exit==CardExit::interrupted) {  // retire_service takes it at this card PC.
            suspend({service,s.pc,s.sp,static_cast<std::uint8_t>(card.depth)});++suspended_;
        } else if(exit==CardExit::called_out) {
            if(card.resume)suspend(*card.resume);
            s.pc=card.target;++called_out_;
        }
        bus.retire_service(s,0);
        return;
    }
    if(resumed!=suspensions_.end())throw Fault("a non-resumable firmware service has a suspension");
    switch(service) {
    case FirmwareService::ex_getver: getver(routine);break;
    case FirmwareService::ex_setvec: setvec(routine);break;
    case FirmwareService::ex_bgoff: case FirmwareService::ex_spron:
    case FirmwareService::ex_dspon: case FirmwareService::ex_dspoff: display(routine,service);break;
    case FirmwareService::ex_binbcd: binbcd(routine);break;
    case FirmwareService::ma_mul8u: mul8u(routine);break;
    case FirmwareService::ex_scrsiz: case FirmwareService::ex_dotmod: mwr(routine,service);break;
    case FirmwareService::ex_imode: case FirmwareService::ex_vmode: case FirmwareService::ex_hmode: increment(routine,service);break;
    case FirmwareService::ex_rcron: case FirmwareService::ex_rcroff: case FirmwareService::ex_irqon: control(routine,service);break;
    case FirmwareService::ex_setrcr: case FirmwareService::ex_setred: case FirmwareService::ex_setwrt: set_register(routine,service);break;
    case FirmwareService::ex_sprdma: sprdma(routine);break;
    case FirmwareService::ex_satclr: satclr(routine);break;
    case FirmwareService::ex_sprput: sprput(routine);break;
    case FirmwareService::ex_scrmod: scrmod(routine);break;
    case FirmwareService::ex_colorcmd: colorcmd(routine);break;
    case FirmwareService::ma_div16u: div16u(routine);break;
    case FirmwareService::ex_joysns: joysns(routine);break;
    case FirmwareService::bm_free: bm_free(routine);break;
    case FirmwareService::bm_read: bm_read(routine);break;
    case FirmwareService::bm_write: bm_write(routine);break;
    case FirmwareService::bm_files: bm_files(routine);break;
    case FirmwareService::cd_fade: cd_fade(routine);break;
    case FirmwareService::ad_stop: ad_stop(routine);break;
    case FirmwareService::ad_stat: ad_stat(routine);break;
    case FirmwareService::ad_read: case FirmwareService::cd_read:
    case FirmwareService::ad_trans: case FirmwareService::ad_cplay:
    case FirmwareService::cd_base: case FirmwareService::cd_play:
    case FirmwareService::ex_vsync: case FirmwareService::irq_vdc:
    case FirmwareService::irq_timer: case FirmwareService::irq_cd:
        throw Fault("resumable firmware service reached the single-run path");
    }
    s.p&=static_cast<std::uint8_t>(~T); // The final RTS clears T like any instruction.
    ++calls_[index(service)];
    bus.retire_service(s,0); // Cycles already advanced per modeled instruction.
}
std::string FirmwareServices::status_json() const {
    std::ostringstream json;json<<"{\"card\":\"super-3.0\",\"services\":{";
    bool first=true;
    for(unsigned i=0;i<firmware_service_count;++i) if(enabled_[i]) {
        json<<(first?"":",")<<'"'<<table[i].name<<"\":"<<calls_[i];first=false;
    }
    // Interrupts taken inside resumable routines, and those whose RTI has not come back yet.
    json<<"},\"suspended\":"<<suspended_<<",\"called_out\":"<<called_out_<<",\"open_suspensions\":"<<suspensions_.size()<<'}';
    return json.str();
}

FirmwareVerifier::~FirmwareVerifier() {if(active_)detach_firmware_log();}
void FirmwareVerifier::begin(Bus& bus,Cpu& s) {
    if(active_)return; // A nested call runs inside the outer routine's real path.
    const auto service=services_.entered(s);
    if(!service)return;
    Active state;
    state.comparison.service=*service;state.comparison.entry=s;state.comparison.sequence=++sequence_;
    state.start=encode_checkpoint(bus,s);
    // A routine returns to its JSR's caller; an interrupt handler returns by RTI
    // under the flags the interrupt pushed.
    const bool handler=*service==FirmwareService::irq_vdc || *service==FirmwareService::irq_timer ||
                       *service==FirmwareService::irq_cd;
    const auto stacked=[&](unsigned offset) {
        return bus.read(s,static_cast<std::uint16_t>(0x2100|static_cast<std::uint8_t>(s.sp+offset)));
    };
    const unsigned low=stacked(handler ? 2:1),high=stacked(handler ? 3:2);
    state.return_pc=static_cast<std::uint16_t>((low|(high<<8))+(handler ? 0:1));
    state.return_sp=static_cast<std::uint8_t>(s.sp+(handler ? 3:2));state.irq_entries=s.irq_entries;
    active_=std::move(state);
    attach_firmware_log(bus,s,&active_->comparison.real_accesses);
}
std::optional<FirmwareComparison> FirmwareVerifier::after(Bus& bus,Cpu& s) {
    if(!active_)return std::nullopt;
    auto& state=*active_;auto& c=state.comparison;
    ++c.real_steps;
    const bool returned=s.pc==state.return_pc && s.sp==state.return_sp && s.mpr[7]==c.entry.mpr[7];
    if(!returned && c.real_steps<max_steps_)return std::nullopt;
    detach_firmware_log();
    c.real=s;
    const auto index=static_cast<unsigned>(c.service);
    if(!returned) c.result="unreturned";
    else if(s.irq_entries!=state.irq_entries) c.result="interrupted";
    else {
        const auto real_end=encode_checkpoint(bus,s);
        restore_checkpoint(bus,s,state.start);
        attach_firmware_log(bus,s,&c.replaced_accesses);
        // A replacement that stops for an interrupt here is a mismatch; its
        // suspension never outlives the comparison.
        const auto suspensions=services_.suspensions().size();
        const auto calls_out=services_.called_out();
        try {services_.replace(c.service,bus,s);}
        catch(...) {services_.drop_suspensions(suspensions);detach_firmware_log();restore_checkpoint(bus,s,real_end);active_.reset();throw;}
        services_.drop_suspensions(suspensions);
        detach_firmware_log();
        c.replaced=s;
        restore_checkpoint(bus,s,real_end);
        // A replacement that handed control to a game hook (or card code another
        // milestone covers) cannot finish inside the comparison: not comparable.
        if(services_.called_out()!=calls_out) c.result="called_out";
        else {
            c.difference=difference(c);
            c.result=c.difference.empty() ? "matched":"mismatched";
        }
    }
    const unsigned slot=c.result=="matched" ? 0:c.result=="mismatched" ? 1:c.result=="interrupted" ? 2:
                        c.result=="unreturned" ? 3:4;
    ++outcomes_[index][slot];
    auto out=std::move(c);active_.reset();
    return out;
}
std::string FirmwareVerifier::status_json() const {
    std::ostringstream json;json<<"{\"mode\":\"verify\",\"services\":{";
    bool first=true;
    for(unsigned i=0;i<firmware_service_count;++i) if(services_.enabled(static_cast<FirmwareService>(i))) {
        const auto& o=outcomes_[i];
        json<<(first?"":",")<<'"'<<table[i].name<<"\":{\"matched\":"<<o[0]<<",\"mismatched\":"<<o[1]
            <<",\"interrupted\":"<<o[2]<<",\"unreturned\":"<<o[3]<<",\"called_out\":"<<o[4]<<'}';
        first=false;
    }
    json<<"},\"open_call\":"<<(active_?"true":"false")<<'}';return json.str();
}
std::string firmware_comparison_json(const FirmwareComparison& c) {
    std::ostringstream json;
    json<<"{\"sequence\":"<<c.sequence<<",\"service\":\""<<firmware_service_info(c.service).name<<"\",\"result\":\""<<c.result
        <<"\",\"entry_ticks\":"<<c.entry.ticks<<",\"real_steps\":"<<c.real_steps<<",\"entry\":";
    cpu_json(json,c.entry,c.entry);json<<",\"real\":";cpu_json(json,c.real,c.entry);
    if(c.result=="matched"||c.result=="mismatched") {json<<",\"replaced\":";cpu_json(json,c.replaced,c.entry);}
    json<<",\"real_effects\":"<<effects(c.real_accesses).size();
    if(c.result=="mismatched") {
        json<<",\"difference\":\""<<c.difference<<"\",\"real_accesses\":";accesses_json(json,c.real_accesses,c.entry);
        json<<",\"replaced_accesses\":";accesses_json(json,c.replaced_accesses,c.entry);
    }
    json<<'}';return json.str();
}
}
