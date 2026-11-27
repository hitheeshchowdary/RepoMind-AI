import { useEffect, useMemo, useRef, useState } from "react";

import {
  getRepositoryIssues,
  startRepositoryScan,
} from "../services/issuesService";

import "./CodeIssues.css";

const ACTIVE_STATUSES = ["pending", "running"];
const POLL_INTERVAL = 1500;

function isTestFile(filePath = "") {
  const path = filePath.replaceAll("\\", "/").toLowerCase();
  const parts = path.split("/");
  const filename = parts[parts.length - 1];

  return (
    parts.includes("tests") ||
    parts.includes("test") ||
    filename.startsWith("test_") ||
    filename.endsWith("_test.py") ||
    filename === "conftest.py"
  );
}

function formatDuration(milliseconds) {
  if (!Number.isFinite(milliseconds)) return "Unavailable";

  return milliseconds < 1000
    ? `${Math.round(milliseconds)} ms`
    : `${(milliseconds / 1000).toFixed(2)} s`;
}

function CodeIssues({ repositoryName }) {
  const [scan, setScan] = useState(null);
  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);

  const [severity, setSeverity] = useState("all");
  const [category, setCategory] = useState("all");
  const [scope, setScope] = useState("source");
  const [search, setSearch] = useState("");

  const actionController = useRef(null);

  const isScanning = ACTIVE_STATUSES.includes(scan?.status);

  useEffect(() => {
    const controller = new AbortController();
    let timer;
    let cancelled = false;

    async function loadIssues() {
      try {
        const result = await getRepositoryIssues(
          repositoryName,
          controller.signal,
        );

        if (cancelled) return;

        setScan(result);
        setError("");

        if (ACTIVE_STATUSES.includes(result?.status)) {
          timer = window.setTimeout(loadIssues, POLL_INTERVAL);
        }
      } catch (requestError) {
        if (cancelled || requestError.name === "AbortError") {
          return;
        }

        setError(requestError.message || "Unable to retrieve code findings.");
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    loadIssues();

    return () => {
      cancelled = true;
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [repositoryName, refreshKey]);

  useEffect(() => {
    return () => {
      actionController.current?.abort();
    };
  }, [repositoryName]);

  async function handleRescan() {
    if (starting || isScanning || loading) return;

    const controller = new AbortController();
    actionController.current = controller;

    setStarting(true);
    setError("");

    try {
      const result = await startRepositoryScan(
        repositoryName,
        controller.signal,
      );

      if (controller.signal.aborted) return;

      setScan(result);
      setRefreshKey((value) => value + 1);
    } catch (requestError) {
      if (controller.signal.aborted) return;

      if (requestError.status === 409) {
        setRefreshKey((value) => value + 1);
      } else {
        setError(requestError.message || "Unable to start a code scan.");
      }
    } finally {
      if (!controller.signal.aborted) {
        setStarting(false);
      }
    }
  }

  const issues = useMemo(
    () => (Array.isArray(scan?.issues) ? scan.issues : []),
    [scan],
  );

  const testCount = useMemo(
    () => issues.filter((issue) => isTestFile(issue.file_path)).length,
    [issues],
  );

  const filteredIssues = useMemo(() => {
    const query = search.trim().toLowerCase();

    return issues.filter((issue) => {
      if (severity !== "all" && issue.severity !== severity) {
        return false;
      }

      if (category !== "all" && issue.category !== category) {
        return false;
      }

      const testFile = isTestFile(issue.file_path);

      if (scope === "source" && testFile) {
        return false;
      }

      if (scope === "tests" && !testFile) {
        return false;
      }

      if (query) {
        const text = [
          issue.file_path,
          issue.rule_id,
          issue.title,
          issue.message,
        ]
          .filter(Boolean)
          .join(" ")
          .toLowerCase();

        if (!text.includes(query)) return false;
      }

      return true;
    });
  }, [issues, severity, category, scope, search]);

  const summary = scan?.summary || {};

  return (
    <section className="ci-dashboard">
      <div className="ci-header">
        <div>
          <span className="ci-eyebrow">REPOSITORY ANALYSIS</span>

          <h1>Code Issues</h1>

          <p>{repositoryName}</p>
        </div>

        <button
          type="button"
          className="ci-rescan-button"
          onClick={handleRescan}
          disabled={loading || starting || isScanning}
        >
          {starting || isScanning
            ? "Scanning..."
            : scan
              ? "↻ Rescan"
              : "Run scan"}
        </button>
      </div>

      <div className="ci-notice">
        Python static analysis using Ruff and Bandit. Findings are potential
        issues requiring human review, not confirmed vulnerabilities. Repository
        code is not executed.
      </div>

      {error && (
        <div className="ci-error" role="alert">
          <span>{error}</span>

          <button
            type="button"
            onClick={() => setRefreshKey((value) => value + 1)}
          >
            Retry
          </button>
        </div>
      )}

      {loading && (
        <div className="ci-empty" role="status">
          Loading code analysis results...
        </div>
      )}

      {!loading && !scan && !error && (
        <div className="ci-empty">
          <h3>No scan available</h3>
          <p>Run a scan to analyze this repository.</p>
        </div>
      )}

      {scan && (
        <>
          <div className="ci-scan-meta">
            <span
              className={`ci-status ci-status-${scan.status}`}
              role="status"
            >
              {scan.status}
            </span>

            <span>{scan.scanned_files ?? 0} Python files</span>

            <span>{scan.skipped_files ?? 0} skipped</span>

            <span>{formatDuration(scan.duration_ms)}</span>
          </div>

          {isScanning && (
            <div className="ci-progress" role="status">
              <div className="ci-progress-track">
                <div />
              </div>
              <p>Static analysis is in progress...</p>
            </div>
          )}

          {scan.status === "failed" && (
            <div className="ci-error">
              Code analysis could not be completed. You can retry using Rescan.
            </div>
          )}

          {scan.status === "partial" && (
            <div className="ci-warning">
              This scan is incomplete. Some files or scanners could not be fully
              analyzed.
            </div>
          )}

          {scan.warnings?.length > 0 && (
            <div className="ci-warning">
              {scan.warnings.map((warning, index) => (
                <p key={index}>{warning}</p>
              ))}
            </div>
          )}

          {!isScanning && (
            <>
              <div className="ci-summary-grid">
                {[
                  ["Total findings", "total"],
                  ["High", "high"],
                  ["Medium", "medium"],
                  ["Low", "low"],
                ].map(([label, key]) => (
                  <div
                    className={`ci-summary-card ci-summary-${key}`}
                    key={key}
                  >
                    <span>{label}</span>
                    <strong>{summary[key] ?? 0}</strong>
                  </div>
                ))}
              </div>

              {scan.scanners?.length > 0 && (
                <div className="ci-scanner-list">
                  {scan.scanners.map((scanner) => (
                    <div className="ci-scanner" key={scanner.scanner}>
                      <strong>{scanner.scanner}</strong>
                      <span>{scanner.status}</span>
                      <span>{scanner.findings_count} findings</span>
                      <span>{formatDuration(scanner.duration_ms)}</span>
                    </div>
                  ))}
                </div>
              )}

              <div className="ci-filter-bar">
                <input
                  type="search"
                  aria-label="Search code findings"
                  placeholder="Search files or rules..."
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                />

                <select
                  aria-label="Filter by severity"
                  value={severity}
                  onChange={(event) => setSeverity(event.target.value)}
                >
                  <option value="all">All severities</option>
                  <option value="high">High</option>
                  <option value="medium">Medium</option>
                  <option value="low">Low</option>
                </select>

                <select
                  aria-label="Filter by category"
                  value={category}
                  onChange={(event) => setCategory(event.target.value)}
                >
                  <option value="all">All categories</option>
                  <option value="syntax">Syntax</option>
                  <option value="error">Errors</option>
                  <option value="security">Security</option>
                  <option value="quality">Quality</option>
                </select>

                <select
                  aria-label="Filter by file type"
                  value={scope}
                  onChange={(event) => setScope(event.target.value)}
                >
                  <option value="source">
                    Source files ({issues.length - testCount})
                  </option>

                  <option value="tests">Test files ({testCount})</option>

                  <option value="all">All files ({issues.length})</option>
                </select>
              </div>

              <div className="ci-results-count">
                Showing {filteredIssues.length} of {issues.length} findings
              </div>

              <div className="ci-issue-list">
                {filteredIssues.length === 0 ? (
                  <div className="ci-empty">
                    <h3>
                      {issues.length === 0
                        ? "No findings reported"
                        : "No matching findings"}
                    </h3>

                    <p>
                      {issues.length === 0
                        ? "This does not guarantee that the repository is defect-free."
                        : "Try changing your filters."}
                    </p>
                  </div>
                ) : (
                  filteredIssues.map((issue) => (
                    <article
                      className={`ci-issue ci-issue-${issue.severity}`}
                      key={issue.issue_id}
                    >
                      <div className="ci-issue-heading">
                        <h3>{issue.title}</h3>

                        <span
                          className={`ci-severity ci-severity-${issue.severity}`}
                        >
                          {issue.severity}
                        </span>
                      </div>

                      <div className="ci-file-path">
                        {issue.file_path}:{issue.line_number}
                        {issue.column ? `:${issue.column}` : ""}
                      </div>

                      <div className="ci-issue-tags">
                        <span>{issue.rule_id}</span>
                        <span>{issue.scanner}</span>
                        <span>{issue.category}</span>
                        <span>{issue.confidence || "unknown"} confidence</span>

                        {isTestFile(issue.file_path) && <span>Test file</span>}
                      </div>

                      {issue.message &&
                        issue.message.trim() !== issue.title?.trim() && (
                          <p className="ci-issue-message">{issue.message}</p>
                        )}

                      {issue.suggestion && (
                        <div className="ci-suggestion">
                          <strong>Suggested action</strong>
                          <p>{issue.suggestion}</p>
                        </div>
                      )}
                    </article>
                  ))
                )}
              </div>
            </>
          )}
        </>
      )}
    </section>
  );
}

export default CodeIssues;
