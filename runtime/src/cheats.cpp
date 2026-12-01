#include "pce/cheats.hpp"
#include <array>
#include <limits>
#include <sstream>

namespace pce {
namespace {
std::uint32_t hex_address(const std::string& text) {
    if(text.empty() || text.size()>6)throw Fault("cheat address must be 1-6 hex digits");
    std::uint32_t value=0;
    for(const char c:text) {
        const int digit=c>='0' && c<='9' ? c-'0':c>='a' && c<='f' ? c-'a'+10:c>='A' && c<='F' ? c-'A'+10:-1;
        if(digit<0)throw Fault("cheat address must be hex");
        value=value*16+static_cast<std::uint32_t>(digit);
    }
    if(value>=0x200000)throw Fault("cheat address is outside the 2 MiB physical space");
    return value;
}
std::vector<std::string> split(const std::string& text,char separator) {
    std::vector<std::string> parts;std::string part;
    for(const char c:text) {if(c==separator){parts.push_back(part);part.clear();}else part+=c;}
    parts.push_back(part);return parts;
}
void check_ram(const Bus& bus,std::uint32_t address,unsigned size,const std::string& name) {
    for(unsigned i=0;i<size;++i)
        if(address+i>=0x200000 || bus.kind[(address+i)>>13]!=BankKind::ram)
            throw Fault("cheat "+name+" touches a byte outside RAM");
}
}

CheatSpec parse_cheat(const std::string& text) {
    const auto fields=split(text,',');
    if(fields.size()!=4)throw Fault("cheat requires NAME,MODE,ADDRESS,VALUE");
    CheatSpec spec;spec.name=fields[0];
    if(spec.name.empty() || spec.name.size()>32)throw Fault("cheat name must be 1-32 characters");
    for(const char c:spec.name)
        if(!((c>='A' && c<='Z') || (c>='a' && c<='z') || (c>='0' && c<='9') || c=='_' || c=='-'))
            throw Fault("cheat name allows A-Z a-z 0-9 _ -");
    if(fields[1]=="freeze")spec.freeze=true;
    else if(fields[1]=="once")spec.freeze=false;
    else throw Fault("cheat mode must be freeze or once");
    spec.address=hex_address(fields[2]);
    const auto& value=fields[3];
    if(value.rfind("from:",0)==0) {
        const auto copy=split(value.substr(5),':');
        if(copy.size()!=2 || copy[1].size()!=1 || copy[1][0]<'1' || copy[1][0]>'4')
            throw Fault("cheat copy must be from:SOURCE:N with N 1-4");
        spec.source=hex_address(copy[0]);spec.size=static_cast<unsigned>(copy[1][0]-'0');
        if(*spec.source+spec.size>0x200000)throw Fault("cheat copy source runs past the physical space");
    } else {
        if(value.empty() || value.size()%2 || value.size()>8)throw Fault("cheat value must be 1-4 bytes of hex");
        for(std::size_t i=0;i<value.size();i+=2)
            spec.bytes.push_back(static_cast<std::uint8_t>(hex_address(value.substr(i,2))));
        spec.size=static_cast<unsigned>(spec.bytes.size());
    }
    if(spec.address+spec.size>0x200000)throw Fault("cheat runs past the physical space");
    return spec;
}

std::uint64_t write_guest_ram(Bus& bus,std::uint32_t address,std::span<const std::uint8_t> data) {
    if(data.empty() || data.size()>256 || address>=0x200000 || data.size()>0x200000-address)
        throw Fault("guest RAM write out of bounds");
    std::array<std::uint64_t,256> changes{};
    std::uint64_t changed=0;
    // Preflight the whole write: a refused one changes no byte or generation.
    for(std::size_t i=0;i<data.size();++i) {
        const auto pa=static_cast<std::uint32_t>(address+i);
        if(bus.kind[pa>>13]!=BankKind::ram)throw Fault("guest RAM writes require RAM; ROM/MMIO/BRAM/unmapped rejected");
        if((*bus.bytes)[bus.backing_address(pa)]!=data[i]) {
            ++changed;
            const auto backing=bus.backing_address(pa);
            if(bus.work_ram_mirrors && (backing>>13)==0xF8)
                for(unsigned alias=0xF8;alias<=0xFB;++alias)++changes[alias];
            else if(bus.hucard_profile==HuCardProfile::populous && pa>=0x80000 && pa<0xC0000)
                for(unsigned alias=0x40+((pa>>13)&3);alias<0x60;alias+=4)++changes[alias];
            else ++changes[pa>>13];
        }
    }
    for(unsigned bank=0;bank<256;++bank)
        if(changes[bank]>std::numeric_limits<std::uint64_t>::max()-bus.generation[bank])
            throw Fault("guest RAM generation overflow");
    for(std::size_t i=0;i<data.size();++i)(*bus.bytes)[bus.backing_address(static_cast<std::uint32_t>(address+i))]=data[i];
    for(unsigned bank=0;bank<256;++bank)bus.generation[bank]+=changes[bank];
    return changed;
}

void Cheats::add(CheatSpec spec) {
    if(cheats_.size()>=max_cheats)throw Fault("at most 32 cheats");
    for(const auto& c:cheats_)if(c.spec.name==spec.name)throw Fault("cheat names must be distinct");
    cheats_.push_back({std::move(spec)});
}
void Cheats::bind(const Bus& bus) const {
    for(const auto& c:cheats_) {
        check_ram(bus,c.spec.address,c.spec.size,c.spec.name);
        if(c.spec.source)check_ram(bus,*c.spec.source,c.spec.size,c.spec.name);
    }
}
void Cheats::frame_boundary(Bus& bus,const std::function<std::uint64_t(std::uint32_t,std::span<const std::uint8_t>)>& write) {
    for(auto& c:cheats_) {
        if(!c.spec.freeze && c.applied)continue;
        std::array<std::uint8_t,4> copied{};
        std::span<const std::uint8_t> data=c.spec.bytes;
        if(c.spec.source) {
            for(unsigned i=0;i<c.spec.size;++i)copied[i]=(*bus.bytes)[bus.backing_address(*c.spec.source+i)];
            data=std::span<const std::uint8_t>(copied.data(),c.spec.size);
        }
        c.changed+=write(c.spec.address,data);++c.writes;c.applied=true;
    }
}
std::string Cheats::identity() const {
    std::ostringstream text;text<<"pce-cheats-v1";
    for(const auto& c:cheats_) {
        text<<'|'<<c.spec.name<<','<<(c.spec.freeze?"freeze":"once")<<','<<c.spec.address<<',';
        if(c.spec.source)text<<"from:"<<*c.spec.source<<':'<<c.spec.size;
        else for(const auto b:c.spec.bytes)text<<unsigned(b)<<'.';
    }
    return text.str();
}
std::string Cheats::status_json() const {
    std::ostringstream json;json<<'{';
    for(std::size_t i=0;i<cheats_.size();++i) {
        const auto& c=cheats_[i];
        json<<(i?",":"")<<'"'<<c.spec.name<<"\":{\"mode\":\""<<(c.spec.freeze?"freeze":"once")
            <<"\",\"writes\":"<<c.writes<<",\"bytes_changed\":"<<c.changed<<'}';
    }
    json<<'}';return json.str();
}
} // namespace pce
