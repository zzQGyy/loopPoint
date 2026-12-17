"""Rebuild the recovered Linux release/configuration without modifying frozen inputs."""
from pathlib import Path
import shutil
import subprocess

from controller.common import ROOT, dump, execute, load, pinned_source, resolve, sha, verified_image


def assignments(text):
    return dict(line.split('=', 1) for line in text.splitlines()
                if line.startswith('CONFIG_') and '=' in line)


def configured_fragment(template, initramfs):
    import json
    values = assignments(template)
    if 'CONFIG_INITRAMFS_SOURCE' not in values:
        raise ValueError('Missing initramfs source option in reference fragment')
    values['CONFIG_INITRAMFS_SOURCE'] = json.dumps(str(initramfs))
    return ''.join(f'{key}={value}\n' for key, value in values.items())


def configuration_delta(expected, actual):
    expected = assignments(expected)
    actual = assignments(actual)
    return {key: {'expected': expected.get(key), 'actual': actual.get(key)}
            for key in expected.keys() | actual.keys() if expected.get(key) != actual.get(key)}


def replace_payload(firmware, old_kernel, new_kernel):
    offset = firmware.find(old_kernel)
    if offset < 0 or firmware.find(old_kernel, offset + 1) >= 0:
        raise ValueError('Template kernel must occur exactly once inside boot firmware')
    # The frozen boot stub uses a fixed payload placement. Preserve its extent too.
    if len(new_kernel) != len(old_kernel):
        raise ValueError('Rebuilt Image extent changed; boot layout needs explicit revalidation')
    result = firmware[:offset] + new_kernel + firmware[offset + len(old_kernel):]
    return result, offset


def export_git_source(source, dependency, work, logs):
    """Export only pinned tracked files, excluding any stale local build outputs."""
    pinned_source(source, dependency)
    files = subprocess.check_output(['git', '-C', str(source), 'ls-files', '-z'])
    if not files:
        raise ValueError('Linux submodule has no tracked source files')
    file_list = work / 'tracked-source-files'
    file_list.write_bytes(files)
    snapshot = work / 'linux-source.tar'
    destination = work / 'linux-6.6.30'
    destination.mkdir()
    execute(['tar', '-cf', snapshot, '--null', '--verbatim-files-from', '--no-recursion',
             '-T', file_list], logs / 'snapshot-source', cwd=source)
    execute(['tar', '-xf', snapshot, '-C', destination], logs / 'extract-source')
    # Detect tracked changes that happened during the export as well.
    pinned_source(source, dependency)
    identity = {'kind': 'git-submodule', 'path': str(source), 'commit': dependency['commit'],
                'tracked_files': len(files.split(b'\0')) - 1,
                'snapshot_sha256': sha(snapshot)}
    # The exported sources and small identity receipt suffice after extraction.
    snapshot.unlink()
    return destination, identity


def rebuild(config, lock, build, output, work, source_archive, jobs):
    if jobs < 1:
        raise ValueError('jobs must be positive')
    if output.exists() or work.exists():
        raise ValueError('Use fresh --output and --work-dir directories')
    dependency = lock['linux_kernel']
    repository = lock['repositories']['linux']
    if (repository['commit'] != dependency['commit'] or
            repository['url'] != dependency['repository']):
        raise ValueError('Linux repository pin differs from kernel build dependency')
    source_repository = None
    if source_archive is None:
        source_repository = resolve(config.get('linux_source', repository['path']))
        if not (source_repository / 'Makefile').is_file():
            raise ValueError('Initialize Linux first: workflow.py prepare --repositories linux')
        pinned_source(source_repository, repository)
    fragment_path = ROOT / dependency['allconfig']
    if sha(fragment_path) != dependency['allconfig_sha256']:
        raise ValueError('Recovered kernel configuration hash mismatch')
    cross = config['kernel_cross_compile']
    compiler = subprocess.check_output([cross + 'gcc', '--version'], text=True).splitlines()[0]
    linker = subprocess.check_output([cross + 'ld', '--version'], text=True).splitlines()[0]
    if compiler != dependency['compiler_version'] or linker != dependency['linker_version']:
        raise ValueError(f'Original compiler/linker required: {compiler}; {linker}')
    application_build = load(build / 'build.json')
    if application_build['status'] != 'BUILT':
        raise ValueError('Application build has not completed')
    workloads = application_build['workloads']
    cases = [case for workload in workloads
             for case in ([workload, 'fft-selftest'] if workload == 'fft' else [workload])]
    inputs = {case: verified_image(build, case) for case in cases}
    for case in cases:
        if sha(build / 'images' / case / 'rootfs.cpio') != load(build / 'images' / case / 'repack.json')['outputs']['rootfs.cpio']:
            raise ValueError(f'Application rootfs mismatch: {case}')
    output.mkdir(parents=True)
    manifest = {'status': 'BUILDING', 'workloads': workloads, 'harts': 2,
                'kernel_source_built': True, 'kernel_dependency': dependency,
                'compiler': compiler, 'linker': linker, 'input_build': str(build),
                'source_root': application_build.get('source_root', str(build / 'source')),
                'controller_sha256': sha(Path(__file__)), 'cases': [],
                'scope': dependency['scope']}
    dump(output / 'build.json', manifest)
    try:
        work.mkdir(parents=True)
        if source_archive is None:
            source, origin = export_git_source(source_repository, repository, work, output / 'logs')
            manifest['source_origin'] = origin
        else:
            if sha(source_archive) != dependency['archive_sha256']:
                raise ValueError('Linux source archive hash mismatch')
            execute(['tar', '-xf', source_archive, '-C', work], output / 'logs/extract')
            source = work / 'linux-6.6.30'
            manifest['source_archive_sha256'] = sha(source_archive)
            manifest['source_origin'] = {'kind': 'official-release-archive',
                                         'path': str(source_archive),
                                         'sha256': manifest['source_archive_sha256'],
                                         'release_commit': dependency['commit']}
        object_dir = work / 'objects'
        make = ['make', '-C', source, 'O=' + str(object_dir), 'ARCH=riscv', 'CROSS_COMPILE=' + cross]
        manifest['work_directory'] = str(work)
        padded_rootfs = work / 'rootfs.cpio'
        fragment = work / 'recovered-allconfig'
        capacity = lock['rootfs_capacity_bytes']
        for case in cases:
            rootfs = (build / 'images' / case / 'rootfs.cpio').read_bytes()
            if len(rootfs) > capacity:
                raise ValueError(f'Rootfs exceeds original reservation: {case}')
            padded_rootfs.write_bytes(rootfs + b'\0' * (capacity - len(rootfs)))
            fragment.write_text(configured_fragment(fragment_path.read_text(), padded_rootfs))
            if not object_dir.exists():
                execute([*make, 'KCONFIG_ALLCONFIG=' + str(fragment), 'allnoconfig'],
                        output / 'logs/configure')
            delta = configuration_delta(fragment.read_text(), (object_dir / '.config').read_text())
            if delta:
                raise ValueError(f'Kernel configuration changed: {delta}')
            execute([*make, '-j' + str(jobs), 'Image', 'vmlinux'], output / 'logs' / ('compile-' + case))
            destination = output / 'images' / case
            destination.mkdir(parents=True)
            kernel_image = object_dir / 'arch/riscv/boot/Image'
            image = inputs[case].copy()
            new_kernel = kernel_image.read_bytes()
            template = Path(image['firmware']).read_bytes()
            old_kernel = (build / 'images' / case / 'kernel.Image').read_bytes()
            if sha(build / 'images' / case / 'kernel.Image') != image['kernel_sha256']:
                raise ValueError(f'Boot template kernel hash mismatch: {case}')
            firmware, offset = replace_payload(template, old_kernel, new_kernel)
            (destination / 'kernel.Image').write_bytes(new_kernel)
            (destination / 'firmware.bin').write_bytes(firmware)
            shutil.copyfile(padded_rootfs, destination / 'rootfs.cpio')
            for name in ['vmlinux', 'System.map', '.config', 'vmlinux.symvers']:
                if (object_dir / name).is_file():
                    shutil.copyfile(object_dir / name, destination / name)
            image.update(status='BUILT', kernel_source_built=True,
                         kernel_source_version='6.6.30', kernel_source_commit=dependency['commit'],
                         kernel_sha256=sha(destination / 'kernel.Image'),
                         firmware=str(destination / 'firmware.bin'),
                         firmware_sha256=sha(destination / 'firmware.bin'), rootfs_bytes=capacity,
                         kernel_config=str(destination / '.config'),
                         kernel_config_sha256=sha(destination / '.config'),
                         prior_repack_manifest=image.pop('repack_manifest', None),
                         kernel_build_manifest=str(output / 'build.json'))
            dump(destination / 'image.json', image)
            manifest['cases'].append({'case': case, 'status': 'BUILT', 'kernel_sha256': image['kernel_sha256'],
                                      'firmware_sha256': image['firmware_sha256'],
                                      'kernel_offset': hex(offset), 'config_delta': delta,
                                      'boot_template_firmware_sha256': sha(Path(inputs[case]['firmware'])),
                                      'rootfs_sha256': sha(destination / 'rootfs.cpio')})
            dump(output / 'build.json', manifest)
        manifest['status'] = 'BUILT'
    except Exception as error:
        manifest.update(status='FAILED', error=str(error))
        raise
    finally:
        dump(output / 'build.json', manifest)
    return manifest
