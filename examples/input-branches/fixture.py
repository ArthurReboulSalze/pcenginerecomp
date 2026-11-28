"""Authored HuCard: real joypad branches and guest-written RAM code variants.

Only original ROM instructions are declared. The copied RAM routine must be
observed through actual interpreter captures before feedback can compile it.
This fixture contains no retail code, BIOS service or debugger state changes.
"""
import json
from pathlib import Path

from pcerecomp import prepare, project
from pcerecomp.isa import decode

PC = 0xE000
MPR = [255, 248, 0, 0, 0, 0, 0, 0]
OFFSETS = dict(phase=0x40, history=0x41, marker=0x42,
               neutral_hits=0x43, pressed_hits=0x44, ready=0x45)
RAM_PC = 0x2200
RAM_PHYSICAL = 0x1F0200
RAM_TEMPLATE = bytes.fromhex('A9 11 85 42 60')
WARMUP_VBLANKS = 8


class Assembler:
    def __init__(self):
        self.data = bytearray(); self.labels = {}; self.fixups = []; self.instructions = []
        self.mpr = [0]*8; self.a = None

    @property
    def pc(self):
        return PC + len(self.data)

    def label(self, name):
        if name in self.labels:
            raise ValueError('Duplicate authored label')
        self.labels[name] = self.pc

    def emit(self, text):
        raw = bytes.fromhex(text); offset = 0
        while offset < len(raw):
            instruction = decode(lambda address: raw[address-self.pc+offset], self.pc, self.mpr)
            code = bytes(instruction.data)
            self.instructions.append(dict(offset=len(self.data), length=len(code), mpr=self.mpr.copy()))
            self.data.extend(code); offset += len(code)
            if code[0] == 0xA9:
                self.a = code[1]
            elif code[0] == 0x53:
                if self.a is None:
                    raise ValueError('Authored boot TAM requires an explicit accumulator')
                for page in range(8):
                    if code[1] & (1 << page):
                        self.mpr[page] = self.a

    def branch(self, opcode, label):
        start = len(self.data); self.emit(f'{opcode:02X} 00'); self.fixups.append((start+1,label,True))

    def call(self, label):
        start = len(self.data); self.emit('20 00 00'); self.fixups.append((start+1,label,False))

    def copy(self, label, destination, length):
        start = len(self.data)
        self.emit('73 00 00 '+destination.to_bytes(2,'little').hex()+' '+length.to_bytes(2,'little').hex())
        self.fixups.append((start+1,label,False))

    def finish(self):
        for offset, label, relative in self.fixups:
            target = self.labels[label]
            if relative:
                displacement = target-(PC+offset+1)
                if not -128 <= displacement <= 127:
                    raise ValueError('Authored branch displacement exceeds byte range')
                self.data[offset] = displacement & 255
            else:
                self.data[offset:offset+2] = target.to_bytes(2,'little')
        return bytes(self.data)


def program():
    a = Assembler()
    a.label('reset'); a.emit('78 D8 D4 A2 FF 9A A9 FF 53 01 A9 F8 53 02')
    for offset in OFFSETS.values():
        a.emit(f'64 {offset:02X}')
    # Same authored timing recipe used by the title-adapter example. Ready is
    # asserted after eight actual input samplings; the host waits for ready at
    # a completed frame boundary rather than assuming a power-on frame phase.
    for register, value in ((10,0x0202),(11,0x041F),(12,0x0F02),(13,239),(14,2),(5,0x0088)):
        a.emit(f'03 {register:02X} 13 {value&255:02X} 23 {value>>8:02X}')
    a.copy('ram_template', RAM_PC, len(RAM_TEMPLATE))
    a.label('wait_vblank'); a.emit('AD 00 00 29 20'); a.branch(0xF0,'wait_vblank')
    # Latch ordinary two-button pad's action nibble: I is active-low bit zero.
    # The 3 -> 0 writes select the primary action nibble without forcing input.
    a.emit('A9 03 8D 00 10 A9 00 8D 00 10 AD 00 10 29 01')
    a.branch(0xF0,'input_pressed')
    a.label('input_neutral'); a.call('neutral'); a.branch(0x80,'sample_done')
    a.label('input_pressed'); a.call('pressed')
    a.label('sample_done'); a.emit('E6 40 A5 40 C9 08'); a.branch(0x90,'wait_vblank')
    a.emit('A9 01 85 45'); a.label('ready'); a.branch(0x80,'wait_vblank')
    a.label('neutral'); a.emit('06 41 E6 43 A9 11 8D 01 22 20 00 22 60')
    a.label('pressed'); a.emit('06 41 E6 41 E6 44 A9 22 8D 01 22 20 00 22 60')
    # Data, not declared executable ROM. Only the RAM destination is called.
    a.label('ram_template'); a.data.extend(RAM_TEMPLATE)
    code = a.finish()
    return code, a.labels.copy(), a.instructions.copy()


def expected(bits, *, seed_phase=8, seed_history=0, seed_neutral_hits=8, seed_pressed_hits=0):
    """Closed-form toy rules independent of the CPU or emitted operations."""
    if type(bits) not in (tuple,list) or any(type(bit) is not int or bit not in (0,1) for bit in bits):
        raise ValueError('Expected literal zero/one input history')
    for value in (seed_phase,seed_history,seed_neutral_hits,seed_pressed_hits):
        if type(value) is not int or not 0 <= value <= 255:
            raise ValueError('Expected byte-valued seed state')
    history = seed_history
    for bit in bits:
        history = ((history << 1) | bit) & 255
    return dict(phase=(seed_phase+len(bits))&255,history=history,
                marker=0x22 if bits and bits[-1] else 0x11,
                neutral_hits=(seed_neutral_hits+bits.count(0))&255,
                pressed_hits=(seed_pressed_hits+bits.count(1))&255,ready=1)


def prepare_fixture(output):
    output = Path(output).absolute(); output.mkdir(parents=True,exist_ok=False)
    code, labels, instructions = program()
    if len(code) > 0x1FF6:
        raise ValueError('Authored program overlaps vectors')
    rom = bytearray([0xEA]*8192); rom[:len(code)] = code
    for offset in range(0x1FF6,0x2000,2):
        rom[offset:offset+2] = PC.to_bytes(2,'little')
    image = output/'authored-card.pce'; image.write_bytes(rom)
    roots = [dict(pc=PC+row['offset'], mpr=row['mpr'], selector=0,
                  rom_offsets=list(range(row['offset'],row['offset']+row['length'])))
             for row in instructions]
    declarations = output/'roots.json'
    declarations.write_text(json.dumps(dict(format='pce-declared-roots-1',schema=1,kind='declared',
        execution_evidence=False,image=dict(sha256=project.sha256(image),profile='base',header='none',encoding='linear'),
        roots=roots),indent=2)+'\n',encoding='utf-8')
    spec = dict(schema=1,format=prepare.FORMAT,name='authored-input-branches',
        module=dict(kind='declared',path='roots.json',partition_layout='stable'),
        boot=dict(mode='hucard-reset',profile='base',header='none',encoding='linear'),
        cartridge=dict(path=image.name),
        runtime=dict(tier='hybrid',video='continuous',audio='off',cd_unknown_status='fault',joypad=2,
                     region='usa',multitap='off'),
        limits=dict(steps=50000000,ticks=1000000000,wall_seconds=120))
    recipe = output/'recipe.toml'; recipe.write_text(prepare._toml(spec),encoding='utf-8')
    consumer = output/'consumer'; prepare.prepare_project(recipe,consumer)
    return dict(recipe=recipe,descriptor=consumer/'project.toml',image=image,labels=labels,
                offsets=OFFSETS.copy(),mpr=MPR.copy(),ram_pc=RAM_PC,ram_physical=RAM_PHYSICAL,
                warmup_vblanks=WARMUP_VBLANKS,declared_instructions=len(roots),
                scope='Authored ROM declarations only; RAM variants require actual reference discovery')
