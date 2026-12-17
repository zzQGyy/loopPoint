from pathlib import Path
import subprocess
import tempfile
import unittest

from controller.common import ROOT, load
from controller.kernel import export_git_source


class LinuxSourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='looppoint-linux-source-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / 'repo'
        self.source.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.source)], check=True)
        (self.source / 'Makefile').write_text('VERSION = 6\n')
        (self.source / 'link').symlink_to('Makefile')
        subprocess.run(['git', '-C', str(self.source), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(self.source), '-c', 'user.name=Test',
                        '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture'], check=True)
        self.commit = subprocess.check_output(['git', '-C', str(self.source), 'rev-parse', 'HEAD'], text=True).strip()
        self.dependency = {'commit': self.commit}
        self.work = self.root / 'work'
        self.work.mkdir()

    def test_only_tracked_files_are_exported(self):
        (self.source / 'stale-generated-header.h').write_text('do not export')
        exported, identity = export_git_source(self.source, self.dependency, self.work, self.root / 'logs')
        self.assertEqual((exported / 'Makefile').read_text(), 'VERSION = 6\n')
        self.assertTrue((exported / 'link').is_symlink())
        self.assertFalse((exported / '.git').exists())
        self.assertFalse((exported / 'stale-generated-header.h').exists())
        self.assertEqual(identity['kind'], 'git-submodule')
        self.assertEqual(identity['commit'], self.commit)
        self.assertEqual(identity['tracked_files'], 2)

    def test_changed_tracked_source_rejected(self):
        (self.source / 'Makefile').write_text('VERSION = 7\n')
        with self.assertRaisesRegex(ValueError, 'Tracked source modifications'):
            export_git_source(self.source, self.dependency, self.work, self.root / 'logs')

    def test_wrong_commit_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Source commit mismatch'):
            export_git_source(self.source, {'commit': '0' * 40}, self.work, self.root / 'logs')

    def test_linux_gitlink_and_build_dependency_are_consistent(self):
        lock = load(ROOT / 'dependencies.lock.json')
        repository = lock['repositories']['linux']
        self.assertEqual(repository['commit'], lock['linux_kernel']['commit'])
        self.assertEqual(repository['url'], lock['linux_kernel']['repository'])
        modules = subprocess.check_output(['git', 'config', '-f', str(ROOT / '.gitmodules'),
                                            '--get-regexp', r'^submodule\..*\.path$'], text=True)
        self.assertIn(repository['path'], modules)
        indexed = subprocess.check_output(['git', '-C', str(ROOT), 'ls-files', '--stage',
                                            repository['path']], text=True)
        self.assertIn('160000 ' + repository['commit'], indexed)


if __name__ == '__main__':
    unittest.main()
