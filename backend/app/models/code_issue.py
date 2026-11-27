
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


IssueSeverity = Literal["high", "medium", "low"]

IssueCategory = Literal[
    "syntax",
    "error",
    "security",
    "quality",
]

IssueConfidence = Literal[
    "high",
    "medium",
    "low",
    "unknown",
]

ScanStatus = Literal[
    "pending",
    "running",
    "completed",
    "partial",
    "failed",
]


class CodeIssue(BaseModel):
    issue_id: str

    repository_name: str
    file_path: str

    line_number: int = Field(ge=1)
    end_line: int | None = Field(default=None, ge=1)
    column: int | None = Field(default=None, ge=1)

    rule_id: str
    title: str
    message: str

    category: IssueCategory
    severity: IssueSeverity

    confidence: IssueConfidence = "unknown"

    scanner: Literal["ruff", "bandit", "python_ast"]

    suggestion: str | None = None


class IssueSummary(BaseModel):
    total: int = Field(default=0, ge=0)

    high: int = Field(default=0, ge=0)
    medium: int = Field(default=0, ge=0)
    low: int = Field(default=0, ge=0)

    syntax: int = Field(default=0, ge=0)
    error: int = Field(default=0, ge=0)
    security: int = Field(default=0, ge=0)
    quality: int = Field(default=0, ge=0)

    @classmethod
    def from_issues(
        cls,
        issues: list[CodeIssue],
    ) -> "IssueSummary":

        summary = cls(total=len(issues))

        for issue in issues:
            severity = issue.severity
            category = issue.category

            setattr(
                summary,
                severity,
                getattr(summary, severity) + 1,
            )

            setattr(
                summary,
                category,
                getattr(summary, category) + 1,
            )

        return summary


class ScannerResult(BaseModel):
    scanner: Literal["ruff", "bandit", "python_ast"]

    status: Literal[
        "completed",
        "partial",
        "failed",
        "skipped",
    ]

    findings_count: int = Field(default=0, ge=0)

    duration_ms: float = Field(default=0, ge=0)

    error: str | None = None


class RepositoryScanResult(BaseModel):
    repository_name: str

    scan_id: str

    status: ScanStatus = "pending"

    scanned_files: int = Field(default=0, ge=0)
    skipped_files: int = Field(default=0, ge=0)

    supported_languages: list[str] = Field(
        default_factory=lambda: ["Python"]
    )

    issues: list[CodeIssue] = Field(default_factory=list)

    summary: IssueSummary = Field(
        default_factory=IssueSummary
    )

    scanners: list[ScannerResult] = Field(
        default_factory=list
    )

    warnings: list[str] = Field(default_factory=list)

    duration_ms: float = Field(default=0, ge=0)

    scanned_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
