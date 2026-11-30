"""Operand-live declarations: self-modified operands run natively under an opcode guard."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from pcerecomp import cd_loads as cd
from pcerecomp.declarations import load_compilation
from pcerecomp.emitter import emit_declarations, OPERAND_LIVE_PROTOCOL
from pcerecomp.native_catalog import load_native_catalog
from pcerecomp.toc import Toc
from pcerecomp import project
from scripts.build_config import consumer_compiler

ROOT = Path(__file__).resolve().parents[1]
MPR = [255, 248, 128, 129, 130, 131, 132, 0]
# Authored program at logical $4000 (physical $100000):
#   $4000 LDA $3000,Y   (operand-live: a patched table base)
#   $4003 LDA #$42      (operand-live: a patched immediate)
#   $4005 ST1 #$07      (operand-live: a patched VDC data byte)
#   $4007 BRA $4007     (ordinary exact site)
PROGRAM = bytes.fromhex('b90030' 'a942' '1307' '80fe')
LIVE = [dict(pc=0x4000, opcode=0xB9), dict(pc=0x4003, opcode=0xA9), dict(pc=0x4005, opcode=0x13)]


def authored(directory, live=LIVE, roots=(0x4000, 0x4003, 0x4005, 0x4007)):
    disc = directory/'disc.iso'
    disc.write_bytes(bytes(2048) + PROGRAM + bytes(2048 - len(PROGRAM)))
    toc = directory/'toc.txt';toc.write_text(Toc.from_image(disc).text(), encoding='ascii', newline='\n')
    group = dict(id='resident', mpr=MPR, roots=list(roots),
                 loads=[dict(id='program', lba=1, byte_offset=0, sectors=1, length=len(PROGRAM),
                             destination=0x100000, sha256=hashlib.sha256(PROGRAM).hexdigest())])
    if live is not None:
        group['operand_live'] = copy.deepcopy(live)
    document = dict(format=cd.MAP_FORMAT, schema=1, coordinate=cd.COORDINATE, policy=cd.POLICY,
                    media=dict(format='iso', image_sha256=Toc.from_image(disc).image_sha256, toc_sha256=project.sha256(toc)),
                    groups=[group])
    path = directory/'map.json';path.write_text(json.dumps(document), encoding='utf-8')
    return path, dict(disc=disc, toc=toc), document


class OperandLiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.map, self.images, self.document = authored(self.root)
        self.declared = cd.declare(self.map, self.root/'declared', **self.images)

    def test_declared_sites_are_marked_and_refusals_hold(self):
        marked = {(row['pc'], row['data'][0]) for row in self.declared.instructions if row.get('operand_live')}
        self.assertEqual(marked, {(0x4000, 0xB9), (0x4003, 0xA9), (0x4005, 0x13)})
        compilation = load_compilation(self.declared.path, source_images=self.images)
        sites = compilation.selection()['operand_live_sites']
        self.assertEqual([(site['pc'], site['opcode'], site['physical'][0]) for site in sites],
                         [(0x4000, 0xB9, 0x100000), (0x4003, 0xA9, 0x100003), (0x4005, 0x13, 0x100005)])
        cases = {
            'opcode disagrees with disc': [dict(pc=0x4003, opcode=0xA2)],
            'site is not a root': [dict(pc=0x4001, opcode=0x00)],
            'unsorted': [dict(pc=0x4003, opcode=0xA9), dict(pc=0x4000, opcode=0xB9)],
            'control flow is not live-capable': [dict(pc=0x4007, opcode=0x80)],
            'bytes field': [dict(pc=0x4003, opcode=0xA9, data=[0x42])],
            'empty': [],
        }
        for label, live in cases.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as other:
                path, images, _ = authored(Path(other), live=live)
                with self.assertRaises(ValueError):
                    cd.declare(path, Path(other)/'declared', **images)

    def test_emission_records_sites_and_the_catalogue_rederives_them(self):
        output = self.root/'module'
        manifest = emit_declarations(self.declared.path, None, output, source_images=self.images)
        self.assertEqual(manifest['operand_live']['protocol'], OPERAND_LIVE_PROTOCOL)
        self.assertEqual(len(manifest['operand_live']['sites']), 3)
        text = (output/'module.cpp').read_text(encoding='utf-8')
        self.assertIn('unsigned(*operand_0)|(unsigned(*operand_1)<<8)', text)  # Live table base.
        load_native_catalog(output/'module.json', self.declared.path, source_images=self.images,
                            producer_contract='declared-cd-loads-abi29-v1')
        original = (output/'module.json').read_bytes()
        for tamper in (lambda m: m['operand_live']['sites'].pop(), lambda m: m.pop('operand_live'),
                       lambda m: m['operand_live'].update(protocol='anything-goes')):
            with self.subTest(tamper=tamper):
                value = json.loads(original);tamper(value)
                (output/'module.json').write_text(json.dumps(value, indent=2)+'\n', encoding='utf-8', newline='\n')
                with self.assertRaises(ValueError):
                    load_native_catalog(output/'module.json', self.declared.path, source_images=self.images,
                                        producer_contract='declared-cd-loads-abi29-v1')
        (output/'module.json').write_bytes(original)

    def test_maps_without_sites_emit_exactly_as_before(self):
        with tempfile.TemporaryDirectory() as other:
            path, images, _ = authored(Path(other), live=None)
            declared = cd.declare(path, Path(other)/'declared', **images)
            manifest = emit_declarations(declared.path, None, Path(other)/'module', source_images=images)
            self.assertNotIn('operand_live', manifest)
            self.assertNotIn('operand_0)|', (Path(other)/'module/module.cpp').read_text(encoding='utf-8'))

    def two_contexts(self, directory, live):
        """The same load and roots in two contexts that differ only in MPR6; one declares the site live."""
        path, images, document = authored(directory, live=None)
        other = copy.deepcopy(document['groups'][0]);other['id'] = 'other';other['mpr'] = MPR[:6]+[133, 0]
        if live:
            document['groups'][0]['operand_live'] = [dict(pc=0x4003, opcode=0xA9)]
        document['groups'].append(other)
        path.write_text(json.dumps(document), encoding='utf-8')
        return cd.declare(path, directory/'declared', **images), images

    def test_shared_layout_never_reuses_a_non_live_chunk_for_a_live_context(self):
        with tempfile.TemporaryDirectory() as other:
            directory = Path(other)
            declared, images = self.two_contexts(directory, live=True)
            manifest = emit_declarations(declared.path, None, directory/'module', source_images=images,
                                         partition_layout='shared', operand_sharing=True)
            self.assertEqual(len(manifest['operand_live']['sites']), 1)
            self.assertEqual(manifest['shared_part_count'], manifest['unshared_partition_count'])  # Not merged (#102).
            load_native_catalog(directory/'module/module.json', declared.path, source_images=images,
                                producer_contract='declared-cd-loads-abi29-v1')
        with tempfile.TemporaryDirectory() as other:
            directory = Path(other)
            declared, images = self.two_contexts(directory, live=False)
            manifest = emit_declarations(declared.path, None, directory/'module', source_images=images,
                                         partition_layout='shared', operand_sharing=True)
            self.assertLess(manifest['shared_part_count'], manifest['unshared_partition_count'])  # Ordinary reuse kept.

    @unittest.skipUnless(consumer_compiler() and shutil.which('cmake') and shutil.which('ninja'), 'CMake/Ninja/C++ required')
    def test_compiled_sites_follow_rewritten_operands_and_miss_rewritten_opcodes(self):
        emit_declarations(self.declared.path, None, self.root/'module', source_images=self.images)
        (self.root/'probe.cpp').write_text(r'''#include "pce/runtime.hpp"
#include <iostream>
#include <stdexcept>
int main(){try{
pce::Bus bus;bus.kind[0x80]=pce::BankKind::ram;bus.kind[0xF8]=pce::BankKind::ram;
auto& m=*bus.bytes;const unsigned char program[]={0xB9,0x00,0x30,0xA9,0x42,0x13,0x07,0x80,0xFE};
for(unsigned i=0;i<sizeof program;++i)m[0x100000+i]=program[i];
m[0x1F1002]=0x77;m[0x1F1102]=0x55;
auto step=[&](unsigned pc,unsigned y){pce::Cpu s;s.mpr={255,248,128,129,130,131,132,0};s.pc=pc;s.y=y;
  auto exit=pce::generated_step(bus,s,1000000);return std::make_pair(exit,s);};
auto need=[](bool ok,const char* why){if(!ok)throw std::runtime_error(why);};
auto [e1,s1]=step(0x4000,2);need(e1==pce::Exit::executed&&s1.a==0x77&&s1.pc==0x4003&&s1.cycles==5&&s1.native_steps==1,"disc table base");
m[0x100002]=0x31;
auto [e2,s2]=step(0x4000,2);need(e2==pce::Exit::executed&&s2.a==0x55&&s2.pc==0x4003&&s2.cycles==5&&s2.native_steps==1,"patched table base not read live");
auto [e3,s3]=step(0x4003,0);need(e3==pce::Exit::executed&&s3.a==0x42&&s3.cycles==2,"disc immediate");
m[0x100004]=0x99;
auto [e4,s4]=step(0x4003,0);need(e4==pce::Exit::executed&&s4.a==0x99&&(s4.p&0x80)&&s4.cycles==2&&s4.native_steps==1,"patched immediate not read live");
m[0x100004]=0x00;
auto [e5,s5]=step(0x4003,0);need(e5==pce::Exit::executed&&s5.a==0&&(s5.p&0x02),"patched zero immediate flags");
m[0x100003]=0xA2;
auto [e6,s6]=step(0x4003,0);need(e6==pce::Exit::miss&&s6.native_steps==0&&s6.ticks==0,"rewritten opcode executed natively");
m[0x100008]=0xFD;
auto [e7,s7]=step(0x4007,0);need(e7==pce::Exit::miss&&s7.native_steps==0,"ordinary site accepted a new operand");
std::cout<<"operand-live sites: patched base and immediate read live, opcode and ordinary-site rewrites miss\n";
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
''', encoding='utf-8')
        (self.root/'CMakeLists.txt').write_text(f'''cmake_minimum_required(VERSION 3.20)
project(OperandLive LANGUAGES CXX)
set(PCE_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(PCE_BUILD_TOOLS OFF CACHE BOOL "" FORCE)
add_subdirectory("{ROOT.as_posix()}" tool)
pce_add_native_module(objects MODULE module/module.cpp MANIFEST module/module.json)
add_executable(live-probe probe.cpp)
target_link_libraries(live-probe PRIVATE pce-runtime ${{objects}})
''', encoding='utf-8')
        for command in (['cmake', '-S', str(self.root), '-B', str(self.root/'build'), '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
                         '-DCMAKE_CXX_COMPILER='+consumer_compiler()],
                        ['cmake', '--build', str(self.root/'build'), '--target', 'live-probe', '--parallel', '2'],
                        [str(self.root/'build'/('live-probe.exe' if os.name == 'nt' else 'live-probe'))]):
            result = subprocess.run(command, capture_output=True, text=True, timeout=300)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)


if __name__ == '__main__':
    unittest.main()
