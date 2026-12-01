"""Run the same suites as CTest, including in toolchains without ctest."""
from pathlib import Path
import argparse
import os
import subprocess
import sys
from build_config import cmake_cache
try:
    from check_environment import normalized_test_environment
except ModuleNotFoundError:
    from scripts.check_environment import normalized_test_environment

root = Path(__file__).resolve().parent.parent

def python_timeout(value):
    try:
        seconds = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Python suite timeout requires an integer in 1..86400") from error
    if not 1 <= seconds <= 86400:
        raise argparse.ArgumentTypeError("Python suite timeout requires an integer in 1..86400")
    return seconds

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--build", type=Path, default=root / "build")
parser.add_argument("--jobs", type=int, default=0,
                    help="run Python modules and native suites in parallel with this many workers, fail-fast (default: serial)")
parser.add_argument("--rerun-failed", action="store_true",
                    help="with --jobs: run only the jobs that failed or never started in the last parallel run")
parser.add_argument("--heavy-jobs", type=int, default=None,
                    help="with --jobs: at most this many compile-heavy test modules at once (default: a quarter of --jobs)")
parser.add_argument("--keep-going", action="store_true", help="with --jobs: keep starting jobs after a failure")
parser.add_argument("--python-timeout", type=python_timeout, default=600,
                    help="finite wall deadline for the complete Python suite in seconds (1..86400; default 600)")
args = parser.parse_args()
cache=cmake_cache(args.build,os.environ.get("PCE_TEST_CMAKE_CACHE"))
desktop_enabled=cache is not None and "PCE_BUILD_DESKTOP:BOOL=ON" in cache.read_text(encoding="utf-8").splitlines()
environment=normalized_test_environment(os.environ)
if cache is not None:
    environment["PCE_TEST_CMAKE_CACHE"]=str(cache)
environment["PCE_TEST_DESKTOP"]=str(args.build.resolve()/("pce-desktop.exe" if os.name=="nt" else "pce-desktop")) if desktop_enabled else "disabled"
environment["PCE_TEST_HEADLESS"]=str(args.build.resolve() / ("pce-headless.exe" if os.name=="nt" else "pce-headless"))
environment["PCE_TEST_HUC6280_PROBE"]=str(args.build.resolve() / ("pce-huc6280-vector-probe.exe" if os.name=="nt" else "pce-huc6280-vector-probe"))
environment["PCE_TEST_BUS_PROBE"]=str(args.build.resolve() / ("pce-bus-trace-tests.exe" if os.name=="nt" else "pce-bus-trace-tests"))
# Tests opt in to the history derivation memo with their own directory.
environment["PCE_DERIVATION_MEMO"]="off"
environment["SDL_AUDIODRIVER"]="dummy"
environment["SDL_VIDEODRIVER"]="dummy"
environment["SDL_RENDER_DRIVER"]="software"
native=[]
native.append([str(args.build.resolve() / ("pce-native-dispatch-tests.exe" if os.name=="nt" else "pce-native-dispatch-tests"))])
native.append([str(args.build.resolve() / ("pce-disc-origin-tests.exe" if os.name=="nt" else "pce-disc-origin-tests"))])
native.append([environment["PCE_TEST_HUC6280_PROBE"],"selftest"])
for suite in ("pce-branch-search-tests", "pce-recorder-profile-tests", "pce-firmware-service-tests", "pce-cheat-tests", "pce-frame-video-state-tests", "pce-reset-tests", "pce-hucard-tests", "pce-mapper-tests", "pce-arcade-tests", "pce-mirror-tests", "pce-brk-tests", "pce-context-tests", "pce-speed-trace-tests", "pce-cd-decode-tests", "pce-sprite-tests", "pce-vram-latch-tests", "pce-vdc-queue-tests", "pce-timer-tests", "pce-code-capture-tests", "pce-bus-trace-tests"):
    native.append([str(args.build.resolve() / (suite+(".exe" if os.name=="nt" else "")))])
binary = args.build.resolve() / ("pce-runtime-tests.exe" if os.name == "nt" else "pce-runtime-tests")
native.append([str(binary)])
io_binary=args.build.resolve() / ("pce-io-tests.exe" if os.name=="nt" else "pce-io-tests")
native.append([str(io_binary)])
native.append([str(args.build.resolve() / ("pce-cdda-leadout-checkpoint-tests.exe" if os.name=="nt" else "pce-cdda-leadout-checkpoint-tests"))])
vdc_binary=args.build.resolve() / ("pce-vdc-tests.exe" if os.name=="nt" else "pce-vdc-tests")
native.append([str(vdc_binary)])
raster_binary=args.build.resolve() / ("pce-raster-tests.exe" if os.name=="nt" else "pce-raster-tests")
native.append([str(raster_binary)])
scsi_binary=args.build.resolve() / ("pce-scsi-tests.exe" if os.name=="nt" else "pce-scsi-tests")
native.append([str(scsi_binary)])
native.append([str(args.build.resolve() / ("pce-cd-unknown-tests.exe" if os.name=="nt" else "pce-cd-unknown-tests"))])
native.append([str(args.build.resolve() / ("pce-cd-timing-tests.exe" if os.name=="nt" else "pce-cd-timing-tests"))])
native.append([str(args.build.resolve() / ("pce-cd-timing-checkpoint-tests.exe" if os.name=="nt" else "pce-cd-timing-checkpoint-tests"))])
joypad_binary=args.build.resolve() / ("pce-joypad-tests.exe" if os.name=="nt" else "pce-joypad-tests")
native.append([str(joypad_binary)])

for suite in ("pce-read-tests", "pce-sense-tests", "pce-cue-tests", "pce-cue-gap-tests", "pce-sector-tests", "pce-subchannel-sector-tests", "pce-subchannel-tests", "pce-cd-position-tests"):
    command=[str(args.build.resolve() / (suite + (".exe" if os.name=="nt" else "")))]
    if suite in ("pce-sector-tests", "pce-subchannel-sector-tests", "pce-cd-position-tests"):
        extension=".dll" if os.name=="nt" else (".so")
        prefix=""
        if sys.platform=="darwin": extension=".so"
        command.append(str(args.build.resolve() / (prefix+"pce-sector-decoder-fixture"+extension)))
    native.append(command)

native.append([str(args.build.resolve() / ("pce-block-tests.exe" if os.name=="nt" else "pce-block-tests"))])

native.append([str(args.build.resolve() / ("pce-irq-tests.exe" if os.name=="nt" else "pce-irq-tests"))])
native.append([str(args.build.resolve() / ("pce-irq-boundary-tests.exe" if os.name=="nt" else "pce-irq-boundary-tests"))])
native.append([str(args.build.resolve() / ("pce-irq-device-tests.exe" if os.name=="nt" else "pce-irq-device-tests"))])
native.append([str(args.build.resolve() / ("pce-irq-stall-tests.exe" if os.name=="nt" else "pce-irq-stall-tests"))])
native.append([str(args.build.resolve() / ("pce-vram-active-tests.exe" if os.name=="nt" else "pce-vram-active-tests"))])
native.append([str(args.build.resolve() / ("pce-vdc-scroll-tests.exe" if os.name=="nt" else "pce-vdc-scroll-tests"))])

native.append([str(args.build.resolve() / ("pce-video-tests.exe" if os.name=="nt" else "pce-video-tests"))])

for suite in ("pce-audio-tests","pce-dma-tests","pce-psg-pcm-tests","pce-adpcm-pcm-tests","pce-pcm-output-tests","pce-cdda-stream-tests","pce-audio-dsp-tests","pce-audio-timing-tests","pce-cdda-latch-tests"):
    native.append([str(args.build.resolve() / (suite+(".exe" if os.name=="nt" else "")))])

native.append([str(args.build.resolve() / ("pce-adpcm-tests.exe" if os.name=="nt" else "pce-adpcm-tests"))])

native.append([str(args.build.resolve() / ("pce-cdda-tests.exe" if os.name=="nt" else "pce-cdda-tests"))])
native.append([str(args.build.resolve() / ("pce-cdda-pcm-tests.exe" if os.name=="nt" else "pce-cdda-pcm-tests")),
                str(args.build.resolve() / ("pce-sector-decoder-fixture.dll" if os.name=="nt" else "pce-sector-decoder-fixture.so"))])

native.append([str(args.build.resolve() / ("pce-input-script-tests.exe" if os.name=="nt" else "pce-input-script-tests"))])
native.append([str(args.build.resolve() / ("pce-presentation-history-tests.exe" if os.name=="nt" else "pce-presentation-history-tests"))])

native.append([str(args.build.resolve() / ("pce-scanline-tests.exe" if os.name=="nt" else "pce-scanline-tests"))])
desktop_tests=args.build.resolve() / ("pce-desktop-tests.exe" if os.name=="nt" else "pce-desktop-tests")
if desktop_enabled:
    desktop_env=os.environ.copy()
    desktop_env.update(SDL_VIDEODRIVER="dummy",SDL_RENDER_DRIVER="software",SDL_AUDIODRIVER="dummy")
    native.append(([str(desktop_tests)],desktop_env))
    native.append(([str(args.build.resolve() / ("pce-display-settings-tests.exe" if os.name=="nt" else "pce-display-settings-tests"))],desktop_env))
    native.append(([str(args.build.resolve() / ("pce-audio-host-tests.exe" if os.name=="nt" else "pce-audio-host-tests"))],desktop_env))

native.append([str(args.build.resolve() / ("pce-dev-server-tests.exe" if os.name=="nt" else "pce-dev-server-tests"))])
native.append([str(args.build.resolve() / ("pce-adpcm-irq-tests.exe" if os.name=="nt" else "pce-adpcm-irq-tests"))])
native.append([str(args.build.resolve() / ("pce-title-adapter-tests.exe" if os.name=="nt" else "pce-title-adapter-tests"))])
native.append([str(args.build.resolve() / ("pce-checkpoint-bram-tests.exe" if os.name=="nt" else "pce-checkpoint-bram-tests"))])
native.append([str(args.build.resolve() / ("pce-checkpoint-inspection-tests.exe" if os.name=="nt" else "pce-checkpoint-inspection-tests"))])
native.append([str(args.build.resolve() / ("pce-port-render-tests.exe" if os.name=="nt" else "pce-port-render-tests"))])
native.append([str(args.build.resolve() / ("pce-presentation-effects-tests.exe" if os.name=="nt" else "pce-presentation-effects-tests"))])
for suite in ("pce-reference-execution-tests","pce-reference-policy-tests","pce-checkpoint-tests","pce-rewind-tests","pce-checkpoint-audio-tests","pce-cd-read-checkpoint-tests","pce-cd-adpcm-checkpoint-tests","pce-dma-irq-checkpoint-tests","pce-block-dma-irq-checkpoint-tests","pce-vdc-adpcm-irq-checkpoint-tests","pce-cdda-gap-tests","pce-cdda-end-tests","pce-psg-phase-tests","pce-psg-pipeline-tests","pce-vdc-latch-checkpoint-tests"):
    native.append([str(args.build.resolve() / (suite+(".exe" if os.name=="nt" else "")))])

native.append([sys.executable, str(root/'tests/test_psg_pipeline_fixture.py'), '--fresh',
                str(args.build.resolve()/('pce-psg-pipeline-tests.exe' if os.name=='nt' else 'pce-psg-pipeline-tests'))])


def _name(command):
    stem=Path(command[0]).stem
    return 'psg-pipeline-fixture' if stem in ('python','python3') or stem.startswith('python') else stem
# Each entry is a command list, or (command, environment) for the SDL suites.
entries=[item if type(item) is tuple else (item,None) for item in native]
if args.jobs:
    if args.jobs<1 or args.jobs>256:parser.error("--jobs requires 1..256")
    try:
        from parallel_check import run
    except ModuleNotFoundError:
        from scripts.parallel_check import run
    names={}
    jobs=[]
    for command,env in entries:
        name=_name(command);names[name]=names.get(name,0)+1
        if names[name]>1:name=f"{name}-{names[name]}"
        jobs.append((name,command,env))  # None inherits the process environment, as the serial runs do
    raise SystemExit(run(root,args.build,environment,jobs,jobs=args.jobs,python_timeout=args.python_timeout,
                         rerun_failed=args.rerun_failed,keep_going=args.keep_going,heavy_jobs=args.heavy_jobs))
if args.rerun_failed or args.keep_going or args.heavy_jobs is not None:parser.error("--rerun-failed, --keep-going and --heavy-jobs require --jobs")
subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"], cwd=root, env=environment, check=True, timeout=args.python_timeout)
for command,env in entries:
    if env is None:subprocess.run(command,cwd=root,check=True,timeout=60)
    else:subprocess.run(command,cwd=root,env=env,check=True,timeout=60)
