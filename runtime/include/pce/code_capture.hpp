#pragma once
// Opt-in host observation only. Capture bytes are private generated-code inputs.
#include "pce/runtime.hpp"
#include <algorithm>
#include <cstdio>
#include <filesystem>
#include <limits>
#include <sstream>
#include <unordered_map>
#include <vector>

namespace pce {
class CodeCapture {
    struct Identity {
        std::uint16_t pc=0;
        std::array<std::uint8_t,8> mpr{};
        std::array<std::uint8_t,7> data{};
        std::uint8_t length=0;
        bool operator==(const Identity&) const = default;
    };
    struct Hash {
        std::size_t operator()(const Identity& key) const noexcept {
            std::size_t result=key.pc;
            for(auto value:key.mpr) result=(result^value)*16777619U;
            for(unsigned i=0;i<key.length;++i) result=(result^key.data[i])*16777619U;
            return result^key.length;
        }
    };
    struct Entry { Identity identity; std::uint64_t native_hits=0, interpreted_hits=0; };
public:
    enum class Profile { legacy, extended };
    struct Pending {
        Identity identity;
        std::uint64_t native_before=0, interpreted_before=0;
        bool readable=false;
    };
private:
    std::FILE* file_=nullptr;
    std::size_t capacity_;
    Profile profile_;
    std::vector<Entry> entries_;
    std::unordered_map<Identity,std::size_t,Hash> index_;
    std::array<std::uint32_t,65536> last_{};
    std::uint64_t retired_=0, dropped_=0, unreadable_=0;
    std::uint64_t native_=0, interpreted_=0, retained_native_=0, retained_interpreted_=0;
    bool finished_=false;
    struct CheckpointOrigin {
        std::string sha256;
        std::uint64_t ticks=0,frame=0,native_steps=0,interpreter_steps=0;
    };
    std::optional<CheckpointOrigin> checkpoint_origin_;
    struct ExecutionPolicy { bool selected; std::string tier; unsigned span; };
    std::optional<ExecutionPolicy> execution_policy_;
    mutable bool observed_=false;
    void policy_fields(std::ostream& json) const {
        if(!execution_policy_)return;
        const auto& p=*execution_policy_;
        json<<",\"execution_policy\":{\"schema\":1,\"reference_enabled\":true,\"selected\":"
            <<(p.selected?"true":"false")<<",\"configured_tier\":\""<<p.tier
            <<"\",\"effective_policy\":\""<<(p.selected?"interpreter":p.tier)
            <<"\",\"effective_native_span\":"<<(p.selected?0:p.span)<<'}';
    }
    void checkpoint_fields(std::ostream& json) const {
        if(!checkpoint_origin_)return;
        const auto& o=*checkpoint_origin_;
        json<<",\"checkpoint_origin\":{\"sha256\":\""<<o.sha256<<"\",\"ticks\":"<<o.ticks
            <<",\"frame\":"<<o.frame<<",\"native_steps\":"<<o.native_steps
            <<",\"interpreter_steps\":"<<o.interpreter_steps<<'}';
    }
    void summary_fields(std::ostream& json,unsigned schema=1) const {
        json<<"\"schema\":"<<schema<<",\"runtime_abi\":"<<abi_version<<",\"enabled\":true,\"capacity\":"<<capacity_
            <<",\"identity_count\":"<<entries_.size()<<",\"retired_instructions\":"<<retired_
            <<",\"native_instructions\":"<<native_<<",\"interpreted_instructions\":"<<interpreted_
            <<",\"retained_native_instructions\":"<<retained_native_
            <<",\"retained_interpreted_instructions\":"<<retained_interpreted_
            <<",\"dropped_instructions\":"<<dropped_<<",\"unreadable_instructions\":"<<unreadable_
            <<",\"complete\":"<<(!dropped_&&!unreadable_ ? "true":"false");
        checkpoint_fields(json);
        policy_fields(json);
        if(profile_==Profile::extended)
            json<<",\"capture_schema\":2,\"capture_format\":\"pce-code-capture-2\"";
    }
public:
    CodeCapture(const std::filesystem::path& path,std::size_t capacity,Profile profile=Profile::legacy)
        :capacity_(capacity),profile_(profile) {
        if(profile!=Profile::legacy && profile!=Profile::extended)throw Fault("invalid code-capture profile");
        if(capacity<1 || capacity>(profile==Profile::extended ? 1048576U:65536U))
            throw Fault(profile==Profile::extended ? "extended code-capture limit requires 1..1048576":
                                                    "code-capture limit requires 1..65536");
        // Exclusive create prevents symlink/hardlink/source replacement, even
        // if another process creates this name after argument validation.
#ifdef _WIN32
        file_=_wfopen(path.c_str(),profile==Profile::extended ? L"wbx":L"wx");
#else
        file_=std::fopen(path.c_str(),profile==Profile::extended ? "wbx":"wx");
#endif
        if(!file_) throw Fault("cannot exclusively create code capture; choose a new output file");
        last_.fill(std::numeric_limits<std::uint32_t>::max());
        entries_.reserve(capacity_); index_.reserve(capacity_);
    }
    CodeCapture(const CodeCapture&)=delete;
    CodeCapture& operator=(const CodeCapture&)=delete;
    ~CodeCapture() {if(file_) std::fclose(file_);}
    void set_execution_policy(bool selected,const std::string& tier,unsigned span) {
        if(observed_ || finished_)throw Fault("capture execution policy must precede first observation");
        if((tier!="native" && tier!="hybrid") || span<1 || span>256)
            throw Fault("invalid capture execution policy configuration");
        if(execution_policy_ && (execution_policy_->selected || execution_policy_->tier!=tier || execution_policy_->span!=span))
            throw Fault("capture execution policy cannot be reselected");
        execution_policy_=ExecutionPolicy{selected,tier,span};
    }
    void set_checkpoint_origin(const std::string& sha256,std::uint64_t ticks,std::uint64_t frame,
                               std::uint64_t native,std::uint64_t interpreted) {
        if(observed_ || finished_ || checkpoint_origin_)throw Fault("checkpoint capture origin must precede first observation");
        if(sha256.size()!=64 || std::any_of(sha256.begin(),sha256.end(),[](char c) {
            return !((c>='0'&&c<='9') || (c>='a'&&c<='f'));
        }))throw Fault("checkpoint capture origin requires lowercase SHA256");
        checkpoint_origin_=CheckpointOrigin{sha256,ticks,frame,native,interpreted};
    }
    Pending before(const Bus& bus,const Cpu& cpu) const {
        observed_=true;
        if(checkpoint_origin_ && (cpu.ticks<checkpoint_origin_->ticks ||
           cpu.native_steps<checkpoint_origin_->native_steps || cpu.interpreter_steps<checkpoint_origin_->interpreter_steps))
            throw Fault("code capture precedes checkpoint origin");
        static constexpr std::array<std::uint8_t,256> lengths{2,2,1,2,2,2,2,2,1,2,1,1,3,3,3,3,2,2,2,2,2,2,2,2,1,3,1,1,3,3,3,3,3,2,1,2,2,2,2,2,1,2,1,1,3,3,3,3,2,2,2,1,2,2,2,2,1,3,1,1,3,3,3,3,1,2,1,2,2,2,2,2,1,2,1,1,3,3,3,3,2,2,2,2,1,2,2,2,1,3,1,1,1,3,3,3,1,2,1,1,2,2,2,2,1,2,1,1,3,3,3,3,2,2,2,7,2,2,2,2,1,3,1,1,3,3,3,3,2,2,1,3,2,2,2,2,1,2,1,1,3,3,3,3,2,2,2,4,2,2,2,2,1,3,1,1,3,3,3,3,2,2,2,3,2,2,2,2,1,2,1,1,3,3,3,3,2,2,2,4,2,2,2,2,1,3,1,1,3,3,3,3,2,2,1,7,2,2,2,2,1,2,1,1,3,3,3,3,2,2,2,7,1,2,2,2,1,3,1,1,1,3,3,3,2,2,1,7,2,2,2,2,1,2,1,1,3,3,3,3,2,2,2,7,1,2,2,2,1,3,1,1,1,3,3,3};
        Pending pending;
        pending.native_before=cpu.native_steps;pending.interpreted_before=cpu.interpreter_steps;
        auto& key=pending.identity;key.pc=cpu.pc;key.mpr=cpu.mpr;
        auto opcode=bus.peek(Bus::physical(cpu,cpu.pc));
        if(!opcode) return pending;
        key.length=lengths[*opcode];key.data[0]=*opcode;
        for(unsigned i=1;i<key.length;++i) {
            auto byte=bus.peek(Bus::physical(cpu,static_cast<std::uint16_t>(cpu.pc+i)));
            if(!byte) return pending;
            key.data[i]=*byte;
        }
        pending.readable=true;return pending;
    }
    void after(const Pending& pending,const Cpu& cpu) {
        const auto native=cpu.native_steps-pending.native_before;
        const auto interpreted=cpu.interpreter_steps-pending.interpreted_before;
        if(!native && !interpreted) return; // guard misses, budgets and traps are not instructions.
        if(native+interpreted!=1) throw Fault("invalid code-capture retirement delta");
        if(execution_policy_ && execution_policy_->selected && native)
            throw Fault("interpreter reference capture retired native code");
        ++retired_;
        native_+=native;interpreted_+=interpreted;
        if(!pending.readable) {++unreadable_;return;}
        const auto& key=pending.identity;
        auto candidate=last_[key.pc];
        std::size_t index;
        if(candidate<entries_.size() && entries_[candidate].identity==key) index=candidate;
        else {
            const auto found=index_.find(key);
            if(found!=index_.end()) index=found->second;
            else {
                if(entries_.size()==capacity_) {++dropped_;return;}
                index=entries_.size();entries_.push_back({key});index_.emplace(key,index);
            }
            last_[key.pc]=static_cast<std::uint32_t>(index);
        }
        entries_[index].native_hits+=native;entries_[index].interpreted_hits+=interpreted;
        retained_native_+=native;retained_interpreted_+=interpreted;
    }
    // Const stored observations only: no bus peeks, clocks, finalization or file
    // writes. source_id is an append index local to this capture, not a digest.
    std::string summary_json() const {
        std::ostringstream json;json<<'{';summary_fields(json);json<<'}';return json.str();
    }
    std::size_t capacity() const noexcept { return capacity_; }
    std::string sources_json(std::uint64_t retired,std::size_t offset,std::size_t limit,bool identities=false) const {
        if(retired!=retired_) throw Fault("stale code-capture retirement token");
        if(!limit || limit>256 || offset>entries_.size()) throw Fault("code-capture page out of bounds");
        const auto end=offset+std::min(limit,entries_.size()-offset);
        std::ostringstream json;json<<'{';summary_fields(json,identities?2:1);
        if(identities)json<<",\"identity_encoding\":\"stored-instruction-bytes-v1\"";
        json<<",\"offset\":"<<offset<<",\"limit\":"<<limit<<",\"next_offset\":"<<end
            <<",\"done\":"<<(end==entries_.size()?"true":"false")<<",\"sources\":[";
        for(auto index=offset;index<end;++index) {
            const auto& entry=entries_[index];const auto& key=entry.identity;
            json<<(index==offset?"":",")<<"{\"source_id\":"<<index<<",\"pc\":"<<key.pc<<",\"mpr\":[";
            for(unsigned i=0;i<8;++i)json<<(i?",":"")<<unsigned(key.mpr[i]);
            json<<"],\"physical\":[";
            for(unsigned i=0;i<key.length;++i) {
                const auto logical=static_cast<std::uint16_t>(key.pc+i);
                json<<(i?",":"")<<((unsigned(key.mpr[logical>>13])<<13)|(logical&8191));
            }
            json<<']';
            if(identities) {
                json<<",\"data\":[";
                for(unsigned i=0;i<key.length;++i)json<<(i?",":"")<<unsigned(key.data[i]);
                json<<']';
            }
            json<<",\"native_hits\":"<<entry.native_hits<<",\"interpreted_hits\":"<<entry.interpreted_hits<<'}';
        }
        json<<"]}";return json.str();
    }
    void finish() {
        if(finished_) throw Fault("code capture already finalized");
        std::vector<const Entry*> ordered;ordered.reserve(entries_.size());
        for(const auto& entry:entries_) ordered.push_back(&entry);
        std::sort(ordered.begin(),ordered.end(),[](const auto* a,const auto* b) {
            const auto& x=a->identity;const auto& y=b->identity;
            if(x.mpr!=y.mpr) return x.mpr<y.mpr;
            if(x.pc!=y.pc) return x.pc<y.pc;
            if(x.data!=y.data) return x.data<y.data;
            return x.length<y.length;
        });
        if(profile_==Profile::extended) {
            // Framed bounded records are written only at closure, when loss and
            // retirement counters are final. Never allocate a whole-file string.
            std::size_t written=0;
            const auto write=[&](const std::string& line) {
                constexpr std::size_t maximum=512ULL*1024*1024;
                if(line.empty() || line.size()>64*1024 || line.back()!='\n' || line.size()>maximum-written)
                    throw Fault("extended code-capture record/file byte limit exceeded");
                if(std::fwrite(line.data(),1,line.size(),file_)!=line.size())
                    throw Fault("cannot write extended code capture");
                written+=line.size();
            };
            write("{\"format\":\"pce-code-capture-2\",\"schema\":2}\n");
            std::ostringstream header;
            header<<"{\"runtime_abi\":"<<abi_version<<",\"capacity\":"<<capacity_
                <<",\"dropped_instructions\":"<<dropped_<<",\"unreadable_instructions\":"<<unreadable_
                <<",\"retired_instructions\":"<<retired_<<",\"complete\":"<<(!dropped_&&!unreadable_ ? "true":"false");
            checkpoint_fields(header);policy_fields(header);header<<"}\n";write(header.str());
            for(const auto* entry:ordered) {
                const auto& key=entry->identity;
                std::ostringstream row;
                row<<"{\"pc\":"<<key.pc<<",\"mpr\":[";
                for(unsigned i=0;i<8;++i)row<<(i ? ",":"")<<unsigned(key.mpr[i]);
                row<<"],\"physical\":[";
                for(unsigned i=0;i<key.length;++i) {
                    const auto logical=static_cast<std::uint16_t>(key.pc+i);
                    row<<(i ? ",":"")<<((unsigned(key.mpr[logical>>13])<<13)|(logical&8191));
                }
                row<<"],\"data\":[";
                for(unsigned i=0;i<key.length;++i)row<<(i ? ",":"")<<unsigned(key.data[i]);
                row<<"],\"native_hits\":"<<entry->native_hits<<",\"interpreted_hits\":"<<entry->interpreted_hits<<"}\n";
                write(row.str());
            }
            write("{\"record\":\"end\",\"observations\":"+std::to_string(ordered.size())+"}\n");
            if(std::fflush(file_)!=0)throw Fault("cannot flush extended code capture");
            finished_=true;return;
        }
        std::ostringstream json;
        json<<"{\"schema\":1,\"runtime_abi\":"<<abi_version<<",\"capacity\":"<<capacity_
            <<",\"dropped_instructions\":"<<dropped_<<",\"unreadable_instructions\":"<<unreadable_
            <<",\"retired_instructions\":"<<retired_<<",\"complete\":"<<(!dropped_&&!unreadable_ ? "true":"false");
        checkpoint_fields(json);policy_fields(json);json<<",\"observations\":[";
        bool comma=false;
        for(const auto* entry:ordered) {
            const auto& key=entry->identity;
            json<<(comma ? ",":"")<<"{\"pc\":"<<key.pc<<",\"mpr\":[";comma=true;
            for(unsigned i=0;i<8;++i) json<<(i ? ",":"")<<unsigned(key.mpr[i]);
            json<<"],\"physical\":[";
            for(unsigned i=0;i<key.length;++i) {
                auto logical=static_cast<std::uint16_t>(key.pc+i);
                json<<(i ? ",":"")<<((unsigned(key.mpr[logical>>13])<<13)|(logical&8191));
            }
            json<<"],\"data\":[";
            for(unsigned i=0;i<key.length;++i) json<<(i ? ",":"")<<unsigned(key.data[i]);
            json<<"],\"native_hits\":"<<entry->native_hits<<",\"interpreted_hits\":"<<entry->interpreted_hits<<'}';
        }
        json<<"]}\n";
        const auto text=json.str();
        if(std::fwrite(text.data(),1,text.size(),file_)!=text.size() || std::fflush(file_)!=0)
            throw Fault("cannot write code capture");
        finished_=true;
    }
};
} // namespace pce
