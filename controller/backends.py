from pathlib import Path
import sys

from controller.common import ROOT, dump, elf_layout, execute, load, resolve, sha, verified_image


def slice_command(config, build, workload, output, method, through, resume=False, review=None):
    image = verified_image(build, workload)
    source = resolve(config['qemu_source'])
    build_manifest = load(build / 'build.json')
    application_source = Path(build_manifest.get('source_root', str(build / 'source')))
    command = [sys.executable, str(source / 'experiments/looppoint-header/looppoint.py'),
               '--root', str(output), '--workload', workload, '--source', str(application_source / workload),
               '--image', str(build / 'images' / workload / 'image.json'),
               '--qemu', str(resolve(config['qemu_binary'])), '--loop-method', method,
               '--through', through, '--tcg', config['tcg']]
    if image['harts'] != config['harts']:
        raise ValueError('Image hart configuration mismatch')
    if through == 'checkpoints':
        if not config.get('restorer'):
            raise ValueError('Configure restorer for checkpoint generation')
        command.extend(['--restorer', str(resolve(config['restorer']))])
    if resume:
        command.append('--resume')
    if review:
        command.extend(['--review', str(review)])
    return command


def run_slice(config, build, workload, output, method, through, resume, review, dry_run):
    command = slice_command(config, build, workload, output, method, through, resume, review)
    if dry_run:
        return {'command': command}
    if through == 'checkpoints' and not resolve(config['restorer']).is_file():
        raise ValueError('Checkpoint restorer file is missing')
    if output.exists() and not resume:
        raise ValueError('Slice output exists. Use --resume to continue it.')
    from uuid import uuid4
    log = output.parent / (output.name + '-launcher-' + uuid4().hex[:8])
    result = execute(command, log, cwd=ROOT)
    result['log_directory'] = str(log)
    return result


def region_config(image, directory, qemu_source):
    layout = elf_layout(image['binary'], qemu_source)
    fields = {'version': 3, 'region': 0, 'app_begin': hex(layout['app_begin']),
              'app_end': hex(layout['app_end']), 'warmup_regions': 0,
              'output': str(directory / 'region-end.json')}
    for prefix in ('start', 'end'):
        fields.update({prefix + '_pc': hex(layout[prefix + '_pc']), prefix + '_count': 1,
                       prefix + '_baseline': 0, prefix + '_target': '0x0', prefix + '_kind': 'pc'})
    return ''.join(f'{key} {value}\n' for key, value in fields.items())


def emu(config, build, workload, output, dry_run):
    image = verified_image(build, workload)
    backend = config['emu']
    if not backend.get('binary'):
        raise ValueError('Configure emu.binary and emu.arguments for your external EMU')
    binary = resolve(backend['binary'])
    substitutions = {'image': image['firmware'], 'output': str(output),
                     'region_config': str(output / 'region.cfg')}
    arguments = [argument.format_map(substitutions) for argument in backend['arguments']]
    command = [str(binary), *arguments]
    environment = dict(backend.get('environment', {}))
    environment.update(LP_QEMU_CONTROL='keep-timers', LP_REGION_CONFIG=str(output / 'region.cfg'))
    plan = {'command': command, 'environment': environment, 'harts': config['harts'],
            'binary_sha256': image['binary_sha256'], 'firmware_sha256': image['firmware_sha256'],
            'roi_scope': 'after-begin-hook-to-before-end-hook',
            'region_config': region_config(image, output, config['qemu_source'])}
    if dry_run:
        return plan
    if not binary.is_file():
        raise ValueError(f'External EMU missing: {binary}')
    output.mkdir(parents=True, exist_ok=False)
    plan['emu_sha256'] = sha(binary)
    dump(output / 'launch.json', plan)
    (output / 'region.cfg').write_text(plan['region_config'])
    execute(command, output / 'process', environment=environment)
    receipt_path = output / 'region-end.json'
    if not receipt_path.is_file():
        raise RuntimeError(f'EMU exited without a ROI receipt, see {output}')
    receipt = load(receipt_path)
    if receipt.get('measured_cycles', 0) <= 0:
        raise RuntimeError(f'EMU returned an invalid ROI cycle receipt, see {receipt_path}')
    return {'status': 'ROI_RECEIPT_PRESENT', 'receipt': receipt, 'output': str(output)}
