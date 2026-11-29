// Authored scalar native/reference fixture; no retail source or game policy.
#include "pce/branch_search.hpp"
#include <iostream>
#include <memory>
#include <chrono>

namespace {
unsigned checks=0;
void check(bool ok,const char* why){++checks;if(!ok)throw std::runtime_error(why);}
std::unique_ptr<pce::MachineCheckpoint> fixture() {
    auto m=std::make_unique<pce::MachineCheckpoint>();auto& b=m->bus;auto& c=m->cpu;
    std::vector<std::uint8_t> rom(8192,0xEA);rom[0]=0x80;rom[1]=0xFE;
    b.configure_hucard(rom);b.enable_continuous_video();b.enable_joypad();b.enable_psg();
    b.enable_audio_output(pce::AudioProfile::filtered,48000);
    b.psg.main_volume=255;b.psg.synthesis_enabled=true;
    b.psg.channels[0].control=0xDF;b.psg.channels[0].balance=255;b.psg.channels[0].dda=31;
    c.pc=0xE000;c.mpr={255,248,0,0,0,0,0,0};c.native_steps=13;c.interpreter_steps=7;
    b.clock_cpu(c,12000);b.joypad.set_pressed(0,9);
    check(b.pcm.queued_frames()>0&&b.pcm.mixed_nonzero>0,"authored base lacks nonzero pending PCM");return m;
}
pce::BranchRequest request() {
    pce::BranchRequest r;r.policy=pce::ExecutionPolicy::native_only;
    r.candidates.push_back(pce::BranchCandidate{{pce::BranchRun{2,{1,2,4,8,16}}}});
    r.candidates.push_back(pce::BranchCandidate{{pce::BranchRun{1,{2,0,0,0,0}},pce::BranchRun{1,{4,0,0,0,0}}}});
    r.observations={{0x1F0000,1},{0x1F0001,2}};
    r.invariants={{0,pce::BranchCompare::equal,0}};return r;
}
void run() {
    auto m=fixture();const auto base=pce::encode_checkpoint(m->bus,m->cpu);auto r=request();
    auto native=pce::evaluate_branches(base,m->bus,r);auto repeat=pce::evaluate_branches(base,m->bus,r);
    check(base==pce::encode_checkpoint(m->bus,m->cpu),"branches changed parent CORE/PCM/input");
    r.policy=pce::ExecutionPolicy::interpreter_only;auto reference=pce::evaluate_branches(base,m->bus,r);
    for(unsigned j=0;j<2;++j) {
        auto& n=native[j];auto& f=reference[j];check(n.stop==pce::BranchStop::complete,"native branch failed");
        check(n.endpoint_core==repeat[j].endpoint_core,"repeat endpoint differs");
        check(n.samples.size()==3&&f.samples.size()==3,"initial/every-frame samples missing");
        check(n.imported_native==13&&n.imported_interpreted==7&&n.fresh_native>0&&n.fresh_interpreted==0,
              "imported/fresh tier accounting wrong");
        check(n.fresh_native==f.fresh_interpreted&&f.fresh_native==0,"reference accounting wrong");
        check(n.drained_pcm_frames>0&&n.drained_pcm_hash==f.drained_pcm_hash,"clone PCM drain differs");
        auto a=pce::decode_checkpoint(n.endpoint_core,m->bus);auto b=pce::decode_checkpoint(f.endpoint_core,m->bus);
        a->cpu.native_steps=b->cpu.native_steps;a->cpu.interpreter_steps=b->cpu.interpreter_steps;
        check(pce::encode_checkpoint(a->bus,a->cpu)==pce::encode_checkpoint(b->bus,b->cpu),"full endpoints differ beyond tiers");
        for(const auto& pad:a->bus.joypad.pads)check(!pad.pressed,"endpoint held an input");
        for(unsigned k=0;k<3;++k)check(n.samples[k].frame==f.samples[k].frame&&n.samples[k].ticks==f.samples[k].ticks,
            "frame observation boundary differs");
    }
    r=request();r.goal={{0,pce::BranchCompare::equal,0}};
    auto goal=pce::evaluate_branches(base,m->bus,r);check(goal[0].stop==pce::BranchStop::goal&&goal[0].fresh_native==0,"initial goal missed");
    r=request();r.invariants[0].value=1;
    check(pce::evaluate_branches(base,m->bus,r)[0].stop==pce::BranchStop::invariant,"initial invariant missed");
    r=request();
    const auto changing=[](pce::Bus& b,pce::Cpu& c,std::uint64_t d,pce::ExecutionPolicy p) {
        const auto frame=b.vdc.video.sequence();const auto result=pce::step(b,c,d,p);
        if(b.vdc.video.sequence()!=frame)(*b.bytes)[0x1F0000]=1;
        return result;
    };
    auto changed=pce::evaluate_branches(base,m->bus,r,changing);
    check(changed[0].stop==pce::BranchStop::invariant&&changed[0].samples.size()==2&&
          changed[0].samples.back().values[0]==1,"per-frame invariant missed changed RAM");
    r.invariants.clear();r.goal={{0,pce::BranchCompare::equal,1}};
    auto reached=pce::evaluate_branches(base,m->bus,r,changing);
    check(reached[0].stop==pce::BranchStop::goal&&reached[0].samples.size()==2,"per-frame goal missed");
    r=request();r.reject={{0,pce::BranchCompare::equal,1}};
    auto rejected=pce::evaluate_branches(base,m->bus,r,changing);
    check(rejected[0].stop==pce::BranchStop::invariant,"invariant precedence lost");
    r.invariants.clear();r.terminal=r.reject;r.goal=r.reject;
    check(pce::evaluate_branches(base,m->bus,r,changing)[0].stop==pce::BranchStop::rejected,"reject precedence lost");
    r.reject.clear();check(pce::evaluate_branches(base,m->bus,r,changing)[0].stop==pce::BranchStop::terminal,"terminal precedence lost");
    r=request();r.max_steps=1;
    check(pce::evaluate_branches(base,m->bus,r)[0].stop==pce::BranchStop::step_limit,"step cap missed");
    r=request();r.max_ticks=1;
    check(pce::evaluate_branches(base,m->bus,r)[0].stop==pce::BranchStop::tick_limit,"tick cap missed");
    r=request();r.max_report_bytes=64;
    check(pce::evaluate_branches(base,m->bus,r)[0].stop==pce::BranchStop::report_limit,"report cap missed");
    r=request();auto skipped=pce::evaluate_branches(base,m->bus,r,[](pce::Bus& b,pce::Cpu& c,std::uint64_t,pce::ExecutionPolicy){
        b.clock_cpu(c,300000);++c.native_steps;return pce::Exit::executed;});
    check(skipped[0].stop==pce::BranchStop::skipped_frame,"skipped observation falsely accepted");
    auto fault=pce::evaluate_branches(base,m->bus,r,[](pce::Bus&,pce::Cpu&,std::uint64_t,pce::ExecutionPolicy)->pce::Exit{
        throw pce::Fault("authored failure");});
    check(fault[0].stop==pce::BranchStop::fault,"callback fault missed");
    r=request();r.candidates[0].max_wall_ms=1;r.candidates[1].max_wall_ms=1;
    auto timeout_now=std::chrono::steady_clock::time_point{};
    auto timeout=pce::evaluate_branches(base,m->bus,r,[&](pce::Bus& b,pce::Cpu& c,std::uint64_t d,pce::ExecutionPolicy p){
        timeout_now+=std::chrono::milliseconds(2);return pce::step(b,c,d,p);},[&]{return timeout_now;});
    check(timeout[0].stop==pce::BranchStop::wall_limit&&timeout[0].detail.find("candidate wall deadline")==0,
          "candidate wall bound ignored operation slack");
    for(bool goal:{false,true}) {
        r=request();r.candidates.resize(1);r.candidates[0].runs[0].frames=1;
        r.invariants.clear();
        // Decode/inspection consume zero deterministic test time; one mocked
        // indivisible instruction takes3ms, crossing only its1ms own budget.
        r.candidates[0].max_wall_ms=1;r.max_wall_ms=20;
        if(goal)r.goal={{0,pce::BranchCompare::equal,1}};
        auto now=std::chrono::steady_clock::time_point{};
        const auto final=pce::evaluate_branches(base,m->bus,r,[&](pce::Bus& b,pce::Cpu& c,std::uint64_t,pce::ExecutionPolicy){
            const auto before=b.vdc.video.sequence();
            while(b.vdc.video.sequence()==before)b.clock_cpu(c,1000);
            (*b.bytes)[0x1F0000]=1;++c.native_steps;
            now+=std::chrono::milliseconds(3);return pce::Exit::executed;
        },[&]{return now;});
        check(final[0].stop==pce::BranchStop::wall_limit,"final indivisible instruction escaped wall bound");
        check(final[0].fresh_native==1&&final[0].advanced_frames==1&&final[0].samples.size()==2,
            "overdue final instruction lost frame samples");
        check(final[0].detail.find(goal?"previous_stop=goal":"previous_stop=complete")!=std::string::npos,
              "overdue final instruction lost original outcome");
    }
    r=request();r.candidates.resize(1);r.candidates[0].max_wall_ms=1;r.max_wall_ms=20;
    r.goal={{0,pce::BranchCompare::equal,0}};
    unsigned clock_calls=0;
    auto decode_timeout=pce::evaluate_branches(base,m->bus,r,{},[&]{
        ++clock_calls;return std::chrono::steady_clock::time_point{}+
            std::chrono::milliseconds(clock_calls>=3?3:0);});
    check(decode_timeout[0].stop==pce::BranchStop::wall_limit&&decode_timeout[0].fresh_native==0&&
          decode_timeout[0].samples.size()==1&&decode_timeout[0].detail.find("previous_stop=goal")!=std::string::npos,
          "initial goal hid expired decode wall budget");
    r.observations={{0x1FE000,1}};bool refused=false;
    try{(void)pce::evaluate_branches(base,m->bus,r);}catch(const pce::Fault&){refused=true;}
    check(refused,"I/O observation accepted");check(base==pce::encode_checkpoint(m->bus,m->cpu),"failure mutated parent");
    std::vector<std::uint8_t> wire{'P','B','R','1',2,1,1,1,1,1,1};
    const auto put=[&](std::uint64_t value,unsigned width){for(unsigned i=0;i<width;++i)wire.push_back(std::uint8_t(value>>(i*8)));};
    put(10000000,8);put(500000000,8);put(600,4);put(30000,4);put(1048576,4);
    put(0x1F0000,4);put(1,1);
    for(unsigned i=0;i<4;++i){put(0,2);put(i,1);put(i+7,8);}
    put(1,1);put(500,4);put(2,4);for(unsigned i=0;i<5;++i)put(i,2);
    const auto decoded=pce::decode_branch_request(wire);
    check(decoded.policy==pce::ExecutionPolicy::interpreter_only&&decoded.invariants[0].value==7&&
          decoded.reject[0].value==8&&decoded.terminal[0].value==9&&decoded.goal[0].value==10&&
          decoded.candidates[0].runs[0].buttons[4]==4&&decoded.candidates[0].max_wall_ms==500,"binary request codec order differs");
    for(std::size_t cut=0;cut<wire.size();++cut){bool fail=false;
        try{(void)pce::decode_branch_request(std::span(wire).first(cut));}catch(const pce::Fault&){fail=true;}
        check(fail,"truncated binary request accepted");}
    wire.push_back(0);refused=false;try{(void)pce::decode_branch_request(wire);}catch(const pce::Fault&){refused=true;}
    check(refused,"trailing binary request accepted");
    wire.pop_back();check(!decoded.novelty,"PBR1 selected novelty");
    // PBR2: a flags byte after the magic; bit 0 selects novelty, others refuse.
    auto v2=wire;v2[3]='2';v2.insert(v2.begin()+4,1);
    check(pce::decode_branch_request(v2).novelty,"PBR2 novelty flag lost");
    v2[4]=0;check(!pce::decode_branch_request(v2).novelty,"PBR2 zero flags selected novelty");
    v2[4]=2;refused=false;try{(void)pce::decode_branch_request(v2);}catch(const pce::Fault&){refused=true;}
    check(refused,"unknown PBR2 flag accepted");
    // Novelty: the authored loop retires one identity (BRA $E000 under the
    // fixture mapping). It is new against an empty set and not against a set
    // that already holds it; without novelty nothing is recorded.
    r=request();r.novelty=true;
    auto fresh=pce::evaluate_branches(base,m->bus,r);
    for(const auto& out:fresh) {
        check(out.stop==pce::BranchStop::complete&&out.distinct_identities==1&&out.novel_identities==1&&
              out.novel.size()==1&&out.unreadable_identities==0&&out.novelty_complete,"novelty counts wrong");
        check(out.novel[0].pc==0xE000&&out.novel[0].length==2&&out.novel[0].data[0]==0x80&&out.novel[0].data[1]==0xFE&&
              out.novel[0].mpr==m->cpu.mpr,"novelty identity differs from the retired instruction");
    }
    pce::BranchIdentitySet known{fresh[0].novel[0]};
    auto again=pce::evaluate_branches(base,m->bus,r,{},{},&known);
    check(again[0].distinct_identities==1&&again[0].novel_identities==0&&again[0].novel.empty(),"known identity counted as novel");
    r.novelty=false;auto plain=pce::evaluate_branches(base,m->bus,r);
    check(plain[0].distinct_identities==0&&plain[0].novel.empty(),"novelty recorded without being requested");
    check(base==pce::encode_checkpoint(m->bus,m->cpu),"novelty evaluation mutated parent");
}
}
namespace pce {
Exit generated_step(Bus& b,Cpu& c,std::uint64_t deadline) {
    if(c.ticks>=deadline)return Exit::budget;
    if(c.pc!=0xE000||b.peek(0)!=0x80||b.peek(1)!=0xFE)return Exit::miss;
    b.begin_instruction(c);c.p&=~T;b.retire(c,4,true);return Exit::executed;
}
}
int main(){try{run();std::cout<<"isolated branch checks: "<<checks<<'\n';return 0;}
catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
