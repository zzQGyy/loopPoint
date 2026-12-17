from concurrent.futures import ThreadPoolExecutor
import subprocess

from controller.common import ROOT, dump, elf_layout, execute, load, resolve, sha, verified_image


def test(config, build, output):
    qemu = resolve(config['qemu_binary'])
    headers = resolve(config['qemu_source']) / 'include/plugins'
    cases = []
    for workload in load(build / 'build.json')['workloads']:
        cases.extend([workload, 'fft-selftest'] if workload == 'fft' else [workload])
    images = {case: verified_image(build, case) for case in cases}
    output.mkdir(parents=True, exist_ok=False)
    flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'glib-2.0'], text=True).split()
    plugin = output / 'libroi-smoke.so'
    execute(['gcc', '-shared', '-fPIC', '-O2', '-Wall', '-Werror=incompatible-pointer-types',
             ROOT / 'tools/image_build/roi_smoke.c', '-I' + str(headers), '-o', plugin, *flags],
            output / 'plugin-build')
    qemu_hash = sha(qemu)

    def one(case):
        image = images[case]
        layout = elf_layout(image['binary'], config['qemu_source'])
        directory = output / case
        receipt_path = directory / 'roi-receipt.json'
        options = (f'{plugin},begin={hex(layout["start_pc"])},end={hex(layout["end_pc"])},'
                   f'lo={hex(layout["app_begin"])},hi={hex(layout["app_end"])},out={receipt_path}')
        command = [qemu, '-m', '512M', '-smp', '2', '-cpu',
                   'rv64,v=false,h=false,smstateen=true,sv48=false,sv57=false',
                   '-nographic', '-monitor', 'none', '-accel', 'tcg,thread=' + config['tcg'],
                   '-M', 'nemu', '-bios', image['firmware'], '-plugin', options,
                   '-serial', 'file:' + str(directory / 'uart.log')]
        result = {'case': case, 'status': 'FAIL', 'qemu_sha256': qemu_hash,
                  'plugin_sha256': sha(plugin), 'tcg': config['tcg'], 'harts': config['harts'],
                  'binary_sha256': image['binary_sha256'], 'firmware_sha256': image['firmware_sha256'],
                  'roi_scope': 'after-begin-hook-to-before-end-hook'}
        try:
            process = execute(command, directory, timeout=config['qemu_timeout_seconds'])
            result['process'] = process
            result['host_wall_seconds'] = process['host_wall_seconds']
            receipt = load(receipt_path)
            uart = (directory / 'uart.log').read_text(errors='replace')
            result['roi_receipt'] = receipt
            result['roi_entry_exit_valid'] = bool(receipt['start_hits'] == 1 and receipt['end_hits'] == 1
                                                 and not receipt['active_at_exit']
                                                 and len(receipt['roi_application_callbacks_by_hart']) == 2
                                                 and all(value > 0 for value in receipt['roi_application_callbacks_by_hart']))
            result['program_exit_status_valid'] = f'SPLASH_EXIT workload={image["workload"]} wait_status=0' in uart
            result['numeric_self_test'] = 'NOT_REQUESTED'
            if case == 'fft-selftest':
                result['numeric_self_test'] = 'PASS' if 'TEST PASSED' in uart and 'TEST FAILED' not in uart else 'FAIL'
            result['numerical_correctness_proven'] = result['numeric_self_test'] == 'PASS'
            if result['roi_entry_exit_valid'] and result['program_exit_status_valid'] and result['numeric_self_test'] != 'FAIL':
                result['status'] = 'PASS'
        except Exception as error:
            result['error'] = str(error)
        dump(directory / 'result.json', result)
        return result

    with ThreadPoolExecutor(max_workers=len(cases)) as executor:
        results = list(executor.map(one, cases))
    dump(output / 'results.json', results)
    if any(result['status'] != 'PASS' for result in results):
        raise RuntimeError(f'QEMU test failed, see {output / "results.json"}')
    return results
