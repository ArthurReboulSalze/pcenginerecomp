#include "pce/runtime.hpp"
#include "pce/sector.hpp"
#include "pce/cartridge.hpp"
#include "pce/input_script.hpp"
#include "pce/dev_server.hpp"
#include "pce/code_capture.hpp"
#include "pce/bus_trace.hpp"
#include "pce/disc_origin.hpp"
#include "pce/native_span.hpp"
#include "pce/wav.hpp"
#include "pce/bram_export.hpp"
#include "pce/checkpoint_bram.hpp"
#include "pce/checkpoint_inspection.hpp"
#include "pce/cheats.hpp"
#include "pce/checkpoint_file.hpp"
#include "pce/checkpoint_continuation.hpp"
#include "pce/checkpoint_archive.hpp"
#include "pce/branch_search.hpp"
#include "pce/title_adapter.hpp"
#include "pce/firmware_services.hpp"
#include "pce/boot_state.hpp"
#include <algorithm>
#include "sector_internal.hpp"
#include <fstream>
#include <filesystem>
#include <iostream>
#include <limits>
#include <sstream>
#include <vector>
#include <chrono>
#include <thread>
#include <map>
#include <optional>
#include <random>
#include <iomanip>
#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <shellapi.h>
#endif
#ifdef PCE_DESKTOP
#include "pce/desktop.hpp"
#include "pce/audio_host.hpp"
#endif
#ifdef PCE_PORT_RENDERER
#include "pce/desktop_view.hpp"
#endif

static std::uint64_t number(const char* text) {
    std::size_t end=0;
    auto value=std::stoull(text,&end,0);
    if(text[0]=='-' || text[end]!='\0') throw pce::Fault("invalid nonnegative number");
    return value;
}
static std::string branch_quote(const std::string& text) {
    std::ostringstream out;out<<'"';
    for(unsigned char c:text){if(c=='"'||c=='\\')out<<'\\'<<char(c);
        else if(c<32)out<<"\\u00"<<std::hex<<std::setw(2)<<std::setfill('0')<<unsigned(c)<<std::dec;
        else out<<char(c);}
    out<<'"';return out.str();
}
struct BranchPool {
    std::string session;
    std::uint64_t counter=0,bytes=0;
    std::map<std::string,std::vector<std::uint8_t>> cores;
    // Identities retired by committed novelty batches in this session; bounded.
    pce::BranchIdentitySet seen;bool seen_complete=true;
    static constexpr std::size_t max_seen=4194304;
    explicit BranchPool(bool enabled) {if(!enabled)return;std::random_device random;std::ostringstream value;value<<std::hex<<std::setfill('0');
        for(unsigned i=0;i<4;++i)value<<std::setw(8)<<random();session=value.str();}
    std::string handle(std::uint64_t offset=1)const{return session+"."+std::to_string(counter+offset);}
    void capacity(std::size_t count,std::uint64_t additional)const {
        if(count>64-cores.size()||additional>64*1024*1024-bytes)throw pce::Fault("branch endpoint pool capacity exceeded; drop unused handles");
    }
};
static bool same_path(const std::filesystem::path& first,const std::filesystem::path& second) {
    if(std::filesystem::exists(first) && std::filesystem::exists(second) &&
       std::filesystem::equivalent(first,second)) return true;
    const auto a=std::filesystem::weakly_canonical(first),b=std::filesystem::weakly_canonical(second);
#ifdef _WIN32
    const auto& x=a.native();const auto& y=b.native();
    return CompareStringOrdinal(x.data(),static_cast<int>(x.size()),y.data(),static_cast<int>(y.size()),TRUE)==CSTR_EQUAL;
#else
    return a==b;
#endif
}
static std::string checkpoint_report_json(const pce::CheckpointInspection& report,const std::string& identity) {
    std::ostringstream json;
    json<<"{\"schema\":1,\"format\":\"pce-checkpoint-inspection-1\",\"runtime_abi\":"<<pce::abi_version
        <<",\"checkpoint_schema\":"<<(report.host.adapter ? 2:1)
        <<",\"diagnostic_only\":true,\"executed\":false,\"restored\":false"
        <<",\"network_started\":false,\"presentation_started\":false,\"native_steps\":0,\"interpreter_steps\":0"
        <<",\"checkpoint_identity\":\""<<identity<<"\",\"checkpoint_sha256\":\""<<report.checkpoint_sha256
        <<"\",\"core_sha256\":\""<<report.core_sha256<<"\",\"host_sha256\":\""<<report.host_sha256
        <<"\",\"tier_neutral_core_sha256\":\""<<report.tier_neutral_core_sha256<<"\",\"cpu\":{";
    const auto array=[&](const auto& values) {
        json<<'[';bool first=true;
        for(const auto value:values){if(!first)json<<',';first=false;json<<std::uint64_t(value);}json<<']';
    };
    bool first=true;
    const auto field=[&](const char* name,std::uint64_t value) {
        if(!first)json<<',';first=false;json<<'"'<<name<<"\":"<<value;
    };
    const auto& c=report.cpu;
    field("a",c.a);field("x",c.x);field("y",c.y);field("sp",c.sp);field("p",c.p);field("pc",c.pc);
    json<<",\"mpr\":";array(c.mpr);
    field("mpr_latch",c.mpr_latch);field("ticks",c.ticks);field("cycles",c.cycles);
    field("native_steps",c.native_steps);field("interpreter_steps",c.interpreter_steps);
    field("guard_misses",c.guard_misses);field("vdc_wait_ticks",c.vdc_wait_ticks);
    field("native_block_steps",c.native_block_steps);field("interpreter_block_steps",c.interpreter_block_steps);
    field("block_bytes",c.block_bytes);field("clock_divisor",c.clock_divisor);field("irq_sampled",c.irq_sampled);
    field("irq_vector",c.irq_vector);field("irq_entries",c.irq_entries);field("rti_steps",c.rti_steps);
    const auto& h=report.host;
    json<<"},\"host\":{\"scripted\":";array(h.scripted);json<<",\"remote\":";array(h.remote);
    first=false;
    field("input_applied",h.input_applied);field("memory_requests",h.memory_requests);
    field("memory_changes",h.memory_changes);field("source_wav_frames",h.source_wav_frames);field("next_poll",h.next_poll);
    json<<"},\"frame\":"<<report.frame<<",\"raster_frames\":"<<report.raster_frames
        <<",\"pending_pcm_frames\":"<<report.pending_pcm_frames
        <<",\"guest_input\":{\"enabled\":"<<(report.joypad_enabled ? "true":"false")<<",\"pressed\":";
    array(report.joypad_pressed);json<<"},\"adapter\":";
    if(h.adapter)json<<"{\"binding_sha256\":\""<<h.adapter->binding_sha256<<"\",\"state_sha256\":\""
        <<report.adapter_state_sha256<<"\",\"state_bytes\":"<<h.adapter->state.size()<<'}';
    else json<<"null";
    json<<'}';return json.str();
}
class TitleAuditFile {
    std::FILE* file_=nullptr;
    std::uint64_t events_=0;
public:
    explicit TitleAuditFile(const char* name) {
        const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(name)));
#ifdef _WIN32
        file_=_wfopen(path.c_str(),L"wbx");
#else
        file_=std::fopen(path.c_str(),"wbx");
#endif
        if(!file_)throw pce::Fault("cannot exclusively create title-adapter audit; choose a new output file");
    }
    ~TitleAuditFile(){if(file_)std::fclose(file_);}
    void write(const std::string& line,bool event=false) {
        if(event && events_>=65536)throw pce::Fault("title-adapter audit exceeds 65536 events; shorten the diagnostic window");
        if(std::fwrite(line.data(),1,line.size(),file_)!=line.size() || std::fputc('\n',file_)==EOF || std::fflush(file_)!=0)
            throw pce::Fault("title-adapter audit write failed");
        if(event)++events_;
    }
    void finish(){auto* file=file_;file_=nullptr;if(file&&std::fclose(file)!=0)throw pce::Fault("title-adapter audit close failed");}
};
// Exclusive, bounded JSONL record of call-by-call firmware comparisons.
class FirmwareVerifyFile {
    std::FILE* file_=nullptr;
    std::uint64_t lines_=0;
public:
    explicit FirmwareVerifyFile(const char* name) {
        const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(name)));
#ifdef _WIN32
        file_=_wfopen(path.c_str(),L"wbx");
#else
        file_=std::fopen(path.c_str(),"wbx");
#endif
        if(!file_)throw pce::Fault("cannot exclusively create firmware verification log; choose a new output file");
    }
    ~FirmwareVerifyFile(){if(file_)std::fclose(file_);}
    void write(const std::string& line) {
        if(lines_>=1048576)throw pce::Fault("firmware verification exceeds 1048576 calls; shorten the diagnostic window");
        if(std::fwrite(line.data(),1,line.size(),file_)!=line.size() || std::fputc('\n',file_)==EOF || std::fflush(file_)!=0)
            throw pce::Fault("firmware verification log write failed");
        ++lines_;
    }
    void finish(){auto* file=file_;file_=nullptr;if(file&&std::fclose(file)!=0)throw pce::Fault("firmware verification log close failed");}
};
int main(int argc, char** argv) {
#ifdef _WIN32
    // The narrow CRT argv uses the active ANSI code page. The host's path
    // contract is UTF-8; obtain the original UTF-16 command line without loss.
    std::vector<std::string> utf8_arguments;
    std::vector<char*> utf8_pointers;
    int wide_count=0;
    auto** wide_arguments=CommandLineToArgvW(GetCommandLineW(),&wide_count);
    if(!wide_arguments) {std::cerr<<"cannot read Unicode command line\n";return 2;}
    try {
        utf8_arguments.reserve(static_cast<std::size_t>(wide_count));
        for(int i=0;i<wide_count;++i) {
            const int size=WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,wide_arguments[i],-1,nullptr,0,nullptr,nullptr);
            if(size<=0) throw pce::Fault("invalid Unicode command-line argument");
            std::string argument(static_cast<std::size_t>(size),'\0');
            if(WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,wide_arguments[i],-1,argument.data(),size,nullptr,nullptr)!=size)
                throw pce::Fault("cannot encode Unicode command-line argument");
            argument.pop_back();utf8_arguments.push_back(std::move(argument));
        }
        for(auto& argument:utf8_arguments) utf8_pointers.push_back(argument.data());
        utf8_pointers.push_back(nullptr);
    } catch(const std::exception& error) {
        LocalFree(wide_arguments);std::cerr<<error.what()<<'\n';return 2;
    }
    LocalFree(wide_arguments);argc=wide_count;argv=utf8_pointers.data();
#endif
    // Baseline developer sandbox: one contiguous payload, no implicit saves,
    // no implicit BIOS or hardware implementation. Optional desktop uses the
    // same loader/dispatcher and volatile state as this headless sandbox.
    // --card-data-boot BOOT_STATE CARD_DATA STEPS TICKS TIER: a Super System Card
    // machine whose card banks hold card data, started from a boot state (#129).
    const bool card_boot=argc>1 && std::string(argv[1])=="--card-data-boot";
    const bool system_card_boot=argc>1 && (std::string(argv[1])=="--system-card-reset" || card_boot);
    const bool hucard_boot=argc>1 && std::string(argv[1])=="--hucard-reset";
    const bool reset_boot=system_card_boot || hucard_boot;
    const int option_start=reset_boot ? 7:8;
#ifdef PCE_PORT_RENDERER
    // Plus up to 32 --port-setting and 16 --port-file pairs (#155), and
    // --vsync / --present-rate (#154).
    constexpr int max_option_args=108+2*(32+16);
#elif defined(PCE_DESKTOP)
    constexpr int max_option_args=104;
#else
    constexpr int max_option_args=94;
#endif
    if(argc<option_start || argc>option_start+max_option_args || (argc-option_start)%2) {
        std::cerr << "usage: pce-headless IMAGE PHYSICAL_LOAD PC MPR_CSV MAX_STEPS MAX_TICKS native|hybrid [--bios RAW_256K_SYSTEM_CARD] [--bram RAW_2048_IMAGE] [--toc PCE_TOC_DESCRIPTOR] [--disc ISO_CHD_OR_CUE] [--libchdr LIBRARY] [--joypad 2|6] [--joypad-region usa|japan] [--multitap off|on] [--buttons MASK_CSV] [--frame-out NEW_PPM_FILE] [--input-script PCE_INPUT_FILE] [--cd-unknown-status fault|gear-good|nec-invalid] [--video-output snapshot|continuous] [--vdc-access queued|immediate] [--dev-port 0..65535] [--dev-start-paused on|off] [--dev-memory-write on|off] [--wall-seconds 1..86400] [--code-capture NEW_PRIVATE_JSON] [--capture-limit 1..65536] [--code-capture-start-frame N] [--audio-output on|off] [--audio-profile raw|filtered] [--audio-rate 44100|48000] [--audio-timing gear|legacy] [--audio-out NEW_WAV] [--audio-frames 1..RATE*120]\nMAX_STEPS: 1..20000000000; tick deadlines remain active.\nDesktop only: [--window-scale 1..6] [--unthrottled on|off] [--hidden on|off] [--window-capture NEW_PPM]\n";
        std::cerr << "CD drive timing: [--cd-timing fixed|gear-distance]; fixed is the retained default, distance timing is calibrated only for LBAs 0..333012.\n";
        std::cerr << "Desktop presentation: [--display-mode integer|square|4:3|16:9] [--display-filter nearest|linear] [--display-shader off|sharp|crt|smooth|lcd|mono|crt-mask] [--fullscreen on|off]\n";
        std::cerr << "Software presentation effects: [--display-softness 0..100] [--display-persistence 0..100]\n";
        std::cerr << "Cheats (#148, never qualification evidence): [--cheat NAME,freeze|once,ADDRESS,HEXBYTES|from:SOURCE:N] repeatable, up to 32; RAM only, written at completed frame boundaries."<<std::endl;
        std::cerr << "Desktop controls: [--input-profile FILE] [--shader-scanline 0..100] [--shader-mask 0..100] [--shader-grid 0..100] [--shader-vignette 0..100] [--shader-brightness 0..200] [--shader-saturation 0..200] [--shader-dedither 0..100]\n";
#ifdef PCE_PORT_RENDERER
        std::cerr << "Port renderer: [--port-view guest|4:3|16:9|21:9|auto] [--port-setting NAME=INTEGER]... (up to 32) [--port-file NAME=PATH]... (up to 16); settings require a port view\n";
        std::cerr << "Display-paced presents: [--present-rate guest|display]; display presents every refresh (VSync), one guest frame behind, between frames when the renderer interpolates; requires a port view and pacing\n";
#endif
        std::cerr << "CD subchannels: [--cd-subchannel synthesized|captured-q]; captured-q requires original raw P-W media and keeps the existing BRAM port profile.\n";
        std::cerr << "Code capture: [--capture-profile legacy|extended]; default legacy keeps schema1/65536 identities. Extended writes framed schema2 JSONL and permits --capture-limit 1..1048576; requires --code-capture.\n";
        std::cerr << "reset boot: pce-headless --system-card-reset standard|super RAW_256K_SYSTEM_CARD MAX_STEPS MAX_TICKS native|hybrid [same options except --bios] [--arcade-card duo (super only)]\n";
        std::cerr << "BRAM snapshot: [--bram-out NEW_RAW_2048_FILE] exports existing CD backup memory only after successful finalization; never replaces a file.\n";
        std::cerr << "Offline BRAM diagnostic: --checkpoint-bram-export NAME.pcec --checkpoint-bram-sha SHA256 --checkpoint-bram-output NEW_RAW_FILE; requires the exact source checkpoint recipe and exits without execution.\n";
        std::cerr << "Offline typed checkpoint report: --checkpoint-report NAME.pcec --checkpoint-report-sha SHA256; exact source recipe required, JSON only, no restore or execution.\n";
        std::cerr << "Optional native dispatch: [--native-span 1..256]; limits above one require an opted-in stable module. Omission preserves single-step execution.\n";
        std::cerr << "Developer checkpoints: [--checkpoint-dir EXISTING_PRIVATE_DIRECTORY --checkpoint-context REVIEWED_SHA256] [--checkpoint-load BASENAME.pcec]; paused TCP only, exact build/media, fresh-window restore, no BRAM export.\n";
        std::cerr << "Explicit additive continuation: --checkpoint-continuation REVIEWED_PERMIT --checkpoint-continuation-sha SHA256; startup checkpoint load only. --checkpoint-inspect on exposes host identity at paused startup.\n";
        std::cerr << "Reference execution: [--dev-reference on|off]; enabled paused TCP supports bounded reference_frames before first dispatch, retaining exact enabled checkpoint identity.\n";
        std::cerr << "HuCard boot: pce-headless --hucard-reset base|sf2|populous RAW_ROM MAX_STEPS MAX_TICKS native|hybrid [--rom-header none|copier512] [--rom-encoding linear|bit-reversed] [ordinary non-CD options]\n";
        std::cerr << "System Card routine replacement: --firmware-services NAME[,NAME...] (Super System Card reset boot, or payload sandbox with --bios) [--firmware-verify NEW_PRIVATE_JSONL] runs the real routine and compares each call instead of replacing it. In a payload sandbox, --card-data EXTRACTED_BANKS replaces --bios: the card's data banks only, no card code (#129). Boot state (#129): --boot-state-out NEW_FILE on a Super System Card reset captures the machine at the game's IPL handoff and stops; --card-data-boot BOOT_STATE CARD_DATA STEPS TICKS native|hybrid starts from it with card data instead of the BIOS (requires --firmware-services).\n";
        std::cerr << "Software data-access tracing: --bus-trace NEW_PRIVATE_JSONL --bus-trace-calls 1..10000 --bus-trace-events 1..60000 --bus-trace-context SHA256 --bus-trace-source SHA256 --bus-trace-revision GIT40; requires scalar span 1 and regenerated separate-v1 module.\n";
        return 2;
    }
    try {
        const char* video_mode=nullptr;
        const char* vdc_access=nullptr;
        const char* native_span_option=nullptr;
        const char* dev_port=nullptr;
        const char* dev_start_paused=nullptr;
        const char* dev_memory_write=nullptr;
        const char* dev_reference=nullptr;
        const char* dev_branches=nullptr;
        const char* recorder_profile=nullptr;
        const char* firmware_services_arg=nullptr;
        const char* firmware_verify_path=nullptr;
        const char* wall_seconds=nullptr;
        const char* code_capture_path=nullptr;
        const char* bus_trace_path=nullptr;
        const char* bus_trace_calls=nullptr;
        const char* disc_origin_arg=nullptr;
        const char* bus_trace_events=nullptr;
        const char* bus_trace_context=nullptr;
        const char* bus_trace_source=nullptr;
        const char* bus_trace_revision=nullptr;
        const char* capture_limit=nullptr;
        const char* capture_profile=nullptr;
        const char* capture_start_frame=nullptr;
        const char* audio_mode=nullptr;
        const char* audio_path=nullptr;
        const char* audio_frames=nullptr;
        const char* audio_profile=nullptr;
        const char* audio_rate=nullptr;
        const char* audio_timing=nullptr;
        const char* checkpoint_directory=nullptr;
        const char* checkpoint_context=nullptr;
        const char* quick_state_dir=nullptr;    // #148: one-slot quick save/load
        const char* screenshot_dir=nullptr;     // #148: screenshot hotkey output
        const char* fast_forward_speed=nullptr; // #148: hold-to-fast-forward cap
        const char* checkpoint_load=nullptr;
        const char* checkpoint_inspect=nullptr;
        const char* checkpoint_bram_export=nullptr;
        const char* checkpoint_bram_sha=nullptr;
        const char* checkpoint_bram_output=nullptr;
        const char* checkpoint_report=nullptr;
        const char* checkpoint_report_sha=nullptr;
        const char* checkpoint_continuation=nullptr;
        const char* checkpoint_continuation_sha=nullptr;
        const char* title_mode=nullptr;
        const char* title_settings=nullptr;
        const char* title_audit_path=nullptr;
#ifdef PCE_DESKTOP
        const char* window_scale=nullptr;
        const char* display_mode=nullptr;
        const char* display_filter=nullptr;
        const char* display_shader=nullptr;
        const char* display_softness=nullptr;
        const char* display_persistence=nullptr;
        const char* input_profile=nullptr;
        std::array<const char*,7> shader_controls{};
#ifdef PCE_PORT_RENDERER
        const char* port_view_arg=nullptr;
        pce::PortSettings port_settings;
#endif
        const char* fullscreen=nullptr;
        const char* unthrottled=nullptr;
        const char* vsync_arg=nullptr;
        const char* present_rate_arg=nullptr;
        const char* hidden=nullptr;
        const char* capture_path=nullptr;

#endif
        const char* unknown_status=nullptr;
        const char* cd_timing=nullptr;
        const char* cd_subchannel=nullptr;
        const char* input_path=nullptr;
        const char* bios_path=system_card_boot && !card_boot ? argv[3]:nullptr;
        const char* card_data_path=card_boot ? argv[3]:nullptr;
        const char* boot_state_path=card_boot ? argv[2]:nullptr;
        const char* boot_state_out=nullptr;
        const char* cartridge_path=hucard_boot ? argv[3]:nullptr;
        const char* payload_path=reset_boot ? nullptr:argv[1];
        const char* rom_header=nullptr;
        const char* rom_encoding=nullptr;
        const char* arcade_card=nullptr;
        pce::SystemCardProfile system_card=pce::SystemCardProfile::none;
        if(card_boot) system_card=pce::SystemCardProfile::super;
        else if(system_card_boot) {
            const std::string selected=argv[2];
            if(selected=="standard") system_card=pce::SystemCardProfile::standard;
            else if(selected=="super") system_card=pce::SystemCardProfile::super;
            else throw pce::Fault("System Card reset requires standard or super profile");
        }
        pce::HuCardProfile hucard_profile=pce::HuCardProfile::none;
        const char* hucard_name=hucard_boot ? argv[2]:"none";
        if(hucard_boot) {
            const std::string selected=hucard_name;
            if(selected=="base") hucard_profile=pce::HuCardProfile::base;
            else if(selected=="sf2") hucard_profile=pce::HuCardProfile::sf2;
            else if(selected=="populous") hucard_profile=pce::HuCardProfile::populous;
            else throw pce::Fault("HuCard reset requires an explicit base, sf2 or populous profile");
        }
        const char* bram_path=nullptr;
        const char* bram_out_path=nullptr;
        const char* frame_path=nullptr;
        const char* toc_path=nullptr;
        const char* disc_path=nullptr;
        const char* chdr_path=nullptr;
        const char* pad_type=nullptr;
        const char* pad_region=nullptr;
        const char* pad_tap=nullptr;
        const char* pad_buttons=nullptr;
        pce::Cheats cheats;  // #148: repeatable --cheat NAME,MODE,ADDRESS,VALUE
        for(int option=option_start;option<argc;option+=2) {
            const std::string name=argv[option];
            if(name=="--video-output" && !video_mode) video_mode=argv[option+1];
            else if(name=="--checkpoint-dir" && !checkpoint_directory) checkpoint_directory=argv[option+1];
            else if(name=="--checkpoint-context" && !checkpoint_context) checkpoint_context=argv[option+1];
            else if(name=="--quick-state-dir" && !quick_state_dir) quick_state_dir=argv[option+1];
            else if(name=="--screenshot-dir" && !screenshot_dir) screenshot_dir=argv[option+1];
            else if(name=="--fast-forward-speed" && !fast_forward_speed) fast_forward_speed=argv[option+1];
            else if(name=="--checkpoint-load" && !checkpoint_load) checkpoint_load=argv[option+1];
            else if(name=="--checkpoint-inspect" && !checkpoint_inspect) checkpoint_inspect=argv[option+1];
            else if(name=="--checkpoint-bram-export" && !checkpoint_bram_export) checkpoint_bram_export=argv[option+1];
            else if(name=="--checkpoint-bram-sha" && !checkpoint_bram_sha) checkpoint_bram_sha=argv[option+1];
            else if(name=="--checkpoint-bram-output" && !checkpoint_bram_output) checkpoint_bram_output=argv[option+1];
            else if(name=="--checkpoint-report" && !checkpoint_report) checkpoint_report=argv[option+1];
            else if(name=="--checkpoint-report-sha" && !checkpoint_report_sha) checkpoint_report_sha=argv[option+1];
            else if(name=="--checkpoint-continuation" && !checkpoint_continuation) checkpoint_continuation=argv[option+1];
            else if(name=="--checkpoint-continuation-sha" && !checkpoint_continuation_sha) checkpoint_continuation_sha=argv[option+1];
            else if(name=="--title-mode" && !title_mode) title_mode=argv[option+1];
            else if(name=="--title-settings" && !title_settings) title_settings=argv[option+1];
            else if(name=="--title-audit" && !title_audit_path) title_audit_path=argv[option+1];
            else if(name=="--vdc-access" && !vdc_access) vdc_access=argv[option+1];
            else if(name=="--native-span" && !native_span_option) native_span_option=argv[option+1];
            else if(name=="--audio-output" && !audio_mode) audio_mode=argv[option+1];
            else if(name=="--audio-out" && !audio_path) audio_path=argv[option+1];
            else if(name=="--audio-frames" && !audio_frames) audio_frames=argv[option+1];
            else if(name=="--audio-profile" && !audio_profile) audio_profile=argv[option+1];
            else if(name=="--audio-rate" && !audio_rate) audio_rate=argv[option+1];
            else if(name=="--audio-timing" && !audio_timing) audio_timing=argv[option+1];
            else if(name=="--dev-port" && !dev_port) dev_port=argv[option+1];
            else if(name=="--dev-start-paused" && !dev_start_paused) dev_start_paused=argv[option+1];
            else if(name=="--dev-memory-write" && !dev_memory_write) dev_memory_write=argv[option+1];
            else if(name=="--dev-reference" && !dev_reference) dev_reference=argv[option+1];
            else if(name=="--dev-branches" && !dev_branches) dev_branches=argv[option+1];
            else if(name=="--recorder-profile" && !recorder_profile) recorder_profile=argv[option+1];
            else if(name=="--firmware-services" && !firmware_services_arg) firmware_services_arg=argv[option+1];
            else if(name=="--firmware-verify" && !firmware_verify_path) firmware_verify_path=argv[option+1];
            else if(name=="--code-capture" && !code_capture_path) code_capture_path=argv[option+1];
            else if(name=="--bus-trace" && !bus_trace_path) bus_trace_path=argv[option+1];
            else if(name=="--bus-trace-calls" && !bus_trace_calls) bus_trace_calls=argv[option+1];
            else if(name=="--disc-origin" && !disc_origin_arg) disc_origin_arg=argv[option+1];
            else if(name=="--bus-trace-events" && !bus_trace_events) bus_trace_events=argv[option+1];
            else if(name=="--bus-trace-context" && !bus_trace_context) bus_trace_context=argv[option+1];
            else if(name=="--bus-trace-source" && !bus_trace_source) bus_trace_source=argv[option+1];
            else if(name=="--bus-trace-revision" && !bus_trace_revision) bus_trace_revision=argv[option+1];
            else if(name=="--capture-limit" && !capture_limit) capture_limit=argv[option+1];
            else if(name=="--capture-profile" && !capture_profile) capture_profile=argv[option+1];
            else if(name=="--code-capture-start-frame" && !capture_start_frame) capture_start_frame=argv[option+1];
            else if(name=="--wall-seconds" && !wall_seconds) wall_seconds=argv[option+1];
#ifdef PCE_DESKTOP
            else if(name=="--window-scale" && !window_scale) window_scale=argv[option+1];
            else if(name=="--display-mode" && !display_mode) display_mode=argv[option+1];
            else if(name=="--display-filter" && !display_filter) display_filter=argv[option+1];
            else if(name=="--display-shader" && !display_shader) display_shader=argv[option+1];
            else if(name=="--display-softness" && !display_softness) display_softness=argv[option+1];
            else if(name=="--display-persistence" && !display_persistence) display_persistence=argv[option+1];
            else if(name=="--input-profile" && !input_profile) input_profile=argv[option+1];
            else if(name=="--shader-scanline" && !shader_controls[0]) shader_controls[0]=argv[option+1];
            else if(name=="--shader-mask" && !shader_controls[1]) shader_controls[1]=argv[option+1];
            else if(name=="--shader-grid" && !shader_controls[2]) shader_controls[2]=argv[option+1];
            else if(name=="--shader-vignette" && !shader_controls[3]) shader_controls[3]=argv[option+1];
            else if(name=="--shader-brightness" && !shader_controls[4]) shader_controls[4]=argv[option+1];
            else if(name=="--shader-saturation" && !shader_controls[5]) shader_controls[5]=argv[option+1];
            else if(name=="--shader-dedither" && !shader_controls[6]) shader_controls[6]=argv[option+1];
#ifdef PCE_PORT_RENDERER
            else if(name=="--port-view" && !port_view_arg) port_view_arg=argv[option+1];
            else if(name=="--port-setting") port_settings.add_setting(argv[option+1]);
            else if(name=="--port-file") port_settings.add_file(argv[option+1]);
#endif
            else if(name=="--fullscreen" && !fullscreen) fullscreen=argv[option+1];
            else if(name=="--unthrottled" && !unthrottled) unthrottled=argv[option+1];
            else if(name=="--vsync" && !vsync_arg) vsync_arg=argv[option+1];
            else if(name=="--present-rate" && !present_rate_arg) present_rate_arg=argv[option+1];
            else if(name=="--hidden" && !hidden) hidden=argv[option+1];
            else if(name=="--window-capture" && !capture_path) capture_path=argv[option+1];

#endif
            else if(name=="--cd-unknown-status" && !unknown_status) unknown_status=argv[option+1];
            else if(name=="--cd-timing" && !cd_timing) cd_timing=argv[option+1];
            else if(name=="--cd-subchannel" && !cd_subchannel) cd_subchannel=argv[option+1];
            else if(name=="--input-script" && !input_path) input_path=argv[option+1];
            else if(name=="--bios" && !bios_path) bios_path=argv[option+1];
            else if(name=="--card-data" && !card_data_path) card_data_path=argv[option+1];
            else if(name=="--boot-state-out" && !boot_state_out) boot_state_out=argv[option+1];
            else if(name=="--bram" && !bram_path) bram_path=argv[option+1];
            else if(name=="--bram-out" && !bram_out_path) bram_out_path=argv[option+1];
            else if(name=="--toc" && !toc_path) toc_path=argv[option+1];
            else if(name=="--frame-out" && !frame_path) frame_path=argv[option+1];
            else if(name=="--disc" && !disc_path) disc_path=argv[option+1];
            else if(name=="--libchdr" && !chdr_path) chdr_path=argv[option+1];
            else if(name=="--rom-header" && !rom_header) rom_header=argv[option+1];
            else if(name=="--rom-encoding" && !rom_encoding) rom_encoding=argv[option+1];
            else if(name=="--arcade-card" && !arcade_card) arcade_card=argv[option+1];
            else if(name=="--joypad" && !pad_type) pad_type=argv[option+1];
            else if(name=="--joypad-region" && !pad_region) pad_region=argv[option+1];
            else if(name=="--multitap" && !pad_tap) pad_tap=argv[option+1];
            else if(name=="--buttons" && !pad_buttons) pad_buttons=argv[option+1];
            else if(name=="--cheat") cheats.add(pce::parse_cheat(argv[option+1]));
            else throw pce::Fault("unknown or duplicate optional argument");
        }
        const auto native_span_limit=native_span_option ? number(native_span_option):1;
        if(disc_origin_arg && std::string(disc_origin_arg)!="on" && std::string(disc_origin_arg)!="off")
            throw pce::Fault("--disc-origin requires on or off");
        const bool disc_origin_enabled=disc_origin_arg && std::string(disc_origin_arg)=="on";
        const pce::TitleAdapterSpec* title_spec=nullptr;
#ifdef PCE_TITLE_ADAPTER
        title_spec=pce::consumer_title_adapter();
        if(!title_spec)throw pce::Fault("compiled title-adapter binding is missing");
#endif
        if(!title_spec && (title_mode || title_settings || title_audit_path))
            throw pce::Fault("title-adapter options require a compiled consumer adapter");
        pce::TitleAdapterRuntime title_adapter(title_spec,title_mode ? title_mode:"pristine",title_settings ? title_settings:"");
#ifdef PCE_TITLE_ADAPTER
        // Mode is immutable, including across checkpoint restoration. Keep its
        // out-of-line query outside the per-instruction boundary callbacks.
        const bool title_adapter_enabled=title_adapter.enabled();
#else
        constexpr bool title_adapter_enabled=false;
#endif
        if(title_adapter.compiled() && checkpoint_continuation)
            throw pce::Fault("title-adapter packages do not support cross-module checkpoint continuation in v1");
        if(title_adapter_enabled && (code_capture_path || bus_trace_path || disc_origin_enabled))
            throw pce::Fault("enhanced execution cannot produce original-program code captures, bus traces or disc-origin discovery");
        if(title_audit_path && !title_adapter_enabled)throw pce::Fault("title-adapter audit requires enhanced mode");
        const bool checkpoint_bram_diagnostic=checkpoint_bram_export || checkpoint_bram_sha || checkpoint_bram_output;
        const bool checkpoint_report_diagnostic=checkpoint_report || checkpoint_report_sha;
        if(checkpoint_report_diagnostic) {
            if(!checkpoint_report || !checkpoint_report_sha || !checkpoint_directory || !checkpoint_context ||
               !dev_port || !dev_start_paused || std::string(dev_start_paused)!="on" ||
               !pce::checkpoint_hex_identity(checkpoint_report_sha))
                throw pce::Fault("offline checkpoint report requires the complete source recipe and exact SHA256");
            if(checkpoint_bram_diagnostic || checkpoint_load || checkpoint_continuation || checkpoint_continuation_sha ||
               checkpoint_inspect || bram_out_path || frame_path || audio_path || code_capture_path || bus_trace_path ||
#ifdef PCE_DESKTOP
               capture_path ||
#endif
               title_audit_path || disc_origin_enabled || (dev_memory_write && std::string(dev_memory_write)!="off"))
                throw pce::Fault("offline checkpoint report excludes live restore, outputs, observers and writes");
        }
        if(checkpoint_bram_diagnostic) {
            if(!checkpoint_bram_export || !checkpoint_bram_sha || !checkpoint_bram_output ||
               !checkpoint_directory || !checkpoint_context || !dev_port || !dev_start_paused ||
               std::string(dev_start_paused)!="on" || !pce::checkpoint_hex_identity(checkpoint_bram_sha))
                throw pce::Fault("offline checkpoint BRAM export requires a complete source checkpoint recipe and exact SHA256");
            if(checkpoint_load || checkpoint_continuation || checkpoint_continuation_sha || checkpoint_inspect ||
               bram_out_path || frame_path || audio_path || code_capture_path || bus_trace_path ||
#ifdef PCE_DESKTOP
               capture_path ||
#endif
               title_audit_path || disc_origin_enabled || title_adapter.compiled() ||
               (dev_memory_write && std::string(dev_memory_write)!="off"))
                throw pce::Fault("offline checkpoint BRAM export excludes live restore, outputs, observers, writes and adapters");
            const auto out=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(checkpoint_bram_output)));
            pce::validate_bram_output(out);
            auto parent=std::filesystem::absolute(out).parent_path();
            for(;;) {
                const auto st=std::filesystem::symlink_status(parent);
                if(!std::filesystem::is_directory(st) || std::filesystem::is_symlink(st))
                    throw pce::Fault("diagnostic BRAM output parents must be ordinary directories");
#ifdef _WIN32
                const auto attributes=GetFileAttributesW(parent.c_str());
                if(attributes==INVALID_FILE_ATTRIBUTES || (attributes&FILE_ATTRIBUTE_REPARSE_POINT))
                    throw pce::Fault("diagnostic BRAM output parents cannot be reparse points");
#endif
                const auto next=parent.parent_path();if(next==parent || next.empty())break;parent=next;
            }
        }
        if(title_audit_path) {
            const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(title_audit_path)));
            if(!std::filesystem::is_directory(path.parent_path().empty()?std::filesystem::path("."):path.parent_path()) ||
               std::filesystem::is_symlink(path) || std::filesystem::exists(path))
                throw pce::Fault("title-adapter audit requires a new ordinary output file");
            for(const auto* other:{frame_path,code_capture_path,bus_trace_path,audio_path,bram_out_path,
                bios_path,card_data_path,bram_path,toc_path,disc_path,chdr_path,input_path,payload_path,cartridge_path,
#ifdef PCE_DESKTOP
                capture_path,input_profile,
#endif
                checkpoint_continuation})
                if(other && same_path(path,std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(other)))))
                    throw pce::Fault("title-adapter audit aliases another input or output");
        }
        if(disc_origin_enabled && native_span_limit!=1)
            throw pce::Fault("disc-origin tracking requires scalar native span 1");
        if(!native_span_limit || native_span_limit>pce::NativeSpan::maximum)
            throw pce::Fault("--native-span requires 1..256");
        const auto trace_calls=bus_trace_calls ? number(bus_trace_calls):256;
        const auto trace_events=bus_trace_events ? number(bus_trace_events):60000;
        if(bus_trace_path) {
#ifndef PCE_BUS_TRACE_FETCH_SEPARATE
            throw pce::Fault("bus tracing requires a regenerated module with the separate-v1 code-fetch capability");
#endif
            if(native_span_limit!=1)throw pce::Fault("bus tracing requires explicit scalar native span 1");
            if(!trace_calls || trace_calls>10000 || !trace_events || trace_events>60000)
                throw pce::Fault("bus tracing requires 1..10000 calls and 1..60000 events");
            if(!bus_trace_context || !bus_trace_source || !bus_trace_revision ||
               !pce::checkpoint_hex_identity(bus_trace_context) || !pce::checkpoint_hex_identity(bus_trace_source) ||
               std::string(bus_trace_revision).size()!=40 ||
               !std::all_of(bus_trace_revision,bus_trace_revision+40,[](char c){return (c>='0'&&c<='9')||(c>='a'&&c<='f');}))
                throw pce::Fault("bus tracing requires reviewed context/source SHA256 and full Git revision");
        } else if(bus_trace_calls || bus_trace_events || bus_trace_context || bus_trace_source || bus_trace_revision)
            throw pce::Fault("bus trace options require --bus-trace");
#ifdef PCE_NATIVE_SPAN
        constexpr bool native_span_supported=true;
#else
        constexpr bool native_span_supported=false;
        if(native_span_limit>1) throw pce::Fault("--native-span > 1 requires an opted-in generated module");
#endif
        if(!hucard_boot && (rom_header || rom_encoding))
            throw pce::Fault("ROM header/encoding options require --hucard-reset");
        if(arcade_card && (!system_card_boot || system_card!=pce::SystemCardProfile::super ||
                           std::string(arcade_card)!="duo"))
            throw pce::Fault("--arcade-card duo requires explicit Super System Card reset boot");
        if(rom_header && std::string(rom_header)!="none" && std::string(rom_header)!="copier512")
            throw pce::Fault("--rom-header requires none or copier512");
        if(rom_encoding && std::string(rom_encoding)!="linear" && std::string(rom_encoding)!="bit-reversed")
            throw pce::Fault("--rom-encoding requires linear or bit-reversed");
        if(hucard_boot && (bios_path || bram_path || bram_out_path || toc_path || disc_path || chdr_path ||
           (unknown_status && std::string(unknown_status)!="fault") ||
           (cd_timing && std::string(cd_timing)!="fixed") ||
           (cd_subchannel && std::string(cd_subchannel)!="synthesized")))
            throw pce::Fault("Base HuCard reset does not accept CD, firmware or BRAM inputs/profiles");
        if(bram_out_path) {
            const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(bram_out_path)));
            pce::validate_bram_output(path);
            for(const auto* other:{frame_path,code_capture_path,bus_trace_path,audio_path,
#ifdef PCE_DESKTOP
                capture_path,
#endif
                bios_path,card_data_path,bram_path,toc_path,disc_path,chdr_path,input_path,payload_path,cartridge_path}) {
                if(other && same_path(path,std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(other)))))
                    throw pce::Fault("BRAM export aliases another input or output");
            }
        }
        if(frame_path && std::filesystem::exists(std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(frame_path))))) throw pce::Fault("snapshot output exists; choose a new output path");
        if(audio_mode && std::string(audio_mode)!="on" && std::string(audio_mode)!="off")throw pce::Fault("--audio-output requires on or off");
        const bool audio_enabled=audio_mode ? std::string(audio_mode)=="on":
#ifdef PCE_DESKTOP
            true;
#else
            audio_path!=nullptr;
#endif
        if(audio_profile && std::string(audio_profile)!="raw" && std::string(audio_profile)!="filtered")
            throw pce::Fault("--audio-profile requires raw or filtered");
        const auto profile=audio_profile && std::string(audio_profile)=="filtered" ? pce::AudioProfile::filtered:pce::AudioProfile::raw;
        if(audio_rate && std::string(audio_rate)!="44100" && std::string(audio_rate)!="48000")
            throw pce::Fault("--audio-rate requires 44100 or 48000");
        const unsigned output_rate=audio_rate && std::string(audio_rate)=="48000" ? 48000:44100;
        if(audio_timing && std::string(audio_timing)!="gear" && std::string(audio_timing)!="legacy")
            throw pce::Fault("--audio-timing requires gear or legacy");
        const auto timing=audio_timing && std::string(audio_timing)=="legacy" ? pce::AudioTiming::legacy:pce::AudioTiming::gear;
        if((audio_profile || audio_rate || audio_timing) && !audio_enabled)throw pce::Fault("--audio-profile, --audio-rate and --audio-timing require enabled audio");
        if(profile==pce::AudioProfile::raw && output_rate!=44100)throw pce::Fault("raw audio requires 44100 Hz");
        if(audio_frames && !audio_path)throw pce::Fault("--audio-frames requires --audio-out");
        const auto capture_frames=audio_frames ? number(audio_frames):output_rate*30;
        if(audio_path && (!audio_enabled || capture_frames<1 || capture_frames>output_rate*120))throw pce::Fault("WAV capture requires enabled audio and 1..120 seconds of output frames");
        if(audio_path) {
            const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(audio_path)));
            if(std::filesystem::exists(path) || std::filesystem::is_symlink(path))throw pce::Fault("WAV capture exists; choose a new file");
            for(const auto* other:{frame_path,code_capture_path,bus_trace_path,
#ifdef PCE_DESKTOP
                capture_path,
#endif
                bios_path,card_data_path,bram_path,toc_path,disc_path,chdr_path,input_path,payload_path,cartridge_path}) {
                if(other && same_path(path,std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(other)))))throw pce::Fault("WAV capture aliases another input or output");
            }
        }
        if(unknown_status && std::string(unknown_status)!="fault" && std::string(unknown_status)!="gear-good" &&
           std::string(unknown_status)!="nec-invalid") throw pce::Fault("--cd-unknown-status requires fault, gear-good or nec-invalid");
        if(cd_timing && std::string(cd_timing)!="fixed" && std::string(cd_timing)!="gear-distance")
            throw pce::Fault("--cd-timing requires fixed or gear-distance");
        if(cd_subchannel && std::string(cd_subchannel)!="synthesized" && std::string(cd_subchannel)!="captured-q")
            throw pce::Fault("--cd-subchannel requires synthesized or captured-q");
        if(cd_subchannel && std::string(cd_subchannel)=="captured-q" && !disc_path)
            throw pce::Fault("--cd-subchannel captured-q requires an explicit disc provider");
        const std::string output_mode=video_mode ? video_mode:
#ifdef PCE_DESKTOP
            "continuous";
#else
            (dev_port ? "continuous":"snapshot");
#endif
        const auto network_port=dev_port ? number(dev_port):0;
        if(network_port>65535) throw pce::Fault("--dev-port requires 0..65535");
        if(dev_start_paused && (!dev_port || (std::string(dev_start_paused)!="on" && std::string(dev_start_paused)!="off"))) throw pce::Fault("--dev-start-paused requires --dev-port and on or off");
        if(dev_memory_write && (!dev_port || (std::string(dev_memory_write)!="on" && std::string(dev_memory_write)!="off"))) throw pce::Fault("--dev-memory-write requires --dev-port and on or off");
        const bool memory_write_enabled=dev_memory_write && std::string(dev_memory_write)=="on";
        if(dev_reference && std::string(dev_reference)!="on" && std::string(dev_reference)!="off")
            throw pce::Fault("--dev-reference requires on or off");
        const bool reference_enabled=dev_reference && std::string(dev_reference)=="on";
        if(dev_branches && std::string(dev_branches)!="on"&&std::string(dev_branches)!="off")
            throw pce::Fault("--dev-branches requires on or off");
        const bool branches_enabled=dev_branches&&std::string(dev_branches)=="on";
        if(branches_enabled && (!dev_port||!dev_start_paused||std::string(dev_start_paused)!="on"||
           !checkpoint_directory||output_mode!="continuous"||audio_path||bram_out_path||
           bus_trace_path||code_capture_path||disc_origin_enabled||title_adapter_enabled||checkpoint_inspect||
           checkpoint_report||checkpoint_bram_export))
            throw pce::Fault("branch evaluation requires paused continuous checkpoint TCP and excludes adapters, observers and output exports");
#ifdef PCE_DESKTOP
        if(branches_enabled)throw pce::Fault("branch evaluation is headless-only");
#endif
        if(recorder_profile&&std::string(recorder_profile)!="hardware"&&std::string(recorder_profile)!="pcehawk-2.3.1")
            throw pce::Fault("--recorder-profile requires hardware or pcehawk-2.3.1");
        const bool legacy_recorder=recorder_profile&&std::string(recorder_profile)=="pcehawk-2.3.1";
#ifndef PCE_RECORDER_PROFILE_MODULE_V1
        if(legacy_recorder)throw pce::Fault("PCEHawk recorder profile requires a regenerated recorder-capable native module");
#endif
        if(reference_enabled && (!dev_port || !dev_start_paused || std::string(dev_start_paused)!="on" || output_mode!="continuous" || bram_out_path))
            throw pce::Fault("--dev-reference on requires continuous paused TCP startup and excludes BRAM export");
        if(checkpoint_directory || checkpoint_context || checkpoint_load || checkpoint_continuation || checkpoint_continuation_sha || checkpoint_inspect) {
            if(checkpoint_inspect && (std::string(checkpoint_inspect)!="on" || !dev_start_paused || std::string(dev_start_paused)!="on"))
                throw pce::Fault("checkpoint inspection requires explicit on and paused startup");
            if((checkpoint_continuation || checkpoint_continuation_sha) &&
               (!checkpoint_continuation || !checkpoint_continuation_sha || !checkpoint_load ||
                !pce::checkpoint_hex_identity(checkpoint_continuation_sha)))
                throw pce::Fault("checkpoint continuation requires a reviewed permit digest and explicit startup checkpoint load");
            if(!checkpoint_directory || !checkpoint_context || !dev_port ||
               !pce::checkpoint_hex_identity(checkpoint_context))
                throw pce::Fault("checkpoints require --dev-port, --checkpoint-dir and a reviewed --checkpoint-context SHA256");
            if(checkpoint_load && (!dev_start_paused || std::string(dev_start_paused)!="on" || bram_out_path))
                throw pce::Fault("checkpoint load requires start-paused and excludes BRAM export");
        }
        std::uint64_t memory_write_requests=0, memory_bytes_changed=0;
        if(dev_port && output_mode!="continuous") throw pce::Fault("development server requires continuous video output");
        const auto wall_limit=wall_seconds ? number(wall_seconds):0;
        // A caller may opt into a longer finite diagnostic session. Omitting
        // the flag retains the raw host's existing disabled wall-timer policy.
        if(wall_seconds && (wall_limit<1 || wall_limit>86400)) throw pce::Fault("--wall-seconds requires 1..86400");
        if(output_mode!="snapshot" && output_mode!="continuous") throw pce::Fault("--video-output requires snapshot or continuous");
        if(vdc_access && std::string(vdc_access)!="queued" && std::string(vdc_access)!="immediate")
            throw pce::Fault("--vdc-access requires queued or immediate");
#ifdef PCE_DESKTOP
        if(output_mode!="continuous") throw pce::Fault("desktop requires continuous video output");
        const auto scale=window_scale ? number(window_scale):3;
        if(scale<1 || scale>6) throw pce::Fault("--window-scale requires 1..6");
        for(const auto* toggle:{unthrottled,hidden,fullscreen,vsync_arg})
            if(toggle && std::string(toggle)!="on" && std::string(toggle)!="off") throw pce::Fault("desktop toggle requires on or off");
        const std::string mode=display_mode ? display_mode:"integer";
        auto presentation=pce::DisplayMode::integer;
        if(mode=="square")presentation=pce::DisplayMode::square;
        else if(mode=="4:3")presentation=pce::DisplayMode::four_three;
        else if(mode=="16:9")presentation=pce::DisplayMode::sixteen_nine;
        else if(mode!="integer")throw pce::Fault("--display-mode requires integer, square, 4:3 or 16:9");
#ifdef PCE_PORT_RENDERER
        const std::string view_name=port_view_arg ? port_view_arg:"guest";
        std::optional<pce::PortView> port_view;
        if(view_name=="4:3")port_view=pce::PortView::four_three;
        else if(view_name=="16:9")port_view=pce::PortView::sixteen_nine;
        else if(view_name=="21:9")port_view=pce::PortView::twenty_one_nine;
        else if(view_name=="auto")port_view=pce::PortView::adaptive;
        else if(view_name!="guest")throw pce::Fault("--port-view requires guest, 4:3, 16:9, 21:9 or auto");
        if(port_view && !display_mode)presentation=pce::DisplayMode::square;
        if(!port_view && !port_settings.empty())throw pce::Fault("--port-setting and --port-file require --port-view other than guest");
        if(!port_settings.empty()) {
            std::cerr<<"Port renderer settings:";
            for(const auto& [setting,value]:port_settings.values)std::cerr<<' '<<setting<<'='<<value;
            for(const auto& entry:port_settings.files)std::cerr<<' '<<entry.first<<"=<file>";
            std::cerr<<std::endl;
        }
#endif
        const std::string filter=display_filter ? display_filter:"nearest";
        if(filter!="nearest" && filter!="linear")throw pce::Fault("--display-filter requires nearest or linear");
        const std::string effect=display_shader ? display_shader:"off";
        auto shader=pce::DisplayShader::off;
        if(effect=="sharp")shader=pce::DisplayShader::sharp;
        else if(effect=="crt")shader=pce::DisplayShader::crt;
        else if(effect=="smooth")shader=pce::DisplayShader::smooth;
        else if(effect=="lcd")shader=pce::DisplayShader::lcd;
        else if(effect=="mono")shader=pce::DisplayShader::mono;
        else if(effect=="crt-mask")shader=pce::DisplayShader::crt_mask;
        else if(effect!="off")throw pce::Fault("--display-shader requires off, sharp, crt, smooth, lcd, mono or crt-mask");
        pce::ShaderParameters shader_parameters;
        pce::PresentationEffectSettings effect_settings;
        if(display_softness) {
            const auto value=number(display_softness);
            if(value>100)throw pce::Fault("display softness percentage out of range");
            effect_settings.softness=static_cast<unsigned>(value);
        }
        if(display_persistence) {
            const auto value=number(display_persistence);
            if(value>100)throw pce::Fault("display persistence percentage out of range");
            effect_settings.persistence=static_cast<unsigned>(value);
        }
        const std::array<unsigned*,7> shader_values{&shader_parameters.scanline,&shader_parameters.mask,
            &shader_parameters.grid,&shader_parameters.vignette,&shader_parameters.brightness,&shader_parameters.saturation,
            &shader_parameters.dedither};
        for(unsigned n=0;n<shader_controls.size();++n)if(shader_controls[n]) {
            const auto value=number(shader_controls[n]);
            if(value>(n<4 || n==6 ? 100u:200u))throw pce::Fault("shader percentage out of range");
            *shader_values[n]=static_cast<unsigned>(value);
        }
        const bool fast_forward=unthrottled && std::string(unthrottled)=="on";
        const std::string present_rate=present_rate_arg ? present_rate_arg:"guest";
        if(present_rate!="guest" && present_rate!="display")throw pce::Fault("--present-rate requires guest or display");
        const bool display_paced=present_rate=="display";
#ifdef PCE_PORT_RENDERER
        if(display_paced && (!port_view_arg || std::string(port_view_arg)=="guest"))
            throw pce::Fault("--present-rate display requires --port-view other than guest");
#else
        if(display_paced)throw pce::Fault("--present-rate display requires a port renderer build");
#endif
        if(display_paced && fast_forward)throw pce::Fault("--present-rate display requires pacing (not --unthrottled on)");
        if(capture_path && std::filesystem::exists(std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(capture_path))))) throw pce::Fault("desktop capture output exists; choose a new output path");
        if(capture_path && frame_path && same_path(
           std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(capture_path))),
           std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(frame_path)))))
            throw pce::Fault("frame and desktop captures require different output paths");
#endif
        const auto observation_limit=capture_limit ? number(capture_limit):16384;
        const auto observation_start=capture_start_frame ? number(capture_start_frame):0;
        if(capture_start_frame && (!code_capture_path || output_mode!="continuous"))
            throw pce::Fault("--code-capture-start-frame requires --code-capture and continuous video");
        if(capture_limit && !code_capture_path) throw pce::Fault("--capture-limit requires --code-capture");
        if(capture_profile && !code_capture_path)throw pce::Fault("--capture-profile requires --code-capture");
        if(capture_profile && std::string(capture_profile)!="legacy" && std::string(capture_profile)!="extended")
            throw pce::Fault("--capture-profile requires legacy or extended");
        const bool extended_capture=capture_profile && std::string(capture_profile)=="extended";
        if(observation_limit<1 || observation_limit>(extended_capture ? 1048576U:65536U))
            throw pce::Fault(extended_capture ? "--capture-limit requires 1..1048576 for extended":
                                               "--capture-limit requires 1..65536 for legacy");
        if(code_capture_path) {
            const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(code_capture_path)));
            if(std::filesystem::exists(path) || std::filesystem::is_symlink(path)) throw pce::Fault("code capture exists; choose a new output file");
            for(const auto* other:{frame_path,
#ifdef PCE_DESKTOP
                capture_path,
#endif
                bios_path,card_data_path,bram_path,toc_path,disc_path,chdr_path,input_path,payload_path,cartridge_path}) {
                if(other && same_path(path,std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(other)))))
                    throw pce::Fault("code capture aliases another input or output");
            }
        }
        if(bus_trace_path) {
            const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(bus_trace_path)));
            if(std::filesystem::exists(path) || std::filesystem::is_symlink(path))throw pce::Fault("bus trace exists; choose a new output file");
            for(const auto* other:{frame_path,code_capture_path,audio_path,bram_out_path,
#ifdef PCE_DESKTOP
                capture_path,
#endif
                bios_path,card_data_path,bram_path,toc_path,disc_path,chdr_path,input_path,payload_path,cartridge_path})
                if(other && same_path(path,std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(other)))))
                    throw pce::Fault("bus trace aliases another input or output");
        }
        const auto input_events=input_path ? pce::read_input_script(input_path) : std::vector<pce::InputEvent>{};
        std::size_t input_applied=0;
        if(chdr_path && !disc_path) throw pce::Fault("--libchdr requires --disc");
        const unsigned buttons=pad_type ? static_cast<unsigned>(number(pad_type)):2;
        if(pad_type && std::string(pad_type)!="2" && std::string(pad_type)!="6") throw pce::Fault("--joypad requires 2 or 6");
        const std::string region=pad_region ? pad_region:"usa";
        if(region!="usa" && region!="japan") throw pce::Fault("--joypad-region requires usa or japan");
        const std::string tap=pad_tap ? pad_tap:"off";
        if(tap!="off" && tap!="on") throw pce::Fault("--multitap requires off or on");
        if(legacy_recorder&&(!hucard_boot||!input_path||output_mode!="continuous"||
           !vdc_access||std::string(vdc_access)!="immediate"||buttons!=2||tap!="on"))
            throw pce::Fault("PCEHawk recorder profile requires HuCard reset, input script, continuous video, immediate VDC, two-button pads and multitap on");
        std::array<unsigned,5> pressed{};
        if(pad_buttons) {
            const std::string values=pad_buttons;
            if(values.empty() || values.back()==',') throw pce::Fault("--buttons requires one to five 12-bit masks");
            std::stringstream masks(values); std::string mask; unsigned slot=0;
            while(std::getline(masks,mask,',')) {
                const auto value=number(mask.c_str());
                if(slot==5 || value>0xFFF) throw pce::Fault("--buttons requires one to five 12-bit masks");
                pressed[slot++]=static_cast<unsigned>(value);
            }
        }
        const auto initial_pressed=pressed;
        if(legacy_recorder) {
            if(pressed[0]>255)throw pce::Fault("PCEHawk recorder profile requires standard two-button P1 masks");
            for(unsigned slot=1;slot<5;++slot)if(pressed[slot])
                throw pce::Fault("PCEHawk recorder profile requires unplugged P2 through P5");
            for(const auto& event:input_events) {
                if(event.buttons[0]>255)throw pce::Fault("PCEHawk recorder script contains nonstandard P1 input");
                for(unsigned slot=1;slot<5;++slot)if(event.buttons[slot])
                    throw pce::Fault("PCEHawk recorder script requires unplugged P2 through P5");
            }
        }
        const auto load=reset_boot ? 0:number(argv[2]), pc=reset_boot ? 0:number(argv[3]);
        const auto max_steps=number(argv[reset_boot ? 4:5]), tick_allowance=number(argv[reset_boot ? 5:6]);
        auto deadline=tick_allowance;
        if(load>=0x200000 || pc>0xFFFF || !max_steps || max_steps>20000000000ULL) throw pce::Fault("load/PC/step limit out of range");
        const std::string tier=argv[reset_boot ? 6:7];
        if(tier!="native" && tier!="hybrid") throw pce::Fault("tier must be native or hybrid");
        pce::Cpu s;
        std::vector<std::uint8_t> payload;
        if(!reset_boot) {
            s.pc=static_cast<std::uint16_t>(pc);
            std::stringstream mprs(argv[4]); std::string item; unsigned index=0;
            while(std::getline(mprs,item,',')) {
                auto value=number(item.c_str());
                if(index>=8 || value>255) throw pce::Fault("MPR must have eight bytes");
                s.mpr[index++]=static_cast<std::uint8_t>(value);
            }
            if(index!=8) throw pce::Fault("MPR must have eight bytes");
            std::ifstream stream(std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(payload_path))),std::ios::binary|std::ios::ate);
            if(!stream) throw pce::Fault("cannot open input");
            const auto length=stream.tellg();
            if(length<=0 || static_cast<std::uint64_t>(length)>0x200000-load) throw pce::Fault("input exceeds physical address space");
            payload.resize(static_cast<std::size_t>(length));
            stream.seekg(0); stream.read(reinterpret_cast<char*>(payload.data()),length);
            if(!stream) throw pce::Fault("short input read");
        }
        pce::Bus bus;
        std::size_t hucard_rom_bytes=0;
        if(hucard_boot) {
            const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(cartridge_path)));
            std::ifstream cartridge(path,std::ios::binary|std::ios::ate);
            if(!cartridge) throw pce::Fault("cannot open HuCard ROM");
            const auto length=cartridge.tellg();
            const std::uint64_t maximum=hucard_profile==pce::HuCardProfile::sf2 ? 0x280000:0x100000;
            if(length<=0 || static_cast<std::uint64_t>(length)>maximum+512)
                throw pce::Fault("HuCard input exceeds the bounded raw ROM size");
            std::vector<std::uint8_t> raw(static_cast<std::size_t>(length));
            cartridge.seekg(0);cartridge.read(reinterpret_cast<char*>(raw.data()),length);
            if(!cartridge || cartridge.peek()!=std::ifstream::traits_type::eof())
                throw pce::Fault("HuCard input changed size during read");
            const auto decoded=pce::decode_hucard(raw,
                rom_header && std::string(rom_header)=="copier512" ? pce::HuCardHeader::copier512:pce::HuCardHeader::none,
                rom_encoding && std::string(rom_encoding)=="bit-reversed" ? pce::HuCardEncoding::bit_reversed:pce::HuCardEncoding::linear,hucard_profile);
            hucard_rom_bytes=decoded.rom.size();
            bus.configure_hucard(hucard_profile,decoded.rom);
            if(output_mode=="continuous")bus.enable_continuous_video();else bus.enable_video();
            bus.enable_interrupts();bus.enable_psg();
        }
        std::string boot_card_data_sha256;  // For --boot-state-out: the card data this BIOS gives.
        if(bios_path) {
            std::ifstream firmware(std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(bios_path))),std::ios::binary|std::ios::ate);
            if(!firmware) throw pce::Fault("cannot open System Card ROM");
            if(firmware.tellg()!=262144) throw pce::Fault("System Card ROM must be a raw 256 KiB image");
            std::vector<std::uint8_t> rom(262144);
            firmware.seekg(0); firmware.read(reinterpret_cast<char*>(rom.data()),static_cast<std::streamsize>(rom.size()));
            if(!firmware) throw pce::Fault("short System Card ROM read");
            if(boot_state_out) boot_card_data_sha256=pce::card_data_sha256(rom);
            if(system_card_boot) {
                bus.configure_system_card(system_card,rom);
                if(arcade_card) bus.configure_arcade_card_duo();
            }
            else {
                for(unsigned bank=0; bank<32; ++bank) bus.kind[bank]=pce::BankKind::rom;
                bus.load(0,rom.data(),rom.size());
            }
            bus.enable_cd_transport();
            if(output_mode=="continuous") bus.enable_continuous_video(); else bus.enable_video();
            bus.enable_interrupts();
            bus.enable_psg();
            bus.enable_adpcm();
        } else if(card_data_path) {
            // The card's data banks in place of the BIOS (#129); see load_card_data.
            const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(card_data_path)));
            std::ifstream file(path,std::ios::binary|std::ios::ate);
            if(!file) throw pce::Fault("cannot open card data");
            std::vector<std::uint8_t> data(static_cast<std::size_t>(file.tellg()));
            file.seekg(0);file.read(reinterpret_cast<char*>(data.data()),static_cast<std::streamsize>(data.size()));
            if(!file) throw pce::Fault("short card data read");
            if(card_boot) {  // The card's machine; its banks then take the card data.
                std::vector<std::uint8_t> absent(262144,0);
                bus.configure_system_card(system_card,absent);
            }
            pce::load_card_data(bus,data);
            bus.enable_cd_transport();
            if(output_mode=="continuous") bus.enable_continuous_video(); else bus.enable_video();
            bus.enable_interrupts();
            bus.enable_psg();
            bus.enable_adpcm();
        }
        if(output_mode=="continuous" && !bios_path && !card_data_path && !hucard_boot) bus.enable_continuous_video();
        if(unknown_status && std::string(unknown_status)!="fault") {
            if(!bus.cd.scsi.enabled) bus.enable_cd_transport();
            bus.cd.unknown_policy=std::string(unknown_status)=="gear-good" ?
                pce::CdUnknownPolicy::gear_good:pce::CdUnknownPolicy::nec_invalid;
        }
        if(toc_path) {
            if(!bus.cd.scsi.enabled) bus.enable_cd_transport();
            bus.cd.set_toc(pce::read_toc(toc_path));
        }
        if(cd_timing && std::string(cd_timing)=="gear-distance") {
            if(!bus.cd.scsi.enabled) bus.enable_cd_transport();
            bus.cd.timing_profile=pce::CdTimingProfile::gear_distance;
        }
        if(disc_path) {
            if(!bus.cd.scsi.enabled) bus.enable_cd_transport();
            bus.cd.set_sector_provider(pce::open_sector_provider(disc_path,chdr_path ? chdr_path:""));
        }
        if(cd_subchannel) bus.cd.set_subchannel_profile(std::string(cd_subchannel)=="captured-q" ?
            pce::CdSubchannelProfile::captured_q:pce::CdSubchannelProfile::synthesized);
        std::optional<std::array<std::uint8_t,2048>> initial_bram;
        if(bram_path) {
            const auto path=std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(bram_path)));
            std::ifstream bram(path,std::ios::binary|std::ios::ate);
            if(!bram) throw pce::Fault("cannot open initial BRAM image");
            if(bram.tellg()!=2048) throw pce::Fault("initial BRAM image must be exactly 2048 raw bytes");
            auto& initial=initial_bram.emplace();
            bram.seekg(0); bram.read(reinterpret_cast<char*>(initial.data()),static_cast<std::streamsize>(initial.size()));
            if(!bram) throw pce::Fault("short initial BRAM image read");
            if(bram.peek()!=std::ifstream::traits_type::eof()) throw pce::Fault("initial BRAM image changed size while reading");
            if(!bus.cd.enabled) bus.enable_cd_control();
            bus.load(0xF7u<<13,initial.data(),initial.size());
        }
        if(bram_out_path && !bus.cd.enabled)
            throw pce::Fault("BRAM export requires an already enabled CD backup-memory device");
        if(vdc_access && !bus.vdc.raster.enabled)
            throw pce::Fault("--vdc-access requires an enabled clocked VDC profile");
        if(bus.vdc.raster.enabled)
            bus.vdc.queued_cpu_accesses=!(vdc_access && std::string(vdc_access)=="immediate");
        if(hucard_boot || bios_path || card_data_path || bram_path || toc_path || disc_path || pad_type || pad_region || pad_tap || pad_buttons || input_path || output_mode=="continuous") {
            bus.enable_joypad(region=="japan",bus.cd.enabled);
            bus.joypad.set_multitap(tap=="on");
            for(unsigned slot=0;slot<5;++slot) {
                bus.joypad.set_type(slot,buttons); bus.joypad.set_pressed(slot,pressed[slot]);
            }
        }
        if(card_boot) {
            const auto boot=pce::read_boot_state(boot_state_path);
            if(boot.header.card_data_sha256!=pce::image_sha256(card_data_path))
                throw pce::Fault("card data is not the one this boot state's BIOS gives");
            if(boot.header.disc_sha256!=(disc_path ? pce::image_sha256(disc_path):std::string()))
                throw pce::Fault("disc is not the one this boot state booted");
            bus.set_recorder_profile(pce::RecorderProfile::hardware);  // Before the restored clocks run.
            // Audio output is configuration the restore validates against the
            // captured machine, and it must be enabled before guest clocks run (#140).
            if(audio_enabled)bus.enable_audio_output(profile,output_rate,timing);
            pce::restore_boot_state(bus,s,boot.core);
            // The boot state carries the BRAM the card left at handoff (the
            // capture refuses --bram, so never a player's save). A loaded save
            // replaces it, as it would have been in BRAM from power-on.
            if(initial_bram) bus.load(0xF7u<<13,initial_bram->data(),initial_bram->size());
        } else if(reset_boot) bus.power_on_cpu(s);
        else {
            for(unsigned bank=0x80; bank<=0x87; ++bank) bus.kind[bank]=pce::BankKind::ram;
            bus.kind[0xF8]=pce::BankKind::ram; bus.kind[0xFF]=pce::BankKind::io;
            bus.enable_work_ram_mirrors();
            for(std::size_t bank=load>>13; bank<=(load+payload.size()-1)>>13; ++bank) {
                if(bus.kind[bank]!=pce::BankKind::ram) throw pce::Fault("payload must reside in standard CD RAM or work RAM");
            }
            bus.load(static_cast<std::uint32_t>(load),payload.data(),payload.size());
        }
        const auto initial_cpu=s;
        if(!cheats.empty()) {
            // Cheats change guest RAM: never inside observers or evidence tools.
            if(code_capture_path || bus_trace_path || firmware_verify_path || disc_origin_enabled || reference_enabled ||
               boot_state_out || checkpoint_report || checkpoint_bram_export || title_audit_path)
                throw pce::Fault("cheats exclude captures, traces, verification, reference, boot-state capture and offline diagnostics");
            if(output_mode!="continuous")
                throw pce::Fault("cheats are written between completed frames: they require --video-output continuous");
            cheats.bind(bus);
        }
        std::uint64_t cheat_frame=bus.vdc.video.sequence();
        // Guest work retired in this process. A card-data boot starts with the
        // capture run's counts, which this process did not execute (#143).
        const auto retired_here=[&] {
            return s.native_steps!=initial_cpu.native_steps || s.interpreter_steps!=initial_cpu.interpreter_steps;
        };
        auto boot_json=[&] {
            std::ostringstream json;
            json<<"{\"mode\":\""<<(hucard_boot ? "hucard-reset":card_boot ? "card-data-boot":system_card_boot ? "system-card-reset":"snapshot")<<'"';
            if(card_boot) {
                // Not a reset: the machine as the real card handed over in the
                // capture run. Its step counts are that run's, imported here.
                json<<",\"profile\":\"super\",\"pc\":"<<initial_cpu.pc<<",\"a\":"<<unsigned(initial_cpu.a)
                    <<",\"x\":"<<unsigned(initial_cpu.x)<<",\"y\":"<<unsigned(initial_cpu.y)<<",\"sp\":"<<unsigned(initial_cpu.sp)
                    <<",\"p\":"<<unsigned(initial_cpu.p)<<",\"clock_divisor\":"<<initial_cpu.clock_divisor
                    <<",\"ticks\":"<<initial_cpu.ticks<<",\"cycles\":"<<initial_cpu.cycles<<",\"mpr\":[";
                for(unsigned i=0;i<8;++i)json<<(i ? ",":"")<<unsigned(initial_cpu.mpr[i]);
                json<<"],\"imported_native_steps\":"<<initial_cpu.native_steps
                    <<",\"imported_interpreter_steps\":"<<initial_cpu.interpreter_steps
                    <<",\"bram\":\""<<(bram_path ? "explicit-image":"boot-state")<<"\"";
            } else if(reset_boot) {
                json<<",\"profile\":\""<<(hucard_boot ? hucard_name:system_card==pce::SystemCardProfile::super ? "super":"standard")
                    <<"\",\"initialization\":\"gear-deterministic-zero-v1\",\"vector_physical\":8190"
                    <<",\"pc\":"<<initial_cpu.pc<<",\"a\":"<<unsigned(initial_cpu.a)<<",\"x\":"<<unsigned(initial_cpu.x)
                    <<",\"y\":"<<unsigned(initial_cpu.y)<<",\"sp\":"<<unsigned(initial_cpu.sp)<<",\"p\":"<<unsigned(initial_cpu.p)
                    <<",\"clock_divisor\":"<<initial_cpu.clock_divisor<<",\"ticks\":0,\"cycles\":0,\"mpr\":[";
                for(unsigned i=0;i<8;++i)json<<(i ? ",":"")<<unsigned(initial_cpu.mpr[i]);
                json<<']';
                if(hucard_boot) {
                    json<<",\"header\":\""<<(rom_header ? rom_header:"none")
                        <<"\",\"encoding\":\""<<(rom_encoding ? rom_encoding:"linear")
                        <<"\",\"rom_bytes\":"<<hucard_rom_bytes<<",\"cd\":false";
                    if(hucard_profile==pce::HuCardProfile::sf2) json<<",\"mapper_latch\":0";
                    if(hucard_profile==pce::HuCardProfile::populous) json<<",\"cartridge_ram_bytes\":32768";
                }
                else {
                    json<<",\"bram\":\""<<(bram_path ? "explicit-image":"blank-unformatted")<<"\"";
                    if(arcade_card) json<<",\"arcade_card\":\"duo\"";
                }
            }
            json<<'}';return json.str();
        };
        const auto write_cartridge_status=[&](std::ostream& json) {
            json<<"\"cartridge\":{\"profile\":\""<<hucard_name
                <<"\",\"mapper_latch\":"<<unsigned(bus.hucard_mapper_latch)
                <<",\"rom_bytes\":"<<hucard_rom_bytes
                <<",\"ram_bytes\":"<<(hucard_profile==pce::HuCardProfile::populous ? 32768:0)<<'}';
        };
        if(!card_boot)bus.set_recorder_profile(legacy_recorder?pce::RecorderProfile::pcehawk_2_3_1:pce::RecorderProfile::hardware);
        pce::FirmwareServices firmware;
        if(firmware_services_arg) {
            std::string_view list(firmware_services_arg);
            while(!list.empty()) {
                const auto comma=list.find(',');
                const auto name=list.substr(0,comma);
                const auto service=pce::firmware_service_named(name);
                if(!service || firmware.enabled(*service))
                    throw pce::Fault("--firmware-services requires distinct known service names");
                firmware.enable(*service);
                if(comma==std::string_view::npos)break;
                list.remove_prefix(comma+1);
                if(list.empty())throw pce::Fault("--firmware-services requires distinct known service names");
            }
            if(!firmware.any())throw pce::Fault("--firmware-services requires at least one service");
            if(system_card_boot ? system_card!=pce::SystemCardProfile::super:(!(bios_path || card_data_path) || hucard_boot))
                throw pce::Fault("firmware services model the Super System Card: use its reset boot or a payload sandbox with --bios");
            if(legacy_recorder || bus_trace_path || disc_origin_enabled || branches_enabled)
                throw pce::Fault("firmware services exclude historical recorder profiles, bus traces, disc-origin discovery and branch evaluation");
            // Title adapters (#150): events in guest code only, which project
            // admission checks against the manifest; never under verification.
            if(title_adapter_enabled && firmware_verify_path)
                throw pce::Fault("firmware verification is evidence: verify on a build without a title adapter");
        }
        if(firmware_verify_path && !firmware.any())throw pce::Fault("--firmware-verify requires --firmware-services");
        if(card_data_path && (!firmware.any() || firmware_verify_path || (system_card_boot && !card_boot) || hucard_boot || bios_path))
            throw pce::Fault("card data replaces --bios in a payload sandbox or a --card-data-boot and requires --firmware-services (no --firmware-verify: there is no card to compare)");
        if(boot_state_out && (card_boot || !system_card_boot || system_card!=pce::SystemCardProfile::super || !bios_path))
            throw pce::Fault("--boot-state-out captures a Super System Card reset boot with its BIOS");
        if(boot_state_out && bram_path)
            throw pce::Fault("--boot-state-out captures from blank BRAM; a boot state must not carry a save (load it with --bram on the card-data boot)");
        std::unique_ptr<FirmwareVerifyFile> firmware_log;
        std::unique_ptr<pce::FirmwareVerifier> firmware_verifier;
        if(firmware_verify_path) {
            firmware_log=std::make_unique<FirmwareVerifyFile>(firmware_verify_path);
            firmware_verifier=std::make_unique<pce::FirmwareVerifier>(firmware);
        } else if(firmware.any()) bus.firmware=&firmware;
        const auto firmware_status_json=[&] {
            return firmware_verifier ? firmware_verifier->status_json():firmware.status_json();
        };
        const auto write_vdc_access_status=[&](std::ostream& json) {
            json<<"\"vdc_access\":{\"profile\":\""<<(bus.vdc.queued_cpu_accesses ? "queued":"immediate")
                <<"\",\"pending_read\":"<<(bus.vdc.pending_vram_read ? "true":"false")
                <<",\"pending_write\":"<<(bus.vdc.pending_vram_write ? "true":"false")
                <<",\"delay\":"<<bus.vdc.vram_transfer_delay
                <<",\"phase\":"<<bus.vdc.vram_cpu_cycles
                <<",\"wait_ticks\":"<<s.vdc_wait_ticks<<'}';
            if(legacy_recorder)json<<",\"recorder_profile\":{\"profile\":\"pcehawk-2.3.1\",\"scope\":\"historical-pcehawk-replay-subset\",\"knobs\":{\"block_wait_cycles\":1,\"sprite_status\":false,\"vblank_status_master\":237,\"vblank_irq_master\":243,\"irq_poll\":\"retire-boundary\",\"joypad\":\"live-p1-standard2\"}}";
        };
        const auto write_arcade_status=[&](std::ostream& json) {
            const auto& card=*bus.arcade_card;
            json<<"\"arcade_card\":{\"profile\":\"duo\",\"ram_bytes\":2097152"
                <<",\"shift_register\":"<<card.shift_register
                <<",\"shift_amount\":"<<unsigned(card.shift_amount)
                <<",\"rotate_amount\":"<<unsigned(card.rotate_amount)
                <<",\"reads\":"<<card.reads<<",\"writes\":"<<card.writes<<",\"ports\":[";
            for(unsigned i=0;i<card.ports.size();++i) {
                const auto& port=card.ports[i];
                json<<(i ? ",":"")<<"{\"base\":"<<port.base<<",\"offset\":"<<port.offset
                    <<",\"increment\":"<<port.increment<<",\"control\":"<<unsigned(port.control)
                    <<",\"effective_address\":"<<card.effective_address(i)<<'}';
            }
            json<<"]}";
        };
        if(audio_enabled && !card_boot)bus.enable_audio_output(profile,output_rate,timing);  // A card boot did it before its restore.
        // The reviewed context binds unshipped source/module manifests. The host
        // independently fingerprints the executable, adjacent DLLs, boot inputs
        // and normalized machine recipe; a TCP request cannot supply identity.
        const auto utf8_path=[](const char* path) {
            return std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(path)));
        };
        const auto path_utf8=[](const std::filesystem::path& path) {
            const auto value=path.u8string();return std::string(reinterpret_cast<const char*>(value.data()),value.size());
        };
        std::filesystem::path checkpoint_root;
        std::string checkpoint_identity;
        std::vector<std::filesystem::path> checkpoint_binaries;
        const auto compute_checkpoint_identity=[&](const char* context=nullptr,bool memory_card=true) {
            pce::checkpoint::Writer identity;
            identity.string("pce-host-checkpoint-identity-v1");identity.string(context ? context:checkpoint_context);
            for(const auto& path:checkpoint_binaries) {
                identity.string(path_utf8(path.filename()));identity.string(pce::detail::file_sha256(path_utf8(path)));
            }
            for(const auto* path:{payload_path,cartridge_path,bios_path,bram_path,toc_path,disc_path,chdr_path,input_path}) {
                // A quick state keeps the current BRAM on load, so it is not bound
                // to the session's seed (which changes every launch of a save session).
                if(path==bram_path && !memory_card) {identity(false);continue;}
                identity(bool(path));if(path) identity.string(pce::image_sha256(path));
            }
            if(card_data_path) {identity.string("card_data");identity.string(pce::image_sha256(card_data_path));}
            identity.string(boot_json());identity(load,pc);identity.string(tier);
            if(!reset_boot)identity.string(argv[4]);
            // Presentation, output paths and finite execution limits are window
            // choices. Every machine/input/dispatch choice remains exact.
            for(const auto* value:{rom_header,rom_encoding,arcade_card,video_mode,vdc_access,native_span_option,
                    unknown_status,cd_timing,cd_subchannel,pad_type,pad_region,pad_tap,pad_buttons,audio_mode,audio_profile,audio_rate,audio_timing}) {
                identity(bool(value));if(value) identity.string(value);
            }
            identity(audio_enabled,std::uint32_t(output_rate));identity.string(output_mode);
            // Disabled recipes retain their exact old identity. An enabled
            // baseline and either fork share this immutable capability.
            if(reference_enabled)identity.string("pce-reference-capability-v1");
            if(legacy_recorder)identity.string("pce-recorder-profile-pcehawk-2.3.1-v3");
            if(title_adapter.compiled())identity.string(title_adapter.binding_digest());
            // Cheat checkpoints bind their cheat set: a run without it refuses them.
            if(!cheats.empty())identity.string(cheats.identity());
            return pce::checkpoint_hash(identity.data);
        };
        if(checkpoint_directory || quick_state_dir) {
            if(checkpoint_directory) {
                if(std::filesystem::is_symlink(utf8_path(checkpoint_directory)))throw pce::Fault("checkpoint directory cannot be a symbolic link");
                checkpoint_root=std::filesystem::canonical(utf8_path(checkpoint_directory));
                (void)pce::checkpoint_path(checkpoint_root,"validation.pcec");
            }
            std::filesystem::path executable;
#ifdef _WIN32
            std::wstring path(32768,L'\0');const auto length=GetModuleFileNameW(nullptr,path.data(),static_cast<DWORD>(path.size()));
            if(!length || length>=path.size())throw pce::Fault("cannot identify checkpoint executable");
            path.resize(length);executable=std::filesystem::canonical(path);
#else
            executable=std::filesystem::exists("/proc/self/exe") ? std::filesystem::canonical("/proc/self/exe"):std::filesystem::canonical(argv[0]);
#endif
            checkpoint_binaries.push_back(executable);
            std::vector<std::filesystem::path> libraries;
            for(const auto& entry:std::filesystem::directory_iterator(executable.parent_path()))
                if(entry.is_regular_file() && entry.path().extension()==".dll") libraries.push_back(entry.path());
            std::sort(libraries.begin(),libraries.end());
            checkpoint_binaries.insert(checkpoint_binaries.end(),libraries.begin(),libraries.end());
            if(checkpoint_directory)checkpoint_identity=compute_checkpoint_identity();
        }
        // Quick state (#148): the player's one slot. Same encoding and binary-bound
        // identity as developer checkpoints, under its own context, so the two
        // never cross. A run that quick-loads is never qualification evidence.
        std::filesystem::path quick_root;std::string quick_identity;
        if(quick_state_dir) {
            if(std::filesystem::is_symlink(utf8_path(quick_state_dir)))throw pce::Fault("quick-state directory cannot be a symbolic link");
            quick_root=std::filesystem::canonical(utf8_path(quick_state_dir));
            if(!std::filesystem::is_directory(quick_root))throw pce::Fault("--quick-state-dir requires an existing directory");
            if(input_path || code_capture_path || bus_trace_path || firmware_verify_path || reference_enabled ||
               boot_state_out || disc_origin_enabled || legacy_recorder || checkpoint_report || checkpoint_bram_export)
                throw pce::Fault("quick state is a player feature: it excludes input scripts, captures, traces, verification and diagnostics");
            quick_identity=compute_checkpoint_identity("pce-quick-state-v1",false);
        }
        const auto ff_speed=fast_forward_speed ? number(fast_forward_speed):4;
        if(ff_speed<2 || ff_speed>16)throw pce::Fault("--fast-forward-speed requires 2..16");

        const auto validate_checkpoint_recipe=[&](const pce::Cpu& cpu,const pce::CheckpointHostState& state,
                bool joypad_enabled,const std::array<std::uint16_t,5>& masks) {
            if(title_adapter_enabled) {
                if(!state.adapter)throw pce::Fault("checkpoint title-adapter state is missing");
                title_adapter.validate_restore(state.adapter->state,cpu.native_steps,cpu.interpreter_steps);
            }
            if(state.input_applied>input_events.size())throw pce::Fault("checkpoint input cursor exceeds bound recipe");
            for(unsigned slot=0;slot<5;++slot) {
                const auto expected=state.input_applied ? input_events[state.input_applied-1].buttons[slot]:initial_pressed[slot];
                if(state.scripted[slot]!=expected || (joypad_enabled && masks[slot]!=(state.scripted[slot]|state.remote[slot])))
                    throw pce::Fault("checkpoint controller state disagrees with bound host input cursor");
                if(legacy_recorder && ((slot && (state.scripted[slot] || state.remote[slot] || masks[slot])) ||
                   (!slot && (state.scripted[slot]>255 || state.remote[slot]>255 || masks[slot]>255))))
                    throw pce::Fault("checkpoint controller state violates PCEHawk standard P1/unplugged-deck profile");
            }
            if(state.input_applied && input_events[state.input_applied-1].ticks>cpu.ticks)
                throw pce::Fault("checkpoint applied input cursor precedes its guest time");
        };
        if(checkpoint_report_diagnostic) {
            if(retired_here())throw pce::Fault("diagnostic startup retired guest work");
            std::optional<pce::CheckpointAdapterBinding> title_binding;
            if(title_adapter_enabled)title_binding=pce::CheckpointAdapterBinding{
                title_adapter.binding_digest(),static_cast<std::uint32_t>(title_adapter.checkpoint_state().size())};
            const auto source=pce::checkpoint_path(checkpoint_root,checkpoint_report);
            const auto report=pce::inspect_checkpoint_state(source,checkpoint_identity,checkpoint_report_sha,bus,
                title_binding ? &*title_binding:nullptr);
            validate_checkpoint_recipe(report.cpu,report.host,report.joypad_enabled,report.joypad_pressed);
            const auto recheck=[&] {
                if(compute_checkpoint_identity()!=checkpoint_identity || pce::image_sha256(path_utf8(source))!=report.checkpoint_sha256)
                    throw pce::Fault("checkpoint report source/package changed during inspection");
            };
            recheck();const auto json=checkpoint_report_json(report,checkpoint_identity);recheck();
            std::cout<<json<<'\n';std::cout.flush();
            if(!std::cout)throw pce::Fault("cannot publish checkpoint inspection metadata");
            return 0;
        }
        if(checkpoint_bram_diagnostic) {
            // Exact producer identity is computed above using this executable,
            // dependencies, source context and independently configured media.
            // No SDL/audio device, server, live restore or guest loop exists yet.
            if(retired_here())throw pce::Fault("diagnostic startup retired guest work");
            const auto source=pce::checkpoint_path(checkpoint_root,checkpoint_bram_export);
            const auto result=pce::inspect_checkpoint_bram(source,checkpoint_identity,checkpoint_bram_sha,bus);
            const auto recheck=[&] {
                if(compute_checkpoint_identity()!=checkpoint_identity ||
                   pce::image_sha256(path_utf8(source))!=result.checkpoint_sha256)
                    throw pce::Fault("checkpoint diagnostic source/package changed during export");
            };
            recheck();
            std::ostringstream receipt;
            receipt<<"{\"schema\":1,\"format\":\"pce-checkpoint-bram-diagnostic-1\",\"diagnostic_only\":true"
                <<",\"executed\":false,\"restored\":false,\"native_steps\":0,\"interpreter_steps\":0"
                <<",\"network_started\":false,\"presentation_started\":false,\"game_save_validated\":false"
                <<",\"checkpoint_identity\":\""<<checkpoint_identity<<"\",\"checkpoint_sha256\":\""<<result.checkpoint_sha256
                <<"\",\"core_sha256\":\""<<result.core_sha256<<"\",\"bram_sha256\":\""<<result.bram_sha256
                <<"\",\"bytes\":2048,\"physical_address\":"<<result.physical_address
                <<",\"source_state\":{\"ticks\":"<<result.cpu.ticks<<",\"frame\":"<<result.frame
                <<",\"raster_frames\":"<<result.raster_frames<<",\"native_steps\":"<<result.cpu.native_steps
                <<",\"interpreter_steps\":"<<result.cpu.interpreter_steps
                <<",\"pending_pcm_frames\":"<<result.pending_pcm_frames
                <<",\"source_wav_frames\":"<<result.host.source_wav_frames<<"}}";
            const auto report=receipt.str();
            pce::export_bram_new(utf8_path(checkpoint_bram_output),result.bytes);
            recheck();
            std::cout<<report<<'\n';std::cout.flush();
            if(!std::cout)throw pce::Fault("cannot publish checkpoint BRAM diagnostic metadata");
            return 0;
        }
        std::unique_ptr<pce::WaveWriter> wave;
        if(audio_path)wave=std::make_unique<pce::WaveWriter>(audio_path,static_cast<std::uint32_t>(capture_frames),output_rate);
        std::unique_ptr<pce::BusTrace> bus_trace;
        bool bus_trace_attached=false;
        std::optional<pce::BusTraceCheckpointOrigin> bus_trace_origin;
        std::string bus_trace_sha256;
        if(bus_trace_path)bus_trace=std::make_unique<pce::BusTrace>(pce::BusTraceLimits{
            static_cast<std::size_t>(trace_calls),static_cast<std::size_t>(trace_events)});
        const auto bus_trace_summary=[&] {
            if(!bus_trace)return std::string("{\"schema\":1,\"enabled\":false}");
            std::uint64_t native=0,interpreted=0,irqs=0;
            for(const auto& call:bus_trace->calls()) {native+=call.native;interpreted+=call.interpreted;irqs+=call.irq_entries;}
            std::ostringstream json;
            json<<"{\"schema\":1,\"enabled\":true,\"calls\":"<<bus_trace->calls().size()
                <<",\"events\":"<<bus_trace->events().size()<<",\"call_limit\":"<<trace_calls
                <<",\"event_limit\":"<<trace_events<<",\"native\":"<<native<<",\"interpreted\":"<<interpreted
                <<",\"irq\":"<<irqs<<",\"complete\":"<<(bus_trace->complete()?"true":"false")<<'}';
            return json.str();
        };
        std::unique_ptr<pce::CodeCapture> code_capture;
        std::unique_ptr<TitleAuditFile> title_audit;
        if(title_audit_path) {
            title_audit=std::make_unique<TitleAuditFile>(title_audit_path);
            title_audit->write("{\"format\":\"pce-title-adapter-audit-1\",\"schema\":1,\"adapter\":"+title_adapter.status_json()+"}");
        }
        if(code_capture_path) code_capture=std::make_unique<pce::CodeCapture>(std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(code_capture_path))),static_cast<std::size_t>(observation_limit),
            extended_capture ? pce::CodeCapture::Profile::extended:pce::CodeCapture::Profile::legacy);
        if(code_capture && reference_enabled)code_capture->set_execution_policy(false,tier,static_cast<unsigned>(native_span_limit));
        bool reference_selected=false,dispatch_started=false;
        const auto execution_policy_json=[&] {
            std::ostringstream json;
            json<<"{\"schema\":1,\"reference_enabled\":true,\"selected\":"<<(reference_selected?"true":"false")
                <<",\"configured_tier\":\""<<tier<<"\",\"effective_policy\":\""<<(reference_selected?"interpreter":tier)
                <<"\",\"effective_native_span\":"<<(reference_selected?0:native_span_limit)<<'}';
            return json.str();
        };
        bool capture_started=false;
        std::uint64_t capture_actual_frame=0,capture_actual_ticks=0,capture_native_before=0,capture_interpreted_before=0;
        auto status=pce::Exit::executed;
        std::string diagnostic;
        const auto wall_start=std::chrono::steady_clock::now();
        std::unique_ptr<pce::DiscOrigin> disc_origin;
        if(disc_origin_enabled) {
            disc_origin=std::make_unique<pce::DiscOrigin>();
            disc_origin->attach(bus,s);
        }
        bool host_quit=false,wall_expired=false,boot_state_written=false;
        std::uint64_t next_poll=0;
#ifdef PCE_DESKTOP
        pce::DesktopHost host({
            .title="PC Engine Recomp - development host",
            .scale=static_cast<unsigned>(scale),
            .hidden=hidden && std::string(hidden)=="on",
            .paced=!fast_forward,
            .display_mode=presentation,
            .display_filter=filter=="linear" ? pce::DisplayFilter::linear:pce::DisplayFilter::nearest,
            .fullscreen=fullscreen && std::string(fullscreen)=="on",
            .display_shader=shader,
            .input_profile=input_profile ? input_profile:"",
            .shader_parameters=shader_parameters,
            .effect_settings=effect_settings,
            .vsync=vsync_arg && std::string(vsync_arg)=="on",
            .display_paced=display_paced,
        });
        {   // Declared hotkeys need their outputs; refuse now, not at the first press.
            bool wants_state=false,wants_shot=false;
            auto note=[&](pce::DesktopHotkey h) {
                wants_state|=h==pce::DesktopHotkey::quick_save || h==pce::DesktopHotkey::quick_load;
                wants_shot|=h==pce::DesktopHotkey::screenshot;
            };
            for(const auto h:host.hotkeys().keyboard)note(h);
            for(const auto h:host.hotkeys().gamepad)note(h);
            if(wants_state && !quick_state_dir)throw pce::Fault("quick save/load hotkeys require --quick-state-dir");
            if(wants_shot && !screenshot_dir)throw pce::Fault("the screenshot hotkey requires --screenshot-dir");
        }
        bool fast_forward_held=false;
        std::unique_ptr<pce::AudioHost> audio_device;
        if(audio_enabled) {
            try{audio_device=std::make_unique<pce::AudioHost>(output_rate);}
            catch(const std::exception& error) {
                if(audio_mode)throw;
                std::cerr<<"PCE_AUDIO_DEVICE_UNAVAILABLE="<<error.what()<<'\n';
            }
        }
        std::uint64_t last_presented=0;
        std::uint64_t presentation_epoch=0;
#ifdef PCE_PORT_RENDERER
        // A port view reads the frame-latched video state; capture it only then.
        if(port_view)bus.vdc.video.capture_state(true);
        pce::VideoFrame port_frame;
        pce::DesktopExtent rendered_drawable;
        // Per completed guest frame: did the port renderer publish, or fall back?
        std::uint64_t port_published=0, port_fallback=0;
        unsigned port_last_width=0, port_last_height=0;
        bool port_last_published=false;
        const auto port_renderer_json=[&] {
            static constexpr const char* names[]={"4:3","16:9","21:9","auto"};
            std::ostringstream json;
            json<<"{\"view\":\""<<names[static_cast<unsigned>(*port_view)]<<"\",\"published\":"<<port_published
                <<",\"fallback\":"<<port_fallback<<",\"last_width\":"<<port_last_width<<",\"last_height\":"<<port_last_height
                <<",\"last_published\":"<<(port_last_published?"true":"false");
            // Names are [a-z0-9_] (validated), so they need no JSON escapes.
            // File paths are not reported: they are the owner's private paths.
            json<<",\"settings\":{";
            bool first=true;
            for(const auto& [setting,value]:port_settings.values){json<<(first?"":",")<<'"'<<setting<<"\":"<<value;first=false;}
            json<<"},\"files\":[";
            first=true;
            for(const auto& entry:port_settings.files){json<<(first?"":",")<<'"'<<entry.first<<'"';first=false;}
            json<<"]}";
            return json.str();
        };
        std::uint64_t seen_resize_events=0;
        // Display-paced presents (#154): the last three completed frames, each
        // with its snapshot and the image render_desktop_frame published for it.
        struct DisplayFrame {
            pce::FrameSnapshot snapshot;
            pce::VideoFrame image;
            pce::PresentationStamp stamp;
        };
        std::array<DisplayFrame,3> display_frames;
        unsigned display_newest=0,display_count=0;
        pce::VideoFrame display_between;
        std::optional<std::uint64_t> display_shown;  // Sequence of the image on screen, unless interpolated.
        // Host time in the port renderer: render_desktop_frame per guest frame,
        // and the between-frames renderer per display present.
        std::uint64_t display_frame_render_ns=0,display_between_ns=0;
        const auto display_present=[&] {
            // The display runs one guest frame behind: at guest time g it shows
            // the pair (previous, current) with current the newest frame at or
            // before g, and phase = how far g is past current, in frame lengths.
            const auto g=host.display_guest_ticks();
            const DisplayFrame* current=nullptr;
            const DisplayFrame* previous=nullptr;
            for(unsigned n=0;n<display_count;++n) {
                const auto& entry=display_frames[(display_newest+3-n)%3];
                if(!current && (!g || entry.snapshot.completed_ticks<=*g))current=&entry;
            }
            if(!current && display_count)current=&display_frames[(display_newest+3-(display_count-1))%3];
            if(!current) {host.skip_display_refresh();return;}
            for(unsigned n=0;n<display_count;++n) {
                const auto& entry=display_frames[(display_newest+3-n)%3];
                if(entry.snapshot.sequence+1==current->snapshot.sequence && entry.snapshot.epoch==current->snapshot.epoch
                   && entry.snapshot.completed_ticks<current->snapshot.completed_ticks)previous=&entry;
            }
            const DisplayFrame* shown=current;
            if(previous && g) {
                const double phase=double(*g-current->snapshot.completed_ticks)
                    /double(current->snapshot.completed_ticks-previous->snapshot.completed_ticks);
                if(phase<1) {
                    shown=previous;  // The image for display time without interpolation.
                    if(const auto between=pce::desktop_between_renderer()) {
                        const pce::DesktopFrameInput before(bus,previous->snapshot,*port_view,rendered_drawable,&port_settings);
                        const pce::DesktopFrameInput after(bus,current->snapshot,*port_view,rendered_drawable,&port_settings);
                        const auto between_start=std::chrono::steady_clock::now();
                        const bool drawn=between(before,after,phase,display_between);
                        const auto between_ns=static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(
                            std::chrono::steady_clock::now()-between_start).count());
                        display_between_ns+=between_ns;
                        if(drawn) {
                            auto stamp=current->stamp;
                            stamp.width=display_between.width;stamp.height=display_between.height;
                            host.present_display(&display_between,&stamp,pce::DisplayPresent::interpolated,between_ns);
                            display_shown.reset();
                            return;
                        }
                    }
                }
            }
            if(display_shown==shown->snapshot.sequence)host.skip_display_refresh();  // Already on screen.
            else {
                host.present_display(&shown->image,&shown->stamp,pce::DisplayPresent::latest);
                display_shown=shown->snapshot.sequence;
            }
        };
        const auto write_display_status=[&](std::ostream& json) {
            const auto& stats=host.stats();
            json<<"\"display\":{\"present_rate\":\""<<(host.display_paced() ? "display":"guest")<<"\",\"vsync\":"
                <<((vsync_arg && std::string(vsync_arg)=="on") || host.display_paced() ? "true":"false")
                <<",\"refresh_hz\":"<<host.display_refresh_hz()<<",\"guest_frames\":"<<stats.presented
                <<",\"presents\":"<<stats.display_presents<<",\"interpolated\":"<<stats.display_interpolated
                <<",\"latest\":"<<stats.display_latest<<",\"repeated\":"<<stats.display_repeated
                <<",\"between_renderer\":"<<(pce::desktop_between_renderer() ? "true":"false")
                <<",\"present_max_ns\":"<<stats.display_present_max_ns
                <<",\"missed\":"<<stats.display_missed<<",\"upload_ns\":"<<stats.display_upload_ns
                <<",\"present_ns\":"<<stats.display_present_ns<<",\"between_ns\":"<<display_between_ns
                <<",\"frame_render_ns\":"<<display_frame_render_ns<<",\"lead_ns\":"<<stats.display_lead_ns
                <<",\"deferred\":"<<stats.display_deferred<<",\"cost_ns\":"<<stats.display_cost_ns<<'}';
        };
#endif
        const auto publish_frame=[&](bool advanced=true) {
            // A restored machine may legitimately precede its first completed
            // raster frame. Texture invalidation is not a guest frame event.
            if(!bus.vdc.video.sequence())return;
            const auto* frame=&bus.vdc.video.completed();
#ifdef PCE_PORT_RENDERER
            if(port_view) {
                rendered_drawable=host.drawable_size();
                const auto render_start=std::chrono::steady_clock::now();
                const bool published=pce::render_desktop_frame({bus,*port_view,rendered_drawable,presentation_epoch,s.ticks,&port_settings},port_frame);
                if(advanced)display_frame_render_ns+=static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(
                    std::chrono::steady_clock::now()-render_start).count());
                if(published)frame=&port_frame;
                if(advanced) {  // Redraws of the same guest frame are not counted.
                    ++(published ? port_published:port_fallback);port_last_published=published;
                    port_last_width=frame->width;port_last_height=frame->height;
                }
            }
#endif
            // Completed RGB time stays fixed while CPU-only partial-frame
            // steps advance s.ticks. Redraws must never decay temporal effects.
            pce::PresentationStamp stamp{.sequence=bus.vdc.video.sequence(),
                .ticks=bus.vdc.video.completed_ticks(),.epoch=presentation_epoch,
                .width=frame->width,.height=frame->height};
#ifdef PCE_PORT_RENDERER
            stamp.view=port_view ? static_cast<std::uint64_t>(*port_view)+1:0;
            if(host.display_paced() && advanced) {
                // Keep the frame; display_present() shows it on the display schedule.
                const auto& newest=display_frames[display_newest];
                if(display_count && (newest.snapshot.epoch!=presentation_epoch || newest.snapshot.sequence>=bus.vdc.video.sequence()))
                    display_count=0;  // A restore or other discontinuity: start over.
                display_newest=(display_newest+1)%3;
                auto& slot=display_frames[display_newest];
                slot.snapshot.capture(bus,presentation_epoch);
                slot.image.width=frame->width;slot.image.height=frame->height;
                slot.image.rgb.assign(frame->rgb.begin(),frame->rgb.end());
                slot.stamp=stamp;
                display_count=std::min(display_count+1,3u);
                host.guest_frame_completed();
                last_presented=bus.vdc.video.sequence();
                return;
            }
#endif
            if(advanced)host.present(*frame,stamp);
            else host.redraw(*frame,stamp);
            last_presented=bus.vdc.video.sequence();
        };
        const auto write_presentation_effect_status=[&](std::ostream& json) {
            const auto settings=host.effect_settings();const auto& stats=host.stats();
            json<<"\"presentation_effects\":{\"softness\":"<<settings.softness
                <<",\"persistence\":"<<settings.persistence<<",\"sequence\":"<<stats.presentation_sequence
                <<",\"completed_ticks\":"<<stats.presentation_ticks<<",\"epoch\":"<<stats.presentation_epoch
                <<",\"temporal\":"<<(stats.effect_temporal ? "true":"false")
                <<",\"reason\":\""<<pce::presentation_break_name(stats.effect_reason)<<"\"}";
        };
#ifdef PCE_PORT_RENDERER
        const auto redraw_adaptive_view=[&] {
            if(port_view!=pce::PortView::adaptive || !bus.vdc.video.sequence())return;
            const auto drawable=host.drawable_size();
            if(drawable.width && drawable.height && drawable!=rendered_drawable)publish_frame(false);
        };
#endif
#endif
        std::unique_ptr<pce::DevServer> dev;
        if(dev_port) {
            dev=std::make_unique<pce::DevServer>(static_cast<std::uint16_t>(network_port),dev_start_paused && std::string(dev_start_paused)=="on");
            // One write: a host polling the log never sees the line without its number.
            std::cerr<<("PCE_DEV_PORT="+std::to_string(dev->port())+"\n")<<std::flush;
        }
        const auto effective_buttons=[&](unsigned slot) {
            return pressed[slot]
                | (dev ? dev->input_masks()[slot]:0)
#ifdef PCE_DESKTOP
                | host.buttons(slot)
#endif
                ;
        };
        const auto apply_buttons=[&] {
            if(legacy_recorder) {
                if(effective_buttons(0)>255)throw pce::Fault("PCEHawk recorder input requires standard P1");
                for(unsigned slot=1;slot<5;++slot)if(effective_buttons(slot))
                    throw pce::Fault("PCEHawk recorder input requires unplugged P2 through P5");
            }
            for(unsigned slot=0;slot<5;++slot) bus.joypad.set_pressed(slot,effective_buttons(slot));
        };
        // The script event in force at a tick, derived from the tick alone, so a
        // firmware verifier's rewind to a call entry re-applies the earlier press.
        const auto apply_script=[&](std::uint64_t ticks) {
            const bool ahead=input_applied<input_events.size() && input_events[input_applied].ticks<=ticks;
            const bool behind=input_applied && input_events[input_applied-1].ticks>ticks;
            if(!ahead && !behind)return;
            const auto due=static_cast<std::size_t>(std::upper_bound(input_events.begin(),input_events.end(),ticks,
                [](std::uint64_t t,const pce::InputEvent& e){return t<e.ticks;})-input_events.begin());
            for(unsigned slot=0;slot<5;++slot) pressed[slot]=due ? input_events[due-1].buttons[slot]:initial_pressed[slot];
            apply_buttons();input_applied=due;
        };
        struct ScriptedInput final : pce::ServiceBoundary {
            const decltype(apply_script)& apply;
            explicit ScriptedInput(const decltype(apply_script)& a):apply(a) {}
            void before_instruction(pce::Cpu& c) override {apply(c.ticks);}
        } scripted_input(apply_script);
        // Replacing or verifying, the replacement runs the modeled instructions itself.
        struct BoundaryReset {pce::Bus& bus;~BoundaryReset(){bus.service_boundary=nullptr;}} boundary_reset{bus};
        if(firmware.any() && !input_events.empty())bus.service_boundary=&scripted_input;
        const auto paused=[&] {return (dev && dev->paused(bus.vdc.video.sequence()))
#ifdef PCE_DESKTOP
            || host.paused()
#endif
            ;};
        const auto drain_audio=[&] {
            if(!bus.pcm.enabled)return;
            const auto samples=bus.pcm.drain();
            if(wave)wave->write(samples);
#ifdef PCE_DESKTOP
            if(audio_device) {
                audio_device->set_paused(fast_forward || fast_forward_held || paused());
                for(std::size_t offset=0;offset<samples.size();) {
                    const auto count=std::min<std::size_t>(samples.size()-offset,4410*2);
                    audio_device->submit(std::span<const std::int16_t>(samples.data()+offset,count));offset+=count;
                }
            }
#endif
        };
        std::optional<pce::CheckpointContinuation> continuation;
        if(checkpoint_continuation) {
            continuation=pce::read_checkpoint_continuation(utf8_path(checkpoint_continuation),checkpoint_continuation_sha);
            if(continuation->destination_identity!=checkpoint_identity)
                throw pce::Fault("checkpoint continuation destination package/recipe mismatch");
        }
        bool checkpoint_resumed=false;
        std::string checkpoint_origin_sha;
        pce::Cpu checkpoint_origin_cpu;
        std::uint64_t checkpoint_origin_frame=0;
        std::uint64_t checkpoint_pending_pcm=0,checkpoint_source_wav=0;
        const auto checkpoint_window_json=[&] {
            if(!checkpoint_resumed)return std::string("{\"resumed\":false}");
            std::ostringstream json;
            json<<"{\"resumed\":true,\"origin\":{\"sha256\":\""<<checkpoint_origin_sha
                <<"\",\"ticks\":"<<checkpoint_origin_cpu.ticks<<",\"frame\":"<<checkpoint_origin_frame
                <<",\"native_steps\":"<<checkpoint_origin_cpu.native_steps<<",\"interpreter_steps\":"<<checkpoint_origin_cpu.interpreter_steps
                <<"},\"audio_origin\":{\"pending_pcm_frames\":"<<checkpoint_pending_pcm
                <<",\"source_wav_frames\":"<<checkpoint_source_wav<<"},\"window\":{\"ticks\":"<<s.ticks-checkpoint_origin_cpu.ticks
                <<",\"native_steps\":"<<s.native_steps-checkpoint_origin_cpu.native_steps
                <<",\"interpreter_steps\":"<<s.interpreter_steps-checkpoint_origin_cpu.interpreter_steps<<'}';
            if(continuation)json<<",\"continuation\":{\"schema\":1,\"receipt_sha256\":\""<<continuation->receipt_sha256
                <<"\",\"permit_sha256\":\""<<checkpoint_continuation_sha<<"\",\"source_identity\":\""<<continuation->source_identity
                <<"\",\"destination_identity\":\""<<continuation->destination_identity<<"\"}";
            json<<'}';
            return json.str();
        };
        const auto checkpoint_metadata=[&](const pce::CheckpointFile& file,const pce::Bus& machine,const pce::Cpu& cpu) {
            std::ostringstream json;
            json<<"{\"schema\":1,\"sha256\":\""<<file.sha256<<"\",\"payload_sha256\":\""<<file.payload_sha256
                <<"\",\"ticks\":"<<cpu.ticks<<",\"frame\":"<<machine.vdc.video.sequence()
                <<",\"native_steps\":"<<cpu.native_steps<<",\"interpreter_steps\":"<<cpu.interpreter_steps
                <<",\"source_wav_frames\":"<<file.host.source_wav_frames<<",\"pending_pcm_frames\":"<<machine.pcm.queued_frames()<<'}';
            return json.str();
        };
        const auto verify_checkpoint_inputs=[&] {
            if(compute_checkpoint_identity()!=checkpoint_identity)throw pce::Fault("checkpoint source files changed since startup");
#ifdef PCE_DESKTOP
            if(!host.checkpoint_input_quiescent())throw pce::Fault("release local desktop input before checkpoint I/O; use TCP/script inputs");
#endif
        };
        const auto save_checkpoint=[&](const std::string& name) {
            verify_checkpoint_inputs();
            const auto path=pce::checkpoint_path(checkpoint_root,name);
            pce::CheckpointHostState host_state;
            for(unsigned slot=0;slot<5;++slot)host_state.scripted[slot]=static_cast<std::uint16_t>(pressed[slot]);
            host_state.remote=dev->input_masks();host_state.input_applied=input_applied;
            host_state.memory_requests=memory_write_requests;host_state.memory_changes=memory_bytes_changed;
            host_state.source_wav_frames=wave ? wave->frames():0;
            host_state.next_poll=next_poll;
            if(title_adapter_enabled)host_state.adapter=pce::CheckpointAdapterState{
                title_adapter.binding_digest(),title_adapter.checkpoint_state()};
            const auto file=pce::save_checkpoint_file(path,checkpoint_identity,bus,s,host_state);
            return checkpoint_metadata(file,bus,s);
        };
        const auto load_checkpoint=[&](const std::string& name) {
            if(bus_trace_attached)throw pce::Fault("checkpoint load cannot change an attached bus trace window");
            if(reference_selected)throw pce::Fault("checkpoint load cannot change a selected reference window");
            if(retired_here() || capture_started || (wave&&wave->frames()) || checkpoint_resumed || bram_out_path)
                throw pce::Fault("checkpoint load requires a fresh execution window without retirements, capture or BRAM export");
            verify_checkpoint_inputs();
            std::optional<pce::CheckpointAdapterBinding> title_binding;
            if(title_adapter_enabled)title_binding=pce::CheckpointAdapterBinding{
                title_adapter.binding_digest(),static_cast<std::uint32_t>(title_adapter.checkpoint_state().size())};
            auto file=pce::load_checkpoint_file(pce::checkpoint_path(checkpoint_root,name),
                continuation ? continuation->source_identity:checkpoint_identity,bus,
                continuation ? continuation->checkpoint_sha256:std::string{},title_binding ? &*title_binding:nullptr);
            std::array<std::uint16_t,5> saved_pressed{};
            for(unsigned slot=0;slot<5;++slot)saved_pressed[slot]=file.machine->bus.joypad.pads[slot].pressed;
            validate_checkpoint_recipe(file.machine->cpu,file.host,file.machine->bus.joypad.enabled,saved_pressed);
            if(tick_allowance>std::numeric_limits<std::uint64_t>::max()-file.machine->cpu.ticks)
                throw pce::Fault("checkpoint tick allowance overflows");
            const auto reply=checkpoint_metadata(file,file.machine->bus,file.machine->cpu);
            if(title_audit) {
                // Prepare diagnostics on a private copy before any live commit.
                // An incomplete audit is never proof that import completed.
                auto restored_title=title_adapter;
                restored_title.commit_restore(file.host.adapter->state);
                std::ostringstream origin;
                origin<<"{\"checkpoint_origin\":{\"sha256\":\""<<file.sha256
                    <<"\",\"ticks\":"<<file.machine->cpu.ticks<<",\"frame\":"<<file.machine->bus.vdc.video.sequence()
                    <<",\"native_steps\":"<<file.machine->cpu.native_steps<<",\"interpreter_steps\":"<<file.machine->cpu.interpreter_steps
                    <<"},\"validated_before_commit\":true,\"adapter\":"<<restored_title.status_json()<<'}';
                title_audit->write(origin.str());
            }
            // All throwing validation/allocation precedes the nonthrowing guest
            // commit. Fresh host presentation/audio handles remain local.
            if(code_capture)code_capture->set_checkpoint_origin(file.sha256,file.machine->cpu.ticks,
                file.machine->bus.vdc.video.sequence(),file.machine->cpu.native_steps,file.machine->cpu.interpreter_steps);
            dev->restore_input_masks(file.host.remote);
            checkpoint_origin_sha=std::move(file.sha256);
            checkpoint_origin_cpu=file.machine->cpu;checkpoint_origin_frame=file.machine->bus.vdc.video.sequence();
            checkpoint_pending_pcm=file.machine->bus.pcm.queued_frames();checkpoint_source_wav=file.host.source_wav_frames;
            bus=std::move(file.machine->bus);s=file.machine->cpu;
            if(title_adapter_enabled)title_adapter.commit_restore(file.host.adapter->state);
            for(unsigned slot=0;slot<5;++slot)pressed[slot]=file.host.scripted[slot];
            input_applied=static_cast<std::size_t>(file.host.input_applied);
            memory_write_requests=file.host.memory_requests;memory_bytes_changed=file.host.memory_changes;
            deadline=s.ticks+tick_allowance;next_poll=file.host.next_poll;
            checkpoint_resumed=true;
            cheats.restored();cheat_frame=bus.vdc.video.sequence();
            if(disc_origin)disc_origin->reset();
#ifdef PCE_DESKTOP
            last_presented=std::numeric_limits<std::uint64_t>::max();host.reset_pacing();host.reset_input();
            ++presentation_epoch;
#endif
            return reply;
        };
        if(checkpoint_load)(void)load_checkpoint(checkpoint_load);
        // Host actions (#148): hotkeys or the development "hotkey" command queue
        // them; the dispatch loop performs them between dispatch calls, where no
        // dispatcher holds CPU state or a deadline.
        enum class HostAction {quick_save,quick_load,screenshot};
        std::vector<HostAction> host_actions;
        std::uint64_t quick_saves=0,quick_loads=0,screenshots=0;
        std::string last_host_action_error;
        const auto quick_host_state=[&] {
            pce::CheckpointHostState state;
            for(unsigned slot=0;slot<5;++slot)state.scripted[slot]=static_cast<std::uint16_t>(pressed[slot]);
            if(dev)state.remote=dev->input_masks();
            state.input_applied=input_applied;
            state.memory_requests=memory_write_requests;state.memory_changes=memory_bytes_changed;
            state.source_wav_frames=wave ? wave->frames():0;state.next_poll=next_poll;
            if(title_adapter_enabled)state.adapter=pce::CheckpointAdapterState{
                title_adapter.binding_digest(),title_adapter.checkpoint_state()};
            return state;
        };
        const auto quick_save=[&] {
            const auto slot=quick_root/"quick.pcec",fresh=quick_root/"quick-new.pcec";
            std::error_code ignored;std::filesystem::remove(fresh,ignored);  // A stale half-write.
            (void)pce::save_checkpoint_file(fresh,quick_identity,bus,s,quick_host_state());
            // Replace the slot only with a complete, closed file.
#ifdef _WIN32
            if(!MoveFileExW(fresh.c_str(),slot.c_str(),MOVEFILE_REPLACE_EXISTING|MOVEFILE_WRITE_THROUGH))
                throw pce::Fault("cannot replace the quick-state slot");
#else
            std::filesystem::rename(fresh,slot);
#endif
            ++quick_saves;
        };
        const auto quick_load=[&] {
            const auto slot=quick_root/"quick.pcec";
            if(!std::filesystem::exists(slot))throw pce::Fault("no quick state saved yet");
            std::optional<pce::CheckpointAdapterBinding> title_binding;
            if(title_adapter_enabled)title_binding=pce::CheckpointAdapterBinding{
                title_adapter.binding_digest(),static_cast<std::uint32_t>(title_adapter.checkpoint_state().size())};
            // Validates the whole file against this build before anything live changes.
            auto file=pce::load_checkpoint_file(slot,quick_identity,bus,{},title_binding ? &*title_binding:nullptr);
            // BRAM is the memory card, not the console: keep the current saves,
            // so a session's BRAM export never goes back in time.
            std::vector<std::uint8_t> card;
            if(bus.cd.enabled) {
                card.resize(2048);
                for(std::uint32_t i=0;i<2048;++i)card[i]=(*bus.bytes)[bus.backing_address((0xF7u<<13)+i)];
            }
            const auto remaining=deadline>s.ticks ? deadline-s.ticks:0;
            const auto old_frame=bus.vdc.video.sequence();
            if(dev)dev->restore_input_masks(file.host.remote);
            bus=std::move(file.machine->bus);s=file.machine->cpu;
            if(!card.empty() && bus.cd.enabled)bus.load(0xF7u<<13,card.data(),card.size());
            if(title_adapter_enabled)title_adapter.commit_restore(file.host.adapter->state);
            for(unsigned slot_index=0;slot_index<5;++slot_index)pressed[slot_index]=file.host.scripted[slot_index];
            next_poll=file.host.next_poll;
            deadline=remaining>std::numeric_limits<std::uint64_t>::max()-s.ticks ? std::numeric_limits<std::uint64_t>::max():s.ticks+remaining;
            cheats.restored();cheat_frame=bus.vdc.video.sequence();
            if(dev)dev->restored(old_frame,bus.vdc.video.sequence());
#ifdef PCE_DESKTOP
            last_presented=std::numeric_limits<std::uint64_t>::max();host.reset_pacing();host.block_held_input();
            ++presentation_epoch;
#endif
            ++quick_loads;
        };
        const auto run_host_actions=[&] {
            auto actions=std::move(host_actions);host_actions.clear();
            for(const auto action:actions) {
                // A refused action is reported, never fatal to the player's session.
                try {
                    if(action==HostAction::quick_save)quick_save();
                    else if(action==HostAction::quick_load)quick_load();
                    else {
#ifdef PCE_DESKTOP
                        std::ostringstream name;name<<"screenshot-"<<bus.vdc.video.sequence()<<'-'<<screenshots<<".png";
                        host.save_screenshot(path_utf8(std::filesystem::canonical(utf8_path(screenshot_dir))/name.str()));
                        ++screenshots;
#endif
                    }
                    last_host_action_error.clear();
                } catch(const std::exception& error) {last_host_action_error=error.what();}
            }
        };
        const auto host_actions_json=[&] {
            std::ostringstream json;
            json<<"{\"quick_saves\":"<<quick_saves<<",\"quick_loads\":"<<quick_loads<<",\"screenshots\":"<<screenshots
                <<",\"pending\":"<<host_actions.size()<<",\"last_error\":\"";
            for(const char c:last_host_action_error)json<<(c=='"' || c==char(92) || c<32 ? ' ':c);  // No JSON escapes needed.
            json<<"\"}";return json.str();
        };
        const auto queue_host_action=[&](HostAction action) {
            if(action!=HostAction::screenshot && quick_root.empty())throw pce::Fault("quick save/load requires --quick-state-dir");
            if(action==HostAction::screenshot && !screenshot_dir)throw pce::Fault("screenshots require --screenshot-dir");
#ifndef PCE_DESKTOP
            if(action==HostAction::screenshot)throw pce::Fault("screenshots require the desktop host");
#endif
            if(host_actions.size()<16)host_actions.push_back(action);
        };
        BranchPool branch_pool(branches_enabled);
        const auto branch_host_bytes=[&] {
            pce::CheckpointHostState state;
            for(unsigned slot=0;slot<5;++slot)state.scripted[slot]=static_cast<std::uint16_t>(pressed[slot]);
            state.remote=dev->input_masks();state.input_applied=input_applied;
            state.memory_requests=memory_write_requests;state.memory_changes=memory_bytes_changed;
            state.source_wav_frames=wave?wave->frames():0;state.next_poll=next_poll;
            return pce::encode_checkpoint_host(state);
        };
        const auto branch_seed=[&] {
            verify_checkpoint_inputs();const auto core=pce::encode_checkpoint(bus,s),host_before=branch_host_bytes();
            branch_pool.capacity(1,core.size());
            const auto handle=branch_pool.handle();
            std::map<std::string,std::vector<std::uint8_t>> staged;staged.emplace(handle,core);
            const auto digest=pce::checkpoint_hash(core);
            const auto response=std::string("{\"schema\":1,\"session\":")+branch_quote(branch_pool.session)+
                ",\"checkpoint_identity\":"+branch_quote(checkpoint_identity)+",\"core_sha256\":"+branch_quote(digest)+
                ",\"handle\":"+branch_quote(handle)+"}";
            verify_checkpoint_inputs();
            if(core!=pce::encode_checkpoint(bus,s)||host_before!=branch_host_bytes())throw pce::Fault("branch seed changed live CORE/HOST");
            branch_pool.cores.merge(staged);branch_pool.bytes+=core.size();++branch_pool.counter;return response;
        };
        const auto branch_drop=[&](const std::string& handle) {
            // Releasing an existing process-local allocation makes no execution
            // or source-admission claim. It remains possible after an input
            // changes; seed/batch still recheck immutable inputs on both sides.
            const auto found=branch_pool.cores.find(handle);
            if(found==branch_pool.cores.end())throw pce::Fault("unknown or expired branch handle");
            const auto response=std::string("{\"schema\":1,\"session\":")+branch_quote(branch_pool.session)+
                ",\"dropped\":"+branch_quote(handle)+"}";
            branch_pool.bytes-=found->second.size();branch_pool.cores.erase(found);return response;
        };
        const auto branch_batch=[&](const std::string& handle,const std::vector<std::uint8_t>& payload) {
            verify_checkpoint_inputs();const auto found=branch_pool.cores.find(handle);
            if(found==branch_pool.cores.end())throw pce::Fault("unknown or expired branch handle");
            const auto request=pce::decode_branch_request(payload);
            // Candidates run on CORE clones decoded with this bus's configuration,
            // so a recorder-profile session branches under the same profile. Its
            // standard-P1 / unplugged-P2..P5 input rule applies to every run.
            if(legacy_recorder)for(const auto& candidate:request.candidates)for(const auto& run:candidate.runs) {
                if(run.buttons[0]>255)throw pce::Fault("PCEHawk recorder branches require standard P1 inputs");
                for(unsigned slot=1;slot<5;++slot)if(run.buttons[slot])
                    throw pce::Fault("PCEHawk recorder branches require unplugged P2 through P5");
            }
            if(request.policy==pce::ExecutionPolicy::interpreter_only&&!reference_enabled)
                throw pce::Fault("interpreted branches require --dev-reference on");
            if(request.policy==pce::ExecutionPolicy::hybrid&&tier!="hybrid")
                throw pce::Fault("hybrid branches require a hybrid configured tier");
            // The estimated numeric JSON maximum is checked before simulation;
            // the actual encoding is bounded again before committing handles.
            std::uint64_t estimate=0;
            for(const auto& candidate:request.candidates){std::uint64_t frames=1;for(const auto& run:candidate.runs)frames+=run.frames;
                estimate+=1024+frames*(100+21*request.observations.size());}
            if(estimate>4*1024*1024)throw pce::Fault("combined branch report would exceed 4 MiB");
            const auto parent_core=pce::encode_checkpoint(bus,s),parent_host=branch_host_bytes();
            std::vector<pce::BranchOutcome> outcomes;
            try {outcomes=pce::evaluate_branches(found->second,bus,request,{},{},request.novelty?&branch_pool.seen:nullptr);}
            catch(...) {verify_checkpoint_inputs();
                if(parent_core!=pce::encode_checkpoint(bus,s)||parent_host!=branch_host_bytes())
                    throw pce::Fault("failed branch evaluation changed live CORE/HOST");
                throw;}
            std::map<std::string,std::vector<std::uint8_t>> staged;
            std::uint64_t added_bytes=0;
            std::ostringstream json;json<<"{\"schema\":1,\"session\":"<<branch_quote(branch_pool.session)
                <<",\"checkpoint_identity\":"<<branch_quote(checkpoint_identity)<<",\"results\":[";
            for(std::size_t index=0;index<outcomes.size();++index) {
                auto& out=outcomes[index];if(index)json<<',';
                json<<"{\"stop\":"<<branch_quote(pce::branch_stop_name(out.stop))<<",\"detail\":"<<branch_quote(out.detail);
                if(!out.endpoint_core.empty()) {
                    const auto key=branch_pool.handle(staged.size()+1),digest=pce::checkpoint_hash(out.endpoint_core);
                    added_bytes+=out.endpoint_core.size();branch_pool.capacity(staged.size()+1,added_bytes);
                    staged.emplace(key,std::move(out.endpoint_core));
                    json<<",\"handle\":"<<branch_quote(key)<<",\"core_sha256\":"<<branch_quote(digest);
                }else json<<",\"handle\":null,\"core_sha256\":null";
                json<<",\"initial_frame\":"<<out.initial_frame<<",\"initial_ticks\":"<<out.initial_ticks
                    <<",\"fresh_ticks\":"<<out.fresh_ticks<<",\"advanced_frames\":"<<out.advanced_frames
                    <<",\"imported_native\":"<<out.imported_native<<",\"imported_interpreted\":"<<out.imported_interpreted
                    <<",\"fresh_native\":"<<out.fresh_native<<",\"fresh_interpreted\":"<<out.fresh_interpreted
                    <<",\"fresh_guard_misses\":"<<out.fresh_guard_misses
                    <<",\"drained_pcm_frames\":"<<out.drained_pcm_frames<<",\"drained_pcm_hash\":"<<out.drained_pcm_hash;
                if(request.novelty)json<<",\"novelty\":{\"distinct\":"<<out.distinct_identities<<",\"novel\":"<<out.novel_identities
                    <<",\"unreadable\":"<<out.unreadable_identities<<",\"complete\":"<<(out.novelty_complete?"true":"false")<<"}";
                json
                    <<",\"samples\":[";
                for(std::size_t k=0;k<out.samples.size();++k){const auto& sample=out.samples[k];
                    if(k)json<<',';json<<"{\"frame\":"<<sample.frame<<",\"ticks\":"<<sample.ticks<<",\"values\":[";
                    for(std::size_t v=0;v<sample.values.size();++v)json<<(v?",":"")<<sample.values[v];json<<"]}";}
                json<<"]}";
            }
            json<<"]}";auto response=json.str();
            if(response.size()>4*1024*1024)throw pce::Fault("combined branch report exceeds 4 MiB");
            verify_checkpoint_inputs();
            if(parent_core!=pce::encode_checkpoint(bus,s)||parent_host!=branch_host_bytes())
                throw pce::Fault("branch evaluation changed live CORE/HOST");
            branch_pool.counter+=staged.size();branch_pool.bytes+=added_bytes;branch_pool.cores.merge(staged);
            // Only a fully committed batch extends the session's known identities.
            if(request.novelty)for(const auto& out:outcomes)for(const auto& key:out.novel) {
                if(branch_pool.seen.size()>=BranchPool::max_seen){branch_pool.seen_complete=false;break;}
                branch_pool.seen.insert(key);
            }
            return response;
        };
        const auto write_pcm_status=[&](std::ostream& json) {
            const auto& p=bus.pcm;
            json<<"\"audio_output\":{\"enabled\":"<<(p.enabled?"true":"false")
                <<",\"sample_rate\":"<<p.output_rate()<<",\"channels\":2,\"frames\":"<<p.frames
                <<",\"psg_nonzero\":"<<p.psg_nonzero<<",\"adpcm_nonzero\":"<<p.adpcm_nonzero
                <<",\"cdda_nonzero\":"<<p.cdda_nonzero<<",\"mixed_nonzero\":"<<p.mixed_nonzero
                <<",\"peak\":"<<p.peak<<",\"pcm_hash\":"<<p.pcm_hash
                <<",\"discarded_frames\":"<<p.discarded_frames<<",\"wav_frames\":"<<(wave?wave->frames():0)
                <<",\"wav_truncated\":"<<(wave&&wave->truncated()?"true":"false");
            if(p.timing()==pce::AudioTiming::gear)json<<",\"timing\":\"gear-v1\"";
            if(p.profile()==pce::AudioProfile::filtered) {
                const auto processing=p.processing_stats();
                json<<",\"processing\":{\"profile\":\"filtered-v1\",\"source_rate\":44100"
                    <<",\"source_frames\":"<<processing.source_frames<<",\"raw_pcm_hash\":"<<processing.raw_pcm_hash
                    <<",\"raw_peak\":"<<processing.raw_peak<<",\"raw_mixed_nonzero\":"<<processing.raw_mixed_nonzero
                    <<",\"resampler\":\""<<(p.output_rate()==48000?"sinc64-q30-v1":"identity")
                    <<"\",\"latency_source_frames\":"<<processing.latency_source_frames<<",\"tail_flushed\":false}";
            }
#ifdef PCE_DESKTOP
            json<<",\"device_open\":"<<(audio_device?"true":"false")
                <<",\"fast_forward_muted\":"<<(fast_forward?"true":"false");
            if(audio_device) {
                const auto& a=audio_device->stats();
                json<<",\"host\":{\"submitted_frames\":"<<a.submitted_frames<<",\"dropped_frames\":"<<a.dropped_frames
                    <<",\"clears\":"<<a.clears<<",\"pauses\":"<<a.pauses<<",\"queued_frames\":"<<a.queued_frames
                    <<",\"peak_queue_frames\":"<<a.peak_queue_frames;
                if(p.profile()==pce::AudioProfile::filtered)
                    json<<",\"input_rate\":"<<a.input_rate<<",\"device_rate\":"<<a.device_rate
                        <<",\"device_channels\":"<<a.device_channels<<",\"device_format\":"<<a.device_format;
                json<<'}';
            }
#endif
            json<<'}';
        };
        // Stored state only: diagnostics must not acknowledge ports or advance clocks.
        const auto write_sense_status=[&](std::ostream& json) {
            const auto& sense=bus.cd.pending_sense;
            json<<"\"cd_sense\":{\"commands\":"<<bus.cd.sense_commands
                <<",\"errors\":"<<bus.cd.sense_errors<<",\"pending\":{\"key\":"<<unsigned(sense.key)
                <<",\"asc\":"<<unsigned(sense.asc)<<",\"ascq\":"<<unsigned(sense.ascq)
                <<",\"fru\":"<<unsigned(sense.fru)<<",\"failed_lba\":";
            if(sense.failed_lba)json<<*sense.failed_lba;else json<<"null";
            json<<"}}";
        };
        const auto unknown_policy_name=[&]() {
            switch(bus.cd.unknown_policy) {
            case pce::CdUnknownPolicy::fault:return "fault";
            case pce::CdUnknownPolicy::gear_good:return "gear-good";
            case pce::CdUnknownPolicy::nec_invalid:return "nec-invalid";
            }
            throw pce::Fault("invalid CD unknown-command policy");
        };
        const auto write_unknown_status=[&](std::ostream& json) {
            const char* drive_timing=nullptr;
            switch(bus.cd.timing_profile) {
            case pce::CdTimingProfile::fixed:drive_timing="fixed";break;
            case pce::CdTimingProfile::gear_distance:drive_timing="gear-distance";break;
            default:throw pce::Fault("invalid CD timing profile");
            }
            json<<"\"cd_timing\":{\"profile\":\""<<drive_timing<<"\"},";
            const char* subchannel_profile=nullptr;
            switch(bus.cd.subchannel_profile) {
            case pce::CdSubchannelProfile::synthesized:subchannel_profile="synthesized";break;
            case pce::CdSubchannelProfile::captured_q:subchannel_profile="captured-q";break;
            default:throw pce::Fault("invalid CD subchannel profile");
            }
            json<<"\"cd_subchannel\":{\"profile\":\""<<subchannel_profile<<"\"";
            if(bus.cd.subchannel_profile==pce::CdSubchannelProfile::captured_q) {
                const auto& q=bus.cd.subchannel;
                json<<",\"samples\":"<<q.samples<<",\"missing\":"<<q.missing
                    <<",\"crc_errors\":"<<q.crc_errors<<",\"last_valid\":"<<(q.last_valid ? "true":"false")
                    <<",\"position_valid\":"<<(q.position_valid ? "true":"false")<<",\"sampled_lba\":";
                if(q.sampled_lba)json<<*q.sampled_lba;else json<<"null";
                for(const auto& entry:{std::pair{"last",&q.last},std::pair{"position",&q.position}}) {
                    json<<",\""<<entry.first<<"\":[";
                    for(unsigned i=0;i<12;++i)json<<(i ? ",":"")<<unsigned((*entry.second)[i]);
                    json<<']';
                }
            }
            json<<"},";
            json<<"\"cd_unknown\":{\"policy\":\""<<unknown_policy_name()
                <<"\",\"accepted_responses\":"<<bus.cd.unknown_commands
                <<",\"invalid_responses\":"<<bus.cd.invalid_commands<<",\"opcodes\":[";
            bool first=true;
            for(unsigned i=0;i<256;++i) if(bus.cd.unknown_opcodes[i]) {
                json<<(first ? "":",")<<"{\"opcode\":"<<i<<",\"attempts\":"<<bus.cd.unknown_opcodes[i]<<'}';
                first=false;
            }
            json<<"],\"last_command\":[";
            for(unsigned i=0;i<bus.cd.last_unknown_size;++i)
                json<<(i ? ",":"")<<unsigned(bus.cd.last_unknown_command[i]);
            json<<"],\"origin\":";
            const auto& origin=bus.cd.last_unknown_origin;
            if(!origin.valid) json<<"null";
            else {
                json<<"{\"pc\":"<<origin.pc<<",\"ticks\":"<<origin.ticks<<",\"mpr\":[";
                for(unsigned i=0;i<8;++i) json<<(i ? ",":"")<<unsigned(origin.mpr[i]);
                json<<"],\"physical_pc\":"<<((unsigned(origin.mpr[origin.pc>>13])<<13)|(origin.pc&8191))
                    <<",\"fetch\":[";
                for(unsigned i=0;i<7;++i) {
                    if(i) json<<',';
                    if(origin.readable&(1u<<i)) json<<unsigned(origin.fetch[i]);else json<<"null";
                }
                json<<"]}";
            }
            json<<'}';
        };
        const auto write_audio_status=[&](std::ostream& json) {
            const auto& audio=bus.cd.audio;
            const auto& adpcm=bus.adpcm;
            json<<"\"cd_audio\":{\"enabled\":"<<(bus.cd.audio_enabled ? "true":"false")
                <<",\"state\":"<<audio.state<<",\"stop_mode\":"<<audio.stop_mode
                <<",\"start_lba\":"<<audio.start_lba<<",\"current_lba\":"<<audio.current_lba
                <<",\"stop_lba\":"<<audio.stop_lba<<",\"seek_start_lba\":"<<audio.seek_start_lba
                <<",\"deadline\":"<<audio.deadline<<",\"seek_deadline\":"<<audio.seek_deadline
                <<",\"sector_deadline\":"<<audio.sector_deadline<<",\"playback_deadline\":"<<audio.playback_deadline
                <<",\"sectors_played\":"<<audio.sectors_played<<",\"commands\":"<<audio.commands
                <<",\"sector_fraction\":"<<audio.sector_fraction<<",\"fader\":"<<unsigned(audio.fader)
                <<",\"fade_start\":"<<audio.fade_start<<",\"fade_duration\":"<<audio.fade_duration
                <<"},\"adpcm\":{\"enabled\":"<<(adpcm.enabled ? "true":"false")
                <<",\"playing\":"<<(adpcm.playing ? "true":"false")
                <<",\"play_pending\":"<<(adpcm.play_pending ? "true":"false")
                <<",\"nibble\":"<<(adpcm.nibble ? "true":"false")
                <<",\"end_irq\":"<<(adpcm.end_irq ? "true":"false")
                <<",\"half_irq\":"<<(adpcm.half_irq ? "true":"false")
                <<",\"control\":"<<unsigned(adpcm.control)<<",\"dma\":"<<unsigned(adpcm.dma)
                <<",\"sample_rate\":"<<unsigned(adpcm.sample_rate)<<",\"last_nibble\":"<<unsigned(adpcm.last_nibble)
                <<",\"address\":"<<adpcm.address<<",\"read_address\":"<<adpcm.read_address
                <<",\"write_address\":"<<adpcm.write_address<<",\"length\":"<<adpcm.length
                <<",\"master_ticks\":"<<adpcm.master_ticks<<",\"read_deadline\":"<<adpcm.read_deadline
                <<",\"write_deadline\":"<<adpcm.write_deadline<<",\"dma_deadline\":"<<adpcm.dma_deadline
                <<",\"sample_phase\":"<<adpcm.sample_phase<<",\"samples\":"<<adpcm.samples
                <<",\"reads\":"<<adpcm.reads<<",\"writes\":"<<adpcm.writes<<",\"dma_bytes\":"<<adpcm.dma_bytes<<'}';
            if(bus.pcm.enabled){json<<',';write_pcm_status(json);}
        };
        const auto pump=[&] {
#ifdef PCE_DESKTOP
            if(!host.poll()) host_quit=true;
            for(const auto hotkey:host.take_hotkeys()) {
                if(hotkey==pce::DesktopHotkey::quick_save)queue_host_action(HostAction::quick_save);
                else if(hotkey==pce::DesktopHotkey::quick_load)queue_host_action(HostAction::quick_load);
                else if(hotkey==pce::DesktopHotkey::screenshot)queue_host_action(HostAction::screenshot);
            }
            fast_forward_held=host.fast_forward_held();
            host.set_speed(fast_forward_held ? static_cast<unsigned>(ff_speed):1);
            if(bus.vdc.video.sequence() && bus.vdc.video.sequence()!=last_presented)publish_frame();
#ifdef PCE_PORT_RENDERER
            // Display-paced (#154): pump() runs about every millisecond of guest
            // time while emulating, well inside the clock's 2 ms margin.
            if(!paused() && host.display_present_due(s.ticks))display_present();
#endif
#ifdef PCE_PORT_RENDERER
            if(seen_resize_events!=host.stats().resize_events) {
                seen_resize_events=host.stats().resize_events;
                redraw_adaptive_view();
            }
#endif
#endif
            apply_buttons();
            if(dev) {
                pce::DevSnapshot snapshot;
                snapshot.bus_trace_summary=bus_trace_summary;
                if(disc_origin)snapshot.disc_origin=[&](std::uint32_t address,unsigned length) {
                    return disc_origin->json(address,length);
                };
                snapshot.frame=bus.vdc.video.sequence();snapshot.ticks=s.ticks;
                snapshot.host_action=[&](const std::string& action) {
                    if(action=="quick_save")queue_host_action(HostAction::quick_save);
                    else if(action=="quick_load")queue_host_action(HostAction::quick_load);
                    else if(action=="screenshot")queue_host_action(HostAction::screenshot);
                    else throw pce::Fault("hotkey action must be quick_save, quick_load or screenshot");
                    return std::string("{\"queued\":")+std::to_string(host_actions.size())+"}";
                };
                snapshot.frame_ticks=bus.vdc.video.completed_ticks();
                snapshot.apply_input=apply_buttons;
                if(legacy_recorder)snapshot.validate_input=[](const std::array<std::uint16_t,5>& masks) {
                    if(masks[0]>255)throw pce::Fault("PCEHawk recorder remote input requires standard P1");
                    for(unsigned slot=1;slot<5;++slot)if(masks[slot])
                        throw pce::Fault("PCEHawk recorder remote input requires unplugged P2 through P5");
                };
                snapshot.reference_selected=reference_selected;
                snapshot.location=[&] {return pce::DevLocation{s.pc,s.mpr,s.native_steps,s.interpreter_steps};};
                if(reference_enabled && memory_write_enabled)snapshot.write_cpu=[&](const std::vector<std::uint8_t>& data,const std::vector<std::uint8_t>& expected) {
                    std::vector<std::uint8_t> current{static_cast<std::uint8_t>(s.pc),static_cast<std::uint8_t>(s.pc>>8),s.a,s.x,s.y,s.sp,s.p};
                    current.insert(current.end(),s.mpr.begin(),s.mpr.end());
                    if(data.size()!=15 || expected!=current)throw pce::Fault("CPU seed compare-and-set mismatch");
                    s.pc=static_cast<std::uint16_t>(data[0]|(unsigned(data[1])<<8));
                    s.a=data[2];s.x=data[3];s.y=data[4];s.sp=data[5];s.p=data[6];
                    std::copy(data.begin()+7,data.end(),s.mpr.begin());
                    if(disc_origin)disc_origin->reset();
#ifdef PCE_DESKTOP
                    if(data!=current)++presentation_epoch;
#endif
                };
                if(reference_enabled)snapshot.reference_frames=[&] {
                    if(reference_selected)return; // Same policy, another bounded segment.
                    if(dispatch_started || capture_started)
                        throw pce::Fault("reference selection requires a fresh window before first dispatch or capture");
                    if(code_capture)code_capture->set_execution_policy(true,tier,static_cast<unsigned>(native_span_limit));
                    reference_selected=true;
                };
                if(checkpoint_directory) {
                    snapshot.save_checkpoint=save_checkpoint;snapshot.load_checkpoint=load_checkpoint;
                }
                if(branches_enabled){snapshot.branch_seed=branch_seed;snapshot.branch_batch=branch_batch;snapshot.branch_drop=branch_drop;}
#ifdef PCE_DESKTOP
                snapshot.local_paused=host.paused();
#endif
                const auto capture_window=[&](std::string capture) {
                    capture.pop_back();
                    std::ostringstream json;
                    json<<capture<<",\"window\":{\"requested_start_frame\":"<<observation_start
                        <<",\"started\":"<<(capture_started?"true":"false")
                        <<",\"current_frame\":"<<bus.vdc.video.sequence()<<",\"current_ticks\":"<<s.ticks
                        <<",\"current_native_steps\":"<<s.native_steps<<",\"current_interpreter_steps\":"<<s.interpreter_steps;
                    if(capture_started)json<<",\"actual_start_frame\":"<<capture_actual_frame
                        <<",\"actual_start_ticks\":"<<capture_actual_ticks
                        <<",\"native_steps_before\":"<<capture_native_before
                        <<",\"interpreter_steps_before\":"<<capture_interpreted_before;
                    json<<"}}";return json.str();
                };
                snapshot.capture_summary=[&] {
                    if(!code_capture)return std::string("{\"schema\":1,\"runtime_abi\":")+std::to_string(pce::abi_version)+",\"enabled\":false}";
                    return capture_window(code_capture->summary_json());
                };
                if(code_capture)snapshot.capture_sources=[&](std::uint64_t retired,std::uint32_t offset,std::uint32_t limit) {
                    return capture_window(code_capture->sources_json(retired,offset,limit));
                };
                if(code_capture) {
                    snapshot.capture_capacity=static_cast<std::uint32_t>(code_capture->capacity());
                    snapshot.capture_identities=[&](std::uint64_t retired,std::uint32_t offset,std::uint32_t limit) {
                        return capture_window(code_capture->sources_json(retired,offset,limit,true));
                    };
                }
                snapshot.capture_video_state=[&](bool on) {bus.vdc.video.capture_state(on);};
                snapshot.video_state=[&] {return bus.vdc.video.state();};
                snapshot.read_memory=[&](std::uint32_t address,std::uint32_t count) {
                    if(!count || count>65536 || address>=0x200000 || count>0x200000-address) throw pce::Fault("debug memory range out of bounds");
                    for(std::uint32_t i=0;i<count;++i) {
                        const auto kind=bus.kind[(address+i)>>13];
                        if(kind!=pce::BankKind::ram && kind!=pce::BankKind::rom) throw pce::Fault("debug memory reads require RAM or ROM; MMIO/BRAM/unmapped rejected");
                    }
                    std::vector<std::uint8_t> result;
                    result.reserve(count);
                    for(std::uint32_t i=0;i<count;++i) result.push_back(*bus.peek(address+i));
                    return result;
                };
                if(memory_write_enabled) snapshot.write_memory=[&](std::uint32_t address,const std::vector<std::uint8_t>& data,const std::vector<std::uint8_t>& expected) {
                    if(data.empty() || data.size()>256 || data.size()!=expected.size() || address>=0x200000 || data.size()>0x200000-address) throw pce::Fault("debug memory range out of bounds");
                    // Preflight the expected bytes; write_guest_ram then checks RAM
                    // and commits the whole write or none of it.
                    for(std::size_t i=0;i<data.size();++i) {
                        const auto pa=static_cast<std::uint32_t>(address+i);
                        if(bus.kind[pa>>13]!=pce::BankKind::ram) throw pce::Fault("debug memory writes require RAM; ROM/MMIO/BRAM/unmapped rejected");
                        if((*bus.bytes)[bus.backing_address(pa)]!=expected[i]) throw pce::Fault("debug memory expected bytes mismatch");
                    }
                    if(memory_write_requests==std::numeric_limits<std::uint64_t>::max() || data.size()>std::numeric_limits<std::uint64_t>::max()-memory_bytes_changed) throw pce::Fault("debug memory counter overflow");
                    const auto changed=pce::write_guest_ram(bus,address,data);
                    if(disc_origin)disc_origin->invalidate(address,data.size());
                    ++memory_write_requests; memory_bytes_changed+=changed;
#ifdef PCE_DESKTOP
                    if(changed)++presentation_epoch;
#endif
                };
                snapshot.status=[&] {
                    std::ostringstream json;
                    json<<'{';
                    if(title_adapter.compiled())json<<"\"title_adapter\":"<<title_adapter.status_json()<<',';
                    if(firmware.any())json<<"\"firmware_services\":"<<firmware_status_json()<<',';
#ifdef PCE_PORT_RENDERER
                    if(port_view)json<<"\"port_renderer\":"<<port_renderer_json()<<',';
#endif
                    if(reference_enabled)json<<"\"execution_policy\":"<<execution_policy_json()<<',';
                    if(checkpoint_inspect)json<<"\"checkpoint_identity\":\""<<checkpoint_identity<<"\",";
                    if(checkpoint_directory)json<<"\"checkpoint\":"<<checkpoint_window_json()<<',';
                    if(bus.vdc.raster.enabled) {write_vdc_access_status(json);json<<',';}
                    if(reset_boot)json<<"\"boot\":"<<boot_json()<<',';
                    if(hucard_boot && hucard_profile!=pce::HuCardProfile::base) {write_cartridge_status(json);json<<',';}
                    if(bus.arcade_card) {write_arcade_status(json);json<<',';}
#ifdef PCE_DESKTOP
                    json<<"\"desktop\":{";write_presentation_effect_status(json);
#ifdef PCE_PORT_RENDERER
                    json<<',';write_display_status(json);
#endif
                    json<<"},";
#endif
                    if(!cheats.empty())json<<"\"cheats\":"<<cheats.status_json()<<',';
                    if(!quick_root.empty() || screenshot_dir)json<<"\"host_actions\":"<<host_actions_json()<<',';
                    json<<"\"debug_memory\":{\"write_enabled\":"<<(memory_write_enabled ? "true":"false")
                        <<",\"write_requests\":"<<memory_write_requests<<",\"bytes_changed\":"<<memory_bytes_changed
                        <<"},\"pc\":"<<s.pc<<",\"native_steps\":"<<s.native_steps<<",\"interpreter_steps\":"<<s.interpreter_steps
                        <<",\"irq_entries\":"<<s.irq_entries<<",\"rti_steps\":"<<s.rti_steps<<",\"sectors_read\":"<<bus.cd.sectors_read
                        <<",\"read_errors\":"<<bus.cd.read_errors<<",\"unknown_commands\":"<<bus.cd.unknown_commands
                        <<",\"adpcm_dma_bytes\":"<<bus.adpcm.dma_bytes<<",\"buttons\":[";
                    for(unsigned slot=0;slot<5;++slot) json<<(slot ? ",":"")<<effective_buttons(slot);
                    json<<"],\"cpu\":{\"a\":"<<unsigned(s.a)<<",\"x\":"<<unsigned(s.x)<<",\"y\":"<<unsigned(s.y)
                        <<",\"sp\":"<<unsigned(s.sp)<<",\"p\":"<<unsigned(s.p)<<",\"clock_divisor\":"<<s.clock_divisor
                        <<",\"mpr_latch\":"<<unsigned(s.mpr_latch)<<",\"irq_sampled\":"<<unsigned(s.irq_sampled)
                        <<",\"irq_vector\":"<<s.irq_vector<<",\"mpr\":[";
                    for(unsigned i=0;i<8;++i) json<<(i ? ",":"")<<unsigned(s.mpr[i]);
                    json<<"],\"physical_pc\":"<<pce::Bus::physical(s,s.pc)<<",\"instruction_bytes\":[";
                    for(unsigned i=0;i<7;++i) {
                        const auto byte=bus.peek(pce::Bus::physical(s,static_cast<std::uint16_t>(s.pc+i)));
                        if(i) json<<',';
                        if(byte) json<<unsigned(*byte);else json<<"null";
                    }
                    json<<"],\"instruction_physical\":[";
                    for(unsigned i=0;i<7;++i) json<<(i ? ",":"")<<pce::Bus::physical(s,static_cast<std::uint16_t>(s.pc+i));
                    json<<"],\"instruction_generations\":[";
                    for(unsigned i=0;i<7;++i) json<<(i ? ",":"")<<bus.generation[pce::Bus::physical(s,static_cast<std::uint16_t>(s.pc+i))>>13];
                    json<<"]},\"cd_control\":{\"enabled\":"<<(bus.cd.enabled ? "true":"false")
                        <<",\"bram_seeded\":"<<(bram_path ? "true":"false")
                        <<",\"irq_enable\":"<<unsigned(bus.cd.interrupt_enable)<<",\"irq_active\":"<<unsigned(bus.cd.interrupt_active)
                        <<",\"ack\":"<<(bus.cd.ack ? "true":"false")<<",\"reset\":"<<unsigned(bus.cd.reset)
                        <<",\"reads\":"<<bus.cd.reads<<",\"writes\":"<<bus.cd.writes
                        <<"},\"scsi\":{\"enabled\":"<<(bus.cd.scsi.enabled ? "true":"false")
                        <<",\"phase\":"<<bus.cd.scsi.phase<<",\"signals\":"<<bus.cd.scsi.signals
                        <<",\"status_pending\":"<<(bus.cd.scsi.status_pending ? "true":"false")
                        <<",\"host_latch\":"<<unsigned(bus.cd.scsi.latch)<<",\"drive_data\":"<<unsigned(bus.cd.scsi.data)
                        <<",\"master_ticks\":"<<bus.cd.scsi.master_ticks<<",\"event\":"<<bus.cd.scsi.event
                        <<",\"deadline\":"<<bus.cd.scsi.deadline<<",\"auto_ack_deadline\":"<<bus.cd.scsi.auto_ack_deadline
                        <<",\"response_length\":"<<bus.cd.scsi.response_size<<",\"response_index\":"<<bus.cd.scsi.response_index
                        <<",\"data_bytes_acked\":"<<bus.cd.data_bytes_acked<<",\"toc_replies\":"<<bus.cd.toc_replies
                        <<",\"provider_attached\":"<<(bus.cd.provider ? "true":"false")
                        <<",\"read_active\":"<<(bus.cd.scsi.read_active ? "true":"false")
                        <<",\"load_lba\":"<<bus.cd.scsi.load_lba<<",\"load_remaining\":"<<bus.cd.scsi.load_remaining
                        <<",\"load_deadline\":"<<bus.cd.scsi.load_deadline<<",\"current_lba\":"<<bus.cd.scsi.current_lba
                        <<",\"read_commands\":"<<bus.cd.read_commands<<",\"read_retries\":"<<bus.cd.read_retries
                        <<",\"command_size\":"<<bus.cd.scsi.command_size<<",\"last_command\":[";
                    for(unsigned i=0;i<bus.cd.scsi.last_command_size && i<bus.cd.scsi.last_command.size();++i)
                        json<<(i ? ",":"")<<unsigned(bus.cd.scsi.last_command[i]);
                    json<<"]},";
                    if(bus.cd.sense_commands || bus.cd.sense_errors) {write_sense_status(json);json<<',';}
                    write_unknown_status(json);json<<',';write_audio_status(json);
                    json<<",\"vdc\":{\"enabled\":"<<(bus.vdc.enabled ? "true":"false")
                        <<",\"status\":"<<unsigned(bus.vdc.status)<<",\"irq1\":"<<(bus.vdc.irq1 ? "true":"false")
                        <<",\"selected\":"<<unsigned(bus.vdc.selected)<<",\"registers\":[";
                    for(unsigned i=0;i<bus.vdc.reg.size();++i) json<<(i ? ",":"")<<bus.vdc.reg[i];
                    json<<"],\"satb\":[";
                    for(unsigned i=0;i<bus.vdc.satb.size();++i) json<<(i ? ",":"")<<bus.vdc.satb[i];
                    json<<"],\"vram_changes\":"<<bus.vdc.vram_changes<<",\"reads\":"<<bus.vdc.reads
                        <<",\"writes\":"<<bus.vdc.writes<<",\"satb_pending\":"<<bus.vdc.satb_pending
                        <<",\"vram_dma_pending\":"<<bus.vdc.vram_dma_pending
                        <<"},\"raster\":{\"enabled\":"<<(bus.vdc.raster.enabled ? "true":"false")
                        <<",\"master_ticks\":"<<bus.vdc.raster.master_ticks<<",\"line\":"<<bus.vdc.raster.line
                        <<",\"dot\":"<<bus.vdc.raster.dot<<",\"hclock\":"<<bus.vdc.raster.hclock
                        <<",\"frames\":"<<bus.vdc.raster.frames<<",\"vblank_events\":"<<bus.vdc.raster.vblank_events
                        <<",\"rcr_events\":"<<bus.vdc.raster.rcr_events<<",\"h_state\":"<<bus.vdc.raster.h_state
                        <<",\"v_state\":"<<bus.vdc.raster.v_state<<",\"raster_line\":"<<bus.vdc.raster.raster_line
                        <<"},\"interrupts\":{\"enabled\":"<<(bus.irq.enabled ? "true":"false")
                        <<",\"mask\":"<<unsigned(bus.irq.mask)<<",\"external\":"<<unsigned(bus.irq.external)
                        <<",\"timer_pending\":"<<(bus.irq.timer_pending ? "true":"false")
                        <<",\"timer_counter\":"<<unsigned(bus.irq.timer_counter)<<",\"timer_deadline\":"<<bus.irq.timer_deadline
                        <<"}}";return json.str();
                };
                snapshot.capture=[&](bool present) {
                    if(!bus.vdc.video.sequence()) throw pce::Fault("no completed video frame to capture");
                    if(!present) return bus.vdc.video.completed();
#ifdef PCE_DESKTOP
                    return host.readback();
#else
                    throw pce::Fault("SDL presentation is unavailable in the headless runner");
#endif
                };
#ifdef PCE_DESKTOP
                snapshot.resize_window=[&](unsigned width,unsigned height) {
                    host.resize_window(width,height);
#ifdef PCE_PORT_RENDERER
                    redraw_adaptive_view();
#endif
                };
                snapshot.display_settings=[&](const pce::DevDisplayRequest& request) {
                    if(request.action=="preview") {
                        pce::DesktopSettings next;
                        next.width=request.width;next.height=request.height;next.fullscreen=request.fullscreen!=0;
                        next.mode=request.mode=="square" ? pce::DisplayMode::square:
                            request.mode=="4:3" ? pce::DisplayMode::four_three:
                            request.mode=="16:9" ? pce::DisplayMode::sixteen_nine:pce::DisplayMode::integer;
                        next.filter=request.filter=="linear" ? pce::DisplayFilter::linear:pce::DisplayFilter::nearest;
                        host.preview_display(next,request.timeout_ms);
                    } else if(request.action=="confirm")host.confirm_display();
                    else if(request.action=="cancel")host.cancel_display();
                    const auto current=host.display_settings();
                    const char* mode=current.mode==pce::DisplayMode::square ? "square":
                        current.mode==pce::DisplayMode::four_three ? "4:3":
                        current.mode==pce::DisplayMode::sixteen_nine ? "16:9":"integer";
                    std::ostringstream result;
                    result<<"{\"pending\":"<<(host.display_change_pending()?"true":"false")
                        <<",\"width\":"<<current.width<<",\"height\":"<<current.height
                        <<",\"fullscreen\":"<<(current.fullscreen?"true":"false")
                        <<",\"mode\":\""<<mode<<"\",\"filter\":\""
                        <<(current.filter==pce::DisplayFilter::linear?"linear":"nearest")<<"\"}";
                    return result.str();
                };
#endif
                dev->poll(snapshot);
                if(dev->quit_requested()) host_quit=true;
            }
            apply_buttons();
            // A quiescent pause is observational: checkpoint I/O must not drain
            // guest PCM or alter the FIR/queue state between save and resume.
            if(!paused())drain_audio();
#ifdef PCE_DESKTOP
            if(audio_device)audio_device->set_paused(fast_forward || fast_forward_held || paused());
#endif
            if(wall_limit && std::chrono::steady_clock::now()-wall_start>=std::chrono::seconds(wall_limit)) wall_expired=true;
        };
        std::uint64_t span_batches=0,span_generated_calls=0,span_native=0,span_interpreted=0,
                      span_local_continuations=0,span_max_completed=0;
        std::optional<pce::CodeCapture::Pending> capture_pending;
#ifdef PCE_TITLE_ADAPTER
        std::optional<pce::TitleAdapterRuntime::Pending> title_pending;
#endif
        const auto before_instruction=[&]() -> bool {
                if(dev && dev->instruction_control())dev->instruction_boundary({s.pc,s.mpr,s.native_steps,s.interpreter_steps},s.ticks);
                if(s.ticks>=next_poll && (dev || wall_limit || audio_enabled
#ifdef PCE_DESKTOP
                    || true
#endif
                )) {next_poll=s.ticks+20000;pump();}
#ifdef PCE_DESKTOP
                if(paused()) host.reset_pacing();
#endif
                while(paused() && !host_quit && !wall_expired) {
                    pump();
                    std::this_thread::sleep_for(std::chrono::milliseconds(1));
                }
                if(host_quit || wall_expired) return false;
                if(!host_actions.empty()) return false;  // Performed by the dispatch loop.
                apply_script(s.ticks);
                // The game's IPL handoff: the first instruction from outside the
                // card's ROM and work RAM (where its own stubs run).
                if(boot_state_out && !boot_state_written) {
                    const auto bank=pce::Bus::physical(s,s.pc)>>13;
                    if(bank>=0x20 && !(bank>=0xF8 && bank<=0xFB)) {
                        pce::BootStateHeader header;
                        header.bios_sha256=pce::image_sha256(bios_path);header.card_data_sha256=boot_card_data_sha256;
                        header.disc_sha256=disc_path ? pce::image_sha256(disc_path):std::string();
                        header.pc=s.pc;header.mpr=s.mpr;header.ticks=s.ticks;
                        pce::write_boot_state(boot_state_out,header,pce::encode_boot_state(bus,s));
                        boot_state_written=true;
                        return false;
                    }
                }
                if(code_capture && (!capture_start_frame || bus.vdc.video.sequence()>=observation_start)) {
                    if(!capture_started) {
                        capture_started=true;capture_actual_frame=bus.vdc.video.sequence();capture_actual_ticks=s.ticks;
                        capture_native_before=s.native_steps;capture_interpreted_before=s.interpreter_steps;
                    }
                    capture_pending=code_capture->before(bus,s);
                }
#ifdef PCE_TITLE_ADAPTER
                if(title_adapter_enabled)title_pending=title_adapter.before(bus,s);
#endif
                return true;
        };
        const auto finish_capture=[&]() {
                if(capture_pending) {
                    const auto pending=*capture_pending;capture_pending.reset();
                    code_capture->after(pending,s);
                }
        };
        const auto after_instruction=[&]() {
                finish_capture();
                if(!cheats.empty() && bus.vdc.video.sequence()!=cheat_frame) {
                    // A guest frame just completed: write before the next one runs.
                    cheat_frame=bus.vdc.video.sequence();
                    cheats.frame_boundary(bus,[&](std::uint32_t address,std::span<const std::uint8_t> data) {
                        const auto changed=pce::write_guest_ram(bus,address,data);
                        if(changed && disc_origin)disc_origin->invalidate(address,data.size());
#ifdef PCE_DESKTOP
                        if(changed)++presentation_epoch;
#endif
                        return changed;
                    });
                }
#ifdef PCE_TITLE_ADAPTER
                if(title_pending) {
                    const auto pending=*title_pending;title_pending.reset();
                    const auto previous_events=title_adapter.stats().matched_events;
                    title_adapter.after(pending,bus,s);
                    if(title_audit && title_adapter.stats().matched_events!=previous_events)
                        title_audit->write(title_adapter.last_audit_json(),true);
                }
#endif
#ifdef PCE_DESKTOP
                if(bus.vdc.video.sequence() && bus.vdc.video.sequence()!=last_presented) {
                    publish_frame();
#ifdef PCE_PORT_RENDERER
                    if(host.display_paced())host.pace(bus.vdc.video.completed_ticks(),display_present);
                    else
#endif
                    host.pace(bus.vdc.video.completed_ticks());
                }
#endif
        };
        try {
            // Complete startup TCP restore while no dispatch call holds an old
            // deadline by value (also important for native-span entry hooks).
            while(paused() && !host_quit && !wall_expired) {
                pump();std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }
            dispatch_started=true;
            for(std::uint64_t i=0; i<max_steps;) {
                if(!host_actions.empty() && !host_quit && !wall_expired)run_host_actions();
#ifdef PCE_NATIVE_SPAN
                if(native_span_option && !reference_selected && !bus_trace && !firmware.any()) {
                    struct BoundaryContext {
                        const decltype(before_instruction)& before;const decltype(after_instruction)& after;
                        const decltype(finish_capture)& finish;pce::NativeSpan* span=nullptr;
                    };
                    BoundaryContext context{before_instruction,after_instruction,finish_capture};
                    pce::SpanHooks hooks{&context,
                        [](void* p,pce::Bus&,pce::Cpu&){return static_cast<BoundaryContext*>(p)->before();},
                        [](void* p,pce::Bus&,pce::Cpu&){
                            auto& c=*static_cast<BoundaryContext*>(p);
                            if(c.span && c.span->aborting)c.finish();else c.after();}};
                    pce::NativeSpan span(static_cast<unsigned>(std::min<std::uint64_t>(native_span_limit,max_steps-i)),hooks);
                    context.span=&span;
                    const auto aggregate=[&] {
                        ++span_batches;span_generated_calls+=span.generated_calls;
                        span_native+=span.native_completed;span_interpreted+=span.interpreted_completed;
                        span_local_continuations+=span.local_continuations;
                        span_max_completed=std::max(span_max_completed,span.completed);
                    };
                    try {status=pce::dispatch_span(bus,s,deadline,tier=="hybrid",span,pce::generated_span);}
                    catch(...) {aggregate();throw;}
                    aggregate();i+=span.completed;
                    if(host_quit || wall_expired || (span.stopped && !span.completed && status==pce::Exit::executed && host_actions.empty())) break;
                } else
#endif
                {
                    if(!before_instruction()) {
                        if(!host_actions.empty() && !host_quit && !wall_expired)continue;
                        break;
                    }
                    const auto n=s.native_steps,interpreted=s.interpreter_steps;
                    const auto aggregate=[&] {
                        if(native_span_option && !reference_selected) {
                            ++span_batches;++span_generated_calls;
                            span_native+=s.native_steps-n;span_interpreted+=s.interpreter_steps-interpreted;
                            span_max_completed=std::max(span_max_completed,s.native_steps-n+s.interpreter_steps-interpreted);
                        }
                    };
                    if(bus_trace && !bus_trace_attached) {
                        if(checkpoint_resumed)bus_trace_origin=pce::BusTraceCheckpointOrigin{
                            checkpoint_origin_sha,checkpoint_origin_cpu.ticks,checkpoint_origin_frame,
                            checkpoint_origin_cpu.native_steps,checkpoint_origin_cpu.interpreter_steps};
                        bus_trace->attach(bus,s);bus_trace_attached=true;
                    }
                    if(firmware_verifier)firmware_verifier->begin(bus,s);
                    try {status=pce::step(bus,s,deadline,reference_selected ? pce::ExecutionPolicy::interpreter_only:
                        (tier=="hybrid" ? pce::ExecutionPolicy::hybrid:pce::ExecutionPolicy::native_only));}
                    catch(...) {aggregate();finish_capture();throw;}
                    aggregate();
                    if(firmware_verifier && status==pce::Exit::executed)
                        if(auto comparison=firmware_verifier->after(bus,s))firmware_log->write(pce::firmware_comparison_json(*comparison));
                    after_instruction();++i;
                }
                if(status!=pce::Exit::executed) break;
            }
        } catch(const pce::Fault& error) { diagnostic=error.what(); }
        if(bus_trace) {
            if(!bus_trace_attached) {
                if(checkpoint_resumed)bus_trace_origin=pce::BusTraceCheckpointOrigin{
                    checkpoint_origin_sha,checkpoint_origin_cpu.ticks,checkpoint_origin_frame,
                    checkpoint_origin_cpu.native_steps,checkpoint_origin_cpu.interpreter_steps};
                bus_trace->attach(bus,s);
            }
            bus_trace->detach();
            std::filesystem::path trace_executable;
#ifdef _WIN32
            std::wstring trace_path(32768,L'\0');
            const auto trace_length=GetModuleFileNameW(nullptr,trace_path.data(),static_cast<DWORD>(trace_path.size()));
            if(!trace_length || trace_length>=trace_path.size())throw pce::Fault("cannot identify bus trace executable");
            trace_path.resize(trace_length);trace_executable=std::filesystem::canonical(trace_path);
#else
            trace_executable=std::filesystem::exists("/proc/self/exe") ? std::filesystem::canonical("/proc/self/exe"):std::filesystem::canonical(argv[0]);
#endif
            pce::BusTraceMetadata metadata{"pcenginerecomp",bus_trace_revision,bus_trace_source,
                pce::detail::file_sha256(path_utf8(trace_executable)),bus_trace_context,"consumer-bus-window",{}};
            metadata.checkpoint_origin=bus_trace_origin;
            bus_trace->write(utf8_path(bus_trace_path),metadata);
            bus_trace_sha256=pce::detail::file_sha256(bus_trace_path);
        }
        if(code_capture) code_capture->finish();
        drain_audio();
        if(wave)wave->finish();
        if(firmware_log)firmware_log->finish();
        if(title_audit) {
            title_audit->write(std::string("{\"end\":true,\"complete\":")+(diagnostic.empty()?"true":"false")+
                ",\"adapter\":"+title_adapter.status_json()+"}");
            title_audit->finish();
        }
        std::ostringstream report;
        report<<"{\"bus_trace\":"<<bus_trace_summary()<<',';
        if(bus_trace)report<<"\"bus_trace_sha256\":\""<<bus_trace_sha256<<"\",";
        const char* stop=diagnostic.empty() ? (status==pce::Exit::executed ? "step_limit":pce::exit_name(status)):"bus_fault";
        if(host_quit) stop=dev && dev->quit_requested() ? "dev_quit":"window_closed";
        else if(wall_expired) stop="wall_limit";
        else if(boot_state_written) stop="boot_state";
        report << "\"scope\":\"" << (checkpoint_resumed ? "Developer checkpoint continuation; imported prefix is not new execution":card_boot ?
            "Card-data boot from a boot state captured at the IPL handoff; the imported prefix was executed by the real card in the capture run, not here":hucard_boot ?
            (hucard_profile==pce::HuCardProfile::base ?
            "Base HuCard reset-vector boot; deterministic reference initialization; not hardware power-on certification":
            "Enhanced HuCard reset-vector boot; deterministic reference initialization; not hardware power-on certification"):system_card_boot ?
            "System Card reset-vector boot; deterministic reference initialization; not hardware power-on certification":
            "IPL-entry CPU/device sandbox; not authentic reset or game certification") << "\",";
        if(checkpoint_directory)report<<"\"checkpoint\":"<<checkpoint_window_json()<<',';
        if(title_adapter.compiled())report<<"\"title_adapter\":"<<title_adapter.status_json()<<',';
        if(firmware.any())report<<"\"firmware_services\":"<<firmware_status_json()<<',';
#ifdef PCE_PORT_RENDERER
        if(port_view)report<<"\"port_renderer\":"<<port_renderer_json()<<',';
#endif
        if(reference_enabled)report<<"\"execution_policy\":"<<execution_policy_json()<<',';
        if(reset_boot)report<<"\"boot\":"<<boot_json()<<',';
        if(hucard_boot && hucard_profile!=pce::HuCardProfile::base) {write_cartridge_status(report);report<<',';}
        if(bus.arcade_card) {write_arcade_status(report);report<<',';}
        if(bus.vdc.raster.enabled) {write_vdc_access_status(report);report<<',';}
        report << "\"stop\":\"" << stop
                  << "\",\"pc\":" << s.pc << ",\"a\":" << unsigned(s.a) << ",\"x\":" << unsigned(s.x)
                  << ",\"y\":" << unsigned(s.y) << ",\"sp\":" << unsigned(s.sp) << ",\"p\":" << unsigned(s.p)
                  << ",\"ticks\":" << s.ticks << ",\"cycles\":" << s.cycles << ",\"clock_divisor\":" << s.clock_divisor
                  << ",\"native_steps\":" << s.native_steps << ",\"interpreter_steps\":" << s.interpreter_steps
                  << ",\"native_block_steps\":" << s.native_block_steps << ",\"interpreter_block_steps\":" << s.interpreter_block_steps
                  << ",\"block_bytes\":" << s.block_bytes
                  << ",\"irq_entries\":" << s.irq_entries << ",\"irq_vector\":" << s.irq_vector << ",\"rti_steps\":" << s.rti_steps
                  << ",\"irq_mask\":" << unsigned(bus.irq.mask) << ",\"irq_requests\":" << unsigned(bus.irq_requests())
                  << ",\"input_events_applied\":" << input_applied
                  << ",\"guard_misses\":" << s.guard_misses << ",\"mpr_latch\":" << unsigned(s.mpr_latch) << ",\"mpr\":[";
        for(unsigned i=0; i<8; ++i) report << (i ? "," : "") << unsigned(s.mpr[i]);
        report << ']';
        if(native_span_option) report<<",\"native_dispatch\":{\"schema\":1,\"protocol\":\"per_instruction_v1\",\"supported\":"
            <<(native_span_supported ? "true":"false")<<",\"limit\":"<<native_span_limit
            <<",\"batches\":"<<span_batches<<",\"generated_calls\":"<<span_generated_calls
            <<",\"native_completed\":"<<span_native<<",\"interpreted_completed\":"<<span_interpreted
            <<",\"local_continuations\":"<<span_local_continuations<<",\"max_completed\":"<<span_max_completed<<'}';
        report << ",\"instruction_bytes\":[";
        for(unsigned i=0;i<7;++i) {
            const auto byte=bus.peek(pce::Bus::physical(s,static_cast<std::uint16_t>(s.pc+i)));
            if(i) report<<',';
            if(byte) report<<unsigned(*byte); else report<<"null";
        }
        report << "],\"cd_control\":{\"enabled\":" << (bus.cd.enabled ? "true":"false")
                  << ",\"bram_seeded\":" << (bram_path ? "true":"false")
                  << ",\"bram_unlocked\":" << (bus.cd.bram_unlocked ? "true":"false")
                  << ",\"irq_enable\":" << unsigned(bus.cd.interrupt_enable) << ",\"irq_active\":" << unsigned(bus.cd.interrupt_active)
                  << ",\"ack\":" << (bus.cd.ack ? "true":"false") << ",\"reset\":" << unsigned(bus.cd.reset)
                  << ",\"reads\":" << bus.cd.reads << ",\"writes\":" << bus.cd.writes
                  << ",\"bram_changes\":" << bus.generation[0xF7] << "},\"scsi\":{\"enabled\":" << (bus.cd.scsi.enabled ? "true":"false")
                  << ",\"profile\":\"clocked control, TOC and read-only sector streaming; deterministic 1x access\",\"phase\":" << bus.cd.scsi.phase
                  << ",\"signals\":" << bus.cd.scsi.signals << ",\"host_latch\":" << unsigned(bus.cd.scsi.latch)
                  << ",\"drive_data\":" << unsigned(bus.cd.scsi.data) << ",\"master_ticks\":" << bus.cd.scsi.master_ticks
                  << ",\"event\":" << bus.cd.scsi.event << ",\"deadline\":" << bus.cd.scsi.deadline
                  << ",\"auto_ack_deadline\":" << bus.cd.scsi.auto_ack_deadline
                  << ",\"response_length\":" << bus.cd.scsi.response_size << ",\"response_index\":" << bus.cd.scsi.response_index
                  << ",\"toc_replies\":" << bus.cd.toc_replies << ",\"data_bytes_acked\":" << bus.cd.data_bytes_acked
                  << ",\"provider_attached\":" << (bus.cd.provider ? "true":"false")
                  << ",\"read_active\":" << (bus.cd.scsi.read_active ? "true":"false")
                  << ",\"load_lba\":" << bus.cd.scsi.load_lba << ",\"load_remaining\":" << bus.cd.scsi.load_remaining
                  << ",\"load_deadline\":" << bus.cd.scsi.load_deadline << ",\"current_lba\":" << bus.cd.scsi.current_lba
                  << ",\"read_commands\":" << bus.cd.read_commands << ",\"sectors_read\":" << bus.cd.sectors_read
                  << ",\"read_retries\":" << bus.cd.read_retries << ",\"read_errors\":" << bus.cd.read_errors
                  << ",\"reference_unknown_status\":" << (bus.cd.unknown_policy==pce::CdUnknownPolicy::gear_good ? "true":"false")
                  << ",\"unknown_commands\":" << bus.cd.unknown_commands << ",\"invalid_commands\":" << bus.cd.invalid_commands
                  << ",\"cd_audio_state\":" << bus.cd.audio.state << ",\"cd_audio_lba\":" << bus.cd.audio.current_lba << ",\"cd_audio_commands\":" << bus.cd.audio.commands
                  << ",\"command_size\":" << bus.cd.scsi.command_size << ",\"last_command\":[";
        for(unsigned i=0;i<bus.cd.scsi.last_command_size;++i) report<<(i?",":"")<<unsigned(bus.cd.scsi.last_command[i]);
        report << "]},";
        if(bus.cd.sense_commands || bus.cd.sense_errors) {write_sense_status(report);report<<',';}
        write_unknown_status(report);report<<',';write_audio_status(report);
        if(capture_start_frame) {
            report<<",\"code_capture_window\":{\"requested_start_frame\":"<<observation_start
                  <<",\"started\":"<<(capture_started?"true":"false");
            if(capture_started)
                report<<",\"actual_start_frame\":"<<capture_actual_frame<<",\"actual_start_ticks\":"<<capture_actual_ticks
                      <<",\"native_steps_before\":"<<capture_native_before<<",\"interpreter_steps_before\":"<<capture_interpreted_before;
            else report<<",\"actual_start_frame\":null,\"actual_start_ticks\":null,\"native_steps_before\":null,\"interpreter_steps_before\":null";
            report<<'}';
        }
        report << ",\"joypad\":{\"enabled\":" << (bus.joypad.enabled ? "true":"false")
                  << ",\"profile\":\"Gear-reference latched two/six-button protocol\",\"japanese\":" << (bus.joypad.japanese ? "true":"false")
                  << ",\"cd\":" << (bus.joypad.cd ? "true":"false") << ",\"multitap\":" << (bus.joypad.multitap ? "true":"false")
                  << ",\"sel\":" << (bus.joypad.sel ? "true":"false") << ",\"clr\":" << (bus.joypad.clr ? "true":"false")
                  << ",\"extra\":" << (bus.joypad.extra ? "true":"false") << ",\"selected\":" << bus.joypad.selected
                  << ",\"latched\":" << unsigned(bus.joypad.latched) << ",\"reads\":" << bus.joypad.reads << ",\"writes\":" << bus.joypad.writes << ",\"pads\":[";
        for(unsigned slot=0;slot<5;++slot) report<<(slot?",":"")<<"{\"buttons\":"<<bus.joypad.pads[slot].buttons<<",\"pressed\":"<<bus.joypad.pads[slot].pressed<<"}";
        report << "]},\"toc\":{\"attached\":" << (bus.cd.toc ? "true":"false")
                  << ",\"image_sha256\":\"" << (bus.cd.toc ? bus.cd.toc->image_sha256:"")
                  << "\",\"track_count\":" << (bus.cd.toc ? bus.cd.toc->track_count:0)
                  << ",\"leadout_lba\":" << (bus.cd.toc ? bus.cd.toc->leadout_lba:0)
                  << "},\"vdc\":{\"enabled\":" << (bus.vdc.enabled ? "true":"false")
                  << ",\"profile\":\"functional synchronous single VDC\",\"selected\":" << unsigned(bus.vdc.selected)
                  << ",\"mawr\":" << bus.vdc.reg[0] << ",\"marr\":" << bus.vdc.reg[1] << ",\"read_buffer\":" << bus.vdc.read_buffer
                  << ",\"cr\":" << bus.vdc.reg[5] << ",\"reads\":" << bus.vdc.reads << ",\"writes\":" << bus.vdc.writes
                  << ",\"psg_writes\":" << bus.psg.writes << ",\"adpcm_reads\":" << bus.adpcm.reads << ",\"adpcm_writes\":" << bus.adpcm.writes << ",\"adpcm_dma_bytes\":" << bus.adpcm.dma_bytes
                  << ",\"vce_writes\":" << bus.vce.writes << ",\"dma_words\":" << bus.vdc.dma_words << ",\"satb_words\":" << bus.vdc.satb_words
                  << ",\"vram_changes\":" << bus.vdc.vram_changes << "},\"raster\":{\"enabled\":" << (bus.vdc.raster.enabled ? "true":"false")
                  << ",\"master_ticks\":" << bus.vdc.raster.master_ticks << ",\"hclock\":" << bus.vdc.raster.hclock
                  << ",\"line\":" << bus.vdc.raster.line << ",\"dot\":" << bus.vdc.raster.dot << ",\"frames\":" << bus.vdc.raster.frames
                  << ",\"divider\":" << bus.vdc.raster.divider << ",\"total_lines\":" << bus.vdc.raster.total_lines
                  << ",\"vblank_events\":" << bus.vdc.raster.vblank_events << ",\"rcr_events\":" << bus.vdc.raster.rcr_events
                  << ",\"status\":" << unsigned(bus.vdc.status) << ",\"irq1\":" << (bus.vdc.irq1 ? "true":"false") << "},\"video_output\":{\"continuous\":" << (output_mode=="continuous" ? "true":"false")
                  << ",\"frames\":" << bus.vdc.video.sequence() << ",\"completed_ticks\":" << bus.vdc.video.completed_ticks()
                  << ",\"lines\":" << bus.vdc.video.lines_rendered() << ",\"pixels\":" << bus.vdc.video.pixels_rendered()
                  << ",\"width\":" << bus.vdc.video.completed().width << ",\"height\":" << bus.vdc.video.completed().height;
#ifdef PCE_DESKTOP
        report << "},\"desktop\":{\"presented\":" << host.stats().presented << ",\"polls\":" << host.stats().polls
                  << ",\"focus_losses\":" << host.stats().focus_losses << ",\"gamepad_connections\":" << host.stats().gamepad_connections
                  << ",\"resize_events\":" << host.stats().resize_events << ",\"pacing_resets\":" << host.stats().pacing_resets
                  << ",\"pacing_late_rebases\":" << host.stats().pacing_late_rebases
                  << ",\"pacing_last_lateness_ns\":" << host.stats().pacing_last_lateness_ns
                  << ",\"pacing_max_lateness_ns\":" << host.stats().pacing_max_lateness_ns
                  << ",\"pacing_discontinuities\":" << host.stats().pacing_discontinuities
                  << ",\"keyboard_events\":" << host.stats().keyboard_events << ",\"gamepad_events\":" << host.stats().gamepad_events
                  << ",\"input_pulses\":" << host.stats().input_pulses
                  << ",\"unmapped_key_down\":" << host.stats().unmapped_key_down << ",\"last_unmapped_scancode\":" << host.stats().last_unmapped_scancode
                  << ',';
        write_presentation_effect_status(report);
#ifdef PCE_PORT_RENDERER
        report<<',';write_display_status(report);
#endif
#endif
        report << "},";
        // A cheat run is never qualification evidence; its presence says so.
        if(!cheats.empty())report<<"\"cheats\":"<<cheats.status_json()<<',';
        if(!quick_root.empty() || screenshot_dir)report<<"\"host_actions\":"<<host_actions_json()<<',';
        // Cheats or a quick load make a run a player's session, not evidence.
        if(!cheats.empty() || quick_loads)report<<"\"qualification_evidence\":false,";
        report << "\"development\":{\"enabled\":" << (dev ? "true":"false") << ",\"port\":" << (dev ? dev->port():0)
                  << ",\"memory_write_enabled\":" << (memory_write_enabled ? "true":"false")
                  << ",\"memory_write_requests\":" << memory_write_requests << ",\"memory_bytes_changed\":" << memory_bytes_changed
                  << "}}\n";
        if(frame_path && output_mode=="continuous" && !bus.vdc.video.sequence()) throw pce::Fault("no completed video frame to capture");
        if(frame_path) pce::write_ppm(output_mode=="continuous" ? bus.vdc.video.completed():pce::render_snapshot(bus.vdc,bus.vce,bus.vdc.satb),frame_path);
#ifdef PCE_DESKTOP
        if(capture_path) host.capture(capture_path);
#endif
        const bool successful=diagnostic.empty() && (status==pce::Exit::executed || status==pce::Exit::budget);
        if(bram_out_path && wall_expired)
            throw pce::Fault("wall limit interrupted BRAM session; no export was published");
        if(bram_out_path && successful) {
            std::array<std::uint8_t,2048> snapshot{};
            std::copy_n(bus.bytes->data()+(0xF7u<<13),snapshot.size(),snapshot.begin());
            pce::export_bram_new(std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(bram_out_path))),snapshot);
        }
        std::cout << report.str();
        if(!diagnostic.empty()) std::cerr << diagnostic << '\n';
        return successful ? 0 : 3;
    } catch(const std::exception& error) { std::cerr << error.what() << '\n'; return 2; }
}
