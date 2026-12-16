# Engineering decisions

| Decision | Reason | Alternative and tradeoff |
| --- | --- | --- |
| Modular monolith with FastAPI and Streamlit | One API boundary supports the existing UI and independent workers. | Microservices add network and deployment overhead. Split ingestion and query services only when ownership or scaling warrants it. |
| PostgreSQL source of truth, SQLite locally | Transactions protect publication, history and membership. SQLite makes a laptop demo possible. | SQLite has limited write concurrency. PostgreSQL pooling and query plans require a real deployment test. |
| SQL leases plus Redis/RQ wakeups | Durable job state survives a lost queue notification; leases allow recovery. | A broker alone cannot atomically commit business data and enqueue. SQL polling adds delay and contention. Redis failure closes rate limiting. |
| Separate Chroma server | API and workers share an index without sharing an embedded SQLite directory. | The service adds an operational and security dependency. Keep it private and review its image advisories. SQL exact search remains available when Chroma fails. |
| Stable versions and SQL index events | Publish only after vector writes; retries can repeat a stable upsert. | Distributed transactions across SQL and Chroma are unavailable. Reconciliation and deletion can lag. |
| Dense + BM25 with reciprocal rank fusion | Dense retrieval captures paraphrases; lexical retrieval finds identifiers. The heldout comparison measures the gain on the same encoder. | Dense alone is faster on this fixture. Parent expansion reads more text; sparse search currently materializes a workspace. |
| Optional cross encoder | Improves ranking on the measured fixture at additional CPU cost. | A larger model or reranking every query increases latency. The graph uses it for complex queries. |
| LangGraph with bounded read tools | Explicit route, retrieval, assessment and quote verification make execution inspectable. | A single retrieval step is cheaper for simple questions; full agent execution did not improve strict success enough in the current evaluation. No arbitrary tool execution. |
| Extractive default, optional Mistral | A local demo can return source quotes without credentials or provider charges. | Extractive results can be incomplete. Optional generated claims are restricted to exact quotes and require separate live evaluation. |
| Conservative memory updates | Preserve original segments and record manual action changes and linked decisions. | Similarity suggests possible revisions and deadline changes. Explicit negation and changed numeric values flag possible contradictions for human review; these rules cannot prove a contradiction or completion. |
| Argon2, short JWTs and current membership | Password hashing and server-side role checks protect workspace objects. | JWTs remain valid until expiry, but account and membership are rechecked. Enterprise identity and key rotation are future deployment work. |
| Immutable model revisions and bounded caches | Stored vectors and caches cannot silently mix model versions. Redis stores IDs, not full text. | Model upgrades require reindexing. Local caches are small; multi-process cache stampedes remain possible. |
| Compose on one VM | Reproducible service topology with persistent volumes and private data services. | Kubernetes is unnecessary at this scale. VM storage needs backups; AWS S3 integration is a future migration. |

## Scaling and cost

Start with one API, one worker and private data services. Scale workers on queue
age and transcription throughput; scale API replicas on latency and CPU.
Workspace snapshots and BM25 construction are still in process. Partition and
paginate retrieval before claiming large workspace capacity. Monitor database
connections and vector memory separately.

For AWS, use private EC2 instances for API and workers, RDS PostgreSQL, S3 for
encrypted recordings after implementing the storage adapter, private Redis and
an HTTPS load balancer. Budget for instance hours, storage and backups, data
transfer, model downloads and optional provider tokens. Prices depend on region
and usage; no cloud resources were created or priced as a production deployment.
