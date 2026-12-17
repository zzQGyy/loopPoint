#!/usr/bin/env python3
"""Verify actual rebuilt kernel, boot payload, application identity and QEMU receipts."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def options(path):
    return dict(line.split('=', 1) for line in path.read_text().splitlines()
                if line.startswith('CONFIG_') and '=' in line)


def require(condition, description):
    if not condition:
        raise ValueError(description)


def verify(build, applications, tests, archive=None):
    root = Path(__file__).resolve().parents[2]
    lock = read(root / 'dependencies.lock.json')
    manifest = read(build / 'build.json')
    origin = manifest.get('source_origin', {})
    if archive is not None:
        require(digest(archive) == lock['linux_kernel']['archive_sha256'], 'Source archive hash mismatch')
    else:
        require(origin.get('kind') == 'git-submodule', 'Archive-based build verification requires --archive')
        require(origin.get('commit') == lock['linux_kernel']['commit'], 'Linux source commit mismatch')
        source = Path(origin['path'])
        actual = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
        require(actual == origin['commit'], 'Linux submodule moved after build')
        changes = subprocess.check_output(['git', '-C', str(source), 'status', '--porcelain',
                                          '--untracked-files=no'], text=True)
        require(not changes, 'Linux tracked source has changed')
    reference_config = options(root / lock['linux_kernel']['allconfig'])
    results = []
    for case in ['fft', 'fft-selftest', 'fmm']:
        directory = build / 'images' / case
        prior_directory = applications / 'images' / case
        kernel = (directory / 'kernel.Image').read_bytes()
        firmware = (directory / 'firmware.bin').read_bytes()
        prior_kernel = (prior_directory / 'kernel.Image').read_bytes()
        prior_firmware = (prior_directory / 'firmware.bin').read_bytes()
        config = options(directory / '.config')
        expected = reference_config.copy()
        expected['CONFIG_INITRAMFS_SOURCE'] = config['CONFIG_INITRAMFS_SOURCE']
        require(config == expected, 'Recovered active kernel configuration mismatch: ' + case)
        with tempfile.TemporaryDirectory(prefix='looppoint-verify-') as temporary:
            converted = Path(temporary) / 'Image'
            subprocess.run(['riscv64-linux-gnu-objcopy', '-O', 'binary',
                            str(directory / 'vmlinux'), str(converted)], check=True)
            require(converted.read_bytes() == kernel, 'vmlinux/Image content mismatch: ' + case)
        offset = prior_firmware.find(prior_kernel)
        require(offset >= 0 and prior_firmware.find(prior_kernel, offset + 1) < 0,
                'Ambiguous prior boot payload: ' + case)
        require(len(kernel) == len(prior_kernel), 'Image payload extent changed: ' + case)
        require(firmware[:offset] == prior_firmware[:offset], 'Boot prefix modified: ' + case)
        require(firmware[offset:offset + len(kernel)] == kernel, 'New kernel absent from firmware: ' + case)
        require(firmware[offset + len(kernel):] == prior_firmware[offset + len(prior_kernel):],
                'Boot suffix modified: ' + case)
        archive_bytes = (directory / 'rootfs.cpio').read_bytes()
        initramfs_offset = kernel.find(archive_bytes)
        require(initramfs_offset >= 0, 'Rootfs missing from new kernel: ' + case)
        size = struct.unpack_from('<Q', kernel, initramfs_offset + len(archive_bytes))[0]
        require(size == len(archive_bytes), 'Embedded initramfs size mismatch: ' + case)
        require(archive_bytes.rstrip(b'\0') == (prior_directory / 'rootfs.cpio').read_bytes().rstrip(b'\0'),
                'Application archive changed while building kernel: ' + case)
        image = read(directory / 'image.json')
        prior_image = read(prior_directory / 'image.json')
        require(image['binary_sha256'] == prior_image['binary_sha256'] == digest(Path(image['binary'])),
                'Application ELF identity mismatch: ' + case)
        require(image['kernel_sha256'] == digest(directory / 'kernel.Image'), 'Kernel hash mismatch: ' + case)
        require(image['firmware_sha256'] == digest(directory / 'firmware.bin'), 'Firmware hash mismatch: ' + case)
        command = read(tests / case / 'command.json')
        require(Path(command[command.index('-bios') + 1]) == directory / 'firmware.bin',
                'QEMU did not launch this rebuilt firmware: ' + case)
        process = read(tests / case / 'process.json')
        require(process['returncode'] == 0 and not process['stop_reason'], 'QEMU launch failed: ' + case)
        receipt = read(tests / case / 'roi-receipt.json')
        require(receipt['start_hits'] == receipt['end_hits'] == 1 and not receipt['active_at_exit'],
                'Invalid ROI boundary hits: ' + case)
        counts = receipt['roi_application_callbacks_by_hart']
        require(len(counts) == 2 and all(count > 0 for count in counts), 'Missing hart ROI work: ' + case)
        uart = (tests / case / 'uart.log').read_text(errors='replace')
        require(f'SPLASH_EXIT workload={prior_image["workload"]} wait_status=0' in uart,
                'Application exit marker missing: ' + case)
        if case == 'fft-selftest':
            require('TEST PASSED' in uart and 'TEST FAILED' not in uart, 'FFT numerical self-test failed')
        results.append({'case': case, 'kernel_sha256': image['kernel_sha256'],
                        'firmware_sha256': image['firmware_sha256'],
                        'active_options': len(config), 'config_delta_excluding_initramfs_path': {},
                        'boot_kernel_offset': hex(offset), 'initramfs_offset': hex(initramfs_offset),
                        'host_wall_seconds': process['host_wall_seconds'], 'result': 'PASS'})
    return {'checks': results, 'source_archive_sha256': digest(archive) if archive else None,
            'source_origin': origin,
            'kernel_source_commit': lock['linux_kernel']['commit'],
            'scope': 'Public-source Linux rebuild, image embedding and QEMU boot/ROI validation',
            'full_firmware_source_rebuild': False, 'bit_for_bit_old_Image_proven': False,
            'fmm_numeric_oracle_provided': False, 'result': 'PASS'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ['build', 'applications', 'tests', 'output']:
        parser.add_argument('--' + field, type=Path, required=True)
    parser.add_argument('--archive', type=Path, help='Required only to verify archive-mode builds')
    args = parser.parse_args()
    result = verify(args.build.resolve(), args.applications.resolve(), args.tests.resolve(), args.archive.resolve() if args.archive else None)
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
