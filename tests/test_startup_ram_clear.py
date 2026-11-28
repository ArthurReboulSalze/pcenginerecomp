"""Authored empty-stack block-write facts; never guessed restored registers."""
import json
import unittest

from pcerecomp import discovery, memory_flow
from pcerecomp.isa import decode
import test_discovery_memory_flow as base
import test_discovery_software_interrupts as irqbase


class StartupStackClearTests(unittest.TestCase):
    setUp = base.MemoryFlowTests.setUp
    inputs = base.MemoryFlowTests.inputs
    node = staticmethod(base.MemoryFlowTests.node)

    def graph(self, name='graph', **options):
        options.setdefault('startup_stack_clears', True)
        return base.MemoryFlowTests.graph(self, name, **options)

    def test_full_overlapping_startup_clear_continues_and_loses_restore_facts(self):
        self.inputs('64 00 A9 42 A2 17 A0 29 73 00 20 01 20 FF 1F A9 02 53 04 80 FE')
        graph = self.graph(block_transfer_limit=8192)
        self.assertEqual(graph.report['unresolved'], [])
        after = self.node(graph, 15)
        self.assertEqual(after['register_facts'], dict(a=None, x=None, y=None))
        self.assertEqual(after['stack_facts'], [])
        self.assertEqual(after['stack_bytes'], 0)
        effect = self.node(graph, 8)['block_effect']
        self.assertFalse(effect['registers_preserved'])
        self.assertEqual(effect['register_restoration'], 'unknown-after-stack-destination')
        self.assertEqual(effect['stack_destination_policy'], 'empty-symbolic-stack-only')
        # The first 64 destinations precede the stack, and the first source is
        # explicitly known zero. Ordered overlap must propagate that value.
        self.assertEqual([r['value'] for r in effect['transfers'][:64]], [0]*64)
        self.assertEqual(graph.report['analysis_policy'], discovery.STARTUP_POLICY)
        self.assertEqual(max(graph.report['nodes'], key=lambda n:n['pc'])['mpr'][2], 2)
        discovery.load_discovery(graph.report_path, self.image).revalidate()

    def test_all_five_modes_invalidate_restored_registers_without_guessing_sp(self):
        for index, (opcode, source, destination) in enumerate((
                ('73','00 E1','00 21'), ('C3','03 E1','03 21'),
                ('D3','00 E1','00 21'), ('E3','00 E1','00 21'),
                ('F3','00 E1','00 21'))):
            self.inputs(f'A9 42 A2 17 A0 29 {opcode} {source} {destination} 04 00 80 FE',
                        [(0x100, bytes([1,2,3,4]))])
            graph = self.graph(str(index), rom_data_ranges=[(0x100,4)])
            self.assertEqual(graph.report['unresolved'], [])
            self.assertEqual(self.node(graph,13)['register_facts'], dict(a=None,x=None,y=None))
            self.assertFalse(self.node(graph,6)['block_effect']['registers_preserved'])

    def test_clear_preserves_nz_and_other_flags_except_t(self):
        self.inputs('38 F8 78 B8 A9 80 F4 73 00 E1 00 21 01 00 30 02 EA 00 80 FE',
                    [(0x100,b'\x00')])
        graph = self.graph(rom_data_ranges=[(0x100,1)])
        branch = self.node(graph,14)
        self.assertEqual(branch['register_facts'],dict(a=None,x=None,y=None))
        self.assertEqual(branch['flag_facts'],dict(c=1,d=1,t=0,n=1,z=0,v=0,i=1))
        self.assertEqual(branch['conditional']['decision'],'taken')
        self.assertFalse(any(n['pc']==0xE010 for n in graph.report['nodes']))

    def test_stack_aliases_f8_through_fb_have_same_unknown_restoration(self):
        for bank in range(0xF8,0xFC):
            mpr=(0,0xF8,bank,0,0,0,0,0)
            self.inputs('A9 42 73 00 E1 00 41 01 00 80 FE',[(0x100,b'\x00')],mpr=mpr)
            graph=self.graph(str(bank),rom_data_ranges=[(0x100,1)])
            self.assertEqual(graph.report['unresolved'],[])
            self.assertEqual(self.node(graph,9)['register_facts'],dict(a=None,x=None,y=None))

    def test_known_incoming_a_must_not_drive_tam_after_stack_destination(self):
        self.inputs('A9 02 73 00 E1 00 21 01 00 53 04',[(0x100,b'\x00')])
        graph=self.graph(rom_data_ranges=[(0x100,1)])
        self.assertEqual({r['reason'] for r in graph.report['unresolved']},{'mapping_change'})
        self.assertIsNone(self.node(graph,9)['register_facts']['a'])
        self.assertTrue(all(n['mpr'][2]==251 for n in graph.report['nodes']))

    def test_stack_source_does_not_infer_temporary_push_values(self):
        self.inputs('A9 07 85 00 A9 42 A2 17 A0 29 73 00 21 00 20 01 01 A5 00 80 FE')
        graph=self.graph(block_transfer_limit=257)
        effect=self.node(graph,10)['block_effect']
        self.assertEqual(effect['known_reads'],0)
        self.assertEqual(effect['unknown_reads'],257)
        self.assertTrue(all(r['value'] is None for r in effect['transfers']))
        self.assertIsNone(self.node(graph,17)['wram_facts'][0]['value'])
        self.assertIsNone(self.node(graph,19)['register_facts']['a'])

    def test_saved_value_and_call_return_words_remain_frontiers(self):
        self.inputs('A9 42 48 73 00 E1 00 21 01 00 68 80 FE',[(0x100,b'\x00')])
        pushed=self.graph('pushed',rom_data_ranges=[(0x100,1)])
        self.assertIn('stack_write_barrier',{r['reason'] for r in pushed.report['unresolved']})
        self.assertFalse(any(n['pc']==0xE00A for n in pushed.report['nodes']))
        self.inputs('20 20 E0 80 FE',[(0x20,bytes.fromhex('73 00 E1 00 21 01 00 60')),(0x100,b'\x00')])
        called=self.graph('called',rom_data_ranges=[(0x100,1)])
        self.assertIn('stack_write_barrier',{r['reason'] for r in called.report['unresolved']})
        self.assertFalse(any(n['pc'] in (0xE003,0xE027) for n in called.report['nodes']))
        self.assertFalse(any(e['kind']=='return' for e in called.report['edges']))

    def test_nested_call_and_software_interrupt_return_frames_remain_protected(self):
        irqbase.SoftwareInterruptTests.inputs(self,'20 20 E0 80 FE',
            '73 00 E2 00 21 01 00 40',[(0x20,bytes.fromhex('00 EA 60')),(0x200,b'\x00')])
        graph=self.graph(software_interrupts=True,rom_vector_ranges=[(0x1FF6,2)],rom_data_ranges=[(0x200,1)])
        self.assertEqual(self.node(graph,0x100)['stack_bytes'],5)
        self.assertIn('stack_write_barrier',{r['reason'] for r in graph.report['unresolved']})
        self.assertFalse(any(n['pc'] in (0xE003,0xE022,0xE107) for n in graph.report['nodes']))
        self.assertEqual(graph.report['summary']['software_interrupt_returns'],0)
        discovery.load_discovery(graph.report_path,self.image).revalidate()

    def test_stack_mapping_capacity_limits_and_unframed_return_still_stop(self):
        self.inputs('73 00 E1 00 21 01 00',[(0x100,b'\x00')],mpr=(0,0,0,0,0,0,0,0))
        self.assertEqual({r['reason'] for r in self.graph('mapping').report['unresolved']},{'unsupported_block_stack_mapping'})
        ins=decode(lambda a:bytes.fromhex('73 00 E1 00 21 01 00')[a-0xE000],0xE000,base.MPR)
        plan,pairs=memory_flow.plan_block(ins,base.MPR,254,'base',256,allow_empty_stack_write=True)
        self.assertIsNone(pairs);self.assertEqual(plan['reason'],'stack_capacity')
        self.inputs('73 00 E1 00 21 02 00',[(0x100,b'\x00\x00')])
        self.assertEqual({r['reason'] for r in self.graph('limit',block_transfer_limit=1).report['unresolved']},{'block_transfer_limit'})
        self.inputs('73 00 E1 00 21 01 00 60',[(0x100,b'\x00')])
        self.assertEqual({r['reason'] for r in self.graph('return').report['unresolved']},{'dynamic_return'})

    def test_legacy_default_false_reports_remain_exact_and_new_evidence_rederives(self):
        self.inputs('A9 42 73 00 E1 00 21 01 00 80 FE',[(0x100,b'\x00')])
        first=base.MemoryFlowTests.graph(self,'legacy',rom_data_ranges=[(0x100,1)])
        false=self.graph('false',startup_stack_clears=False,rom_data_ranges=[(0x100,1)])
        self.assertEqual(first.report_path.read_bytes(),false.report_path.read_bytes())
        self.assertEqual(first.report['analysis_policy'],discovery.FLOW_POLICY)
        self.assertNotIn('startup_stack_clears',first.report['options'])
        graph=self.graph('new',rom_data_ranges=[(0x100,1)])
        original=graph.report_path.read_bytes()
        for field in ('option','policy','restore','preserved'):
            value=json.loads(original)
            if field=='option':value['options']['startup_stack_clears']=1
            elif field=='policy':value['analysis_policy']=discovery.FLOW_POLICY
            elif field=='restore':next(n['block_effect'] for n in value['nodes'] if 'block_effect' in n)['register_restoration']='preserved'
            else:next(n['block_effect'] for n in value['nodes'] if 'block_effect' in n)['registers_preserved']=True
            graph.report_path.write_bytes(discovery._canonical(value,discovery.MAX_REPORT_BYTES))
            with self.assertRaises(ValueError):discovery.load_discovery(graph.report_path,self.image)
        graph.report_path.write_bytes(original)
        self.assertEqual(discovery.copy_discovery(graph.report_path,self.image,self.root/'copied').sha256,graph.sha256)

    def test_option_requires_literal_boolean_and_memory_flow(self):
        self.inputs('EA 80 FD')
        for i,value in enumerate((None,1,'yes')):
            with self.assertRaises(ValueError):self.graph(str(i),startup_stack_clears=value)
        with self.assertRaises(ValueError):
            discovery.discover_roots(self.seeds,self.image,self.root/'not-flow',rom_ranges=self.ranges,startup_stack_clears=True)

    def test_startup_policy_layers_over_sf2_mapper_and_replays(self):
        self.inputs('73 00 E1 00 21 01 00 A9 02 8D F3 1F 80 FE',[(0x100,b'\x00')],profile='sf2')
        graph=self.graph(mapper_facts=True,rom_data_ranges=[(0x100,1)])
        self.assertEqual(graph.report['unresolved'],[])
        self.assertEqual(self.node(graph,12)['selector'],3)
        self.assertIs(graph.report['options']['mapper_facts'],True)
        discovery.load_discovery(graph.report_path,self.image).revalidate()

    def test_mapper_and_software_interrupt_options_survive_same_startup_policy(self):
        irqbase.SoftwareInterruptTests.inputs(self,
            '73 00 E2 00 21 01 00 A9 01 8D F3 1F 00 EA 80 FE',
            patches=[(0x200,b'\x00')],profile='sf2')
        graph=self.graph(mapper_facts=True,software_interrupts=True,
            rom_vector_ranges=[(0x1FF6,2)],rom_data_ranges=[(0x200,1)])
        self.assertEqual(graph.report['unresolved'],[])
        self.assertIs(graph.report['options']['mapper_facts'],True)
        self.assertIs(graph.report['options']['software_interrupts'],True)
        self.assertEqual(graph.report['summary']['software_interrupt_returns'],1)
        self.assertEqual(self.node(graph,14)['selector'],3)
        discovery.load_discovery(graph.report_path,self.image).revalidate()


if __name__=='__main__':unittest.main()
