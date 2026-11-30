
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from pathlib import Path

from app.models.code_issue import (
    CodeIssue,
    IssueSummary,
    RepositoryScanResult,
    ScannerResult,
)

from app.services.file_security_service import (
    FileSecurityService,
)

class CodeAnalysisService:

    MAX_FILES = 500
    MAX_FILE_SIZE = 512 * 1024
    MAX_TOTAL_SIZE = 20 * 1024 * 1024
    MAX_FINDINGS = 2000
    SCANNER_TIMEOUT = 30

    IGNORED_DIRECTORIES = {
        ".git",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        "node_modules",
        "dist",
        "build",
        ".cache",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "site-packages",
    }

    RUFF_RULES = {
        "F401": (
            "Unused import",
            "quality",
            "low",
            "Remove the import if it is not required.",
        ),
        "F821": (
            "Undefined name",
            "error",
            "high",
            "Define or import the referenced name before using it.",
        ),
        "F822": (
            "Undefined export",
            "error",
            "medium",
            "Check that exported names are defined.",
        ),
        "F823": (
            "Local variable referenced before assignment",
            "error",
            "high",
            "Initialize the variable before referencing it.",
        ),
        "F841": (
            "Unused local variable",
            "quality",
            "low",
            "Remove the variable if it is unnecessary.",
        ),
        "E722": (
            "Bare exception handler",
            "quality",
            "medium",
            "Catch specific exception types.",
        ),
        "E711": (
            "Incorrect None comparison",
            "quality",
            "low",
            "Use 'is None' or 'is not None'.",
        ),
        "E712": (
            "Boolean comparison",
            "quality",
            "low",
            "Use a direct boolean condition.",
        ),
        "B006": (
            "Mutable default argument",
            "error",
            "medium",
            "Use None as the default and initialize inside the function.",
        ),
        "B008": (
            "Function call in default argument",
            "quality",
            "medium",
            "Move the function call into the function body.",
        ),
        "B018": (
            "Useless expression",
            "quality",
            "low",
            "Review or remove the unused expression.",
        ),
    }

    BANDIT_RULES = {
        "B101": "Use of assert",
        "B102": "Use of exec",
        "B105": "Possible hardcoded password",
        "B106": "Possible hardcoded password argument",
        "B107": "Possible hardcoded default password",
        "B108": "Potentially insecure temporary file",
        "B301": "Potentially unsafe deserialization",
        "B303": "Potentially insecure hash function",
        "B307": "Use of eval",
        "B324": "Potentially insecure hash algorithm",
        "B501": "TLS certificate verification disabled",
        "B506": "Potentially unsafe YAML loading",
        "B602": "Subprocess with shell enabled",
        "B608": "Possible SQL injection",
    }

    
    def scan_repository(
        self,
        repository_name: str,
        repository_path: str | Path,
        scan_id: str | None = None,
    ) -> RepositoryScanResult:
        started = time.perf_counter()
        result = RepositoryScanResult(
            repository_name=repository_name,
            scan_id=scan_id or uuid.uuid4().hex,
            status="running",
        )
        root = Path(repository_path).absolute()
        if (
            not FileSecurityService.is_safe_path(
                root, root
            )
            or not root.is_dir()
        ):
            result.status = "failed"

            result.warnings.append(
                "Repository directory is unavailable or unsafe."
            )

            return self._finish(result, started)

        root = root.resolve(strict=True)


        try:
            with tempfile.TemporaryDirectory(
                prefix="repomind-scan-"
            ) as temporary_directory:

                scan_root = Path(temporary_directory)

                file_map, skipped = self._prepare_files(
                    root,
                    scan_root,
                )

                result.scanned_files = len(file_map)
                result.skipped_files = skipped

                if skipped:
                    result.warnings.append(
                        "Some Python files were skipped because of "
                        "scan limits, access errors or safety rules."
                    )

                if not file_map:
                    result.status = (
                        "partial" if skipped else "completed"
                    )

                    result.warnings.append(
                        "No eligible Python files were available."
                    )

                    return self._finish(result, started)

                ruff_issues, ruff_result = self._scan_ruff(
                    repository_name,
                    scan_root,
                    file_map,
                )

                bandit_issues, bandit_result = self._scan_bandit(
                    repository_name,
                    scan_root,
                    file_map,
                )

                result.scanners = [
                    ruff_result,
                    bandit_result,
                ]

                issues = ruff_issues + bandit_issues

                unique_issues = {
                    issue.issue_id: issue
                    for issue in issues
                }

                severity_order = {
                    "high": 0,
                    "medium": 1,
                    "low": 2,
                }

                sorted_issues = sorted(
                    unique_issues.values(),
                    key=lambda issue: (
                        severity_order[issue.severity],
                        issue.file_path,
                        issue.line_number,
                        issue.rule_id,
                    ),
                )

                if len(sorted_issues) > self.MAX_FINDINGS:
                    result.warnings.append(
                        "Findings were truncated to the configured limit."
                    )

                result.issues = sorted_issues[
                    :self.MAX_FINDINGS
                ]

                scanner_statuses = [
                    scanner.status
                    for scanner in result.scanners
                ]

                if all(
                    status == "failed"
                    for status in scanner_statuses
                ):
                    result.status = "failed"

                elif (
                    skipped
                    or len(sorted_issues) > self.MAX_FINDINGS
                    or any(
                        status != "completed"
                        for status in scanner_statuses
                    )
                ):
                    result.status = "partial"

                else:
                    result.status = "completed"

        except Exception:
            result.status = "failed"

            result.warnings.append(
                "The repository scan could not be completed."
            )

        return self._finish(result, started)
    def _prepare_files(
        self,
        root: Path,
        scan_root: Path,
    ) -> tuple[dict[str, str], int]:

        file_map = {}
        skipped = 0
        total_size = 0

        for current_directory, directories, files in os.walk(
            root,
            topdown=True,
            followlinks=False,
        ):

            current_path = Path(current_directory)

            allowed_directories = []

            for directory in sorted(directories):

                candidate = current_path / directory

                relative_directory = candidate.relative_to(
                    root
                ).as_posix()

                if (
                    FileSecurityService
                    .should_ignore_directory_path(
                        relative_directory
                    )
                ):
                    continue

                if not FileSecurityService.is_safe_path(
                    root, candidate
                ):
                    skipped += 1
                    continue

                allowed_directories.append(directory)

            directories[:] = allowed_directories

            for filename in sorted(files):

                if not filename.lower().endswith(".py"):
                    continue

                source = current_path / filename

                try:

                    relative_path = source.relative_to(
                        root
                    ).as_posix()

                    if FileSecurityService.should_ignore_path(
                        relative_path
                    ):
                        skipped += 1
                        continue

                    if not FileSecurityService.is_safe_path(
                        root, source
                    ):
                        skipped += 1
                        continue

                    if not source.is_file():
                        skipped += 1
                        continue

                    if len(file_map) >= self.MAX_FILES:
                        skipped += 1
                        continue

                    size = source.stat().st_size

                    if (
                        size > self.MAX_FILE_SIZE
                        or total_size + size
                        > self.MAX_TOTAL_SIZE
                    ):
                        skipped += 1
                        continue

                    destination = (
                        scan_root
                        / f"source_{len(file_map):05d}.py"
                    )

                    with source.open("rb") as input_file:

                        content = input_file.read(
                            self.MAX_FILE_SIZE + 1
                        )

                    if (
                        len(content) > self.MAX_FILE_SIZE
                        or total_size + len(content)
                        > self.MAX_TOTAL_SIZE
                    ):
                        skipped += 1
                        continue

                    destination.write_bytes(content)

                    file_map[destination.name] = (
                        relative_path
                    )

                    total_size += len(content)

                except (OSError, ValueError, RuntimeError):

                    skipped += 1

        return file_map, skipped


    @staticmethod
    def _is_link(path: Path) -> bool:

        return path.is_symlink() or (
            hasattr(path, "is_junction")
            and path.is_junction()
        )

    def _run_scanner(
        self,
        arguments: list[str],
        scan_root: Path,
    ) -> subprocess.CompletedProcess:

        # Do not pass application API keys to scanners.
        allowed_environment = {
            "SYSTEMROOT",
            "WINDIR",
            "PATH",
            "TEMP",
            "TMP",
            "HOME",
            "USERPROFILE",
            "LANG",
            "LC_ALL",
        }

        environment = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in allowed_environment
        }

        environment["PYTHONIOENCODING"] = "utf-8"

        return subprocess.run(
            [
                sys.executable,
                "-I",
                *arguments,
            ],
            cwd=str(scan_root),
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=self.SCANNER_TIMEOUT,
            shell=False,
            check=False,
        )

    def _scan_ruff(
        self,
        repository_name,
        scan_root,
        file_map,
    ):

        started = time.perf_counter()
        issues = []

        try:
            process = self._run_scanner(
                [
                    "-m",
                    "ruff",
                    "check",
                    "--isolated",
                    "--no-cache",
                    "--no-fix",
                    "--ignore-noqa",
                    "--output-format",
                    "json",
                    "--select",
                    ",".join(self.RUFF_RULES.keys()),
                    ".",
                ],
                scan_root,
            )

            if process.returncode not in (0, 1):
                raise RuntimeError("Ruff execution failed")

            findings = json.loads(process.stdout)

            if not isinstance(findings, list):
                raise ValueError("Invalid Ruff output")

            for finding in findings:

                filename = Path(
                    finding.get("filename", "")
                ).name

                relative_path = file_map.get(filename)

                if not relative_path:
                    continue

                rule = finding.get("code") or "SYNTAX"

                if (
                    rule == "SYNTAX"
                    or rule == "E999"
                    or rule == "invalid-syntax"
                ):
                    title = "Invalid Python syntax"
                    category = "syntax"
                    severity = "high"
                    suggestion = (
                        "Review the Python syntax at this location."
                    )

                elif rule in self.RUFF_RULES:
                    (
                        title,
                        category,
                        severity,
                        suggestion,
                    ) = self.RUFF_RULES[rule]

                else:
                    continue

                location = finding.get("location") or {}
                end_location = (
                    finding.get("end_location") or {}
                )

                line = max(
                    1,
                    int(location.get("row") or 1),
                )

                end_line = max(
                    line,
                    int(end_location.get("row") or line),
                )

                column = max(
                    1,
                    int(location.get("column") or 1),
                )

                issues.append(
                    self._make_issue(
                        repository_name=repository_name,
                        file_path=relative_path,
                        line=line,
                        end_line=end_line,
                        column=column,
                        rule_id=rule,
                        title=title,
                        category=category,
                        severity=severity,
                        confidence="high",
                        scanner="ruff",
                        suggestion=suggestion,
                    )
                )

            return issues, ScannerResult(
                scanner="ruff",
                status="completed",
                findings_count=len(issues),
                duration_ms=self._elapsed(started),
            )

        except subprocess.TimeoutExpired:
            error = "Ruff exceeded the scan timeout."

        except Exception:
            error = "Ruff execution or output processing failed."

        return [], ScannerResult(
            scanner="ruff",
            status="failed",
            duration_ms=self._elapsed(started),
            error=error,
        )

    def _scan_bandit(
        self,
        repository_name,
        scan_root,
        file_map,
    ):

        started = time.perf_counter()
        issues = []

        try:
            process = self._run_scanner(
                [
                    "-m",
                    "bandit",
                    "-r",
                    ".",
                    "-f",
                    "json",
                    "--ignore-nosec",
                    "-q",
                ],
                scan_root,
            )

            if process.returncode not in (0, 1):
                raise RuntimeError("Bandit execution failed")

            report = json.loads(process.stdout)

            if not isinstance(report, dict):
                raise ValueError("Invalid Bandit output")

            findings = report.get("results", [])

            for finding in findings:

                filename = Path(
                    finding.get("filename", "")
                ).name

                relative_path = file_map.get(filename)

                if not relative_path:
                    continue

                rule = str(
                    finding.get("test_id", "BANDIT")
                )

                severity = str(
                    finding.get("issue_severity", "LOW")
                ).lower()

                confidence = str(
                    finding.get(
                        "issue_confidence",
                        "UNKNOWN",
                    )
                ).lower()

                if severity not in {
                    "high",
                    "medium",
                    "low",
                }:
                    severity = "low"

                if confidence not in {
                    "high",
                    "medium",
                    "low",
                }:
                    confidence = "unknown"

                line = max(
                    1,
                    int(finding.get("line_number") or 1),
                )

                title = self.BANDIT_RULES.get(
                    rule,
                    "Potential security issue",
                )

                issues.append(
                    self._make_issue(
                        repository_name=repository_name,
                        file_path=relative_path,
                        line=line,
                        rule_id=rule,
                        title=title,
                        category="security",
                        severity=severity,
                        confidence=confidence,
                        scanner="bandit",
                        suggestion=(
                            "Review the reported location and "
                            "verify whether the operation is safe."
                        ),
                    )
                )

            errors = report.get("errors", [])

            return issues, ScannerResult(
                scanner="bandit",
                status="partial" if errors else "completed",
                findings_count=len(issues),
                duration_ms=self._elapsed(started),
                error=(
                    "Bandit could not analyze some files."
                    if errors
                    else None
                ),
            )

        except subprocess.TimeoutExpired:
            error = "Bandit exceeded the scan timeout."

        except Exception:
            error = "Bandit execution or output processing failed."

        return [], ScannerResult(
            scanner="bandit",
            status="failed",
            duration_ms=self._elapsed(started),
            error=error,
        )

    @staticmethod
    def _make_issue(
        repository_name,
        file_path,
        line,
        rule_id,
        title,
        category,
        severity,
        confidence,
        scanner,
        suggestion,
        end_line=None,
        column=None,
    ) -> CodeIssue:

        identity = (
            f"{repository_name}|{file_path}|"
            f"{line}|{column}|{scanner}|{rule_id}"
        )

        issue_id = hashlib.sha256(
            identity.encode("utf-8")
        ).hexdigest()[:24]

        return CodeIssue(
            issue_id=issue_id,
            repository_name=repository_name,
            file_path=file_path,
            line_number=line,
            end_line=end_line,
            column=column,
            rule_id=rule_id,
            title=title,
            message=title,
            category=category,
            severity=severity,
            confidence=confidence,
            scanner=scanner,
            suggestion=suggestion,
        )

    @staticmethod
    def _elapsed(started):
        return round(
            (time.perf_counter() - started) * 1000,
            2,
        )

    def _finish(self, result, started):

        result.summary = IssueSummary.from_issues(
            result.issues
        )

        result.duration_ms = self._elapsed(started)

        return result
