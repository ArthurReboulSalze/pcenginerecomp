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
    std::uint8_t read(std::uint16_t address) {return bus.read(s,address);}
    void write(std::uint16_t address,std::uint8_t value) {bus.write(s,address,value);}
    std::uint8_t zp(std::uint8_t address) {return read(static_cast<std::uint16_t>(0x2000|address));}
    void zp(std::uint8_t address,std::uint8_t value) {write(static_cast<std::uint16_t>(0x2000|address),value);}
    void charge(unsigned count,bool last=false) {
        cycles+=count;s.cycles+=count;s.ticks+=static_cast<std::uint64_t>(count)*s.clock_divisor;
        if(last)return;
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
    void tma6() {s.mpr_latch=s.mpr[6];s.a=s.mpr_latch;charge(4);}
    void tam6() {s.mpr[6]=s.a;s.mpr_latch=s.a;charge(5);}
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
    if(s.mpr[7]!=0 || (s.pc>>8)!=0xE0)return std::nullopt;
    for(unsigned i=0;i<firmware_service_count;++i)
        if(enabled_[i] && table[i].entry==s.pc)return static_cast<FirmwareService>(i);
    return std::nullopt;
}
void FirmwareServices::replace(FirmwareService service,Bus& bus,Cpu& s) {
    if(!enabled(service))throw Fault("firmware service is not enabled");
    if(s.pc!=firmware_service_info(service).entry || s.mpr[7]!=0)throw Fault("firmware service entered at another identity");
    require_entry(s,service,service==FirmwareService::ex_binbcd || service==FirmwareService::ma_mul8u ||
                  service==FirmwareService::ex_sprput || service==FirmwareService::ex_scrmod ||
                  service==FirmwareService::ma_div16u);
    bus.begin_instruction(s);
    Routine routine{bus,s};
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
    json<<"}}";return json.str();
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
        try {services_.replace(c.service,bus,s);}
        catch(...) {detach_firmware_log();restore_checkpoint(bus,s,real_end);active_.reset();throw;}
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
