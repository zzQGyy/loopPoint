import shutil
import subprocess
import sys

from controller.common import ROOT, dump, execute, load, pinned_source, resolve, sha


def prepare(names, config, lock):
    from uuid import uuid4
    for name in names:
        dependency = lock['repositories'][name]
        path = ROOT / dependency['path']
        execute(['git', 'submodule', 'update', '--init', '--checkout', dependency['path']],
                resolve(config['artifacts']) / 'prepare' / (name + '-' + uuid4().hex[:8]), cwd=ROOT)
        pinned_source(path, dependency)


def build(config, lock, workloads, output):
    source = resolve(config['splash2_source'])
    pinned_source(source, lock['repositories']['splash2'])
    frozen = resolve(config['frozen_root'])
    for workload in workloads:
        for filename, expected in lock['frozen'][workload].items():
            if sha(frozen / workload / filename) != expected:
                raise ValueError(f'Frozen input mismatch: {workload}/{filename}')
    patch = ROOT / lock['fmm_roi_patch']['path']
    if sha(patch) != lock['fmm_roi_patch']['sha256']:
        raise ValueError('FMM ROI patch hash mismatch')
    environment = {}
    if config.get('tool_path'):
        import os
        environment['PATH'] = str(resolve(config['tool_path'])) + os.pathsep + os.environ['PATH']
    for tool in ('git', 'bash', 'm4', 'make', 'libtool', 'riscv64-linux-gnu-gcc'):
        if not shutil.which(tool, path=environment.get('PATH')):
            raise ValueError(f'Missing build tool: {tool}. Configure tool_path if needed.')
    output.mkdir(parents=True, exist_ok=False)
    receipt = {'status': 'BUILDING', 'workloads': workloads, 'harts': config['harts'],
               'source_commit': lock['repositories']['splash2']['commit'],
               'lock_sha256': sha(ROOT / 'dependencies.lock.json'),
               'frozen_inputs': {name: lock['frozen'][name] for name in workloads},
               'controller_sources': {str(path.relative_to(ROOT)): sha(path) for path in
                                      [ROOT / 'workflow.py', *sorted((ROOT / 'controller').glob('*.py')),
                                       ROOT / 'tools/image_build/repack_frozen.py']},
               'fmm_team_ready_roi': config['fmm_team_ready_roi']}
    dump(output / 'build.json', receipt)
    checkout = output / 'source'
    try:
        execute(['git', 'clone', '--no-hardlinks', source, checkout], output / 'logs/clone')
        execute(['git', 'checkout', '--detach', receipt['source_commit']],
                output / 'logs/checkout', cwd=checkout)
        if config['fmm_team_ready_roi'] and 'fmm' in workloads:
            execute(['git', 'apply', patch], output / 'logs/fmm-patch', cwd=checkout)
            receipt['fmm_roi_patch_sha256'] = sha(patch)
        compiler = subprocess.check_output(['riscv64-linux-gnu-gcc', '--version'], text=True)
        receipt['compiler'] = compiler.splitlines()[0]
        # The upstream build shares libhooks.a. Build once in sequence to preserve it.
        for workload in workloads:
            execute(['bash', 'build.sh', '-r', '-p', workload, '-u', 'profiling'],
                    output / 'logs' / ('build-' + workload), cwd=checkout, environment=environment)
            binary = checkout / workload / 'build/rv64/profiling/bin' / workload
            for case in ([workload, 'fft-selftest'] if workload == 'fft' else [workload]):
                image_dir = output / 'images' / case
                command = [sys.executable, ROOT / 'tools/image_build/repack_frozen.py',
                           '--old-kernel', frozen / workload / 'kernel.Image',
                           '--old-rootfs', frozen / workload / 'rootfs.cpio',
                           '--old-firmware', frozen / workload / 'firmware.bin',
                           '--binary', binary, '--workload', workload,
                           '--capacity', str(lock['rootfs_capacity_bytes']), '--output', image_dir]
                if case == 'fft-selftest':
                    command.append('--fft-self-test')
                execute(command, output / 'logs' / ('repack-' + case))
                metadata = load(image_dir / 'image.json')
                dump(image_dir / 'repack.json', metadata)
                image = load(frozen / workload / 'image.json')
                image.update(status='BUILT', binary=str(binary), binary_sha256=sha(binary),
                             firmware=str(image_dir / 'firmware.bin'),
                             firmware_sha256=sha(image_dir / 'firmware.bin'),
                             kernel_sha256=sha(image_dir / 'kernel.Image'),
                             rootfs_bytes=(image_dir / 'rootfs.cpio').stat().st_size,
                             source_commit=receipt['source_commit'],
                             roi_scope='after-begin-hook-to-before-end-hook',
                             fmm_team_ready_roi=bool(workload == 'fmm' and config['fmm_team_ready_roi']),
                             repack_manifest=str(image_dir / 'repack.json'))
                if case == 'fft-selftest':
                    image['argv'] = ['-m16', '-p2', '-t']
                dump(image_dir / 'image.json', image)
        receipt['status'] = 'BUILT'
    except Exception as error:
        receipt.update(status='FAILED', error=str(error))
        raise
    finally:
        dump(output / 'build.json', receipt)
    return receipt
