# Implementation progress

## Phase 1: Baseline and fixtures

* Preserved the original app and measured its dense retrieval against the
  synthetic corpus. Recorded the source commit, chunking and environment in
  [baseline.json](../evaluation/reports/baseline.json).
* Authored 200 questions with stable evidence IDs and a project based split.
  Original generation quality and live speech quality were not measured.

## Phase 2: Platform and memory

* Added the API, Streamlit client, workspace roles, SQL migrations, durable
  jobs, versioned indexing, citations and bounded LangGraph queries.
* Added decision links, action history and review suggestions for changed
  deadlines, recurring blockers and possible contradictions. Automated
  extraction defaults to explicit annotations; optional provider output must
  quote source text. Human review confirms revisions and status.
* Exercised ingestion, isolation, queries, cancellation and recovery in pytest.
  A local HTTP smoke test used real embeddings and a separate Chroma server.

## Phase 3: Evaluation

* Ran retrieval ablations, agent and extraction checks, synthetic load tests
  and security boundary cases. See the
  [benchmark report](../evaluation/reports/benchmark_report.md).
* Hybrid Recall at 5 reached 92.13% on 72 answerable held out questions.
  The original baseline reached 93.06% with different chunking and encoder.
* Strict agent evidence success was 11.25%. Abstention recall was zero;
  context reduction was 7.33%. These targets remain open.

## Phase 4: Operations and deployment

* Added Compose, health checks, structured logs, a local metrics dashboard,
  optional OTLP request tracing, CI and scanner reports.
* Validated Compose configuration and local SQLite plus Chroma HTTP startup.
  The Docker daemon was unavailable, so container startup, PostgreSQL and
  Redis integration remain unverified.
* Review [security findings](SECURITY.md) before any public deployment.
  The Chroma server advisory is a deployment gate.

## Current verification

See [test_summary.json](../evaluation/reports/test_summary.json) for the latest
case counts and coverage, and [resume metrics](RESUME_METRICS.md) for
defensible descriptions. Live provider checks are opt in and were not run.
