import tempfile
import uuid
from pathlib import PurePosixPath
from pathlib import Path
import os
import shutil
import zipfile
import subprocess
import re
import stat
from fastapi import UploadFile
from threading import Lock

from app.services.file_security_service import (
    FileSecurityService,
)
class UploadService:
    """
    Handles repository source operations:

    - Save uploaded ZIP file
    - Extract ZIP contents
    - Clone public GitHub repositories
    """

    MAX_ZIP_SIZE = 50 * 1024 * 1024
    MAX_EXTRACTED_SIZE = 250 * 1024 * 1024
    MAX_FILES = 10000
    MAX_PATH_LENGTH = 240
    MAX_REPOSITORY_NAME_LENGTH = 100
    COPY_BUFFER_SIZE = 1024 * 1024
    GIT_TIMEOUT = 90
    _upload_lock = Lock()
    RESERVED_WINDOWS_NAMES = frozenset({
        'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$',
        *(f'COM{i}' for i in range(1, 10)),
        *(f'LPT{i}' for i in range(1, 10)),
        'COM¹', 'COM²', 'COM³', 'LPT¹', 'LPT²', 'LPT³',
    })

    def __init__(self):
        self.upload_dir = Path('uploads')
        self.upload_dir.mkdir(exist_ok=True)
        self.extracted_dir = self.upload_dir / 'extracted'
        self.extracted_dir.mkdir(parents=True, exist_ok=True)

    def save_and_extract(
        self, file: UploadFile, *, repository_id: str | None = None
    ):
        with self._upload_lock:
            return self._save_and_extract_locked(
                file, repository_id=repository_id
            )

    def _save_and_extract_locked(
        self, file: UploadFile, *, repository_id: str | None = None
    ):
        filename = file.filename or ''
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._ -]*\.zip', filename, re.IGNORECASE):
            raise ValueError('Invalid ZIP filename.')
        repository_name = Path(filename).stem
        self._validate_repository_name(repository_name)
        if repository_id is not None:
            self._validate_new_repository_id(repository_id)
            destination = self.upload_dir / f'{repository_id}.zip'
            extract_folder = self.extracted_dir / repository_id
        else:
            self._reject_reserved_storage_name(repository_name)
            destination = self.upload_dir / filename
            extract_folder = self.extracted_dir / repository_name
        self._validate_storage_target(destination)
        self._validate_storage_target(extract_folder)
        with tempfile.TemporaryDirectory(prefix='.staging-', dir=self.extracted_dir) as temporary_directory:
            staging_dir = Path(temporary_directory)
            temporary_zip = staging_dir / 'upload.zip'
            staging_repo = staging_dir / 'repository'
            staging_repo.mkdir()
            try:
                uploaded_size = 0
                with temporary_zip.open('xb') as output:
                    while chunk := file.file.read(self.COPY_BUFFER_SIZE):
                        uploaded_size += len(chunk)
                        if uploaded_size > self.MAX_ZIP_SIZE:
                            raise ValueError('ZIP exceeds the upload size limit.')
                        output.write(chunk)
                with zipfile.ZipFile(temporary_zip, 'r') as archive:
                    members = self._validate_archive(archive)
                    extracted_files = self._extract_validated_members(archive, members, staging_repo)
                if not extracted_files:
                    raise ValueError('Repository contains no eligible files.')
                entries = list(staging_repo.iterdir())
                repository_root = staging_repo
                if (len(entries) == 1 and entries[0].is_dir()
                        and entries[0].name.casefold() == repository_name.casefold()):
                    repository_root = entries[0]
                self._publish_repository(repository_root, temporary_zip, extract_folder, destination)
                return destination, extract_folder
            except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError) as error:
                raise ValueError('Invalid or unsupported ZIP archive.') from error

    def _validate_new_repository_id(self, repository_id: str) -> None:
        if not isinstance(repository_id, str) or not re.fullmatch(
            r'repo_[a-f0-9]{32}', repository_id
        ):
            raise ValueError('Invalid repository ID.')
        for directory, name in (
            (self.extracted_dir, repository_id),
            (self.upload_dir, f'{repository_id}.zip'),
        ):
            target = directory / name
            self._validate_storage_target(target)
            if target.exists() or target.is_symlink() or any(
                entry.name.casefold() == name.casefold()
                for entry in directory.iterdir()
            ):
                raise ValueError('Repository storage already exists.')

    @staticmethod
    def _reject_reserved_storage_name(name: str) -> None:
        # Keep the legacy replacement mode out of the owned ID namespace.
        if re.fullmatch(r'repo_[a-f0-9]{32}', name, re.IGNORECASE):
            raise ValueError('Reserved repository storage name.')

    def _validate_repository_name(self, name: str) -> None:
        if (not name or len(name) > self.MAX_REPOSITORY_NAME_LENGTH
                or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._ -]*', name)
                or name.endswith((' ', '.')) or self._is_reserved_name(name)):
            raise ValueError('Invalid or reserved repository name.')

    @classmethod
    def _is_reserved_name(cls, name: str) -> bool:
        return name.split('.', 1)[0].rstrip(' ').upper() in cls.RESERVED_WINDOWS_NAMES

    @staticmethod
    def _validate_storage_target(path: Path) -> None:
        if (not FileSecurityService.is_safe_path(path.parent, path.parent)
                or path.is_symlink()
                or (hasattr(path, 'is_junction') and path.is_junction())
                or (path.exists() and not FileSecurityService.is_safe_path(path.parent, path))):
            raise ValueError('Unsafe repository storage target.')

    def _validate_archive(self, archive: zipfile.ZipFile) -> list:
        members = archive.infolist()
        if not members:
            raise ValueError('ZIP archive is empty.')
        if len(members) > self.MAX_FILES:
            raise ValueError('ZIP contains too many entries.')
        if sum(m.file_size for m in members) > self.MAX_EXTRACTED_SIZE:
            raise ValueError('Extracted repository exceeds the size limit.')
        validated = []
        seen_paths = set()
        path_types = {}
        path_spellings = {}
        for member in members:
            raw_name = member.orig_filename.replace('\\', '/')
            is_directory = raw_name.endswith('/')
            name = raw_name[:-1] if is_directory else raw_name
            parts = name.split('/')
            if (not name or name.startswith('/') or len(name) > self.MAX_PATH_LENGTH
                    or any(part in {'', '.', '..'} for part in parts)):
                raise ValueError('Unsafe path detected in ZIP.')
            for part in parts:
                if (part.endswith((' ', '.')) or any(c in part for c in ':<>"|?*')
                        or any(ord(c) < 32 for c in part) or self._is_reserved_name(part)):
                    raise ValueError('Unsafe filename detected in ZIP.')
            if member.flag_bits & 1:
                raise ValueError('Encrypted ZIP files are not supported.')
            entry_type = stat.S_IFMT(member.external_attr >> 16)
            if entry_type not in {0, stat.S_IFREG, stat.S_IFDIR}:
                raise ValueError('Unsafe filesystem entry in ZIP.')
            if ((entry_type == stat.S_IFDIR and not is_directory)
                    or (entry_type == stat.S_IFREG and is_directory)
                    or (is_directory and member.file_size)):
                raise ValueError('Inconsistent ZIP entry type.')
            normalized = name.casefold()
            if normalized in seen_paths:
                raise ValueError('Duplicate archive path detected.')
            seen_paths.add(normalized)
            for index in range(1, len(parts) + 1):
                prefix = '/'.join(parts[:index])
                key = prefix.casefold()
                kind = 'directory' if index < len(parts) or is_directory else 'file'
                if key in path_spellings and path_spellings[key] != prefix:
                    raise ValueError('Conflicting archive path casing.')
                if key in path_types and path_types[key] != kind:
                    raise ValueError('Conflicting file and directory paths.')
                path_spellings[key] = prefix
                path_types[key] = kind
            validated.append((member, PurePosixPath(name), is_directory))
        return validated

    def _extract_validated_members(self, archive, members, staging_repo: Path) -> int:
        extracted_bytes = 0
        extracted_files = 0
        resolved_root = staging_repo.resolve()
        for member, member_path, is_directory in members:
            relative_path = member_path.as_posix()
            if is_directory:
                if FileSecurityService.should_ignore_directory_path(relative_path):
                    continue
            elif FileSecurityService.should_ignore_path(relative_path):
                continue
            target = staging_repo.joinpath(*member_path.parts)
            if not target.resolve().is_relative_to(resolved_root):
                raise ValueError('Unsafe extraction destination.')
            if is_directory:
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            member_bytes = 0
            with archive.open(member) as source, target.open('xb') as output:
                while chunk := source.read(self.COPY_BUFFER_SIZE):
                    member_bytes += len(chunk)
                    extracted_bytes += len(chunk)
                    if extracted_bytes > self.MAX_EXTRACTED_SIZE:
                        raise ValueError('Actual extraction size exceeds the configured limit.')
                    if member_bytes > member.file_size:
                        raise ValueError('ZIP entry size mismatch.')
                    output.write(chunk)
            if member_bytes != member.file_size:
                raise ValueError('ZIP entry size mismatch.')
            extracted_files += 1
        return extracted_files

    def _publish_repository(self, repository_root: Path, temporary_zip: Path,
                            extract_folder: Path, destination: Path) -> None:
        backup_folder = self.extracted_dir / f'.backup-{uuid.uuid4().hex}'
        previous_moved = False
        new_published = False
        try:
            if extract_folder.exists():
                if not extract_folder.is_dir():
                    raise ValueError('Invalid repository storage directory.')
                extract_folder.rename(backup_folder)
                previous_moved = True
            repository_root.rename(extract_folder)
            new_published = True
            os.replace(temporary_zip, destination)
        except Exception:
            try:
                if new_published and extract_folder.exists():
                    shutil.rmtree(extract_folder)
                if previous_moved and backup_folder.exists():
                    backup_folder.rename(extract_folder)
            except Exception as recovery_error:
                raise RuntimeError('Repository replacement failed and requires administrator recovery.') from recovery_error
            raise
        else:
            if previous_moved:
                shutil.rmtree(backup_folder, ignore_errors=True)

    def clone_github_repository(
        self, repository_url: str, *, repository_id: str | None = None
    ) -> Path:
        """Stage and publish a validated GitHub repository."""
        url, name = self._validate_github_url(repository_url)
        with self._upload_lock:
            if repository_id is not None:
                self._validate_new_repository_id(repository_id)
                target = self.extracted_dir / repository_id
            else:
                self._reject_reserved_storage_name(name)
                target = self.extracted_dir / name
            self._validate_storage_target(target)
            with tempfile.TemporaryDirectory(prefix='.github-stage-', dir=self.extracted_dir) as temp:
                workspace = Path(temp).resolve()
                checkout = workspace / 'checkout'
                clean = workspace / 'clean'
                clean.mkdir()
                home = workspace / 'home'
                home.mkdir()
                env = self._git_environment(home)
                command = [
                    'git', '-c', 'protocol.allow=never',
                    '-c', 'protocol.https.allow=always',
                    '-c', 'http.followRedirects=false',
                    '-c', 'http.sslVerify=true',
                    '-c', 'credential.helper=',
                    '-c', 'core.hooksPath=' + str(home / 'hooks'),
                    '-c', 'core.symlinks=false',
                    'clone', '--depth=1', '--single-branch', '--no-tags',
                    '--no-recurse-submodules', '--template=', '--', url, str(checkout),
                ]
                try:
                    subprocess.run(command, cwd=workspace, env=env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=self.GIT_TIMEOUT,
                                   check=True, shell=False)
                except FileNotFoundError as exc:
                    raise RuntimeError('Git is unavailable.') from exc
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError('GitHub import exceeded the time limit.') from exc
                except subprocess.CalledProcessError as exc:
                    raise RuntimeError('Unable to clone the public GitHub repository.') from exc
                self._copy_safe_checkout(checkout, clean)
                self._publish_github_checkout(clean, target)
            return target

    def _validate_github_url(self, value: str) -> tuple[str, str]:
        match = re.fullmatch(r'https://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9_.-]{1,104})/?', value.strip())
        if not match:
            raise ValueError('Please provide a valid public GitHub repository URL.')
        owner, name = match.groups()
        if name.endswith('.git'):
            name = name[:-4]
        self._validate_repository_name(name)
        return f'https://github.com/{owner}/{name}.git', name

    @staticmethod
    def _git_environment(home: Path) -> dict:
        allowed = {'PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'LANG', 'LC_ALL', 'PATHEXT'}
        env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
        env.update({
            'HOME': str(home), 'USERPROFILE': str(home),
            'XDG_CONFIG_HOME': str(home),
            'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_SYSTEM': os.devnull,
            'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_TERMINAL_PROMPT': '0',
            'GIT_LFS_SKIP_SMUDGE': '1', 'GCM_INTERACTIVE': 'never',
        })
        return env

    def _copy_safe_checkout(self, checkout: Path, clean: Path) -> None:
        if not checkout.is_dir() or not FileSecurityService.is_safe_path(checkout, checkout):
            raise ValueError('Unsafe GitHub checkout.')
        count = 0
        total = 0
        copied = 0
        seen = set()
        def walk_error(error):
            raise error
        for current, dirs, files in os.walk(checkout, topdown=True, followlinks=False, onerror=walk_error):
            base = Path(current)
            allowed = []
            for name in sorted(dirs):
                source = base / name
                relative = source.relative_to(checkout).as_posix()
                count += 1
                self._validate_checkout_entry(relative, seen, count)
                if FileSecurityService.should_ignore_directory_path(relative):
                    continue
                if not FileSecurityService.is_safe_path(checkout, source):
                    raise ValueError('Unsafe directory in GitHub checkout.')
                allowed.append(name)
            dirs[:] = allowed
            for name in sorted(files):
                source = base / name
                relative = source.relative_to(checkout).as_posix()
                count += 1
                self._validate_checkout_entry(relative, seen, count)
                if FileSecurityService.should_ignore_path(relative):
                    continue
                if not FileSecurityService.is_safe_path(checkout, source) or not source.is_file():
                    raise ValueError('Unsafe file in GitHub checkout.')
                if total + source.stat().st_size > self.MAX_EXTRACTED_SIZE:
                    raise ValueError('GitHub checkout exceeds the size limit.')
                output = clean / relative
                output.parent.mkdir(parents=True, exist_ok=True)
                with source.open('rb') as inp, output.open('xb') as out:
                    while chunk := inp.read(self.COPY_BUFFER_SIZE):
                        total += len(chunk)
                        if total > self.MAX_EXTRACTED_SIZE:
                            raise ValueError('GitHub checkout exceeds the size limit.')
                        out.write(chunk)
                copied += 1
        if not copied:
            raise ValueError('Repository contains no eligible files.')

    def _validate_checkout_entry(self, relative: str, seen: set, count: int) -> None:
        if count > self.MAX_FILES or len(relative) > self.MAX_PATH_LENGTH:
            raise ValueError('GitHub checkout exceeds entry or path limits.')
        for part in relative.split('/'):
            if (part in {'', '.', '..'} or part.endswith((' ', '.'))
                    or any(c in part for c in ':<>"|?*\\')
                    or any(ord(c) < 32 for c in part) or self._is_reserved_name(part)):
                raise ValueError('Unsafe GitHub checkout filename.')
        key = relative.casefold()
        if key in seen:
            raise ValueError('Conflicting GitHub checkout paths.')
        seen.add(key)

    def _publish_github_checkout(self, clean: Path, target: Path) -> None:
        self._validate_storage_target(target)
        backup = self.extracted_dir / f'.backup-{uuid.uuid4().hex}'
        moved = False
        try:
            if target.exists():
                if not target.is_dir():
                    raise ValueError('Invalid repository storage directory.')
                target.rename(backup)
                moved = True
            clean.rename(target)
        except Exception:
            if moved:
                try:
                    backup.rename(target)
                except OSError as exc:
                    raise RuntimeError('Repository replacement requires administrator recovery.') from exc
            raise
        else:
            if moved:
                shutil.rmtree(backup, ignore_errors=True)
