import json
from pathlib import Path
import unittest

from controller.common import ROOT, load, sha
from controller.kernel import assignments, configured_fragment, configuration_delta, replace_payload


class KernelBuildTests(unittest.TestCase):
    def test_fragment_only_relocates_initramfs(self):
        template = 'CONFIG_SMP=y\nCONFIG_HZ=100\nCONFIG_INITRAMFS_SOURCE=""\n'
        changed = configured_fragment(template, Path('/test/rootfs.cpio'))
        delta = configuration_delta(template, changed)
        self.assertEqual(list(delta), ['CONFIG_INITRAMFS_SOURCE'])
        self.assertEqual(assignments(changed)['CONFIG_INITRAMFS_SOURCE'], '"/test/rootfs.cpio"')

    def test_active_config_coverage_requires_exact_match(self):
        self.assertFalse(configuration_delta('CONFIG_SMP=y\n', 'CONFIG_SMP=y\n# CONFIG_MODULES is not set\n'))
        delta = configuration_delta('CONFIG_SMP=y\nCONFIG_HZ=100\n', 'CONFIG_SMP=y\nCONFIG_HZ=250\n')
        self.assertEqual(delta['CONFIG_HZ'], {'expected': '100', 'actual': '250'})
        self.assertIn('CONFIG_MODULES', configuration_delta('CONFIG_SMP=y\n', 'CONFIG_SMP=y\nCONFIG_MODULES=y\n'))

    def test_missing_initramfs_source_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Missing initramfs'):
            configured_fragment('CONFIG_SMP=y\n', Path('/rootfs.cpio'))

    def test_kernel_payload_preserves_boot_template(self):
        new, offset = replace_payload(b'bootOLD-KERNELtail', b'OLD-KERNEL', b'NEW-KERNEL')
        self.assertEqual(offset, 4)
        self.assertEqual(new, b'bootNEW-KERNELtail')

    def test_duplicate_or_missing_payload_rejected(self):
        for firmware in [b'kernelkernel', b'no-payload']:
            with self.assertRaisesRegex(ValueError, 'exactly once'):
                replace_payload(firmware, b'kernel', b'newker')

    def test_changed_kernel_extent_rejected(self):
        with self.assertRaisesRegex(ValueError, 'extent changed'):
            replace_payload(b'bootkerneltail', b'kernel', b'largekernel')

    def test_locked_reference_fragment(self):
        dependency = load(ROOT / 'dependencies.lock.json')['linux_kernel']
        self.assertEqual(sha(ROOT / dependency['allconfig']), dependency['allconfig_sha256'])
        values = assignments((ROOT / dependency['allconfig']).read_text())
        self.assertEqual(values['CONFIG_HZ'], '100')
        self.assertEqual(values['CONFIG_HZ_PERIODIC'], 'y')
        self.assertEqual(values['CONFIG_CMODEL_MEDLOW'], 'y')
        self.assertNotIn('CONFIG_MODULES', values)


if __name__ == '__main__':
    unittest.main()
