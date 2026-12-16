# MeetIntel benchmark report

## Scope and reproduction

All figures below are from local synthetic runs, not production traffic. The
[benchmark metadata](benchmark.json) records commit
082350815e915c2afb7e9e0d0fc965b927593157; the
[load report](load_test_results.json) records
9576bbab30f77b33c463857a13a082f319b94787. The
[baseline](baseline.json) records the original source commit
8ff7cdb1990724837b3b0fb3bbbdc6ebabca7969. Later code pins the same model
revisions used for these runs.

Host: macOS 15.5 ARM64, Python 3.11.15, 10 logical CPUs. CPU brand and total
RAM were unavailable to the sandbox. Peak resident memory was about 1.67 GB
for the retrieval benchmark and 1.27 GB for the load run, using macOS native
byte units. These are process peaks, not deployment memory requirements.

Use a separate evaluation environment with requirements-evaluation.txt and
the CPU PyTorch installation described in the README. The first run downloads
models. The commands may overwrite the corresponding report files.

~~~bash
python -m evaluation.isolated baseline
python -m evaluation.isolated benchmark
python -m evaluation.isolated load
python -m evaluation.security
python -m evaluation.structure
python -m pytest tests --cov=meetintel --cov-branch --cov-report=json:evaluation/reports/coverage.json --junitxml=evaluation/reports/junit.xml
python -m evaluation.test_report
~~~

## Dataset and method

The fixture contains 100 source segments in 20 fictional meetings and 200
questions. Projects A–F supply 120 development questions; G–J supply 80 held
out, of which 72 have labeled evidence and eight are unanswerable. Stable
segment IDs allow comparisons across chunking schemes. The dataset includes
30 multilingual questions in Hindi transliteration, French and Spanish, against
English source text. It is a small authored fixture, not a multilingual speech
benchmark. The fixture hash and exact model revisions are in benchmark.json.

Recall at K is the fraction of labeled segments covered by the first K results.
Precision at K counts new relevant ranked results divided by K. MRR at 10 is
the reciprocal rank of the first new relevant result; nDCG at 10 discounts
binary gains by rank and divides by ideal gain. Repeated source segments earn
no additional gain. Ranking scores average the 72 answerable queries;
latencies include all 80. Latency is local in process, with no provider calls.
P95 is the nearest ranked percentile. Context tokens are a Unicode word and
punctuation estimate, not a provider tokenizer.

The embedding model is multilingual MiniLM L12 at revision
e8f8c211226b894fcb81acc59f3b34ba3efd5f42; the cross encoder is
mmarco-mMiniLMv2-L12-H384-v1 at revision
1427fd652930e4ba29e8149678df786c240d8825. Sentence Transformers 6.3.0
and Chroma 1.5.9 were used in the evaluation environment.

## Retrieval and ablation

| Strategy | Recall at 5 | MRR at 10 | nDCG at 10 | P95 ms |
| --- | ---: | ---: | ---: | ---: |
| Original dense pipeline | 93.06% | 0.776 | 0.713 | 6.33 |
| New dense | 89.35% | 0.828 | 0.828 | 9.56 |
| BM25 | 83.10% | 0.773 | 0.769 | 8.71 |
| Hybrid RRF | 92.13% | 0.859 | 0.860 | 9.11 |
| Hybrid + rerank | 90.51% | 0.886 | 0.875 | 94.31 |
| Diversity selection | 92.13% | 0.859 | 0.860 | 51.16 |
| Multi query | 92.13% | 0.859 | 0.860 | 9.71 |
| Parent and child | 94.68% | 0.896 | 0.876 | 9.64 |
| Corrective search | 92.13% | 0.859 | 0.860 | 9.59 |

Full K values, precision, context estimates and rerank timings are in
[retrieval_metrics.csv](retrieval_metrics.csv) and
[ablation_study.csv](ablation_study.csv). Hybrid adds 2.78 percentage points
of Recall at 5 over the new dense model. Reranking improves MRR but reduces
Recall at 5 by 1.62 points and adds CPU time. Parent expansion includes adjacent
segments and therefore consumes more context; its score is not a free gain.
Multi query and corrective variants did not improve Recall at 5 here.

The original baseline uses all-MiniLM-L6-v2, 500 character chunks and
50 character overlap. The unchanged index builder ran on concatenated synthetic
meetings, and returned chunks were mapped to overlapping source IDs. Its
different encoder and chunking make this a system comparison, not a controlled
component ablation. The new hybrid score is 0.93 points below the original
Recall at 5; the ranking scores use different chunk units. Original mean top
four context was 353.23 estimated tokens. Original test count was zero tracked
tests; coverage and generation quality were not measured.

ANN recall is distinct from semantic recall: on 20 queries against 100
segments, Chroma matched exact cosine top 10 with mean recall 1.0. The
80 token context experiment reduced tokens by 7.33% on average with zero
measured evidence recall loss on answerable cases. It missed the 25% target;
the short segments left little to remove.

## Agent and structured extraction

On 80 held out questions, the adaptive extractive graph made 1.175 tool calls
per query versus 2.05 for always advanced execution. P95 was 198.34 ms versus
192.28 ms. Strict evidence set success was 11.25% versus 20.00%; adaptive
route accuracy against the fixture categories was 76.25%. No model calls were
made. The adaptive flow reduced calls but did not establish a speed or quality
gain. Corrective search ran for 1.25% of adaptive queries.

Citation relevance precision was 39.27%; all returned excerpts matched source
text exactly. Exact quotation is not semantic faithfulness. Abstention
accuracy was 90%, but precision and recall were zero: none of the eight
unanswerable questions were correctly declined. The class imbalance makes
accuracy misleading. The graph needs better evidence sufficiency checks.
Answer correctness, semantic claim faithfulness, citation completeness,
hallucination rate, independent answer relevance, live provider cost and
provider latency are NOT MEASURED. There is no independent answer annotation
or live judge. Tool argument accuracy and recovery rate are NOT MEASURED as
aggregate metrics; failure paths have regression tests.

[structure_metrics.json](structure_metrics.json) covers 24 labeled cases:
eight actions, six decisions and two blockers. Explicit prefix parsing
achieved precision, recall and F1 of 1.0 for each category; action owner and
date matched 8 of 8. These results apply to explicitly marked text only.
Free form extraction and speech transcription quality are NOT MEASURED.

## Load and resource experiments

The API experiment uses local ASGI, SQLite and a deterministic hash encoder,
with 1,000 SQL segments. Each virtual user sends one query concurrently.
It is a short burst, not a sustained workload. No live LLM, Redis or
PostgreSQL is involved.

| Concurrent users | Success | Requests/s | P50 ms | P95 ms | P99 ms |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 100% | 4.59 | 2059 | 2177 | 2177 |
| 25 | 100% | 4.01 | 5858 | 6223 | 6228 |
| 50 | 100% | 3.65 | 10109 | 13638 | 13653 |

CPU use was 3.41–3.58 core equivalents. The 50 user latency exceeds the
simple Q&A target; workspace materialization and CPU contention are bottlenecks.
Real provider Q&A latency is NOT MEASURED.

Separate Chroma 1.5.9 in-process tests used 64 dimensional random vectors
and 20 queries per size. Recall is overlap with exact cosine top 10.

| Vectors | Index bytes | Build seconds | ANN recall at 10 | P95 ms |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 1,122,764 | 0.04 | 1.00 | 0.26 |
| 10,000 | 6,200,112 | 0.54 | 1.00 | 0.41 |
| 100,000 | 57,537,320 | 11.54 | 0.915 | 1.24 |

These vectors are smaller than the model embeddings and exclude transcript
metadata. This does not establish 100,000 segment API throughput.

Embedding batches of 16, 32 and 64 processed 300 texts each at 642, 728 and
783 texts/s respectively. Ten tiny synthetic meetings completed at 242/s
with queue wait P95 22.85 ms using the hash encoder. A Redis stub returned
19 hits in 20 repeated queries: miss 39.02 ms, hit median 0.036 ms. Network
Redis latency and cache memory were NOT MEASURED. See the load JSON for
durations, percentiles and workload details.

## Security and acceptance

The [security fixture](security_results.json) blocked 16 of 16 defined
cross-tenant attempts in extractive mode. It does not establish resistance
to live model prompt injection. [Security review](../../docs/SECURITY.md)
records scanner findings and deployment gates.

The [test summary](test_summary.json) includes collected, passed, skipped and
failed cases, line and branch coverage and category definitions. The final
local run passed 158 tests, including 46 security cases and 10 in-process
end-to-end cases; one live provider test was skipped. Core line coverage was
87.05% and branch coverage was 74.79%. The live
provider test is skipped unless explicitly enabled. A
[local HTTP smoke check](deployment_checks.json) exercised a real Chroma
server, worker, embeddings, API and tenant check with synthetic text.
The [OTLP smoke check](otel_checks.json) exported one request span to a
loopback receiver and checked that query data was absent.
Docker Compose configuration validated, but the daemon was unavailable:
PostgreSQL, Redis, container startup and public deployment remain unverified.
