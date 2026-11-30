#include "pce/boot_state.hpp"
#include "pce/firmware_services.hpp"
#include "sector_internal.hpp"
#include <filesystem>
#include <fstream>
#include <iterator>
#include <string_view>

namespace pce {
namespace {
constexpr std::string_view magic="PCEBOOT1";
constexpr std::uint32_t version=1;
constexpr std::size_t max_core=64U<<20;

void put(std::vector<std::uint8_t>& out,std::uint64_t value,unsigned bytes) {
    for(unsigned i=0;i<bytes;++i)out.push_back(static_cast<std::uint8_t>(value>>(8*i)));
}
void put(std::vector<std::uint8_t>& out,const std::string& text) {
    put(out,text.size(),2);out.insert(out.end(),text.begin(),text.end());
}
struct Cursor {
    std::span<const std::uint8_t> data;
    std::size_t at=0;
    std::uint64_t get(unsigned bytes) {
        if(data.size()-at<bytes)throw Fault("boot state is truncated");
        std::uint64_t value=0;
        for(unsigned i=0;i<bytes;++i)value|=std::uint64_t(data[at++])<<(8*i);
        return value;
    }
    std::string text() {
        const auto size=static_cast<std::size_t>(get(2));
        if(size>64 || data.size()-at<size)throw Fault("boot state has an invalid digest field");
        std::string out(data.begin()+at,data.begin()+at+size);at+=size;return out;
    }
};
std::string sha(std::span<const std::uint8_t> bytes) {
    return detail::text_sha256(std::string_view(reinterpret_cast<const char*>(bytes.data()),bytes.size()));
}
bool digest_or_empty(const std::string& text) {
    if(text.empty())return true;
    if(text.size()!=64)return false;
    for(const char c:text)if(!((c>='0' && c<='9') || (c>='a' && c<='f')))return false;
    return true;
}
} // namespace

void write_boot_state(const std::string& new_path,const BootStateHeader& h,std::span<const std::uint8_t> core) {
    if(h.bios_sha256.size()!=64 || h.card_data_sha256.size()!=64 || !digest_or_empty(h.disc_sha256))
        throw Fault("boot state needs the BIOS and card-data digests");
    std::vector<std::uint8_t> out(magic.begin(),magic.end());
    put(out,version,4);put(out,h.bios_sha256);put(out,h.card_data_sha256);put(out,h.disc_sha256);
    put(out,h.pc,2);for(const auto m:h.mpr)put(out,m,1);put(out,h.ticks,8);
    put(out,core.size(),8);out.insert(out.end(),core.begin(),core.end());
    const auto digest=sha(out);out.insert(out.end(),digest.begin(),digest.end());
    const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(new_path.c_str())));
    if(std::filesystem::exists(path))throw Fault("boot state output already exists; choose a new file");
    std::ofstream file(path,std::ios::binary);
    if(!file)throw Fault("cannot create boot state output");
    file.write(reinterpret_cast<const char*>(out.data()),static_cast<std::streamsize>(out.size()));
    file.close();
    if(!file)throw Fault("boot state write failed");
}
BootStateFile read_boot_state(const std::string& path_text) {
    const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(path_text.c_str())));
    std::ifstream file(path,std::ios::binary);
    if(!file)throw Fault("cannot open boot state");
    const std::vector<std::uint8_t> data((std::istreambuf_iterator<char>(file)),std::istreambuf_iterator<char>());
    if(data.size()<magic.size()+64 || !std::equal(magic.begin(),magic.end(),data.begin()))
        throw Fault("not a boot state file");
    const auto body=std::span(data).first(data.size()-64);
    if(sha(body)!=std::string(data.end()-64,data.end()))throw Fault("boot state is damaged (digest mismatch)");
    Cursor c{body,magic.size()};
    if(c.get(4)!=version)throw Fault("unsupported boot state version");
    BootStateFile out;
    auto& h=out.header;
    h.bios_sha256=c.text();h.card_data_sha256=c.text();h.disc_sha256=c.text();
    if(h.bios_sha256.size()!=64 || h.card_data_sha256.size()!=64 || !digest_or_empty(h.disc_sha256))
        throw Fault("boot state has an invalid digest field");
    h.pc=static_cast<std::uint16_t>(c.get(2));for(auto& m:h.mpr)m=static_cast<std::uint8_t>(c.get(1));h.ticks=c.get(8);
    const auto size=c.get(8);
    if(size>max_core || body.size()-c.at!=size)throw Fault("boot state core size is invalid");
    out.core.assign(body.begin()+c.at,body.end());
    return out;
}
std::string card_data_sha256(std::span<const std::uint8_t> bios) {
    if(bios.size()!=262144)throw Fault("System Card ROM must be a raw 256 KiB image");
    std::vector<std::uint8_t> data;data.reserve(card_data_size);
    for(const auto bank:card_data_banks)data.insert(data.end(),bios.begin()+bank*8192,bios.begin()+(bank+1)*8192);
    return sha(data);
}
} // namespace pce
