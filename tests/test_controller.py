import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from controller import backends
from controller.common import ROOT, dump, load, sha, verified_image


class ImageContractTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.build = Path(self.temporary.name)
        directory = self.build / 'images/fft'
        directory.mkdir(parents=True)
        self.binary = self.build / 'fft'
        self.binary.write_bytes(b'new-elf')
        self.firmware = directory / 'firmware.bin'
        self.firmware.write_bytes(b'new-firmware')
        self.image = {'binary': str(self.binary), 'binary_sha256': sha(self.binary),
                      'firmware': str(self.firmware), 'firmware_sha256': sha(self.firmware), 'harts': 2}
        dump(directory / 'image.json', self.image)
        dump(self.build / 'build.json', {'status': 'BUILT', 'workloads': ['fft']})
        self.config = load(ROOT / 'configs/workflow.example.json')

    def test_new_elf_changes_rejected(self):
        self.binary.write_bytes(b'stale-map-input')
        with self.assertRaisesRegex(ValueError, 'binary'):
            verified_image(self.build, 'fft')

    def test_new_firmware_changes_rejected(self):
        self.firmware.write_bytes(b'wrong-image')
        with self.assertRaisesRegex(ValueError, 'firmware'):
            verified_image(self.build, 'fft')

    def test_slice_uses_per_workload_source_directory(self):
        command = backends.slice_command(self.config, self.build, 'fft', self.build / 'slices',
                                          'dcfg', 'maps')
        self.assertEqual(command[command.index('--source') + 1], str(self.build / 'source/fft'))
        self.assertEqual(command[command.index('--image') + 1], str(self.build / 'images/fft/image.json'))

    def test_source_built_kernel_keeps_application_source_location(self):
        dump(self.build / 'build.json', {'status': 'BUILT', 'workloads': ['fft'],
                                        'source_root': '/original/build/source'})
        command = backends.slice_command(self.config, self.build, 'fft', self.build / 'slices',
                                          'dcfg', 'maps')
        self.assertEqual(command[command.index('--source') + 1], '/original/build/source/fft')

    def test_checkpoint_generation_requires_restorer(self):
        with self.assertRaisesRegex(ValueError, 'restorer'):
            backends.slice_command(self.config, self.build, 'fft', self.build / 'slices',
                                     'dcfg', 'checkpoints')

    def test_external_emu_plan_binds_new_roi_and_notification_protocol(self):
        config = copy.deepcopy(self.config)
        config['emu']['binary'] = '/external/emu'
        layout = {'app_begin': 0x1000, 'app_end': 0x2000,
                  'start_pc': 0x1100, 'end_pc': 0x1200}
        with patch('controller.backends.elf_layout', return_value=layout):
            plan = backends.emu(config, self.build, 'fft', self.build / 'emu', True)
        self.assertEqual(plan['command'][0], '/external/emu')
        self.assertEqual(plan['command'][2], str(self.firmware))
        self.assertEqual(plan['environment']['LP_QEMU_CONTROL'], 'keep-timers')
        self.assertIn('start_pc 0x1100\n', plan['region_config'])
        self.assertIn('end_pc 0x1200\n', plan['region_config'])
        self.assertFalse((self.build / 'emu').exists())


if __name__ == '__main__':
    unittest.main()
