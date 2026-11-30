import io
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi import UploadFile
from app.services.upload_service import UploadService


class TestZipSecurity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.service = UploadService.__new__(UploadService)
        self.service.upload_dir = self.root / 'uploads'
        self.service.extracted_dir = self.service.upload_dir / 'extracted'
        self.service.extracted_dir.mkdir(parents=True)

    def make_zip(self, entries, filename='repository.zip'):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, content in entries:
                archive.writestr(name, content)
        buffer.seek(0)
        return UploadFile(file=buffer, filename=filename)

    def reject(self, entries, filename='repository.zip'):
        with self.assertRaises(ValueError):
            self.service.save_and_extract(self.make_zip(entries, filename))

    def test_valid_zip(self):
        destination, root = self.service.save_and_extract(self.make_zip([
            ('main.py', 'value = 1'), ('README.md', '# Example')]))
        self.assertTrue(destination.is_file())
        self.assertTrue((root / 'main.py').is_file())

    def test_path_traversal(self):
        self.reject([('../outside.py', 'value = 1')])
        self.assertFalse(list(self.root.rglob('outside.py')))

    def test_absolute_path(self):
        self.reject([('/outside.py', 'value = 1')])

    def test_windows_drive_path(self):
        self.reject([('C:/outside.py', 'value = 1')])

    def test_reserved_filename(self):
        self.reject([('CON.py', 'value = 1')])

    def test_reserved_repository_name(self):
        self.reject([('main.py', 'value = 1')], 'CON.zip')

    def test_case_insensitive_duplicate(self):
        self.reject([('main.py', 'value = 1'), ('MAIN.py', 'value = 2')])

    def test_file_directory_conflict(self):
        self.reject([('src', 'value = 1'), ('src/main.py', 'value = 2')])

    def test_directory_case_conflict(self):
        self.reject([('src/main.py', 'value = 1'), ('SRC/helper.py', 'value = 2')])

    def test_symbolic_link_rejected(self):
        member = zipfile.ZipInfo('linked.py')
        member.create_system = 3
        member.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.reject([(member, 'outside.py')])

    def test_sensitive_files_excluded(self):
        _, root = self.service.save_and_extract(self.make_zip([
            ('main.py', 'value = 1'), ('.env', 'EXAMPLE=test'),
            ('.sf/catalog.json', '{}'), ('credentials.json', '{}'),
            ('secrets/private.py', 'value = 1')]))
        files = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
        self.assertEqual(files, {'main.py'})

    def test_sensitive_only_archive_rejected(self):
        self.reject([('.env', 'EXAMPLE=test'), ('credentials.json', '{}')])

    def test_compressed_upload_limit(self):
        with patch.object(self.service, 'MAX_ZIP_SIZE', 10):
            self.reject([('main.py', 'value = 1')])

    def test_declared_extraction_limit(self):
        with patch.object(self.service, 'MAX_EXTRACTED_SIZE', 100):
            self.reject([('main.py', 'x' * 200)])

    def test_archive_entry_limit(self):
        with patch.object(self.service, 'MAX_FILES', 1):
            self.reject([('a.py', 'value = 1'), ('b.py', 'value = 2')])

    def test_matching_wrapper_normalized(self):
        _, root = self.service.save_and_extract(self.make_zip([
            ('repository/main.py', 'value = 1')]))
        self.assertTrue((root / 'main.py').is_file())

    def test_legitimate_src_folder_preserved(self):
        _, root = self.service.save_and_extract(self.make_zip([
            ('src/main.py', 'value = 1')]))
        self.assertTrue((root / 'src/main.py').is_file())

    def test_invalid_replacement_preserves_old(self):
        destination, root = self.service.save_and_extract(self.make_zip([
            ('main.py', 'value = 1')]))
        original_zip = destination.read_bytes()
        self.reject([('../unsafe.py', 'value = 2')])
        self.assertEqual((root / 'main.py').read_text(), 'value = 1')
        self.assertEqual(destination.read_bytes(), original_zip)

    def test_zip_publish_failure_restores_old(self):
        destination, root = self.service.save_and_extract(self.make_zip([
            ('main.py', 'value = 1')]))
        original_zip = destination.read_bytes()
        with patch('app.services.upload_service.os.replace', side_effect=OSError('Simulated storage failure')):
            with self.assertRaises(OSError):
                self.service.save_and_extract(self.make_zip([('main.py', 'value = 2')]))
        self.assertEqual((root / 'main.py').read_text(), 'value = 1')
        self.assertEqual(destination.read_bytes(), original_zip)

    def test_successful_replacement(self):
        self.service.save_and_extract(self.make_zip([('old.py', 'value = 1')]))
        _, root = self.service.save_and_extract(self.make_zip([('new.py', 'value = 2')]))
        self.assertFalse((root / 'old.py').exists())
        self.assertTrue((root / 'new.py').is_file())

    def test_staging_cleanup_after_failure(self):
        self.reject([('../unsafe.py', 'value = 1')])
        self.assertEqual(list(self.service.extracted_dir.glob('.staging-*')), [])


if __name__ == '__main__':
    unittest.main()
