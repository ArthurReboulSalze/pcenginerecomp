#include "pce/runtime.hpp"
#include "pce/bus_trace.hpp"
#include "pce/disc_origin.hpp"
#include <algorithm>
#include <limits>

namespace pce {
void Bus::validate_recorder_block(const Cpu& cpu,std::uint8_t opcode) const {
    if(recorder_profile!=RecorderProfile::pcehawk_2_3_1)return;
    if(opcode!=0x73 && opcode!=0xC3 && opcode!=0xD3 && opcode!=0xE3 && opcode!=0xF3)
        throw Fault("invalid recorder block-transfer opcode");
    // Old PCEHawk re-fetches the opcode between transfer-byte microsteps.
    // Native direct loops may not silently keep a now-overwritten opcode.
    const auto opcode_backing=backing_address(physical(cpu,cpu.pc));
    std::array<std::uint8_t,7> code{};
    for(unsigned i=0;i<code.size();++i) {
        const auto pa=physical(cpu,static_cast<std::uint16_t>(cpu.pc+i));
        if(kind[pa>>13]!=BankKind::ram && kind[pa>>13]!=BankKind::rom)
            throw Fault("recorder block instruction requires readable code memory");
        const auto byte=peek(pa);if(!byte)throw Fault("recorder block instruction is unreadable");
        code[i]=*byte;
    }
    if(code[0]!=opcode)throw Fault("recorder block instruction changed before validation");
    const auto source=unsigned(code[1])|(unsigned(code[2])<<8);
    const auto destination=unsigned(code[3])|(unsigned(code[4])<<8);
    const auto count=unsigned(code[5])|(unsigned(code[6])<<8);
    for(unsigned i=0;i<count;++i) {
        const auto from=static_cast<std::uint16_t>(source+(opcode==0xC3?0x10000-i:opcode==0xF3?i%2:i));
        const auto to=static_cast<std::uint16_t>(destination+(opcode==0xC3?0x10000-i:opcode==0xD3?0:opcode==0xE3?i%2:i));
        const auto read_pa=physical(cpu,from),write_pa=physical(cpu,to);
        if(kind[write_pa>>13]==BankKind::ram && backing_address(write_pa)==opcode_backing)
            throw Fault("PCEHawk recorder subset does not support a block overwriting its opcode");
        if((read_pa>>13)==255 && kind[255]==BankKind::io && (read_pa&8191)>=0x800 && (read_pa&8191)<0x1800)
            throw Fault("PCEHawk recorder subset does not support block reads from PSG/timer/input/IRQ ports");
        if((write_pa>>13)==255 && kind[255]==BankKind::io && (write_pa&0x1C03)==0x1402)
            throw Fault("PCEHawk recorder subset does not support block writes to the IRQ mask");
    }
}
void Bus::clock_cpu(Cpu& cpu,unsigned cycles) {
    if(!cpu.clock_divisor || cycles>std::numeric_limits<std::uint64_t>::max()/cpu.clock_divisor ||
       cpu.cycles>std::numeric_limits<std::uint64_t>::max()-cycles ||
       cpu.ticks>std::numeric_limits<std::uint64_t>::max()-std::uint64_t(cycles)*cpu.clock_divisor)
        throw Fault("block CPU clock overflow");
    cpu.cycles+=cycles; cpu.ticks+=std::uint64_t(cycles)*cpu.clock_divisor;
    sync(cpu);
    sample_interrupt(cpu);
}
std::uint8_t Bus::read_block(Cpu& cpu,std::uint16_t address) {
    const auto pa=physical(cpu,address), offset=pa&8191;
    if((pa>>13)==255 && kind[255]==BankKind::io && offset<0x400 && vdc.enabled &&
       vdc.raster.enabled && vdc.queued_cpu_accesses) {
        clock_cpu(cpu,2); // Block transfers inject both fixed cycles before the read.
        wait_vdc(cpu,offset&3,false);
        const auto value=vdc.read(offset);
        if(auto* observer=disc_origin(*this,cpu))observer->read(pa,value,std::nullopt);
        observe_bus_access(*this,cpu,BusTraceDirection::read,BusTraceSpace::mapped,address,pa,value);
        return value;
    }
    if((pa>>13)==255 && kind[255]==BankKind::io && offset>=0x800 && offset<0x1800) {
        if(recorder_profile==RecorderProfile::pcehawk_2_3_1)
            throw Fault("PCEHawk recorder subset does not support block reads from PSG/timer/input/IRQ ports");
        sync(cpu); // Block reads do not poll PSG/timer/input/IRQ registers.
        if(auto* observer=disc_origin(*this,cpu))observer->read(pa,0,std::nullopt);
        observe_bus_access(*this,cpu,BusTraceDirection::read,BusTraceSpace::mapped,address,pa,0);
        return 0;
    }
    const auto value=[&]() {
        detail::BusTraceFetch suppress_nested(*this,cpu);
        return read(cpu,address);
    }();
    if((pa>>13)==255 && kind[255]==BankKind::io && offset<0x400 && vdc.enabled &&
       recorder_profile!=RecorderProfile::pcehawk_2_3_1)
        clock_cpu(cpu,1); // Ordinary access already charged one; blocks charge two.
    observe_bus_access(*this,cpu,BusTraceDirection::read,BusTraceSpace::mapped,address,pa,value);
    return value;
}
void Bus::wait_vdc(Cpu& cpu,unsigned port,bool writing) {
    if(!vdc.raster.enabled || !vdc.queued_cpu_accesses)return;
    sync(cpu);
    if(!vdc.vram_wait_required(port,writing))return;
    // The maximum finite DMA is 65,536 words, plus SATB interference and a
    // frame's access-window delay. Eight longest VCE frames bound starvation
    // without inventing a successful transfer for a malformed device state.
    constexpr std::uint64_t maximum_wait=8ULL*1365*263;
    std::uint64_t waited=0;
    // A read enters only for a queued prefetch, but once entered the VDC
    // drains both queues, including a write left behind by read priority.
    while(vdc.has_pending_vram()) {
        if(waited>=maximum_wait)throw Fault("VDC queued access did not obtain a slot within eight frames");
        if(cpu.ticks>std::numeric_limits<std::uint64_t>::max()-3 ||
           cpu.vdc_wait_ticks>std::numeric_limits<std::uint64_t>::max()-3)
            throw Fault("VDC wait clock overflow");
        cpu.ticks+=3;cpu.vdc_wait_ticks+=3;waited+=3;
        sync(cpu);
        sample_interrupt(cpu);
    }
}
unsigned Bus::write_vdc(Cpu& cpu,unsigned port,std::uint8_t value) {
    if(!vdc.enabled)throw Fault("VDC profile is disabled");
    if(!vdc.raster.enabled || !vdc.queued_cpu_accesses) {
        write_vdc(port,value);
        observe_bus_access(*this,cpu,BusTraceDirection::write,BusTraceSpace::fixed_vdc,
                           std::nullopt,port&3,value);
        return 5;
    }
    clock_cpu(cpu,2);
    wait_vdc(cpu,port,true);
    vdc.write(port,value);
    clock_cpu(cpu,1);
    observe_bus_access(*this,cpu,BusTraceDirection::write,BusTraceSpace::fixed_vdc,
                       std::nullopt,port&3,value);
    return 2;
}
void Bus::write_block(Cpu& cpu,std::uint16_t address,std::uint8_t value) {
    const auto pa=physical(cpu,address);
    if(recorder_profile==RecorderProfile::pcehawk_2_3_1 && (pa>>13)==255 &&
       kind[255]==BankKind::io && (pa&0x1C03)==0x1402)
        throw Fault("PCEHawk recorder subset does not support block writes to the IRQ mask");
    {
        detail::BusTraceFetch suppress_nested(*this,cpu);
        write(cpu,address,value);
    }
    if((pa>>13)==255 && kind[255]==BankKind::io && (pa&8191)<0x400 && vdc.enabled &&
       recorder_profile!=RecorderProfile::pcehawk_2_3_1)
        clock_cpu(cpu,1);
    observe_bus_access(*this,cpu,BusTraceDirection::write,BusTraceSpace::mapped,address,pa,value);
}
unsigned Bus::write_block_timed(Cpu& cpu,std::uint16_t address,std::uint8_t value,
                                unsigned remaining_base) {
    const auto pa=physical(cpu,address);
    if(recorder_profile==RecorderProfile::pcehawk_2_3_1 && (pa>>13)==255 &&
       kind[255]==BankKind::io && (pa&0x1C03)==0x1402)
        throw Fault("PCEHawk recorder subset does not support block writes to the IRQ mask");
    {
        detail::BusTraceFetch suppress_nested(*this,cpu);
        remaining_base=write_timed(cpu,address,value,remaining_base);
    }
    // PCEHawk 2.3.1's VDC ReadVDC/WriteVDC deduct one PendingCycles
    // for every access, including block payloads. The default Gear-derived
    // timing uses two fixed cycles for blocks. Both lowering and interpretation use this
    // helper, so the explicit recorder mode changes neither dispatch tier.
    if((pa>>13)==255 && kind[255]==BankKind::io && (pa&8191)<0x400 && vdc.enabled &&
       recorder_profile!=RecorderProfile::pcehawk_2_3_1)
        clock_cpu(cpu,1); // read/write adds the first fixed cycle; blocks need two.
    observe_bus_access(*this,cpu,BusTraceDirection::write,BusTraceSpace::mapped,address,pa,value);
    return remaining_base;
}
void interpret_block(Bus& bus,Cpu& cpu,std::uint8_t opcode) {
    bus.validate_recorder_block(cpu,opcode);
    const auto entry=cpu.pc;
    const bool recorder=bus.recorder_profile==RecorderProfile::pcehawk_2_3_1;
    cpu.p &= static_cast<std::uint8_t>(~T);
    if(!recorder) {push(bus,cpu,cpu.y);push(bus,cpu,cpu.a);push(bus,cpu,cpu.x);}
    // Hardware stack writes precede operand fetching; the recorder branch
    // leaves the stack untouched, as its original CPU implementation does.
    std::uint16_t operands[3]{};
    for(unsigned i=0;i<3;++i) {
        const auto lo=bus.fetch_code(cpu,static_cast<std::uint16_t>(entry+1+2*i));
        const auto hi=bus.fetch_code(cpu,static_cast<std::uint16_t>(entry+2+2*i));
        operands[i]=static_cast<std::uint16_t>(lo|(unsigned(hi)<<8));
    }
    const unsigned length=operands[2] ? operands[2]:(recorder?0:65536);
    block_copy(bus,cpu,opcode,operands[0],operands[1],length);
    if(!recorder) {cpu.x=pop(bus,cpu);cpu.a=pop(bus,cpu);cpu.y=pop(bus,cpu);}
    bus.clock_cpu(cpu,3);
    cpu.pc=static_cast<std::uint16_t>(entry+7);
    ++cpu.interpreter_block_steps; cpu.block_bytes+=length;
    bus.retire(cpu,0,false);
}
void block_copy(Bus& bus,Cpu& cpu,std::uint8_t opcode,std::uint16_t source,std::uint16_t destination,unsigned length) {
    bus.clock_cpu(cpu,14);
    for(unsigned i=0;i<length;++i) {
        const auto value=bus.read_block(cpu,source);
        const auto remaining=bus.write_block_timed(cpu,destination,value,6);
        switch(opcode) {
        case 0x73: ++source; ++destination; break;
        case 0xC3: --source; --destination; break;
        case 0xD3: ++source; break;
        case 0xE3: ++source; destination=static_cast<std::uint16_t>(destination+(i%2 ? -1:1)); break;
        case 0xF3: source=static_cast<std::uint16_t>(source+(i%2 ? -1:1)); ++destination; break;
        default: throw Fault("invalid block-transfer operation");
        }
        bus.clock_cpu(cpu,remaining);
    }
}
} // namespace pce
