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
    {"cd_fade",0xE02D},{"ad_stop",0xE042},{"ad_stat",0xE045},{"ad_read",0xE036},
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
    void adc_imm(std::uint8_t v) {r.adc(v);r.charge(2);}
    void adc_zp(std::uint8_t z) {r.adc(r.read(zp_addr(z)));r.charge(4);}
    void adc_abs(std::uint16_t a) {r.adc(r.read(a));r.charge(5);}
    void adc_idy(std::uint8_t z) {r.adc(r.read(idy(z)));r.charge(7);}
    void adc_zpi(std::uint8_t z) {r.adc(r.read(ptr(z)));r.charge(7);}
    void sbc_imm(std::uint8_t v) {r.sbc(v);r.charge(2);}
    void sbc_zp(std::uint8_t z) {r.sbc(r.read(zp_addr(z)));r.charge(4);}
    void sbc_abs(std::uint16_t a) {r.sbc(r.read(a));r.charge(5);}
    void sbc_idy(std::uint8_t z) {r.sbc(r.read(idy(z)));r.charge(7);}
    void sbc_zpi(std::uint8_t z) {r.sbc(r.read(ptr(z)));r.charge(7);}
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
    void test_bits(std::uint16_t address,bool set) {
        const auto value=r.read(address);
        const auto result=static_cast<std::uint8_t>(set ? value|s.a:value&~s.a);
        s.p=static_cast<std::uint8_t>((s.p&~(N|V|Z))|(value&0xC0)|(result==0 ? Z:0));
        store(address,result,7);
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
struct Card : Ops {
    using Ops::Ops;
    unsigned depth=0;
    using Next=std::optional<std::uint16_t>;
    Next branch(bool taken,std::uint16_t target,std::uint16_t next) {r.branch(taken);return taken ? target:next;}
    Next bne(std::uint16_t t,std::uint16_t f) {return branch(!z(),t,f);}
    Next beq(std::uint16_t t,std::uint16_t f) {return branch(z(),t,f);}
    Next bcc(std::uint16_t t,std::uint16_t f) {return branch(!c(),t,f);}
    Next bcs(std::uint16_t t,std::uint16_t f) {return branch(c(),t,f);}
    Next bmi(std::uint16_t t,std::uint16_t f) {return branch(n(),t,f);}
    Next bpl(std::uint16_t t,std::uint16_t f) {return branch(!n(),t,f);}
    Next bra(std::uint16_t t) {r.branch(true);return t;}
    Next jmp(std::uint16_t t) {r.charge(4);return t;}
    Next jsr(std::uint16_t at,std::uint16_t t) {r.call(static_cast<std::uint16_t>(at+2),7);++depth;return t;}
    Next bsr(std::uint16_t at,std::uint16_t t) {r.call(static_cast<std::uint16_t>(at+1),8);++depth;return t;}
    Next rts() {
        r.rts(depth==0);
        if(!depth)return std::nullopt;
        --depth;return s.pc;
    }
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
// Runs from pc. True when the routine has returned to its caller; false when it
// stopped at the boundary before s.pc to take an interrupt.
template<class Step> bool run_card(Card& c,std::uint16_t pc,Step step) {
    auto& bus=c.r.bus;auto& s=c.s;
    for(bool first=true;;first=false) {
        if(!first) {
            bus.sync(s);
            if(bus.interrupt_vector(s)) {s.pc=pc;return false;}
            c.r.boundary();
        }
        const auto next=step(c,pc);
        if(!next)return true;
        pc=*next;
    }
}

// ad_read ($F420): _cx bytes of ADPCM RAM at _ax to _bx. _dh selects the
// target: 0 CPU memory at _bx, $FF VRAM at _bx (VDC data ports), 1-6 the bank
// _bl mapped at MPR _dh (through the $228E stub); anything else returns A=$22.
// Each byte waits for the ADPCM busy flag ($180C bit 7) with interrupts enabled.
Card::Next ad_read_step(Card& c,std::uint16_t pc) {
    switch(pc) {
    case 0xE036: return c.jmp(0xF420);
    case 0xF350: c.lda_imm(0x01); return 0xF352;
    case 0xF352: c.sta_abs(0x2272); return 0xF355;
    case 0xF355: c.lda_zp(0xFA); return 0xF357;
    case 0xF357: c.sta_abs(0x0002); return 0xF35A;
    case 0xF35A: c.lda_zp(0xFB); return 0xF35C;
    case 0xF35C: c.sta_abs(0x0003); return 0xF35F;
    case 0xF35F: return c.rts();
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
    case 0xF73E: c.trb_abs(0x180D); return 0xF741;
    case 0xF741: return c.rts();
    case 0xF742: c.stx_abs(0x1808); return 0xF745;
    case 0xF745: c.sty_abs(0x1809); return 0xF748;
    case 0xF748: return c.rts();
    case 0x228E: return c.stub_mpr();
    case 0x2290: return c.stub_return();
    }
    throw Fault("ad_read reached a card PC it does not model");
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
    if((s.pc>>8)!=0xE0)return std::nullopt;
    for(unsigned i=0;i<firmware_service_count;++i)
        if(enabled_[i] && table[i].entry==s.pc)return static_cast<FirmwareService>(i);
    return std::nullopt;
}
namespace {
// The card-PC step function of a resumable service, or nullptr.
Card::Next (*resumable_step(FirmwareService service))(Card&,std::uint16_t) {
    switch(service) {
    case FirmwareService::ad_read: return ad_read_step;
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
        const bool returned=run_card(card,s.pc,step);
        s.p&=static_cast<std::uint8_t>(~T);
        if(!returned) {  // Stopped for an interrupt: retire_service takes it at this card PC.
            if(suspensions_.size()==16)suspensions_.erase(suspensions_.begin());  // A handler that never returned.
            suspensions_.push_back({service,s.pc,s.sp,static_cast<std::uint8_t>(card.depth)});
            ++suspended_;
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
    case FirmwareService::ad_read: throw Fault("resumable firmware service reached the single-run path");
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
    json<<"},\"suspended\":"<<suspended_<<",\"open_suspensions\":"<<suspensions_.size()<<'}';return json.str();
}

FirmwareVerifier::~FirmwareVerifier() {if(active_)detach_firmware_log();}
void FirmwareVerifier::begin(Bus& bus,Cpu& s) {
    if(active_)return; // A nested call runs inside the outer routine's real path.
    const auto service=services_.entered(s);
    if(!service)return;
    Active state;
    state.comparison.service=*service;state.comparison.entry=s;state.comparison.sequence=++sequence_;
    state.start=encode_checkpoint(bus,s);
    const auto low=bus.read(s,static_cast<std::uint16_t>(0x2100|static_cast<std::uint8_t>(s.sp+1)));
    const auto high=bus.read(s,static_cast<std::uint16_t>(0x2100|static_cast<std::uint8_t>(s.sp+2)));
    state.return_pc=static_cast<std::uint16_t>((low|(unsigned(high)<<8))+1);
    state.return_sp=static_cast<std::uint8_t>(s.sp+2);state.irq_entries=s.irq_entries;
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
        try {services_.replace(c.service,bus,s);}
        catch(...) {services_.drop_suspensions(suspensions);detach_firmware_log();restore_checkpoint(bus,s,real_end);active_.reset();throw;}
        services_.drop_suspensions(suspensions);
        detach_firmware_log();
        c.replaced=s;
        restore_checkpoint(bus,s,real_end);
        c.difference=difference(c);
        c.result=c.difference.empty() ? "matched":"mismatched";
    }
    const unsigned slot=c.result=="matched" ? 0:c.result=="mismatched" ? 1:c.result=="interrupted" ? 2:3;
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
            <<",\"interrupted\":"<<o[2]<<",\"unreturned\":"<<o[3]<<'}';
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
