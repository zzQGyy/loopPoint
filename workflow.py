#!/usr/bin/env python3
"""Build SPLASH-2 images, test QEMU and invoke external sampling/EMU backends."""
import argparse
import json
from pathlib import Path
import sys

from controller import backends, images, kernel, qemu
from controller.common import ROOT, configuration, load, resolve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'configs/workflow.example.json')
    commands = parser.add_subparsers(dest='action', required=True)
    prepare = commands.add_parser('prepare', help='Initialize pinned source submodules')
    prepare.add_argument('--repositories', nargs='+', choices=['splash2', 'qemu', 'linux'], default=['splash2', 'qemu', 'linux'])
    build = commands.add_parser('build', help='Build applications and repack frozen system components')
    build.add_argument('--workloads', nargs='+', choices=['fft', 'fmm'], default=['fft', 'fmm'])
    build.add_argument('--output', required=True, type=Path)
    linux = commands.add_parser('kernel', help='Rebuild recovered Linux from public release source')
    linux.add_argument('--build', required=True, type=Path)
    linux.add_argument('--output', required=True, type=Path)
    linux.add_argument('--work-dir', required=True, type=Path)
    linux.add_argument('--source-archive', type=Path, help='Explicit official archive alternative to the Linux submodule')
    linux.add_argument('--jobs', type=int, default=32)
    test = commands.add_parser('test', help='Run QEMU boot, ROI and FFT numerical smoke tests')
    test.add_argument('--build', required=True, type=Path)
    test.add_argument('--output', required=True, type=Path)
    slicing = commands.add_parser('slice', help='Invoke the QEMU repository LoopPoint pipeline')
    slicing.add_argument('--build', required=True, type=Path)
    slicing.add_argument('--workload', required=True, choices=['fft', 'fmm'])
    slicing.add_argument('--output', required=True, type=Path)
    slicing.add_argument('--method', choices=['scfg', 'dcfg'], default='dcfg')
    slicing.add_argument('--through', choices=['maps', 'regions', 'checkpoints'], default='maps')
    slicing.add_argument('--resume', action='store_true')
    slicing.add_argument('--review', type=Path)
    slicing.add_argument('--dry-run', action='store_true')
    emu = commands.add_parser('emu', help='Measure a full ROI using an external compatible EMU')
    emu.add_argument('--build', required=True, type=Path)
    emu.add_argument('--workload', required=True, choices=['fft', 'fmm'])
    emu.add_argument('--output', required=True, type=Path)
    emu.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    config = configuration(args.config)
    lock = load(ROOT / 'dependencies.lock.json')
    for name in ('build', 'output', 'review', 'work_dir', 'source_archive'):
        if getattr(args, name, None):
            setattr(args, name, resolve(getattr(args, name)))
    if args.action == 'prepare':
        result = images.prepare(args.repositories, config, lock)
    elif args.action == 'build':
        workloads = list(dict.fromkeys(args.workloads))
        result = images.build(config, lock, workloads, args.output)
    elif args.action == 'kernel':
        result = kernel.rebuild(config, lock, args.build, args.output, args.work_dir, args.source_archive, args.jobs)
    elif args.action == 'test':
        result = qemu.test(config, args.build, args.output)
    elif args.action == 'slice':
        result = backends.run_slice(config, args.build, args.workload, args.output, args.method,
                                    args.through, args.resume, args.review, args.dry_run)
    else:
        result = backends.emu(config, args.build, args.workload, args.output, args.dry_run)
    print(json.dumps(result or {'status': 'DONE'}, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, FileNotFoundError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
