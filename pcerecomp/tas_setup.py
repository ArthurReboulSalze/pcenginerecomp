"""Set a consumer up to replay a published TAS, and find where a replay leaves it.

A movie replays only on a runtime that reproduces its recorder's timing.
``profile`` reads an imported recording (``pcerecomp.replay_inputs``) and names
the runtime settings for its recorder, or refuses a recorder this toolkit does
not model. ``apply`` writes those settings, plus the input script, into a new
preparation recipe. ``locate`` summarizes the first frame where a replay leaves
a reference, from complete ``pcerecomp.replay_compare`` evidence.

Nothing here runs an emulator, downloads anything, edits guest state or shifts
input rows. A selected profile is a precondition for synchronization, not proof
of it: qualify the replay against the original recording core.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from . import replay_compare, replay_inputs

SUPPORTED = 'BizHawk 2.3.1 PCEHawk (HuCard, standard two-button pad on port 1)'
# PCEHawk's frame: 263 lines of 1365 master ticks. This is the period the
# Ninja Spirit recorder qualification used; it is part of the profile.
PCEHAWK_FRAME_TICKS = 263*1365
_SYNC_TYPE = 'BizHawk.Emulation.Cores.PCEngine.PCEngine+PCESyncSettings'
_RUNTIME = dict(recorder_profile='pcehawk-2.3.1', video='continuous', vdc_access='immediate',
                joypad=2, multitap='on')
_UNMODELED = (
    'Block reads of PSG/timer/pad/IRQ ports and block writes of the IRQ mask stop explicitly.',
    'Block writes that overwrite the running opcode stop explicitly.',
    'Interrupt vectors and first handler opcodes must be ROM; the prologue must be PHA/PHX/PHY/NOP with a RAM stack.',
    'This is a tested subset of the historical core, not every quirk: an unlisted difference can still desync.',
)


class Refusal(Exception):
    """The recording cannot be replayed faithfully here."""


def select_profile(recording):
    """Return the recorder profile for a validated recording, or raise Refusal."""
    origin = recording.get('origin') or {}
    kind = origin.get('kind')
    if kind != 'bk2':
        raise Refusal(f'a {kind or "native"} recording has no recorder to model; only {SUPPORTED} is modeled')
    header = origin.get('header') or {}
    core = header.get('Core', '')
    version = header.get('emuVersion', '')
    if core != 'PCEHawk':
        found = core or 'no Core header'
        raise Refusal(f'recorded on {found}: only {SUPPORTED} is modeled; a TurboNyma/HyperNyma (Mednafen) '
                      'or other core movie would desync for reasons unrelated to the port')
    if version != 'Version 2.3.1':
        raise Refusal(f'recorded on PCEHawk {version or "(no emuVersion)"}: only 2.3.1 is source-checked; '
                      'other PCEHawk releases are unverified, not assumed identical')
    notes = []
    sync = origin.get('sync_settings')
    if sync is None:
        notes.append('no SyncSettings.json: assuming PCEHawk defaults (standard pad on port 1, ports 2-5 unplugged)')
    else:
        settings = sync.get('o') if isinstance(sync, dict) else None
        if not isinstance(settings, dict) or str(settings.get('$type', '')).split(',')[0] != _SYNC_TYPE:
            raise Refusal('SyncSettings.json is not PCEHawk PCESyncSettings')
        ports = [settings.get(f'Port{index}') for index in range(1, 6)]
        if ports != [1, 0, 0, 0, 0]:
            raise Refusal(f'controller ports {ports}: only a standard pad on port 1 with ports 2-5 unplugged is modeled')
        extra = set(settings) - {'$type', 'Port1', 'Port2', 'Port3', 'Port4', 'Port5'}
        if extra:
            raise Refusal('unmodeled PCEHawk sync settings: ' + ', '.join(sorted(extra)))
    if recording['ports'] != 1:
        raise Refusal(f'{recording["ports"]} input ports: the profile reads live P1 only')
    return dict(profile='pcehawk-2.3.1', recorder=f'PCEHawk {version}', runtime=dict(_RUNTIME),
                boot_mode='hucard-reset', frame_ticks=PCEHAWK_FRAME_TICKS,
                movie_ticks=recording['frame_count']*PCEHAWK_FRAME_TICKS,
                frame_count=recording['frame_count'], host_flag='--recorder-profile pcehawk-2.3.1',
                notes=notes, unmodeled=list(_UNMODELED))


def _load(recording_path, rom):
    return replay_inputs.load_recording(recording_path, rom)


def apply(recording_path, rom, recipe_path, output, script):
    """Write a NEW recipe beside the original and a new input script; never overwrite."""
    from . import prepare, project
    recording = _load(recording_path, rom)
    chosen = select_profile(recording)
    recipe_path, _, spec = prepare._recipe(recipe_path)
    if (spec.get('boot') or {}).get('mode') != 'hucard-reset' or 'cartridge' not in spec:
        raise Refusal('the recorder profile requires a HuCard reset recipe')
    base = recipe_path.parent
    cartridge, _, _ = prepare._asset(base, spec['cartridge'], 'cartridge')
    if project.sha256(cartridge) != recording['source']['sha256']:
        raise Refusal('the recipe cartridge is not the exact ROM the movie is bound to')
    if 'input_script' in spec:
        raise Refusal('the recipe already binds an input script; start from a recipe without one')
    if spec['limits']['ticks'] < chosen['movie_ticks']:
        raise Refusal(f'limits.ticks {spec["limits"]["ticks"]} ends before the movie ({chosen["movie_ticks"]} ticks)')
    output = Path(output).absolute(); script = Path(script).absolute()
    if output.parent != base:
        raise ValueError('apply writes the new recipe beside the original so its relative asset paths stay valid')
    if output.exists() or script.exists():
        raise FileExistsError('apply never replaces an existing recipe or input script')
    report = replay_inputs.write_tick_script(recording, script, frame_ticks=chosen['frame_ticks'])
    spec = dict(spec)
    spec['runtime'] = {**spec['runtime'], **chosen['runtime']}
    spec['input_script'] = dict(path=prepare._relative(script, base), sha256=project.sha256(script))
    with output.open('x', encoding='utf-8', newline='\n') as stream:
        stream.write(prepare._toml(spec))
    try:
        prepare._recipe(output)
    except ValueError:
        output.unlink(); script.unlink()
        raise
    return dict(chosen, recipe=str(output), input_script=str(script), script=report)


def locate(left, right, *, history=8, sustained_frames=20):
    """Summarize the first divergence of two complete evidence streams."""
    result = replay_compare.compare(left, right, history=history, sustained_frames=sustained_frames)
    first = result['first_difference']
    summary = dict(passed=result['passed'], frames=result['frames'], differing_frames=result['differing_frames'],
                   differing_bytes=result['differing_bytes'], first_difference=first,
                   sustained_ranges=result['sustained_ranges'])
    if first is None:
        summary['verdict'] = f'all {result["frames"]} declared frames equal'
    else:
        lasting = next((r for r in result['sustained_ranges'] if r['first_frame'] <= first['frame'] <= r['last_frame']), None)
        summary['verdict'] = (f'first divergence at frame {first["frame"]} in {first["block"]}; '
                              + (f'it persists for {lasting["frames"]} frames' if lasting else
                                 'it does not persist (check later sustained ranges)'))
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('profile', help='Name the runtime settings for a recording, or refuse.')
    p.add_argument('recording'); p.add_argument('--rom', help='verify the exact raw source binding')
    a = commands.add_parser('apply', help='Write a new recipe and input script for the selected profile.')
    a.add_argument('recording'); a.add_argument('--rom', required=True); a.add_argument('--recipe', required=True)
    a.add_argument('--output', required=True); a.add_argument('--script', required=True)
    l = commands.add_parser('locate', help='Report the first frame where a replay leaves a reference.')
    l.add_argument('reference'); l.add_argument('replay')
    l.add_argument('--history', type=int, default=8); l.add_argument('--sustained-frames', type=int, default=20)
    args = parser.parse_args(argv)
    try:
        if args.command == 'profile':
            result = dict(ok=True, **select_profile(_load(args.recording, args.rom)))
        elif args.command == 'apply':
            result = dict(ok=True, **apply(args.recording, args.rom, args.recipe, args.output, args.script))
        else:
            result = dict(ok=True, **locate(args.reference, args.replay, history=args.history,
                                            sustained_frames=args.sustained_frames))
            print(json.dumps(result, sort_keys=True, indent=2))
            return 0 if result['passed'] else 1
    except Refusal as error:
        print(json.dumps(dict(ok=False, refused=str(error)), sort_keys=True), file=sys.stderr); return 3
    except (ValueError, OSError, replay_compare.EvidenceError) as error:
        print(json.dumps(dict(ok=False, error=str(error)), sort_keys=True), file=sys.stderr); return 2
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
