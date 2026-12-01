// Declared cheats (#148): parsing, frame-boundary writes, RAM-only binding,
// generations and identity. Authored machine state only.
#include "pce/cheats.hpp"
#include <iostream>
#include <stdexcept>

namespace {
unsigned checks=0;
void require(bool ok,const char* why) {++checks;if(!ok)throw std::runtime_error(why);}
template<class F> void refused(F action,const char* why) {
    bool failed=false;try {action();}catch(const pce::Fault&){failed=true;}require(failed,why);
}
std::uint8_t ram(const pce::Bus& b,std::uint32_t address) {return (*b.bytes)[b.backing_address(address)];}
}

int main() {
    try {
        // Parsing.
        const auto gold=pce::parse_cheat("gold,freeze,1F2D16,0F27");
        require(gold.freeze && gold.address==0x1F2D16 && gold.bytes==std::vector<std::uint8_t>{0x0F,0x27} && gold.size==2,
                "constant cheat parsed wrongly");
        const auto hp=pce::parse_cheat("hp,freeze,1F2D18,from:1F2D1E:2");
        require(hp.source && *hp.source==0x1F2D1E && hp.size==2 && hp.bytes.empty(),"copy cheat parsed wrongly");
        require(!pce::parse_cheat("ring,once,1f2d23,ff").freeze,"once cheat parsed as freeze");
        for(const char* bad:{"gold,freeze,1F2D16","gold,hold,1F2D16,00","gold,freeze,200000,00","gold,freeze,1F2D16,0",
                             "gold,freeze,1F2D16,0011223344","gold,freeze,1F2D16,zz","bad name,once,1F2000,00",
                             "gold,freeze,1F2D16,from:1F2D1E:5","gold,freeze,1F2D16,from:1F2D1E","x,freeze,1FFFFF,0011",
                             ",freeze,1F2000,00"})
            refused([&]{(void)pce::parse_cheat(bad);},bad);

        // A machine with work RAM at $F8 (mirrored) and ROM at bank 0.
        pce::Bus b;b.kind[0]=pce::BankKind::rom;b.kind[0xF8]=pce::BankKind::ram;b.enable_work_ram_mirrors();
        (*b.bytes)[b.backing_address(0x1F0D1E)]=0x34;(*b.bytes)[b.backing_address(0x1F0D1F)]=0x12;  // Max HP $1234.
        pce::Cheats cheats;
        cheats.add(pce::parse_cheat("gold,freeze,1F0D16,0F27"));
        cheats.add(pce::parse_cheat("hp,freeze,1F0D18,from:1F0D1E:2"));
        cheats.add(pce::parse_cheat("ring,once,1F0D23,FF"));
        refused([&]{cheats.add(pce::parse_cheat("gold,once,1F0000,00"));},"duplicate cheat name admitted");
        cheats.bind(b);
        {
            pce::Cheats rom;rom.add(pce::parse_cheat("rom,freeze,000010,00"));
            refused([&]{rom.bind(b);},"a ROM cheat bound");
            pce::Cheats source;source.add(pce::parse_cheat("src,freeze,1F0000,from:000010:1"));
            refused([&]{source.bind(b);},"a cheat copying from ROM bound");
            pce::Cheats unmapped;unmapped.add(pce::parse_cheat("gap,freeze,100000,00"));
            refused([&]{unmapped.bind(b);},"a cheat on unmapped memory bound");
        }
        const auto writer=[&](std::uint32_t address,std::span<const std::uint8_t> data) {return pce::write_guest_ram(b,address,data);};
        const auto generation=b.generation[0xF8];
        cheats.frame_boundary(b,writer);
        require(ram(b,0x1F0D16)==0x0F && ram(b,0x1F0D17)==0x27,"constant freeze not written");
        require(ram(b,0x1F0D18)==0x34 && ram(b,0x1F0D19)==0x12,"copy freeze did not copy max HP");
        require(ram(b,0x1F0D23)==0xFF,"once cheat not written");
        require(b.generation[0xF8]>generation && b.generation[0xF9]==b.generation[0xF8],
                "a cheat write did not advance the mirrored work-RAM generations");
        // The game spends gold, takes damage and uses the ring; the next boundary restores
        // the frozen values and leaves the once cheat alone.
        (*b.bytes)[b.backing_address(0x1F0D16)]=0;(*b.bytes)[b.backing_address(0x1F0D18)]=1;(*b.bytes)[b.backing_address(0x1F0D23)]=7;
        (*b.bytes)[b.backing_address(0x1F0D1E)]=0x50;  // Max HP rose.
        cheats.frame_boundary(b,writer);
        require(ram(b,0x1F0D16)==0x0F && ram(b,0x1F0D18)==0x50 && ram(b,0x1F0D23)==7,"freeze/once boundary semantics differ");
        cheats.restored();
        cheats.frame_boundary(b,writer);
        require(ram(b,0x1F0D23)==0xFF,"once cheat not re-armed by a restore");
        const auto status=cheats.status_json();
        require(status.find("\"gold\":{\"mode\":\"freeze\",\"writes\":3")!=std::string::npos &&
                status.find("\"ring\":{\"mode\":\"once\",\"writes\":2")!=std::string::npos,"cheat status counts differ");
        // Identity: the same set gives the same text; any change gives another.
        pce::Cheats same,other;
        same.add(pce::parse_cheat("gold,freeze,1F0D16,0F27"));same.add(pce::parse_cheat("hp,freeze,1F0D18,from:1F0D1E:2"));
        same.add(pce::parse_cheat("ring,once,1F0D23,FF"));
        other.add(pce::parse_cheat("gold,freeze,1F0D16,0F28"));
        require(same.identity()==cheats.identity() && other.identity()!=cheats.identity(),"cheat identity is not exact");
        // A refused write changes nothing.
        const auto before=b.generation;
        const std::uint8_t two[]={1,2};
        refused([&]{pce::write_guest_ram(b,0x1FFFFF,two);},"a write past RAM was admitted");
        require(b.generation==before,"a refused write changed a generation");
        std::cout<<"cheat checks: "<<checks<<'\n';
        return 0;
    } catch(const std::exception& error) {
        std::cerr<<"cheat tests failed: "<<error.what()<<" after "<<checks<<" checks\n";
        return 1;
    }
}
