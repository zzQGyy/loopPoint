import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return json.loads(Path(path).read_text())


def dump(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')
    temporary.replace(path)


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def resolve(value):
    path = Path(value).expanduser()
    return (ROOT / path).resolve() if not path.is_absolute() else path.resolve()


def configuration(path):
    config = load(path)
    if config['harts'] != 2:
        raise ValueError('The frozen FFT/FMM templates require harts=2')
    return config


def execute(command, directory, *, cwd=None, environment=None, timeout=None):
    """Record the command and reap the owned process group on interruption."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    command = [str(value) for value in command]
    dump(directory / 'command.json', command)
    started = time.monotonic()
    reason = None
    env = os.environ.copy()
    env.update(environment or {})
    with (directory / 'stdout.log').open('x') as stdout, (directory / 'stderr.log').open('x') as stderr:
        child = subprocess.Popen(command, cwd=cwd, env=env, stdout=stdout, stderr=stderr,
                                 start_new_session=True)
        dump(directory / 'process.json', {'pid': child.pid, 'status': 'RUNNING'})
        try:
            returncode = child.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
            reason = type(error).__name__
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
            returncode = child.returncode
            if isinstance(error, KeyboardInterrupt):
                dump(directory / 'process.json', {'pid': child.pid, 'status': 'INTERRUPTED',
                                                 'returncode': returncode})
                raise
    result = {'pid': child.pid, 'status': 'EXITED', 'returncode': returncode,
              'host_wall_seconds': time.monotonic() - started, 'stop_reason': reason}
    dump(directory / 'process.json', result)
    if returncode != 0 or reason:
        raise RuntimeError(f'Command failed, see {directory}')
    return result


def pinned_source(path, dependency):
    actual = subprocess.check_output(['git', '-C', str(path), 'rev-parse', 'HEAD'], text=True).strip()
    if actual != dependency['commit']:
        raise ValueError(f'Source commit mismatch at {path}: {actual}')
    changes = subprocess.check_output(['git', '-C', str(path), 'status', '--porcelain',
                                       '--untracked-files=no'], text=True)
    if changes:
        raise ValueError(f'Tracked source modifications at {path}: {changes.strip()}')


def verified_image(build, workload):
    image = load(build / 'images' / workload / 'image.json')
    for field in ('binary', 'firmware'):
        if sha(image[field]) != image[field + '_sha256']:
            raise ValueError(f'Image identity mismatch: {field}')
    return image


def elf_layout(binary, qemu_source):
    """Reuse the sampling backend's final-ELF ROI boundary derivation."""
    code = """
import json
from pathlib import Path
import subprocess
import sys
sys.path.insert(0, sys.argv[1])
from lp_pipeline.source.analysis import derive_tcg_runtime_artifacts
from lp_pipeline.files import sha
binary = Path(sys.argv[2])
symbols = subprocess.check_output(['riscv64-linux-gnu-nm', '-S', '-n', '--defined-only', str(binary)], text=True)
instructions = subprocess.check_output(['riscv64-linux-gnu-objdump', '-d', str(binary)], text=True)
summary, _ = derive_tcg_runtime_artifacts(binary.name, binary, sha(binary), symbols, instructions)
print(json.dumps(summary))
"""
    pipeline = resolve(qemu_source) / 'experiments/looppoint-header'
    output = subprocess.check_output([sys.executable, '-c', code, str(pipeline), str(binary)], text=True)
    summary = json.loads(output)
    return {key: int(summary[source], 16) for key, source in
            [('app_begin', 'app_begin'), ('app_end', 'app_end'),
             ('start_pc', 'roi_begin'), ('end_pc', 'roi_end')]}
