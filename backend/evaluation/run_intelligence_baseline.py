"""Local-only retrieval benchmark. No API routes, no LLM generation, no history writes.

Run from the native backend venv with its server stopped. The original pipeline is
instrumented only inside this Python process; production code remains untouched.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
import hashlib
from importlib.metadata import version, PackageNotFoundError
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import statistics
import sys
import time
from unittest.mock import patch
import zipfile

BACKEND = Path(__file__).resolve().parents[1]
DEFAULT_QUESTIONS = BACKEND / 'evaluation' / 'intelligence_dev_questions.json'
CONFIGS = {
    'baseline': None,  # honor current environment + .env
    'full': (True, True),
    'no-rerank': (False, True),
    'no-adaptive': (True, False),
    'neither': (False, False),
}
REPO_PATTERN = re.compile(r'repo_[a-f0-9]{32}')


def file_path(chunk):
    path = str(chunk.get('relative_path') or '').replace('\\', '/')
    if not path or PurePosixPath(path).is_absolute() or '..' in PurePosixPath(path).parts:
        raise ValueError('Missing/invalid repository-relative path; reimport the fixed ZIP.')
    return path


def distinct_files(chunks):
    return list(dict.fromkeys(file_path(c) for c in chunks))


def file_metrics(files, gold, k):
    """Binary relevance, first occurrence of each file; missing ranks count as misses."""
    gold = set(gold)
    if not gold:
        return None  # negative questions evaluated separately
    ranked = list(dict.fromkeys(files))[:k]
    hits = [int(f in gold) for f in ranked]
    count = sum(hits)
    precision, recall = count / k, count / len(gold)
    dcg = sum(h / math.log2(i + 2) for i, h in enumerate(hits))
    idcg = sum(1 / math.log2(i + 2) for i in range(min(k, len(gold))))
    return {'precision': precision, 'recall': recall,
            'f1': 2 * precision * recall / (precision + recall) if count else 0.0,
            'mrr': next((1 / (i + 1) for i, h in enumerate(hits) if h), 0.0),
            'ndcg': dcg / idcg, 'hit': float(bool(count)), 'returned': len(ranked)}


def span_coverage(chunks, spans):
    """Per-gold-span line coverage; union overlaps to avoid counting twice."""
    if not spans:
        return None
    covered = []
    for span in spans:
        lines = set()
        for chunk in chunks:
            if file_path(chunk) != span['file']:
                continue
            a, b = chunk.get('start_line'), chunk.get('end_line')
            if type(a) is int and type(b) is int and a <= b:
                lines.update(range(max(a, span['start']), min(b, span['end']) + 1))
        covered.append(len(lines) / (span['end'] - span['start'] + 1))
    return {'mean_line_coverage': statistics.mean(covered),
            'fully_covered_span_fraction': sum(x == 1 for x in covered) / len(covered)}


def stage_metrics(chunks, q):
    files = distinct_files(chunks)
    return {'files': files, 'chunks': len(chunks),
            'evidence': [{'file': file_path(c), 'start': c.get('start_line'),
                          'end': c.get('end_line')} for c in chunks],
            'at5': file_metrics(files, q['gold_files'], 5),
            'at10': file_metrics(files, q['gold_files'], 10),
            'spans': span_coverage(chunks, q['gold_spans'])}


def validate_dataset(data):
    if not re.fullmatch(r'[a-f0-9]{64}', data['archive_sha256']):
        raise ValueError('Invalid archive fingerprint.')
    expected = data['expected_index_files']
    if not expected or len(expected) != len(set(expected)):
        raise ValueError('Invalid expected file manifest.')
    for path in expected:
        if file_path({'relative_path': path}) != path or ':' in path:
            raise ValueError('Invalid manifest path.')
    seen = set()
    for q in data['questions']:
        if q['id'] in seen or type(q['answerable']) is not bool or not q['question'].strip():
            raise ValueError('Duplicate question ID or invalid question.')
        seen.add(q['id'])
        if bool(q['gold_files']) != q['answerable'] or bool(q['gold_spans']) != q['answerable']:
            raise ValueError(f"Inconsistent gold labels: {q['id']}")
        if len(q['gold_files']) != len(set(q['gold_files'])) or not set(q['gold_files']).issubset(expected):
            raise ValueError('Invalid gold file set.')
        if set(q['gold_files']) != {s['file'] for s in q['gold_spans']}:
            raise ValueError(f"File/span labels disagree: {q['id']}")
        for s in q['gold_spans']:
            if type(s['start']) is not int or type(s['end']) is not int or not 1 <= s['start'] <= s['end']:
                raise ValueError('Invalid gold span.')
    if not seen:
        raise ValueError('Empty benchmark.')
    return data


def sha256_file(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def resolve_repository(data, repo_id=None):
    """Use only an exact, ready ZIP import; never guess by display name."""
    if repo_id and not REPO_PATTERN.fullmatch(repo_id):
        raise ValueError('Invalid --repo-id.')
    db_path = BACKEND / 'data' / 'auth.sqlite3'
    if not db_path.is_file():
        raise RuntimeError('Native local auth database missing. Import the audit ZIP in the native app, not Docker.')
    with closing(sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True)) as db:
        ready = {r[0] for r in db.execute("SELECT r.repository_id FROM repository_ownership r JOIN users u ON u.user_id=r.owner_id WHERE r.status='ready' AND r.source_type='zip' AND u.is_active=1")}
    matches = []
    for rid in sorted(ready):
        if not REPO_PATTERN.fullmatch(rid) or (repo_id and rid != repo_id):
            continue
        archive = BACKEND / 'uploads' / (rid + '.zip')
        if archive.is_file() and sha256_file(archive) == data['archive_sha256']:
            matches.append((rid, archive))
    if len(matches) != 1:
        raise RuntimeError('No unique matching ready import. Upload the exact original audit ZIP via native app; if multiple matches, use --repo-id. Matching IDs: ' + ', '.join(r[0] for r in matches))
    return matches[0]


def verify_index(collection, repo_id, archive, questions, expected_files):
    """Confirm every indexed chunk matches original ZIP lines, and gold spans are indexed."""
    stored = collection.get(where={'repository_name': repo_id}, include=['documents', 'metadatas'])
    chunks = []
    sources = {}
    covered = {}
    with zipfile.ZipFile(archive) as z:
        for cid, content, meta in zip(stored['ids'], stored['documents'], stored['metadatas'], strict=True):
            if meta.get('repository_name') != repo_id:
                raise RuntimeError('Index repository mismatch.')
            path = file_path(meta)
            if path not in sources:
                text = z.read(path).decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')
                sources[path] = text.split('\n')
            a, b = meta.get('start_line'), meta.get('end_line')
            if type(a) is not int or type(b) is not int or not 1 <= a <= b <= len(sources[path]):
                raise RuntimeError('Invalid indexed source range: ' + path)
            if content != '\n'.join(sources[path][a-1:b]):
                raise RuntimeError('Indexed source does not match snapshot: ' + path)
            covered.setdefault(path, set()).update(range(a, b + 1))
            chunks.append({**meta, 'chunk_id': cid, 'content': content})
    if set(sources) != set(expected_files):
        raise RuntimeError('Indexed file set differs from snapshot. Missing: ' + str(sorted(set(expected_files)-set(sources))) + '; unexpected: ' + str(sorted(set(sources)-set(expected_files))))
    for path, lines in sources.items():
        if any(line.strip() and i not in covered[path] for i, line in enumerate(lines, 1)):
            raise RuntimeError('Indexed source coverage incomplete: ' + path)
    if not chunks:
        raise RuntimeError('Repository index empty.')
    for q in questions:
        c = span_coverage(chunks, q['gold_spans'])
        if c and c['fully_covered_span_fraction'] != 1:
            raise RuntimeError('Gold evidence missing from index: ' + q['id'])
    digest = hashlib.sha256()
    for c in sorted(chunks, key=lambda x: (file_path(x), x['start_line'], x['end_line'], x['content'])):
        digest.update(json.dumps([file_path(c), c['start_line'], c['end_line'], c['content']], ensure_ascii=False).encode('utf-8') + b'\n')
    return {'index_sha256': digest.hexdigest(), 'indexed_chunks': len(chunks), 'indexed_files': len(sources)}


def summarize(rows):
    successful = [r for r in rows if not r.get('error')]
    positive = [r for r in successful if r['answerable'] and r['route'] != 'deterministic']
    output = {'questions': len(rows), 'errors': len(rows)-len(successful),
              'positive_retrieval_questions': len(positive), 'stages': {}}
    for stage in ('selected', 'verified', 'prompt'):
        output['stages'][stage] = {}
        for k in ('at5', 'at10', 'spans'):
            values = [r[stage][k] for r in positive if r[stage][k] is not None]
            output['stages'][stage][k] = {key: statistics.mean(v[key] for v in values) for key in values[0]} if values else None
    output['candidate_file_recall'] = statistics.mean(r['candidate_file_recall'] for r in positive) if positive else None
    outcomes = ('answerable_blocked', 'answerable_allowed', 'unanswerable_blocked', 'unanswerable_allowed')
    output['generation_gate'] = {name: 0 for name in outcomes}
    for r in successful:
        if r['route'] == 'deterministic':
            continue
        name = ('answerable' if r['answerable'] else 'unanswerable') + ('_allowed' if r['generation_attempted'] else '_blocked')
        output['generation_gate'][name] += 1
    for key in ('retrieval_seconds', 'rerank_seconds', 'total_seconds'):
        values = sorted(r[key] for r in successful)
        output[key] = {'mean': statistics.mean(values), 'median': statistics.median(values),
                       'p95_nearest_rank': values[math.ceil(.95 * len(values))-1]} if values else None
    output['reranker_active_questions'] = sum(r['reranker_applied'] for r in successful)
    output['adaptive_selection_questions'] = sum(r['adaptive_applied'] for r in successful)
    output['dependency_followup_questions'] = sum(bool(r['dependency_queries']) for r in successful)
    return output


def run(args):
    data = validate_dataset(json.loads(args.questions.read_text(encoding='utf-8')))
    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))
    from dotenv import load_dotenv
    load_dotenv(BACKEND / '.env', override=False)
    if CONFIGS[args.config] is not None:
        rerank, adaptive = CONFIGS[args.config]
        os.environ['RERANK_ENABLED'] = str(rerank).lower()
        os.environ['ADAPTIVE_RETRIEVAL_ENABLED'] = str(adaptive).lower()
    # Never allow generation or downloads during this offline benchmark.
    os.environ.update(LLM_ALLOW_CLOUD='false', LLM_ALLOW_LOCAL_FALLBACK='false',
                      HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', ANONYMIZED_TELEMETRY='false')
    if os.getenv('REPOMIND_PRODUCTION', 'false').strip().lower() == 'true':
        raise RuntimeError('Run only against the native local development environment, not production.')
    rid, archive = resolve_repository(data, args.repo_id)
    from app.services.local_reranker import LocalReranker
    from app.services.adaptive_evidence import AdaptiveEvidence
    from app.services.evidence_selection_service import EvidenceSelectionService
    from app.services.retrieval_pipeline import RetrievalPipeline
    from app.agents.verifier_agent import EvidenceVerifier
    from app.llm.llm_service import LLMService
    from app.services.citation_service import CitationService
    from app.agents.graph import agent_graph
    from app.agents.rag_node import chat_service

    snapshot = verify_index(chat_service.retrieval_pipeline.hybrid.dense_service.collection, rid, archive, data['questions'], data['expected_index_files'])
    flags = {'rerank_enabled': LocalReranker.enabled(), 'adaptive_enabled': AdaptiveEvidence.enabled(), 'relevance_first_enabled': AdaptiveEvidence.relevance_first_enabled()}
    flags['normalized_verifier_enabled'] = EvidenceVerifier.enabled()
    from app.services.hierarchical_evidence import HierarchicalEvidence
    flags['hierarchical_retrieval_enabled'] = HierarchicalEvidence.enabled()
    flags['shared_recovery_enabled'] = RetrievalPipeline.shared_recovery_enabled()
    from app.services.grounded_evidence import GroundedEvidence
    flags['grounded_evidence_enabled'] = GroundedEvidence.enabled()
    print('Snapshot:', snapshot, '\nFlags:', flags, '\nRepo:', rid)
    # Synchronize before timing to avoid measuring a first-time lexical rebuild only in one config.
    chat_service.retrieval_pipeline.synchronizer.synchronize(rid)
    rows = []
    trace = {}
    original_search = RetrievalPipeline.search
    original_select = EvidenceSelectionService.select
    original_verify = EvidenceVerifier.verify
    original_rerank = LocalReranker.rerank
    original_prepare = CitationService.prepare_evidence
    original_adaptive = AdaptiveEvidence.select
    original_dependencies = AdaptiveEvidence.dependency_queries

    def search(self, *a, **kw):
        started = time.perf_counter()
        try:
            result = original_search(self, *a, **kw)
            trace['retrieval_calls'] += 1
            trace['last_search'] = result
            return result
        finally:
            trace['retrieval_seconds'] += time.perf_counter() - started

    def select(self, question, candidates, *a, **kw):
        if any(c.get('repository_name') != rid for c in candidates):
            raise RuntimeError('Foreign candidate detected.')
        trace['candidate_files'].update(distinct_files(candidates))
        return original_select(self, question, candidates, *a, **kw)

    def verify(self, state):
        trace['selected'] = list(state.get('retrieved_chunks', []))
        result = original_verify(self, state)
        trace['verified'] = list(result.get('retrieved_chunks', []))
        trace['verification_status'] = result.get('verification_status')
        trace['evidence_summary'] = result.get('evidence_summary')
        trace['verification_count'] += 1
        return result

    def rerank(question, scored):
        started = time.perf_counter()
        try:
            result = original_rerank(question, scored)
            trace['reranker_applied'] |= any('pre_rerank_score' in c for c in result)
            return result
        finally:
            trace['rerank_seconds'] += time.perf_counter() - started

    def adaptive(*a, **kw):
        trace['adaptive_applied'] = True
        return original_adaptive(*a, **kw)

    def dependencies(*a, **kw):
        queries = original_dependencies(*a, **kw)
        trace['dependency_queries'] += len(queries)
        return queries

    def prepare(chunks):
        result = original_prepare(chunks)
        trace['prompt'] = result
        return result

    def no_generation(self, prompt):
        trace['generation_attempted'] = True
        # Placeholder ONLY to complete graph routing; never score it as a real answer.
        return CitationService.ABSTENTION

    def deny_provider(*a, **kw):
        raise RuntimeError('Provider calls are forbidden in retrieval-only benchmark.')

    with ExitStack() as stack:
        stack.enter_context(patch.object(RetrievalPipeline, 'search', search))
        stack.enter_context(patch.object(EvidenceSelectionService, 'select', select))
        stack.enter_context(patch.object(EvidenceVerifier, 'verify', verify))
        stack.enter_context(patch.object(LocalReranker, 'rerank', staticmethod(rerank)))
        stack.enter_context(patch.object(CitationService, 'prepare_evidence', staticmethod(prepare)))
        stack.enter_context(patch.object(AdaptiveEvidence, 'select', staticmethod(adaptive)))
        stack.enter_context(patch.object(AdaptiveEvidence, 'dependency_queries', staticmethod(dependencies)))
        stack.enter_context(patch.object(LLMService, 'generate_response', no_generation))
        stack.enter_context(patch.object(LLMService, '_generate_gemini', deny_provider))
        stack.enter_context(patch.object(LLMService, '_generate_ollama', deny_provider))
        for q in data['questions']:
            trace.clear()
            trace.update(retrieval_calls=0, retrieval_seconds=0.0, rerank_seconds=0.0,
                         candidate_files=set(), last_search=[], selected=[], verified=[], prompt=[],
                         verification_status=None, verification_count=0, reranker_applied=False,
                         generation_attempted=False, adaptive_applied=False, dependency_queries=0,
                         evidence_summary=None)
            started = time.perf_counter()
            row = {'id': q['id'], 'category': q['category'], 'answerable': q['answerable']}
            try:
                result = agent_graph.invoke({'repository_name': rid, 'question': q['question'], 'top_k': args.top_k})
                route = result.get('route', 'unknown')
                if not trace['retrieval_calls'] and not trace['generation_attempted'] and result.get('question_type') in {'project_structure', 'test_inventory', 'python_inventory'}:
                    route = 'deterministic'
                for stage in ('selected', 'verified', 'prompt'):
                    chunks = trace[stage]
                    if stage == 'selected' and not trace['verification_count']:
                        chunks = trace['last_search']
                    if stage == 'prompt' and not trace['generation_attempted']:
                        chunks = []
                    if any(c.get('repository_name') != rid for c in chunks):
                        raise RuntimeError('Foreign evidence detected.')
                    row[stage] = stage_metrics(chunks, q)
                gold = set(q['gold_files'])
                row.update(route=route, question_type=result.get('question_type'),
                           retry_count=result.get('retry_count', 0),
                           verification_status=trace['verification_status'],
                           verification_count=trace['verification_count'],
                           evidence_summary=trace['evidence_summary'],
                           retrieval_calls=trace['retrieval_calls'],
                           candidate_file_recall=len(gold & trace['candidate_files']) / len(gold) if gold else None,
                           candidate_files=sorted(trace['candidate_files']),
                           generation_attempted=trace['generation_attempted'],
                           reranker_applied=trace['reranker_applied'],
                           reranker_failed=LocalReranker._failed,
                           adaptive_applied=trace['adaptive_applied'],
                           dependency_queries=trace['dependency_queries'],
                           retrieval_seconds=trace['retrieval_seconds'], rerank_seconds=trace['rerank_seconds'],
                           total_seconds=time.perf_counter()-started)
            except Exception as exc:
                row['error'] = type(exc).__name__ + ': ' + str(exc)
            rows.append(row)
            print('BENCHMARK', q['id'], row.get('verification_status'), 'generation gate:', row.get('generation_attempted'), 'error:', row.get('error', 'none'))
    packages = {}
    for package in ('chromadb', 'langgraph', 'sentence-transformers', 'torch', 'transformers'):
        try:
            packages[package] = version(package)
        except PackageNotFoundError:
            packages[package] = None
    app_hash = hashlib.sha256()
    for path in sorted((BACKEND / 'app').rglob('*.py')):
        app_hash.update(path.relative_to(BACKEND).as_posix().encode() + b'\0' + path.read_bytes() + b'\0')
    report = {'benchmark': data['benchmark'], 'archive_sha256': data['archive_sha256'], **snapshot,
              'questions_sha256': sha256_file(args.questions), 'app_source_sha256': app_hash.hexdigest(),
              'python': sys.version, 'packages': packages,
              'repo_id': rid, 'config': args.config, 'flags': flags, 'top_k': args.top_k,
              'mode': 'retrieval_only_actual_graph', 'gemini_calls': 0,
              'reranker_loaded': LocalReranker._model is not None, 'reranker_failed': LocalReranker._failed,
              'summary': summarize(rows), 'rows': rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as f:
        json.dump(report, f, indent=2, ensure_ascii=False, allow_nan=False)
    print('\n========== BENCHMARK SUMMARY ==========' )
    print(json.dumps(report['summary'], indent=2))
    print('Saved:', args.output)
    return int(bool(report['summary']['errors']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo-id')
    parser.add_argument('--questions', type=Path, default=DEFAULT_QUESTIONS)
    parser.add_argument('--config', choices=CONFIGS, default='baseline')
    parser.add_argument('--top-k', type=int, default=3, choices=range(1, 11))
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.questions = args.questions.resolve()
    args.output = args.output.resolve()
    if args.output.exists():
        parser.error('Output already exists. Choose a new filename to preserve earlier results.')
    return run(args)


if __name__ == '__main__':
    raise SystemExit(main())
