#include "pce/branch_search.hpp"
#include <chrono>
#include <limits>

namespace pce {
namespace {
void require(bool ok,const char* why) {if(!ok)throw Fault(why);}
bool compare(std::uint64_t a,BranchCompare op,std::uint64_t b) {
    switch(op) {
    case BranchCompare::equal:return a==b;case BranchCompare::not_equal:return a!=b;
    case BranchCompare::less:return a<b;case BranchCompare::less_equal:return a<=b;
    case BranchCompare::greater:return a>b;case BranchCompare::greater_equal:return a>=b;
    }throw Fault("invalid branch comparison");
}
bool matches(const std::vector<BranchPredicate>& ps,const BranchSample& s) {
    for(const auto& p:ps)if(!compare(s.values[p.observation],p.comparison,p.value))return false;
    return true;
}
void drain(Bus& bus,BranchOutcome& out) {
    if(!bus.pcm.enabled)return;
    const auto samples=bus.pcm.drain();out.drained_pcm_frames+=samples.size()/2;
    for(auto sample:samples)for(unsigned shift:{0u,8u}) {
        out.drained_pcm_hash^=(static_cast<std::uint16_t>(sample)>>shift)&255;
        out.drained_pcm_hash*=1099511628211ULL;
    }
}
}
const char* branch_stop_name(BranchStop s) {
    switch(s) {
    case BranchStop::complete:return "complete";case BranchStop::goal:return "goal";
    case BranchStop::invariant:return "invariant";case BranchStop::step_limit:return "step_limit";
    case BranchStop::rejected:return "rejected";case BranchStop::terminal:return "terminal";
    case BranchStop::tick_limit:return "tick_limit";case BranchStop::wall_limit:return "wall_limit";
    case BranchStop::report_limit:return "report_limit";case BranchStop::skipped_frame:return "skipped_frame";
    case BranchStop::execution_failure:return "execution_failure";case BranchStop::fault:return "fault";
    }return "invalid";
}
BranchRequest decode_branch_request(std::span<const std::uint8_t> bytes) {
    require(bytes.size()<=3001,"branch payload exceeds 3000 bytes plus flags");
    std::size_t pos=0;
    const auto read=[&](unsigned width) {
        require(width<=bytes.size()-pos,"truncated branch payload");
        std::uint64_t value=0;for(unsigned i=0;i<width;++i)value|=std::uint64_t(bytes[pos++])<<(8*i);
        return value;
    };
    const auto magic=read(4);
    require(magic==0x31524250||magic==0x32524250,"unsupported branch payload");
    BranchRequest r;
    if(magic==0x32524250) {
        const auto flags=read(1);require(flags<=1,"unsupported branch payload flags");
        r.novelty=flags&1;
    }
    const auto policy=read(1);require(policy<=2,"invalid branch policy");
    r.policy=policy==0?ExecutionPolicy::native_only:policy==1?ExecutionPolicy::hybrid:ExecutionPolicy::interpreter_only;
    const auto candidates=read(1),observations=read(1),invariants=read(1),goals=read(1),rejects=read(1),terminals=read(1);
    require(candidates<=32&&observations<=32&&invariants+goals+rejects+terminals<=64,"branch payload capacity exceeded");
    r.max_steps=read(8);r.max_ticks=read(8);r.max_frames=static_cast<std::uint32_t>(read(4));
    r.max_wall_ms=static_cast<std::uint32_t>(read(4));r.max_report_bytes=static_cast<std::uint32_t>(read(4));
    for(unsigned i=0;i<observations;++i)r.observations.push_back({static_cast<std::uint32_t>(read(4)),static_cast<std::uint8_t>(read(1))});
    const auto predicates=[&](std::vector<BranchPredicate>& ps,unsigned count) {
        for(unsigned i=0;i<count;++i){BranchPredicate p;p.observation=static_cast<std::uint16_t>(read(2));
            p.comparison=static_cast<BranchCompare>(read(1));p.value=read(8);ps.push_back(p);}
    };
    predicates(r.invariants,static_cast<unsigned>(invariants));predicates(r.reject,static_cast<unsigned>(rejects));
    predicates(r.terminal,static_cast<unsigned>(terminals));predicates(r.goal,static_cast<unsigned>(goals));
    for(unsigned i=0;i<candidates;++i) {
        BranchCandidate c;const auto runs=read(1);require(runs<=128,"branch run capacity exceeded");
        c.max_wall_ms=static_cast<std::uint32_t>(read(4));
        require(c.max_wall_ms&&c.max_wall_ms<=r.max_wall_ms,"invalid candidate wall deadline");
        for(unsigned j=0;j<runs;++j){BranchRun run;run.frames=static_cast<std::uint32_t>(read(4));
            for(auto& mask:run.buttons)mask=static_cast<std::uint16_t>(read(2));c.runs.push_back(run);}
        r.candidates.push_back(std::move(c));
    }
    require(pos==bytes.size(),"trailing branch payload bytes");return r;
}
std::vector<BranchOutcome> evaluate_branches(std::span<const std::uint8_t> base,
 const Bus& configured,const BranchRequest& r,BranchStep step,BranchClock clock,const BranchIdentitySet* known) {
    require(!r.candidates.empty()&&r.candidates.size()<=32,"branch candidate count outside 1..32");
    require(r.observations.size()<=32&&r.invariants.size()+r.reject.size()+r.terminal.size()+r.goal.size()<=64,"branch observer capacity exceeded");
    require(r.max_steps&&r.max_steps<=100000000&&r.max_ticks&&r.max_ticks<=2000000000ULL,
            "invalid branch execution bounds");
    require(r.max_frames&&r.max_frames<=4096&&r.max_wall_ms&&r.max_wall_ms<=60000&&
            r.max_report_bytes>=64&&r.max_report_bytes<=4194304,"invalid branch report/time bounds");
    require(r.policy==ExecutionPolicy::hybrid||r.policy==ExecutionPolicy::native_only||
            r.policy==ExecutionPolicy::interpreter_only,"invalid branch execution policy");
    for(const auto& o:r.observations) {
        require(o.width==1||o.width==2||o.width==4||o.width==8,"invalid branch observation width");
        require(o.address<0x200000&&o.width<=0x200000-o.address,"branch observation outside memory");
        for(unsigned i=0;i<o.width;++i)require(configured.kind[(o.address+i)>>13]==BankKind::ram&&
            configured.peek(o.address+i).has_value(),"branch observations require ordinary RAM");
    }
    for(const auto* predicates:{&r.invariants,&r.reject,&r.terminal,&r.goal})for(const auto& p:*predicates) {
        require(p.observation<r.observations.size(),"branch predicate observation missing");
        (void)compare(0,p.comparison,0);
    }
    for(const auto& c:r.candidates) {
        require(c.max_wall_ms<=r.max_wall_ms,"candidate wall deadline exceeds operation deadline");
        require(!c.runs.empty()&&c.runs.size()<=128,"branch run count outside 1..128");
        std::uint64_t total=0;
        for(const auto& run:c.runs) {
            require(run.frames>0,"branch run must advance frames");total+=run.frames;
            for(auto mask:run.buttons)require(mask<=0xFFF,"branch input mask outside 12 buttons");
        }
        require(total<=r.max_frames,"branch candidate exceeds frame bound");
    }
    if(!step)step=[](Bus& b,Cpu& c,std::uint64_t d,ExecutionPolicy p){return pce::step(b,c,d,p);};
    if(!clock)clock=[] {return std::chrono::steady_clock::now();};
    const auto start=clock();
    std::vector<BranchOutcome> outcomes;
    for(const auto& candidate:r.candidates) {
        const auto candidate_start=clock();
        auto machine=decode_checkpoint(base,configured);auto& b=machine->bus;auto& c=machine->cpu;
        require(b.vdc.video.enabled,"branch evaluation requires continuous video");
        require(b.joypad.enabled,"branch evaluation requires joypad input");
        BranchOutcome out;out.imported_native=c.native_steps;out.imported_interpreted=c.interpreter_steps;
        out.initial_ticks=c.ticks;out.initial_frame=b.vdc.video.sequence();
        const auto imported_guard=c.guard_misses, initial_ticks=c.ticks;
        require(r.max_ticks<=std::numeric_limits<std::uint64_t>::max()-initial_ticks,"branch tick deadline overflows");
        const auto deadline=initial_ticks+r.max_ticks;
        std::uint64_t next_drain=c.ticks,report_bytes=0,steps=0;
        BranchIdentitySet seen;
        const auto identity=[&](BranchIdentity& key) {
            key.pc=c.pc;key.mpr=c.mpr;
            const auto opcode=b.peek(Bus::physical(c,c.pc));if(!opcode)return false;
            key.length=instruction_length(*opcode);key.data[0]=*opcode;
            for(unsigned i=1;i<key.length;++i) {
                const auto byte=b.peek(Bus::physical(c,static_cast<std::uint16_t>(c.pc+i)));if(!byte)return false;
                key.data[i]=*byte;
            }
            return true;
        };
        const auto check_wall=[&] {
            const auto now=clock();const char* cause=nullptr;
            if(now-start>=std::chrono::milliseconds(r.max_wall_ms))cause="operation wall deadline";
            else if(now-candidate_start>=std::chrono::milliseconds(candidate.max_wall_ms?candidate.max_wall_ms:r.max_wall_ms))
                cause="candidate wall deadline";
            if(!cause)return false;
            if(out.stop!=BranchStop::wall_limit) {
                out.detail=std::string(cause)+"; previous_stop="+branch_stop_name(out.stop)+
                    (out.detail.empty()?std::string{}:"; previous_detail="+out.detail);
            }
            out.stop=BranchStop::wall_limit;return true;
        };
        auto sample=[&]() {
            const auto cost=24+8*r.observations.size();
            if(cost>r.max_report_bytes-report_bytes){out.stop=BranchStop::report_limit;return false;}
            BranchSample value;value.frame=b.vdc.video.sequence();value.ticks=c.ticks;
            for(const auto& o:r.observations) {
                std::uint64_t v=0;for(unsigned i=0;i<o.width;++i) {
                    const auto byte=b.peek(o.address+i);require(byte.has_value()&&b.kind[(o.address+i)>>13]==BankKind::ram,
                        "branch observation ceased to be ordinary RAM");v|=std::uint64_t(*byte)<<(8*i);
                }value.values.push_back(v);
            }
            report_bytes+=cost;out.samples.push_back(std::move(value));
            if(!matches(r.invariants,out.samples.back())){out.stop=BranchStop::invariant;return false;}
            for(const auto& p:r.reject)if(matches({p},out.samples.back())){out.stop=BranchStop::rejected;return false;}
            for(const auto& p:r.terminal)if(matches({p},out.samples.back())){out.stop=BranchStop::terminal;return false;}
            if(!r.goal.empty()&&matches(r.goal,out.samples.back())){out.stop=BranchStop::goal;return false;}
            return true;
        };
        try {
            out.stop=BranchStop::complete;
            bool running=sample();
            if(check_wall())running=false;
            for(const auto& run:candidate.runs) {
                if(!running)break;
                for(unsigned slot=0;slot<5;++slot)b.joypad.set_pressed(slot,run.buttons[slot]);
                const auto run_start=b.vdc.video.sequence();
                while(running&&b.vdc.video.sequence()-run_start<run.frames) {
                    if(check_wall()){running=false;break;}
                    if(steps>=r.max_steps){out.stop=BranchStop::step_limit;running=false;break;}
                    if(c.ticks>=deadline){out.stop=BranchStop::tick_limit;running=false;break;}
                    if(c.ticks>=next_drain){drain(b,out);next_drain=c.ticks+20000;}
                    const auto frame=b.vdc.video.sequence(),before_ticks=c.ticks;
                    const auto n=c.native_steps,i=c.interpreter_steps;
                    BranchIdentity key;const bool readable=r.novelty&&identity(key);
                    const auto result=step(b,c,deadline,r.policy);++steps;
                    if(result!=Exit::executed) {out.stop=result==Exit::budget?BranchStop::tick_limit:BranchStop::execution_failure;
                        out.detail=exit_name(result);running=false;break;}
                    require(c.ticks>before_ticks&&c.native_steps>=n&&c.interpreter_steps>=i&&
                        (c.native_steps-n)+(c.interpreter_steps-i)==1,"branch step must retire exactly one advancing instruction");
                    if(r.novelty) {
                        if(!readable)++out.unreadable_identities;
                        else if(seen.size()<max_branch_candidate_identities)seen.insert(key);
                        else if(!seen.count(key))out.novelty_complete=false;
                    }
                    const auto after=b.vdc.video.sequence();
                    if(after<frame||after-frame>1){out.stop=BranchStop::skipped_frame;running=false;break;}
                    if(after!=frame)running=sample();
                    if(running&&c.ticks>deadline){out.stop=BranchStop::tick_limit;
                        out.detail="tick limit crossed by indivisible instruction";running=false;}
                    if(check_wall())running=false;
                }
            }
        }catch(const std::exception& e){out.stop=BranchStop::fault;out.detail=e.what();}
        for(unsigned slot=0;slot<5;++slot)b.joypad.set_pressed(slot,0);
        out.fresh_native=c.native_steps-out.imported_native;out.fresh_interpreted=c.interpreter_steps-out.imported_interpreted;
        out.fresh_guard_misses=c.guard_misses-imported_guard;
        out.fresh_ticks=c.ticks-out.initial_ticks;out.advanced_frames=b.vdc.video.sequence()-out.initial_frame;
        if(r.novelty) {
            out.distinct_identities=seen.size();
            for(const auto& key:seen)if(!known||!known->count(key))out.novel.push_back(key);
            out.novel_identities=out.novel.size();
        }
        try {out.endpoint_core=encode_checkpoint(b,c);}catch(const std::exception& e){out.stop=BranchStop::fault;out.detail=e.what();}
        // Includes decoding, observation and serialization overhead. An
        // indivisible instruction is never preempted; its actual samples/work
        // remain diagnostic even when its final boundary crosses the deadline.
        (void)check_wall();
        outcomes.push_back(std::move(out));
    }
    return outcomes;
}
} // namespace pce
