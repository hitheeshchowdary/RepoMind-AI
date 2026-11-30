import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.upload_service import UploadService


class TestGitHubSecurity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.service = UploadService.__new__(UploadService)
        self.service.upload_dir = Path(temp.name) / 'uploads'
        self.service.extracted_dir = self.service.upload_dir / 'extracted'
        self.service.extracted_dir.mkdir(parents=True)
        self.url = 'https://github.com/example/repository'
        self.target = self.service.extracted_dir / 'repository'

    def fake_clone(self, command, **kwargs):
        root = Path(command[-1])
        root.mkdir()
        (root / 'main.py').write_text('value = 2', encoding='utf-8')
        (root / '.env').write_text('EXAMPLE=test', encoding='utf-8')
        (root / '.git').mkdir()
        (root / '.git' / 'config').write_text('test', encoding='utf-8')
        (root / '.sf').mkdir()
        (root / '.sf' / 'catalog.json').write_text('{}', encoding='utf-8')
        return subprocess.CompletedProcess(command, 0)

    def clone(self):
        with patch('app.services.upload_service.subprocess.run', side_effect=self.fake_clone):
            return self.service.clone_github_repository(self.url)

    def old_repo(self):
        self.target.mkdir()
        (self.target / 'old.py').write_text('old', encoding='utf-8')

    def test_valid_url(self):
        self.assertEqual(self.service._validate_github_url(self.url + '.git/'), (self.url + '.git', 'repository'))

    def test_invalid_urls(self):
        for url in ['http://github.com/a/b', 'https://github.com.evil.test/a/b', 'https://github.com/a/b?x=1', 'https://github.com/a/b#x', 'https://github.com/a/..', 'https://github.com/a/CON', 'https://github.com/a/b/c', 'https://user@github.com/a/b', 'https://github.com:443/a/b']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.service._validate_github_url(url)

    def test_filtered_clone(self):
        root = self.clone()
        self.assertEqual({p.name for p in root.iterdir()}, {'main.py'})

    def test_successful_replacement(self):
        self.old_repo()
        self.clone()
        self.assertFalse((self.target / 'old.py').exists())
        self.assertTrue((self.target / 'main.py').exists())

    def test_failed_clone_preserves_old(self):
        self.old_repo()
        with patch('app.services.upload_service.subprocess.run', side_effect=subprocess.CalledProcessError(128, 'git')):
            with self.assertRaises(RuntimeError):
                self.service.clone_github_repository(self.url)
        self.assertTrue((self.target / 'old.py').exists())

    def test_timeout_preserves_old(self):
        self.old_repo()
        with patch('app.services.upload_service.subprocess.run', side_effect=subprocess.TimeoutExpired('git', 90)):
            with self.assertRaisesRegex(RuntimeError, 'time limit'):
                self.service.clone_github_repository(self.url)
        self.assertTrue((self.target / 'old.py').exists())

    def test_size_limit_preserves_old(self):
        self.old_repo()
        with patch.object(self.service, 'MAX_EXTRACTED_SIZE', 1), self.assertRaises(ValueError):
            self.clone()
        self.assertTrue((self.target / 'old.py').exists())

    def test_entry_limit(self):
        with patch.object(self.service, 'MAX_FILES', 1), self.assertRaises(ValueError):
            self.clone()
        self.assertFalse(self.target.exists())

    def test_environment_and_git_options(self):
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'synthetic', 'GIT_CONFIG_COUNT': '1', 'HTTP_PROXY': 'synthetic'}):
            with patch('app.services.upload_service.subprocess.run', side_effect=self.fake_clone) as run:
                self.service.clone_github_repository(self.url)
        args, kwargs = run.call_args
        self.assertNotIn('GEMINI_API_KEY', kwargs['env'])
        self.assertNotIn('GIT_CONFIG_COUNT', kwargs['env'])
        self.assertNotIn('HTTP_PROXY', kwargs['env'])
        self.assertEqual(kwargs['env']['GIT_TERMINAL_PROMPT'], '0')
        self.assertIn('http.followRedirects=false', args[0])
        self.assertIn('--no-recurse-submodules', args[0])
        self.assertFalse(kwargs['shell'])
        self.assertEqual(kwargs['timeout'], self.service.GIT_TIMEOUT)

    def test_staging_cleanup(self):
        self.clone()
        self.assertEqual(list(self.service.extracted_dir.glob('.github-stage-*')), [])

    def test_link_rejected(self):
        root = self.service.upload_dir / 'checkout'
        root.mkdir()
        outside = self.service.upload_dir / 'external.py'
        outside.write_text('test', encoding='utf-8')
        try:
            (root / 'linked.py').symlink_to(outside)
        except OSError:
            self.skipTest('Symbolic link permissions unavailable')
        clean = self.service.upload_dir / 'clean'
        clean.mkdir()
        with self.assertRaises(ValueError):
            self.service._copy_safe_checkout(root, clean)

    def test_publish_failure_restores_old(self):
        self.old_repo()
        original = Path.rename
        def fail_clean(path, target):
            if path.name == 'clean':
                raise OSError('simulated failure')
            return original(path, target)
        with patch.object(Path, 'rename', fail_clean), self.assertRaises(OSError):
            self.clone()
        self.assertTrue((self.target / 'old.py').exists())


if __name__ == '__main__':
    unittest.main()
