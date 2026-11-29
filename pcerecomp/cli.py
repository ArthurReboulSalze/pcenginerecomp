import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from .abi import ABI
from . import __version__
from .analysis import Snapshot, analyze
from .emitter import emit, emit_capture, emit_observation_profile, emit_history
from .capture import load_capture
from .observations import (compose_observation_profile, load_observation_profile,
                           plan_observation_profile, serialize_observation_profile,
                           compose_additive_observation_profile, plan_additive_observation_profile)
from .isa import Instruction, listing
from .media import Chd, ChdReader, Ipl, IsoReader, MediaError, sha256
from .cue import Cue
from .toc import Toc
from .cartridge import Cartridge, HEADERS, ENCODINGS, PROFILES


def library_default():
    root = Path(__file__).resolve().parent.parent
    for name in ("libchdr.dll", "libchdr.so", "libchdr.dylib"):
        path = root / ".deps" / "libchdr-build" / name
        if path.exists():
            return path
    return None


def write_json(path: Path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")


def source_images(values):
    from .source_sets import ASSETS
    if values is None:return None
    result={}
    for value in values:
        asset,separator,path=value.partition('=')
        if not separator or asset not in ASSETS or asset in result or not path:
            raise ValueError('Source images require unique ASSET=PATH bindings (cartridge, bios, payload)')
        result[asset]=Path(path)
    return result


def declaration_images(parser,*,required=True):
    group=parser.add_mutually_exclusive_group(required=required)
    group.add_argument('--image',type=Path,help='One read-only ROM or boot-source image')
    group.add_argument('--source-image',action='append',help='Source-set ASSET=PATH; repeat for each boot asset')
    group.add_argument('--cd-source',action='append',help='Offline CD declarations: disc=PATH, toc=PATH and optional libchdr=PATH')


def cd_source_images(values):
    from .cd_loads import MEDIA_ASSETS
    if values is None:return None
    result={}
    for value in values:
        name,separator,path=value.partition('=')
        if not separator or name not in MEDIA_ASSETS or name in result or not path:
            raise ValueError('CD sources require unique disc/toc/libchdr=PATH bindings')
        result[name]=Path(path)
    if not {'disc','toc'}<=result.keys():raise ValueError('CD sources require both disc and toc')
    return result


def declaration_sources(args):
    return cd_source_images(args.cd_source) if args.cd_source is not None else source_images(args.source_image)


def protect_input(source: Path, output: Path):
    if source.resolve() == output.resolve() or (output.exists() and os.path.samefile(source, output)):
        raise ValueError("Output aliases the input; refusing to replace source data")


def protect_media_input(source: Path, output: Path):
    """A CUE descriptor authorizes reads of a set, never writes to a BIN."""
    protect_input(source, output)
    if source.suffix.lower() == ".cue":
        for path in Cue(source).referenced_files.values():
            protect_input(path, output)


def boot(args):
    if args.out.exists() and any(args.out.iterdir()):
        raise ValueError("Boot output must be an empty directory")
    if args.image.suffix.lower() == ".chd":
        disc = Chd(args.image)
        tracks = [t for t in disc.tracks if t.type in ("MODE1", "MODE1_RAW")]
        if len(tracks) != 1:
            raise MediaError("Select a supported single-data-track disc for baseline boot discovery")
        if not args.libchdr:
            raise MediaError("CHD boot discovery needs --libchdr; see scripts/bootstrap_chd.py")
        track = tracks[0]
        with ChdReader(disc, args.libchdr) as reader:
            ipl = Ipl.parse(reader.sector(track, 1))
            validate_boot(ipl)
            # Boot-file coordinates are track-relative for this supported path.
            payload = b"".join(reader.sector(track, ipl.start_sector+n) for n in range(ipl.sector_count))
            transport = {"track": track.number, "disc_index1_lba": track.disc_start,
                         "chd_index1_frame": track.index1_frame,
                         "hunks_decompressed": reader.hunks_read,
                         "sector_coordinate": "relative to sole data track INDEX 01"}
    elif args.image.suffix.lower() == ".cue":
        disc = Cue(args.image)
        tracks = [t for t in disc.tracks if t.type in ("MODE1", "MODE1_RAW")]
        if len(tracks) != 1:
            raise MediaError("Select a supported single-data-track disc for baseline boot discovery")
        track = tracks[0]
        ipl = Ipl.parse(disc.sector(track, 1))
        validate_boot(ipl)
        payload = b"".join(disc.sector(track, ipl.start_sector+n) for n in range(ipl.sector_count))
        transport = {"track": track.number, "disc_index1_lba": track.disc_start,
                     "cue_index1_frame": track.file_index1, "cue_file": track.file,
                     "sector_coordinate": "relative to sole data track INDEX 01"}
    elif args.image.suffix.lower() == ".iso":
        reader = IsoReader(args.image)
        ipl = Ipl.parse(reader.sector(1))
        validate_boot(ipl)
        payload = b"".join(reader.sector(ipl.start_sector+n) for n in range(ipl.sector_count))
        transport = {"sector_coordinate": "relative to single-track ISO"}
    else:
        raise MediaError("Boot discovery accepts CHD, supported BIN/CUE or 2048-byte-sector ISO")
    mpr = tuple(ipl.report()["mpr"])
    # The loader can wrap banks in ways this milestone doesn't yet model.
    # Reject rather than map large programs through assumed MPRs.
    if ipl.load_address < 0x4000 or ipl.load_address+len(payload) > 0xE000:
        raise MediaError("Boot payload crosses unsupported loader/BIOS regions")
    if not ipl.load_address <= ipl.entry_address < ipl.load_address+len(payload):
        raise MediaError("IPL entry does not lie in the loaded program")
    segments = []
    occupied = set()
    for offset in range(0, len(payload), 1):
        logical = ipl.load_address+offset
        pa = (mpr[logical >> 13] << 13) | (logical & 8191)
        if pa in occupied:
            raise MediaError("Aliasing IPL load pages need a loader-aware profile; unsupported")
        occupied.add(pa)
        if not segments or pa != segments[-1][0]+len(segments[-1][1]):
            segments.append((pa, bytearray()))
        segments[-1][1].append(payload[offset])
    args.out.mkdir(parents=True, exist_ok=True)
    text = f"schema = 1\nmpr = {list(mpr)}\nentry_points = [{ipl.entry_address}]\n"
    for index, (pa, data) in enumerate(segments):
        name = f"boot-{index}.bin"
        (args.out / name).write_bytes(data)
        text += f'\n[[segments]]\nphysical = {pa}\nfile = "{name}"\nsha256 = "{hashlib.sha256(data).hexdigest()}"\n'
    (args.out / "snapshot.toml").write_text(text, encoding="utf-8")
    image_digest = disc.image_sha256() if args.image.suffix.lower() == ".cue" else sha256(args.image)
    result = {"schema": 1, "image_sha256": image_digest, "ipl": ipl.report(),
              "transport": transport, "payload_bytes": len(payload), "payload_sha256": hashlib.sha256(payload).hexdigest(),
              "scope": "boot-file extraction and explicit analysis snapshot; no BIOS execution or game boot"}
    write_json(args.out / "boot.json", result)
    print(json.dumps(result, indent=2))


def validate_boot(ipl):
    if not ipl.sector_count:
        raise MediaError("Embedded IPL execution (zero-sector programs) is not yet supported")
    if ipl.opening_mode:
        raise MediaError("IPL opening-mode media initialization needs a System Card loader; unsupported")
    if any(x > 7 for x in ipl.mpr_offsets):
        raise MediaError("Only standard CD RAM IPL mapping is supported in baseline extraction")


def hucard_snapshot(args):
    if args.out.exists() or args.out.is_symlink():
        raise ValueError('HuCard snapshot output must be a new directory')
    card = Cartridge(args.image, args.rom_header, args.rom_encoding, args.profile)
    mapped = card.mapped_rom()
    mapped_hash = hashlib.sha256(mapped).hexdigest()
    result = card.report() | dict(mapped_rom_sha256=mapped_hash,
                                 mapped_rom_bytes=len(mapped), runtime_abi=ABI,
                                 scope='HuCard reset source snapshot only; CFG discovery and execution remain separate')
    card.check_unchanged()
    args.out.mkdir(parents=True)
    (args.out/'mapped-rom.bin').write_bytes(mapped)
    snapshot = 'schema = 1\nmpr = [0,0,0,0,0,0,0,0]\n'+f'entry_points = [{card.reset_pc}]\n'
    for start, length in card.rom_ranges():
        data = mapped[start:start+length]
        name = 'mapped-rom.bin' if length == len(mapped) else f'rom-{start:06x}.bin'
        if name != 'mapped-rom.bin':
            (args.out/name).write_bytes(data)
        snapshot += (f'[[segments]]\nphysical = {start}\nfile = "{name}"\n'
                     f'sha256 = "{hashlib.sha256(data).hexdigest()}"\n')
    (args.out/'snapshot.toml').write_text(snapshot, encoding='utf-8')
    write_json(args.out/'cartridge.json', result)
    print(json.dumps(result, indent=2))


def disc_byte_range(text):
    try:
        start_text, length_text = text.split(':')
        start, length = int(start_text,0), int(length_text,0)
        if start<0 or length<1 or start+length>(1<<32)*2048:
            raise ValueError()
        return start,length
    except ValueError as error:
        raise argparse.ArgumentTypeError('Disc range requires START:LENGTH within cooked CD byte offsets') from error


def physical_range(text):
    try:
        fields = text.split(":")
        if len(fields) != 2:
            raise ValueError()
        return tuple(int(field, 0) for field in fields)
    except ValueError:
        raise argparse.ArgumentTypeError("Expected physical ADDRESS:LENGTH (decimal or 0x hexadecimal)") from None


def decoded_rom_range(text):
    try:
        fields = text.split(':')
        if len(fields) != 2:
            raise ValueError()
        return tuple(int(field, 0) for field in fields)
    except ValueError:
        raise argparse.ArgumentTypeError('Expected decoded-ROM OFFSET:LENGTH (decimal or 0x hexadecimal)') from None


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pcerecomp", description="Experimental PC Engine recompilation toolkit")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="Report tool availability without installing anything")
    card = commands.add_parser('hucard', help='Create a private explicit-board HuCard reset source snapshot')
    card.add_argument('image', type=Path)
    card.add_argument('--out', type=Path, required=True)
    card.add_argument('--rom-header', choices=HEADERS, default='none')
    card.add_argument('--rom-encoding', choices=ENCODINGS, default='linear')
    card.add_argument('--profile', choices=PROFILES, default='base')
    inspect = commands.add_parser("inspect", help="Inspect CHDv5 or supported BIN/CUE metadata; no decompression needed")
    inspect.add_argument("image", type=Path)
    inspect.add_argument("--hash", action="store_true", help="Compute source SHA256s (complete-image identity for CUE); not CHD integrity verification")
    inspect.add_argument("--out", type=Path)
    toc = commands.add_parser("toc", help="Export bounded CD TOC metadata; no sectors or decompression")
    toc.add_argument("image", type=Path)
    toc.add_argument("--out", type=Path, required=True)
    load = commands.add_parser("boot", help="Extract bounded initial program into a private snapshot")
    load.add_argument("image", type=Path)
    load.add_argument("--libchdr", type=Path, default=library_default())
    load.add_argument("--out", type=Path, required=True)
    for name in ("analyze", "emit"):
        command = commands.add_parser(name, help="Analyze a pinned snapshot" if name == "analyze" else "Emit guarded native C++ from a snapshot")
        command.add_argument("snapshot", type=Path)
        command.add_argument("--limit", type=int, default=10000)
        command.add_argument("--follow-mappings", action="store_true",
                             help="Follow proven constant TAM mappings into context-qualified static analysis")
        command.add_argument("--context-limit", type=int, default=None,
                             help="Maximum distinct MPR contexts (1..4096, default 256); requires --follow-mappings")
        command.add_argument("--out", type=Path, required=True)
        if name == "analyze":
            command.add_argument("--listing", action="store_true")
    compose = commands.add_parser("compose-observations", help="Compose private original-ABI captures without relabeling execution evidence")
    compose.add_argument("inputs", nargs="+", type=Path)
    compose.add_argument("--out", type=Path)
    baseline = compose.add_mutually_exclusive_group()
    baseline.add_argument("--baseline-input", action="append", type=Path, default=[],
                         help="Retained original capture; repeat for explicit additive comparisons")
    baseline.add_argument("--baseline-profile", type=Path,
                          help="Retained v1/v2 profile; requires --new-identities-only")
    compose.add_argument("--new-identities-only", action="store_true",
                         help="Compose profile v2: retain baseline contributions and select only novel full identities")
    compose.add_argument("--dry-run", action="store_true",
                         help="Report exact admission/output costs without creating a profile or directory")
    compose.add_argument("--capacity", type=int, default=None,
                         help="Maximum union identities (1..65536); additive profiles inherit the baseline capacity")
    history = commands.add_parser('compose-history', help='Compose a private content-addressed capture history without embedding original bytes in its index')
    history.add_argument('inputs', nargs='*', type=Path,
                         help='Original captures; omit only when importing a retained baseline')
    history.add_argument('--out', required=True, type=Path, help='New private history directory; index is published last')
    history_base = history.add_mutually_exclusive_group()
    history_base.add_argument('--baseline-input', action='append', type=Path, default=[],
                              help='Retained original capture; new inputs select only novel full identities')
    history_base.add_argument('--baseline-profile', type=Path,
                              help='Retained v1/v2 inline profile; preserves its original inputs and selection stages')
    history_base.add_argument('--baseline-history', type=Path,
                              help='Retained history index; preserves its complete bound graph and selection stages')
    history.add_argument('--capacity', type=int, default=None,
                         help='Maximum union identities (v1:65536, v2/v3:1048576); extension inherits its baseline capacity')
    history.add_argument('--history-version', type=int, choices=(1, 2, 3), default=None,
                         help='Explicit history format version; default v1 or inherit retained history')
    prepare = commands.add_parser('prepare-project', help='Prepare an explicit consumer recipe and native module in a new private directory')
    prepare.add_argument('spec', type=Path)
    prepare.add_argument('--out', required=True, type=Path)
    roots = commands.add_parser('declared-roots', help='Validate source-qualified static entries without execution claims')
    roots.add_argument('declarations', type=Path)
    declaration_images(roots)
    roots.add_argument('--history', type=Path, help='Optional retained observation history; original execution accounting stays separate')
    compose_roots=commands.add_parser('compose-roots',help='Compose exact numeric declarations without copying source images')
    compose_roots.add_argument('--source',action='append',required=True,help='ID:ASSET:PATH; repeat for each numeric declaration member')
    compose_roots.add_argument('--source-image',action='append',required=True,help='ASSET=PATH; repeat for each read-only image')
    compose_roots.add_argument('--out',type=Path,required=True)
    overlay_capture=commands.add_parser('capture-overlay',help='Read a paused consumer RAM epoch twice without advancing execution')
    loader_sweep=commands.add_parser('sweep-loaders',help='Run explicit guest loader groups from a same-build baseline checkpoint')
    loader_sweep.add_argument('descriptor',type=Path)
    loader_sweep.add_argument('--build-dir',required=True,type=Path)
    loader_sweep.add_argument('--checkpoint-dir',required=True,type=Path)
    loader_sweep.add_argument('--checkpoint',required=True)
    loader_sweep.add_argument('--plan',required=True,type=Path)
    loader_sweep.add_argument('--native',action='store_true')
    loader_sweep.add_argument('--out',required=True,type=Path)
    feedback=commands.add_parser('prepare-feedback',help='Carry genuine discovery captures into a new consumer history/module')
    feedback.add_argument('recipe',type=Path)
    feedback.add_argument('captures',nargs='+',type=Path)
    feedback.add_argument('--out',required=True,type=Path)
    feedback.add_argument('--history-version',type=int,choices=(1,2,3),default=2,
                          help='History format version; explicitly select v3 for more than 256 retained inputs')
    feedback.add_argument('--capacity',type=int,default=1048576,
                          help='Maximum union identities (v1:65536, v2/v3:1048576)')
    kit=commands.add_parser('export-port-kit',help='Export a source SDK/setup profile without proprietary inputs')
    kit.add_argument('profile',type=Path);kit.add_argument('--out',required=True,type=Path);kit.add_argument('--toolchain-root',type=Path)
    kit_verify=commands.add_parser('verify-port-kit',help='Verify exact kit closure and Git-free SDK pin')
    kit_verify.add_argument('kit',type=Path)
    overlay_capture.add_argument('descriptor',type=Path)
    overlay_capture.add_argument('--build-dir',required=True,type=Path)
    overlay_capture.add_argument('--port',required=True,type=int)
    overlay_capture.add_argument('--ram-range',required=True,action='append',type=physical_range)
    overlay_capture.add_argument('--journal',required=True,type=Path,help='New raw TCP journal; closed after capture')
    overlay_capture.add_argument('--allow-revision-override',action='store_true')
    overlay_capture.add_argument('--out',required=True,type=Path)
    overlay_discovery=commands.add_parser('discover-overlay',help='Derive guarded RAM-code candidates from a closed paused snapshot')
    overlay_discovery.add_argument('snapshot',type=Path)
    overlay_discovery.add_argument('--code-range',required=True,action='append',type=physical_range)
    overlay_discovery.add_argument('--entry',action='append',type=lambda x:int(x,0))
    overlay_discovery.add_argument('--limit',default=10000,type=int)
    overlay_discovery.add_argument('--context-limit',default=256,type=int)
    overlay_discovery.add_argument('--analysis-policy',choices=('bounded-ram-cd-candidates-v1','bounded-ram-cd-stack-values-v1','bounded-ram-cd-vectors-v1'))
    overlay_discovery.add_argument('--call-depth',type=int,help='Bounded synchronous calls, 1..64; requires the shared analysis policy')
    overlay_discovery.add_argument('--data-range',action='append',type=physical_range,help='Canonical physical OFFSET:LENGTH excluded from executable candidates')
    overlay_discovery.add_argument('--vector-range',action='append',type=physical_range,help='Authenticated physical pointer bytes for known-vector analysis')
    overlay_discovery.add_argument('--out',required=True,type=Path)
    origin_capture=commands.add_parser('capture-disc-origins',help='Bind paused disc-origin reports to an existing RAM snapshot')
    origin_capture.add_argument('snapshot',type=Path)
    origin_capture.add_argument('descriptor',type=Path)
    origin_capture.add_argument('--build-dir',required=True,type=Path)
    origin_capture.add_argument('--port',required=True,type=int)
    origin_capture.add_argument('--journal',required=True,type=Path)
    origin_capture.add_argument('--out',required=True,type=Path)
    origin_discovery=commands.add_parser('discover-origin-overlay',help='Select RAM code ranges from observed disc offsets')
    origin_discovery.add_argument('origins',type=Path)
    origin_discovery.add_argument('--disc-range',required=True,action='append',type=disc_byte_range)
    origin_discovery.add_argument('--entry',action='append',type=lambda x:int(x,0))
    origin_discovery.add_argument('--limit',default=10000,type=int)
    origin_discovery.add_argument('--context-limit',default=256,type=int)
    origin_discovery.add_argument('--analysis-policy',choices=('bounded-ram-cd-candidates-v1','bounded-ram-cd-stack-values-v1','bounded-ram-cd-vectors-v1'))
    origin_discovery.add_argument('--call-depth',type=int)
    origin_discovery.add_argument('--data-range',action='append',type=physical_range)
    origin_discovery.add_argument('--vector-range',action='append',type=physical_range,help='Authenticated physical pointer bytes for known-vector analysis')
    origin_discovery.add_argument('--out',required=True,type=Path)
    overlays_compose=commands.add_parser('compose-overlays',help='Compose independently bound RAM epochs without inventing execution')
    overlays_compose.add_argument('epochs',nargs='+',type=Path)
    overlays_compose.add_argument('--out',required=True,type=Path)
    overlays_verify=commands.add_parser('verify-overlays',help='Rederive every source candidate in a closed overlay library')
    overlays_verify.add_argument('library',type=Path)
    overlays_emit=commands.add_parser('emit-overlays',help='Translate a closed overlay library and optional genuine history')
    overlays_emit.add_argument('library',type=Path)
    overlays_emit.add_argument('--history',type=Path)
    emission_arguments(overlays_emit)
    discovery = commands.add_parser('discover-roots', help='Expand explicit ROM entry points into bounded source-qualified static candidates')
    discovery.add_argument('declarations', type=Path, help='Exact seed declarations; never a fabricated execution capture')
    discovery.add_argument('--image', required=True, type=Path)
    discovery.add_argument('--rom-range', required=True, action='append', type=decoded_rom_range,
                           help='Explicit allowed decoded-ROM OFFSET:LENGTH; repeat for separate code regions')
    discovery.add_argument('--rom-vector-range', action='append', type=decoded_rom_range,
                           help='Opt-in ROM-vector policy: allowed decoded-ROM OFFSET:LENGTH for indirect JMP pointer reads')
    discovery.add_argument('--rom-data-range', action='append', type=decoded_rom_range,
                           help='Opt-in constant load facts from explicitly allowed immutable decoded-ROM OFFSET:LENGTH')
    discovery.add_argument('--alu-facts', action='store_true',
                           help='Opt-in conservative A/X/Y arithmetic and C/D/T facts; runtime operations stay dynamic')
    discovery.add_argument('--software-interrupts', action='store_true', help='Follow proven synchronous BRK/RTI frames (requires memory flow)')
    discovery.add_argument('--mapper-facts', action='store_true', help='Follow proven SF2 latch writes (requires memory flow)')
    discovery.add_argument('--memory-flow', action='store_true',
                           help='Opt-in ordered block copies, proven write hazards and optional WRAM tables; requires WRAM facts')
    discovery.add_argument('--startup-stack-clears', action='store_true',
                           help='Allow unframed block writes to the stack, discarding restored register facts; requires memory flow')
    discovery.add_argument('--block-transfer-limit', type=int, help='Maximum analyzed bytes per block, 1..65536; required with memory flow')
    discovery.add_argument('--wram-table-limit', type=int, help='Opt-in unknown-X WRAM tables, 1..256 expanded source states')
    discovery.add_argument('--wram-facts', action='store_true',
                           help='Track explicitly permitted WRAM data and pointers; requires --stack-facts and its prerequisites')
    discovery.add_argument('--wram-data-range', action='append', type=decoded_rom_range,
                           help='Canonical base-WRAM OFFSET:LENGTH for mutable facts; at most 256 bytes, excluding stack page')
    discovery.add_argument('--stack-facts', action='store_true',
        help='track bounded saved stack bits; requires branch/ALU facts and a call depth limit')
    discovery.add_argument('--branch-facts', action='store_true',
                           help='Opt-in N/Z/V and conditional candidate decisions; requires --alu-facts')
    discovery.add_argument('--limit', type=int, default=10000, help='Maximum instruction states; unresolved frontier remains explicit')
    discovery.add_argument('--context-limit', type=int, default=256)
    discovery.add_argument('--call-depth', type=int,
                           help='Opt-in synchronous call/return analysis, maximum nesting 1..64; unsafe stack effects stop')
    discovery.add_argument('--rom-table-limit', type=int,
                           help='Opt-in unknown-X ROM-vector enumeration, at most 1..256 full source views; requires vector ranges')
    discovery.add_argument('--out', required=True, type=Path, help='New closed output directory; original seeds/image remain read-only')
    discovery_verify = commands.add_parser('verify-discovery', help='Recompute and validate an exact static-discovery artifact graph')
    discovery_verify.add_argument('discovery', type=Path, help='Discovery directory or discovery.json')
    discovery_verify.add_argument('--image', required=True, type=Path)
    for name in ('declare-cd-loads','verify-cd-loads','emit-cd-loads'):
        cd=commands.add_parser(name,help='Explicit offline cooked-sector CD loads; no fabricated live snapshots or execution hits')
        cd.add_argument('map' if name=='declare-cd-loads' else 'declarations',type=Path)
        cd.add_argument('--disc',required=True,type=Path)
        cd.add_argument('--toc',required=True,type=Path)
        cd.add_argument('--libchdr',type=Path,help='Explicit decoder required only for CHD')
        if name=='emit-cd-loads':
            cd.add_argument('--history',type=Path)
            emission_arguments(cd)
        elif name=='declare-cd-loads':
            cd.add_argument('--out',required=True,type=Path)
            cd.add_argument('--analysis-policy',choices=('bounded-ram-cd-candidates-v1','bounded-ram-cd-stack-values-v1','bounded-ram-cd-vectors-v1'))
            cd.add_argument('--resident-snapshot',type=Path,help='One closed RAM snapshot supplying explicit resident bytes')
            cd.add_argument('--resident-range',action='append',type=physical_range,help='Canonical resident physical OFFSET:LENGTH, disjoint from every group load')
            cd.add_argument('--call-depth',type=int)
            cd.add_argument('--data-range',action='append',type=physical_range)
            cd.add_argument('--vector-range',action='append',type=physical_range,help='Authenticated physical pointer bytes for known-vector analysis')
            cd.add_argument('--limit',default=10000,type=int)
            cd.add_argument('--context-limit',default=256,type=int)
            cd.add_argument('--graph-record',choices=('full','digest'),default='full',
                help='digest stores each analysis graph as its canonical SHA256 plus diagnostics; load still rederives it')
            cd.add_argument('--thunks',type=Path,help='JSON list of consumer-declared bank-call thunk contracts (stack-value policies)')
            cd.add_argument('--jump-tables',type=Path,help='JSON list of consumer-declared JMP (abs,X) dispatch tables (stack-value policies)')
        if name in ('declare-cd-loads','verify-cd-loads'):
            cd.add_argument('--evidence-history',type=Path,help='Admitted observation history whose executed identities prove returns and thunk banks')
    root_emit = commands.add_parser('emit-roots', help='Emit translated operations from declared roots and an optional observed history')
    root_emit.add_argument('declarations', type=Path)
    declaration_images(root_emit)
    root_emit.add_argument('--history', type=Path)
    emission_arguments(root_emit)
    for name in ("emit-capture", "emit-profile", "emit-history"):
        source_kind = {'emit-capture': 'capture', 'emit-profile': 'observation profile',
                       'emit-history': 'observation history index'}[name]
        capture = commands.add_parser(name, help='Emit guarded native C++ from a private '+source_kind)
        capture.add_argument("capture", type=Path, help='Private '+source_kind+'; originals are preserved')
        emission_arguments(capture)
    gaps = commands.add_parser('native-gaps', help='Report private full-identity native gaps without summing overlapping capture windows')
    gaps.add_argument('manifest', type=Path, help='Observed module manifest; declared membership, not linked-binary proof')
    gaps.add_argument('captures', nargs='+', type=Path, help='Complete closed discovery captures; identical content is deduplicated')
    gaps.add_argument('--observations', type=Path, required=True,
                      help='Exact original profile or capture pinned by the module manifest')
    gaps.add_argument('--out', type=Path, required=True, help='New private code-bearing JSON report; never overwritten')
    gaps.add_argument('--capture-profile', choices=('legacy', 'extended'), default='legacy',
                      help='Explicit larger capture/report admission; legacy bounds remain unchanged')
    declaration_images(gaps,required=False)
    gaps.add_argument('--history', type=Path, help='Exact optional history paired with the declared roots')
    extension = commands.add_parser('compare-native-extensions',
        help='Read-only full-identity module comparison; does not authorize checkpoint migration')
    for side in ('source', 'destination'):
        extension.add_argument('--'+side+'-manifest', required=True, type=Path)
        extension.add_argument('--'+side+'-observations', required=True, type=Path,
            help='Exact capture/profile/history or declared roots for this module')
        images = extension.add_mutually_exclusive_group()
        images.add_argument('--'+side+'-image', type=Path)
        images.add_argument('--'+side+'-asset', dest=side+'_source_image', action='append',
            help='Source-set ASSET=PATH; repeat per asset')
        images.add_argument('--'+side+'-cd-source',dest=side+'_cd_source',action='append',
            help='CD load declarations: disc=PATH, toc=PATH and optional libchdr=PATH')
        extension.add_argument('--'+side+'-history', type=Path)
    extension.add_argument('--out', required=True, type=Path,
        help='New private comparison report; never overwritten')
    atlas = commands.add_parser('coverage-export', help='Export a private source-bound advisory coverage atlas')
    atlas.add_argument('image', type=Path, help='Exact raw source file; never embedded')
    atlas_input = atlas.add_mutually_exclusive_group()
    atlas_input.add_argument('--capture', type=Path)
    atlas_input.add_argument('--history', type=Path)
    atlas_input.add_argument('--declarations', type=Path, help='Admitted roots; retain hit-free static witnesses and authoritative raw mapping')
    atlas_input.add_argument('--discovery', type=Path, help='Reverified static discovery graph; never execution coverage')
    atlas.add_argument('--physical-base', type=lambda s: int(s, 0), help='Explicit advisory linear physical-to-file subtraction base; no mapper inference')
    atlas.add_argument('--format', choices=('json', 'png'), default='json')
    atlas.add_argument('--deepeel-compat', action='store_true', help='Explicit lossy legacy map channels alongside the exact atlas; PNG only')
    atlas.add_argument('--out', type=Path, required=True)
    atlas_import = commands.add_parser('coverage-import', help='Import source-bound atlas JSON/PNG or advisory deepeel PNG')
    atlas_import.add_argument('input', type=Path)
    atlas_import.add_argument('--image', type=Path, required=True)
    atlas_import.add_argument('--out', type=Path, required=True)
    atlas_compose = commands.add_parser('coverage-compose', help='Combine advisory atlas layers without double-counting original evidence')
    atlas_compose.add_argument('atlases', type=Path, nargs='+')
    atlas_compose.add_argument('--image', type=Path, required=True)
    atlas_compose.add_argument('--out', type=Path, required=True)
    atlas_view = commands.add_parser('coverage-view', help='Write a private self-contained interactive HTML coverage viewer')
    atlas_view.add_argument('atlas', type=Path)
    atlas_view.add_argument('--image', type=Path, help='Optionally recheck exact source bytes and linked witnesses')
    atlas_view.add_argument('--out', type=Path, required=True)
    advice = commands.add_parser('coverage-analyze', help='Rank advisory residuals and inspect explicit raw-file padding/pointer hypotheses')
    advice.add_argument('atlas', type=Path)
    advice.add_argument('--image', type=Path)
    advice.add_argument('--padding', action='store_true')
    advice.add_argument('--min-padding', type=int, default=64)
    advice.add_argument('--min-gap', type=int, default=1)
    advice.add_argument('--max-regions', type=int, default=4096)
    advice.add_argument('--pointer-range', type=physical_range, help='Explicit raw-file START:LENGTH, complete little-endian 16-bit entries')
    advice.add_argument('--pointer-base', type=lambda s: int(s, 0), help='Explicit subtraction base for advisory pointer targets')
    advice.add_argument('--out', type=Path, required=True)
    route = commands.add_parser('qualify-route', help='Qualify one input route natively against its own interpreter reference')
    route.add_argument('plan', type=Path)
    route.add_argument('output', type=Path)
    route.add_argument('--phase', choices=('baseline', 'native-build', 'qualify', 'all'), default='all')
    journal = commands.add_parser('process-journal', help='Show toolkit-launched host processes and how they ended')
    journal.add_argument('--around'); journal.add_argument('--since')
    journal.add_argument('--seconds', type=int, default=60); journal.add_argument('--directory', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'process-journal':
        from .process_journal import main as process_journal
        forwarded = ['--seconds', str(args.seconds)]
        for flag in ('around', 'since', 'directory'):
            if getattr(args, flag) is not None:
                forwarded += ['--'+flag, str(getattr(args, flag))]
        return process_journal(forwarded)
    if args.command == 'qualify-route':
        from .route_qualification import main as qualify_route
        return qualify_route([str(args.plan), str(args.output), '--phase', args.phase])
    return run_command(args)


def emission_arguments(capture):
    """Identical guarded-emission options for single captures and profiles."""
    capture.add_argument("--out", type=Path, required=True)
    capture.add_argument("--exclude-range", type=physical_range, action="append", default=[],
                         help="Exclude any instruction touching physical ADDRESS:LENGTH; repeat at most 256 times")
    capture.add_argument("--partition-size", type=int, default=256,
                         help="Balanced/shared target sites per unit (1..4096; same-PC variants stay together)")
    capture.add_argument("--partition-layout", choices=("balanced", "stable", "shared"), default="balanced",
                         help="Stable preserves per-MPR/page units; shared reuses exact guarded 64-PC ranges and packs helpers")
    capture.add_argument("--single-unit", action="store_true",
                         help="Emit one translation unit for controlled build comparisons")
    capture.add_argument("--native-span", action="store_true",
                         help="Add opt-in per-instruction native span dispatch; requires stable layout")
    capture.add_argument('--operand-sharing',action='store_true',help='Share dynamic immediate handling across exactly admitted byte variants')


def run_command(args):
    try:
        if args.command in ('coverage-export', 'coverage-import', 'coverage-compose', 'coverage-view', 'coverage-analyze'):
            from .coverage_atlas import export_atlas, load_atlas, write_atlas
            if args.command == 'coverage-export':
                if args.deepeel_compat and args.format != 'png':
                    raise ValueError('Deepeel compatibility channels require PNG output')
                if args.history is not None:
                    history_root = args.history if args.history.is_dir() else args.history.parent
                    if args.out.resolve().is_relative_to(history_root.resolve()):
                        raise ValueError('Coverage output cannot modify a closed input history')
                if args.declarations is not None or args.discovery is not None:
                    if args.physical_base is not None:
                        raise ValueError('Static mapping uses admitted source metadata, not --physical-base')
                    if args.discovery is not None:
                        graph_root = args.discovery if args.discovery.is_dir() else args.discovery.parent
                        if args.out.resolve().is_relative_to(graph_root.resolve()):
                            raise ValueError('Coverage output cannot modify a closed discovery graph')
                    from .coverage_static import export_static_atlas
                    value = export_static_atlas(args.image, declarations_path=args.declarations, discovery_path=args.discovery)
                else:
                    value = export_atlas(args.image, capture_path=args.capture, history_path=args.history, physical_base=args.physical_base)
                if args.format == 'png':
                    from .coverage_png import export_png
                    export_png(value, args.out, deepeel_compat=args.deepeel_compat)
                else:
                    write_atlas(value, args.out)
            elif args.command == 'coverage-compose':
                from .coverage_composition import compose_atlases
                value = compose_atlases([load_atlas(path, args.image) for path in args.atlases], source_path=args.image)
                write_atlas(value, args.out)
            elif args.command == 'coverage-import':
                with args.input.open('rb') as stream:
                    signature = stream.read(8)
                if signature == b'\x89PNG\r\n\x1a\n':
                    from .coverage_png import import_png
                    value = import_png(args.input, args.image)
                else:
                    value = load_atlas(args.input, args.image)
                write_atlas(value, args.out)
            else:
                value = load_atlas(args.atlas, args.image)
                if args.command == 'coverage-view':
                    from .coverage_viewer import write_viewer
                    write_viewer(value, args.out)
                else:
                    from .coverage_analysis import analyze_atlas
                    result = analyze_atlas(value, args.image, min_gap=args.min_gap,
                        max_regions=args.max_regions, padding=args.padding, min_padding=args.min_padding,
                        pointer_range=args.pointer_range, pointer_base=args.pointer_base)
                    with args.out.open('x', encoding='utf-8', newline='\n') as stream:
                        json.dump(result, stream, sort_keys=True, separators=(',', ':'), allow_nan=False)
                        stream.write('\n')
            print(json.dumps(dict(out=str(args.out), format=value['format'], advisory=True,
                                  execution_evidence=False, identities=len(value['identities']),
                                  source=value['source']), indent=2))
        elif args.command == "doctor":
            print(json.dumps({"version": __version__, "python": sys.version.split()[0],
                              "tools": {name: shutil.which(name) for name in ("cmake", "ninja", "clang++", "git")},
                              "libchdr": str(library_default()) if library_default() else None,
                              "status": "development foundation; no playable games certified"}, indent=2))
        elif args.command == 'hucard':
            hucard_snapshot(args)
        elif args.command == "inspect":
            report = (Cue(args.image) if args.image.suffix.lower() == ".cue" else Chd(args.image)).report(args.hash)
            if args.out:
                protect_media_input(args.image, args.out)
                write_json(args.out, report)
            print(json.dumps(report, indent=2))
        elif args.command == "toc":
            protect_media_input(args.image, args.out)
            descriptor = Toc.from_image(args.image).text()
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(descriptor, encoding="ascii", newline="\n")
            print(descriptor, end="")
        elif args.command == 'compare-native-extensions':
            from .native_extension import compare_native_extensions
            if args.out.exists() or args.out.is_symlink():
                raise ValueError('Native extension reporting requires a new private output file')
            def options(side):
                return dict(image_path=getattr(args, side+'_image'),
                    observation_history=getattr(args, side+'_history'),
                    source_images=(cd_source_images(getattr(args,side+'_cd_source')) if getattr(args,side+'_cd_source') is not None
                                   else source_images(getattr(args, side+'_source_image'))))
            result = compare_native_extensions(args.source_manifest, args.source_observations,
                args.destination_manifest, args.destination_observations,
                source_options=options('source'), destination_options=options('destination'))
            encoded = json.dumps(result, indent=2, allow_nan=False)+'\n'
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open('x', encoding='utf-8', newline='\n') as stream:
                stream.write(encoded)
            print(encoded, end='')
        elif args.command == 'native-gaps':
            from .native_catalog import load_native_catalog
            from .native_gaps import report_native_gaps
            if args.out.exists() or args.out.is_symlink():
                raise ValueError('Native gap reporting requires a new private output file')
            catalog = load_native_catalog(args.manifest, args.observations,
                image_path=args.image, observation_history=args.history,source_images=declaration_sources(args))
            result = report_native_gaps(catalog, args.captures, capture_profile=args.capture_profile)
            encoded = json.dumps(result, indent=2, allow_nan=False) + '\n'
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open('x', encoding='utf-8', newline='\n') as stream:
                stream.write(encoded)
            print(json.dumps(dict(format=result['format'], policy=result['policy'],
                                  qualification=False, summary=result['summary'],
                                  inputs=[dict(sha256=item['sha256'], runtime_abi=item['runtime_abi'],
                                               classifications=item['classifications'])
                                          for item in result['inputs']]), indent=2))
        elif args.command == "compose-observations":
            sources = [*args.baseline_input, *args.inputs]
            if args.baseline_profile is not None:
                sources.append(args.baseline_profile)
            if args.baseline_profile is not None and not args.new_identities_only:
                raise ValueError("--baseline-profile requires --new-identities-only")
            if args.new_identities_only:
                compose_profile = compose_additive_observation_profile
                plan_profile = plan_additive_observation_profile
                options = dict(baseline_inputs=args.baseline_input,
                               baseline_profile=args.baseline_profile, capacity=args.capacity)
                selected_inputs = args.inputs
            else:
                compose_profile = compose_observation_profile
                plan_profile = plan_observation_profile
                options = dict(capacity=65536 if args.capacity is None else args.capacity)
                selected_inputs = [*args.baseline_input, *args.inputs]
            if args.dry_run:
                if args.new_identities_only:
                    report = plan_profile(selected_inputs, **options)
                else:
                    report = plan_profile(args.inputs, baseline_inputs=args.baseline_input, **options)
                if args.out is not None:
                    try:
                        if args.out.exists() or args.out.is_symlink():
                            raise ValueError("existing output")
                        for source in sources:
                            protect_input(source, args.out)
                    except (OSError, ValueError):
                        report['fits'] = False
                        report['refusal'] = dict(code='output_admission',
                                                message='Requested output fails the existing destination policy')
                print(json.dumps(report, indent=2, allow_nan=False))
                return 0 if report['fits'] else 2
            if args.out is None:
                raise ValueError("--out is required unless --dry-run is selected")
            if args.out.exists() or args.out.is_symlink():
                raise ValueError("Observation composition requires a new output file")
            for source in sources:
                protect_input(source, args.out)
            profile = compose_profile(selected_inputs, **options)
            raw = serialize_observation_profile(profile)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("xb") as stream:
                stream.write(raw)
            print(json.dumps({"format": profile["format"], "sha256": hashlib.sha256(raw).hexdigest(),
                              "inputs": len(profile["inputs"]), "identities": len(profile["observations"]),
                              "execution_evidence": False}, indent=2))
        elif args.command == 'compose-history':
            from .history import compose_history
            history = compose_history(args.inputs, args.out,
                baseline_inputs=args.baseline_input, baseline_profile=args.baseline_profile,
                baseline_history=args.baseline_history, capacity=args.capacity,
                history_version=args.history_version)
            print(json.dumps(dict(format=history.index['format'], sha256=history.index_sha256,
                                  inputs=len(history.input_metadata), identities=len(history.instructions),
                                  execution_evidence=False), indent=2))
        elif args.command == 'prepare-project':
            from .prepare import prepare_project
            print(json.dumps(prepare_project(args.spec, args.out), indent=2))
        elif args.command=='prepare-feedback':
            from .feedback import prepare_feedback
            result=prepare_feedback(args.recipe,args.captures,args.out,
                                    history_version=args.history_version,capacity=args.capacity)
            print(json.dumps(dict(passed=result['passed'],compiled=False,executed=False,history_sha256=result['history_sha256']),indent=2))
        elif args.command in ('export-port-kit','verify-port-kit'):
            from .port_setup import export_kit,verify_kit
            print(json.dumps(export_kit(args.profile,args.out,toolchain_root=args.toolchain_root) if args.command=='export-port-kit' else verify_kit(args.kit),indent=2))
        elif args.command=='sweep-loaders':
            from .loader_sweep import sweep
            value=sweep(args.descriptor,args.build_dir,args.checkpoint_dir,args.checkpoint,args.plan,args.out,reference=not args.native)
            print(json.dumps({k:value[k] for k in ('passed','epochs','identities','library_sha256')},indent=2))
        elif args.command=='capture-disc-origins':
            from .origin_overlay import capture_origins
            from .overlay_snapshot import load_snapshot,package_binding,exact
            from scripts.dev_client import DevClient,DevError
            snapshot=load_snapshot(args.snapshot)
            machine,origin=package_binding(args.descriptor,args.build_dir)
            if not exact(machine,snapshot.document['machine']) or not exact(origin,snapshot.document['origin']):
                raise ValueError('Origin capture package differs from original RAM snapshot')
            try:
                with DevClient(args.port,journal=args.journal) as client:
                    admitted=capture_origins(client,snapshot.path,args.out)
                later=package_binding(args.descriptor,args.build_dir)
                if not exact([machine,origin],list(later)):raise ValueError('Consumer package changed during origin capture')
            except DevError as error:raise ValueError('Disc-origin capture refused: '+str(error)) from error
            print(json.dumps(dict(format=admitted.document['format'],sha256=admitted.sha256,
                                  execution_evidence=False,remote_process_authenticated=False),indent=2))
        elif args.command=='discover-origin-overlay':
            from .origin_overlay import load_origins
            from .overlays import discover_origin_overlay
            origin=load_origins(args.origins)
            admitted=discover_origin_overlay(origin.snapshot.path,origin.path,args.out,
                disc_ranges=args.disc_range,entries=args.entry,instruction_limit=args.limit,context_limit=args.context_limit,
                analysis_policy=args.analysis_policy,call_depth_limit=args.call_depth,data_ranges=args.data_range,vector_ranges=args.vector_range)
            print(json.dumps(dict(format=admitted.report['format'],sha256=admitted.sha256,
                                  summary=admitted.report['summary'],execution_evidence=False),indent=2))
        elif args.command=='capture-overlay':
            from .overlay_snapshot import package_binding,capture_snapshot,exact
            from scripts.dev_client import DevClient,DevError
            machine,origin=package_binding(args.descriptor,args.build_dir,allow_revision_override=args.allow_revision_override)
            try:
                with DevClient(args.port,journal=args.journal) as client:
                    admitted=capture_snapshot(client,args.out,machine=machine,origin=origin,regions=args.ram_range)
                    later=package_binding(args.descriptor,args.build_dir,allow_revision_override=args.allow_revision_override)
                    if not exact([machine,origin],list(later)):raise ValueError('Caller-bound consumer package changed during RAM capture')
            except DevError as error:raise ValueError('Overlay TCP capture refused: '+str(error)) from error
            print(json.dumps(dict(format=admitted.document['format'],sha256=admitted.sha256,execution_evidence=False,
                remote_process_authenticated=False,regions=len(admitted.regions)),indent=2))
        elif args.command in ('discover-overlay','compose-overlays','verify-overlays','emit-overlays'):
            from .overlays import discover_overlay,compose_overlays,load_library
            if args.command=='discover-overlay':
                admitted=discover_overlay(args.snapshot,args.out,code_ranges=args.code_range,entries=args.entry,instruction_limit=args.limit,context_limit=args.context_limit,
                    analysis_policy=args.analysis_policy,call_depth_limit=args.call_depth,data_ranges=args.data_range,vector_ranges=args.vector_range)
                result=dict(format=admitted.report['format'],sha256=admitted.sha256,summary=admitted.report['summary'],execution_evidence=False)
            elif args.command=='emit-overlays':
                from .emitter import emit_declarations
                result=emit_declarations(load_library(args.library).path,None,args.out,observation_history=args.history,
                    exclude_ranges=args.exclude_range,partition_size=args.partition_size,single_unit=args.single_unit,
                    partition_layout=args.partition_layout,native_span=args.native_span,operand_sharing=args.operand_sharing)
            else:
                admitted=compose_overlays(args.epochs,args.out) if args.command=='compose-overlays' else load_library(args.library)
                result=dict(format=admitted.format,sha256=admitted.sha256,epochs=len(admitted.source_metadata['epochs']),
                    identities=len(admitted.instructions),execution_evidence=False,emitted=False,compiled=False,executed=False)
            print(json.dumps(result,indent=2))
        elif args.command in ('declare-cd-loads','verify-cd-loads','emit-cd-loads'):
            from .cd_loads import declare,load
            images=dict(disc=args.disc,toc=args.toc)
            if args.libchdr is not None:images['libchdr']=args.libchdr
            if args.command=='declare-cd-loads':
                admitted=declare(args.map,args.out,**images,analysis_policy=args.analysis_policy,
                    call_depth_limit=args.call_depth,data_ranges=args.data_range,vector_ranges=args.vector_range,instruction_limit=args.limit,context_limit=args.context_limit,
                    resident_snapshot=args.resident_snapshot,resident_ranges=args.resident_range,graph_record=args.graph_record,
                    thunks=None if args.thunks is None else json.loads(args.thunks.read_text(encoding='utf-8')),
                    evidence_history=args.evidence_history,
                    jump_tables=None if args.jump_tables is None else json.loads(args.jump_tables.read_text(encoding='utf-8')))
            else:admitted=load(args.declarations,images,evidence_history=getattr(args,'evidence_history',None))
            if args.command=='emit-cd-loads':
                from .emitter import emit_declarations
                manifest=emit_declarations(args.declarations,None,args.out,source_images=images,
                    observation_history=args.history,exclude_ranges=args.exclude_range,partition_size=args.partition_size,
                    single_unit=args.single_unit,partition_layout=args.partition_layout,native_span=args.native_span,operand_sharing=args.operand_sharing)
                print(json.dumps(manifest,indent=2))
            else:
                admitted.revalidate()
                print(json.dumps(dict(format=admitted.format,sha256=admitted.sha256,source=admitted.source_metadata,
                    declared_roots=len(admitted.roots),declared_identities=len(admitted.instructions),
                    execution_evidence=False,compiled=False,executed=False,static_reachability=admitted.static_reachability),indent=2))
        elif args.command == 'declared-roots':
            from .declarations import load_compilation
            admitted = load_compilation(args.declarations, args.image, observation_history=args.history,source_images=declaration_sources(args))
            counts = admitted.counts(())
            admitted.revalidate()
            membership = {key: counts[key] for key in ('observed_instructions', 'declared_instructions',
                'declared_roots_count', 'source_identity_count', 'declared_only', 'observed_only',
                'declared_observed_overlap')}
            print(json.dumps(dict(execution_evidence=False, emitted=False, compiled=False, executed=False,
                static_reachability=admitted.static_reachability, membership=membership), indent=2))
        elif args.command=='compose-roots':
            from .source_sets import compose_source_set
            members=[]
            for value in args.source:
                parts=value.split(':',2)
                if len(parts)!=3 or not parts[2]:raise ValueError('Source members require ID:ASSET:PATH')
                members.append(dict(id=parts[0],asset=parts[1],path=parts[2]))
            admitted=compose_source_set(members,args.out,source_images(args.source_image))
            print(json.dumps(dict(format=admitted.format,sha256=admitted.sha256,members=admitted.source_metadata,
                identities=len(admitted.instructions),execution_evidence=False,compiled=False,executed=False),indent=2))
        elif args.command in ('discover-roots', 'verify-discovery'):
            from .discovery import discover_roots, load_discovery
            if args.command == 'discover-roots':
                admitted = discover_roots(args.declarations, args.image, args.out,
                    rom_ranges=args.rom_range, instruction_limit=args.limit,
                    context_limit=args.context_limit, rom_vector_ranges=args.rom_vector_range,
                    call_depth_limit=args.call_depth, rom_table_limit=args.rom_table_limit,
                    rom_data_ranges=args.rom_data_range, alu_facts=args.alu_facts, branch_facts=args.branch_facts, stack_facts=args.stack_facts, wram_facts=args.wram_facts, wram_data_ranges=args.wram_data_range, memory_flow=args.memory_flow, block_transfer_limit=args.block_transfer_limit, wram_table_limit=args.wram_table_limit, mapper_facts=args.mapper_facts, software_interrupts=args.software_interrupts, startup_stack_clears=args.startup_stack_clears)
            else:
                admitted = load_discovery(args.discovery, args.image)
            admitted.revalidate()
            print(json.dumps(dict(format=admitted.report['format'], sha256=admitted.sha256,
                declarations_sha256=admitted.declarations.sha256,
                declaration_entries=len(admitted.declarations.roots),
                source_identities=len(admitted.declarations.instructions),
                analysis=admitted.report['summary'], derivation_verified=True,
                execution_evidence=False, emitted=False, compiled=False, executed=False), indent=2))
        elif args.command == 'emit-roots':
            from .emitter import emit_declarations
            print(json.dumps(emit_declarations(args.declarations, args.image, args.out,
                observation_history=args.history, exclude_ranges=args.exclude_range,source_images=declaration_sources(args),
                partition_size=args.partition_size, single_unit=args.single_unit,
                partition_layout=args.partition_layout, native_span=args.native_span,operand_sharing=args.operand_sharing), indent=2))
        elif args.command == 'emit-history':
            print(json.dumps(emit_history(args.capture, args.out,
                exclude_ranges=args.exclude_range, partition_size=args.partition_size,
                single_unit=args.single_unit, partition_layout=args.partition_layout,
                native_span=args.native_span,operand_sharing=args.operand_sharing), indent=2))
        elif args.command in ("emit-capture", "emit-profile"):
            loader = load_capture if args.command == "emit-capture" else load_observation_profile
            emitter = emit_capture if args.command == "emit-capture" else emit_observation_profile
            capture, digest = loader(args.capture)
            print(json.dumps(emitter(capture, args.out, digest, exclude_ranges=args.exclude_range,
                                          partition_size=args.partition_size, single_unit=args.single_unit,
                                          partition_layout=args.partition_layout, native_span=args.native_span,operand_sharing=args.operand_sharing), indent=2))
        elif args.command == "boot":
            boot(args)
        else:
            if args.context_limit is not None and not args.follow_mappings:
                raise ValueError("--context-limit requires --follow-mappings")
            result = analyze(Snapshot.load(args.snapshot), args.limit,
                             follow_mappings=args.follow_mappings,
                             context_limit=256 if args.context_limit is None else args.context_limit)
            if args.command == "emit":
                print(json.dumps(emit(result, args.out), indent=2))
            else:
                protect_input(args.snapshot, args.out)
                write_json(args.out, result)
                if args.listing:
                    for item in result["instructions"]:
                        prefix = ("MPR=" + ",".join(f"{bank:02X}" for bank in item["mpr"]) + " "
                                  if result["schema"] == 2 else "")
                        print(prefix + listing(Instruction(item["pc"], tuple(item["physical"]), tuple(item["data"]), item["mnemonic"], item["mode"], item["target"])))
                print(json.dumps(result["summary"], indent=2))
        return 0
    except (OSError, ValueError, KeyError) as exc:
        print(f"pcerecomp: {exc}", file=sys.stderr)
        return 2
