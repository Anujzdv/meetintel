# Resume metrics

Use the following bullets with the stated scope. The reports use fictional
data and local hardware; none represents production traffic.

## AI / GenAI Engineer

**MeetIntel — Agentic Meeting Intelligence and Decision Tracking Platform**

* Built a bounded LangGraph workflow for cross meeting retrieval and cited answers, evaluated on 80 held out questions from a 200 question synthetic fixture.
* Raised Recall at 5 from 89.35% to 92.13% by combining multilingual dense retrieval and BM25 with reciprocal rank fusion on 72 answerable held out questions.
* Improved MRR at 10 from 0.859 to 0.886 with a cross encoder, measuring the latency tradeoff at 94 ms versus 9 ms P95 for hybrid retrieval.
* Implemented evidence backed decision and action extraction; explicit annotations achieved F1 1.0 on 8 actions and 6 decisions in a 24 case fixture.

## Software / Backend Engineer

**MeetIntel — Meeting Intelligence Platform**

* Built a FastAPI and SQL backend with leased background jobs, idempotent indexing and a private Chroma service; verified upload, publication, cited query and tenant isolation over local HTTP.
* Exercised 10, 25 and 50 concurrent synthetic API requests against 1,000 SQLite segments; all 85 succeeded, with P95 rising to 13.6 seconds at 50.
* Implemented workspace RBAC, signed tokens and scoped retrieval; 16 of 16 adversarial cross tenant attempts were blocked in an extractive test.
* Configured pytest and security checks in GitHub Actions; 158 local tests passed with 87.0% core line coverage and one opt-in provider test skipped.

## Evidence and interview notes

| Achievement | Evidence and reproduction | Explanation and limit |
| --- | --- | --- |
| Graph and dataset | [Agent](../meetintel/agent.py), [benchmark](../evaluation/reports/benchmark.json); run python -m evaluation.isolated benchmark | Route simple questions to hybrid search; complex queries get bounded additional searches. The agent did not meet the strict evidence success target. |
| Hybrid recall | [Retrieval](../meetintel/retrieval.py), [ablation](../evaluation/reports/ablation_study.csv); run python -m evaluation.isolated benchmark | Compare dense and hybrid on the same model and 72 answerable questions. The older system reached 93.06% with different chunks and a different encoder. |
| Reranking | [Retrieval](../meetintel/retrieval.py), [metrics](../evaluation/reports/retrieval_metrics.csv); run python -m evaluation.isolated benchmark | Cross encoding improves ranking but lowers Recall at 5 to 90.51% and costs CPU. Timings are local. |
| Structured extraction | [Knowledge](../meetintel/knowledge.py), [structure results](../evaluation/reports/structure_metrics.json); run python -m evaluation.structure | The fixture uses explicit prefixes. It does not measure free form extraction or live model quality. |
| Backend workflow | [Worker](../meetintel/worker.py), [API](../meetintel/api.py), [smoke results](../evaluation/reports/deployment_checks.json); run python -m evaluation.smoke against a disposable local stack | SQL leases and version publication protect against partial indexing. The smoke used SQLite and a real local Chroma server; Compose startup was not verified. |
| Concurrency | [Load results](../evaluation/reports/load_test_results.json); run python -m evaluation.isolated load | One request per virtual user, hash encoder, no live providers. The burst is not sustained production capacity. |
| Isolation | [Security](../meetintel/security.py), [security results](../evaluation/reports/security_results.json); run python -m evaluation.security | Server checks membership and rehydrates authorized source IDs. The 16 attempts do not measure live prompt injection resistance. |
| Test automation | [Test summary](../evaluation/reports/test_summary.json), [CI](../.github/workflows/ci.yml); run the pytest command in the benchmark report | Line and branch coverage are reported separately. Live provider tests are opt in. Dependency findings and deployment limits are in the security review. |

The [benchmark report](../evaluation/reports/benchmark_report.md) records model
revisions, hardware, source commits, baseline differences and limitations.
Answer correctness and semantic faithfulness are not measured; exact quote
matching cannot establish either. Do not claim the proposed 95% faithfulness
or 25% token reduction targets.
