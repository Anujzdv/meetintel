# MeetIntel architecture

## Services and data flow

~~~mermaid
flowchart TB
  UI[Streamlit client] --> API[FastAPI]
  API --> AUTH[JWT and workspace RBAC]
  API --> SQL[(PostgreSQL or SQLite)]
  API --> CACHE[(Redis: rate windows, query IDs, queue wakeups)]
  API -->|authorized current SQL snapshot| AGENT[Bounded LangGraph]
  AGENT --> DENSE[Chroma ANN or exact SQL vector fallback]
  AGENT --> SPARSE[BM25]
  AGENT --> VERIFY[Quote and source verifier]
  VERIFY --> SQL
  API -->|transaction: meeting, job, index event| SQL
  SQL --> WORKER[Independent lease worker]
  WORKER --> AUDIO[FFmpeg, Whisper, optional Sarvam]
  WORKER --> EMBED[Multilingual embeddings]
  WORKER -->|version scoped upsert| DENSE
  WORKER --> SQL
~~~

## Ingestion, publication, and recovery

1. The API validates file extension, signature, size and tenant membership, writes to a server-generated path, hashes content within the workspace, and commits the meeting and SQL job.
2. The worker claims jobs with an atomic SQL lease and heartbeats. Redis/RQ is only a wake-up optimization; SQL remains durable and is swept for queued or expired work.
3. Transcription and segmentation create a new immutable version. A transaction writes stable segment IDs and an index outbox event.
4. The indexing worker embeds the segments and upserts them to the shared Chroma service. After the write succeeds, it stores vectors in SQL and atomically publishes the current version.
5. A failed new version leaves the preceding current version searchable. A failed first version remains hidden. Retry resumes from stable IDs.
6. Deletion hides the meeting and stored chat citations immediately, cancels active jobs, removes vectors, then deletes the SQL source record and uploaded file.

There is no distributed ACID transaction across SQL, Chroma and Redis. SQL is authoritative; search indexes and queue wakeups converge through retryable jobs. Readiness checks require configured dependencies; local mode intentionally uses SQL exact-vector search instead of Chroma.

## Query execution and security boundary

~~~mermaid
sequenceDiagram
  actor U as User
  participant A as API / RBAC
  participant D as SQL current version snapshot
  participant G as LangGraph
  participant R as Hybrid retrieval
  participant V as Citation verifier
  U->>A: authenticated question + optional conversation
  A->>D: authorize workspace and read current indexed segments
  A->>G: question, bounded history, authorized docs
  G->>R: 1 simple query or bounded complex queries
  R-->>G: dense + BM25 + RRF, optional rerank
  G->>V: proposed source IDs and exact excerpts
  V-->>G: only quotes that occur in authorized source segments
  G-->>A: answer, citations, trace and token estimates
  A->>D: recheck evidence visibility and persist user-owned conversation
  A-->>U: cited answer and execution metadata
~~~

No model chooses a workspace, user, SQL query or external tool. Documents are untrusted. The ordinary path has no model generation call. The optional Mistral path returns structured quoted claims, which are checked against actual authorized text before being shown. Matching decisions are review suggestions; explicit changes in negation or numbers flag possible contradictions. An editor links a new revision explicitly. Source endpoints recheck workspace membership and return the original indexed segment and version. Action completion and deadlines are set through optimistic-concurrency API updates that preserve history.

The current SQL snapshot and JSON embeddings are sufficient for a prototype; retrieval materializes all current workspace segments and computes exact dense similarity before combining rankings. This makes retrieval behavior easy to inspect but grows with workspace size. At larger corpora, move sparse retrieval into an indexed search service, add SQL pagination/partitioning and use workspace filters in ANN first. Keep auth checks and rehydrate IDs from the current authorized SQL snapshot.

## Data model and indexes

~~~mermaid
erDiagram
  USERS ||--o{ MEMBERSHIPS : joins
  WORKSPACES ||--o{ MEMBERSHIPS : authorizes
  WORKSPACES ||--o{ MEETINGS : owns
  MEETINGS ||--o{ TRANSCRIPT_VERSIONS : versions
  TRANSCRIPT_VERSIONS ||--o{ SEGMENTS : contains
  TRANSCRIPT_VERSIONS ||--o{ INDEX_EVENTS : publishes
  WORKSPACES ||--o{ DECISIONS : tracks
  DECISIONS ||--o{ DECISION_REVISIONS : records
  SEGMENTS ||--o{ DECISION_REVISIONS : evidences
  SEGMENTS ||--o{ ACTION_ITEMS : evidences
  ACTION_ITEMS ||--o{ ACTION_HISTORY : changes
  WORKSPACES ||--o{ CONVERSATIONS : contains
  CONVERSATIONS ||--o{ MESSAGES : stores
  MEETINGS ||--o{ JOBS : processes
  WORKSPACES ||--o{ AUDIT_EVENTS : audits
~~~

Alembic owns schema changes. Important indexes cover workspace/status meeting lists, workspace/content-hash idempotency, segment/version lookup, decision/action workspace lookup, job state plus availability, and conversation history. API list endpoints paginate meetings; query and intelligence currently load an entire workspace snapshot and need a paged/partitioned search strategy before large multi-tenant operation.

### Query shapes and indexes

The meeting list uses this SQL shape after checking membership:

~~~sql
SELECT * FROM meetings
WHERE workspace_id = :workspace AND status <> 'DELETING'
ORDER BY meeting_date DESC, id
LIMIT :limit OFFSET :offset;
~~~

The workspace prefix of `ix_meeting_workspace_status` narrows the scan. The
status predicate and date ordering may still require filtering and sorting.
For large workspaces, evaluate a composite index on workspace, date and ID
with `EXPLAIN (ANALYZE, BUFFERS)` on representative PostgreSQL data.

Workers find due jobs using state and availability, then claim a specific ID
with an atomic conditional update:

~~~sql
UPDATE jobs SET state = 'running', lease_token = :token,
  lease_until = :expiry, attempts = attempts + 1
WHERE id = :id AND attempts < :max_attempts
  AND ((state = 'queued' AND available_at <= :now)
    OR (state = 'running' AND lease_until < :now));
~~~

`ix_jobs_claim` supports the queued-job scan; the primary key supports the
claim. Expired leases may need a separate index at higher volume. PostgreSQL
query plans have not been measured in this environment.

## Scale and operations

Scale API replicas independently when HTTP concurrency or CPU-bound exact retrieval saturates; scale worker replicas when SQL job age rises; scale PostgreSQL when connection/transaction metrics saturate; scale Chroma when ANN latency or index memory becomes the bottleneck. Keep Redis private and optional for local mode. Keep Chroma private behind network-level controls; the Compose example does not expose it publicly.

For one VM, terminate HTTPS at a reverse proxy, restrict inbound traffic, replace the development DB password, use host-managed secrets, back up PostgreSQL and Chroma volumes, and test restores. A cloud option is private EC2 app/worker instances, S3 encrypted object storage with short-lived upload/download access, RDS PostgreSQL, private subnets, and a managed Redis-compatible service. The current code stores uploads on a shared local volume, so S3 is an explicit production migration; do not launch paid resources without review.

### Example AWS cost worksheet

For illustration, in US East (N. Virginia), using 730 hours per month and
on-demand example rates, two `t3.large` instances cost about $121.47/month
at $0.0832/hour each. An ALB costs about $16.43/month at $0.0225/hour before
capacity charges; 100 GB of S3 Standard costs about $2.30/month at
$0.023/GB-month. The partial subtotal is $140.20/month. These instances are
an initial sizing hypothesis; measure transcription and embedding load first.

Add RDS compute, storage and backups, Redis, EC2 disks, load balancer capacity,
network transfer, public IPv4 or NAT, monitoring, and optional provider usage.
Price these for the chosen region and availability requirements in the AWS
calculator. Multi-AZ, sustained CPU credits and model downloads can increase
costs. No resources were provisioned. Rates are illustrative and can change.
Sources: [EC2 instance examples](https://docs.aws.amazon.com/prescriptive-guidance/latest/optimize-costs-microsoft-workloads/right-size-selection.html),
[ALB pricing](https://aws.amazon.com/elasticloadbalancing/pricing/),
[S3 pricing](https://aws.amazon.com/s3/pricing/),
[RDS PostgreSQL pricing](https://aws.amazon.com/rds/postgresql/pricing/).

## Measured tradeoffs

See [benchmark_report.md](../evaluation/reports/benchmark_report.md) for the exact fixture, split, model revisions, hardware, commands, and limitations. Current 100 segment results do not establish 100,000 segment API performance; Chroma scaling is benchmarked using separate synthetic vectors. LLM answer correctness, live ASR quality, provider cost, deployment uptime, and real users are not measured.

## Ingestion sequence

~~~mermaid
sequenceDiagram
  actor U as Editor
  participant A as API
  participant D as SQL
  participant W as Worker
  participant C as Chroma
  U->>A: Upload transcript or recording
  A->>A: Validate, hash within workspace, save file
  A->>D: Commit meeting and queued job
  A-->>U: Meeting and job IDs
  W->>D: Claim lease and heartbeat
  W->>W: Transcribe and split
  W->>D: Commit immutable version, segments and index event
  W->>C: Upsert by stable segment ID
  W->>D: Commit vectors and publish current version
~~~

## Agent state

~~~mermaid
stateDiagram-v2
  [*] --> Route
  Route --> Retrieve
  Retrieve --> Assess: up to three tool calls
  Assess --> Generate: optional single corrective search
  Generate --> Verify: check source IDs and quotes
  Verify --> [*]: cited answer or insufficient evidence
~~~

The graph bounds routing, searches and output. The optional provider returns quoted claims; verification checks exact text, not whether a quote entails the answer. Conversations are user scoped and only the last user question supplies bounded follow-up context.

## Authorization

~~~mermaid
flowchart LR
  T[Bearer token] --> J[Validate signature, audience and expiry]
  J --> U[Load active user]
  U --> M[Load current membership]
  M --> R[Check role and workspace object]
  R --> S[Read current SQL evidence]
  S --> G[Run read only graph tools]
  G --> V[Verify citations and recheck access]
  V --> O[Persist user conversation]
~~~

## Index publication and failure recovery

~~~mermaid
flowchart TD
  Q[Queued SQL job] --> L[Acquire lease]
  L --> P[Process or index]
  P -->|success| E[Publish version after vector write]
  P -->|transient failure| B[Retry with bounded delay]
  B --> Q
  P -->|permanent or exhausted| F[Failed job for review]
  L -->|lease expired| Q
  F -->|manual retry| Q
  E --> V[Current SQL version visible]
~~~

Redis wakes workers through RQ; SQL job leases and the outbox remain authoritative if a wakeup is lost. A retry may repeat a Chroma upsert. Failed versions remain unpublished. Deletion hides evidence before background cleanup.

## Cache invalidation

~~~mermaid
flowchart LR
  A[Authorize and load current versions] --> K[Hash user, workspace, versions, models, query and mode]
  K --> H{Redis hit?}
  H -->|yes| V[Rehydrate IDs from authorized SQL snapshot]
  H -->|no or invalid| S[Search and cache IDs for 60 seconds]
  S --> V
~~~

Version changes produce new keys. Access is checked before cache lookup and again before persisting answers. Redis failure falls back to search. Concurrent misses can still duplicate work across processes.

## Deployment

~~~mermaid
flowchart TB
  B[Browser] --> U[Streamlit]
  U --> A[FastAPI replicas]
  A --> P[(PostgreSQL)]
  A --> R[(Redis)]
  A --> C[(Private Chroma)]
  W[Worker replicas] --> P
  W --> R
  W --> C
  W --> F[(Shared uploads and model cache)]
  A --> F
~~~

## SQL access paths

* Meeting lists filter by workspace and status; the composite meeting index limits tenant scans. The unique workspace/content hash constraint protects duplicate uploads.
* Workers filter by job state and availability; the composite claim index supports that scan. Lease expiry is checked separately.
* Segment lookup joins through indexed transcript version IDs and unique version/position pairs. Current versions are selected through the meeting pointer; this pointer is maintained in the publication transaction.
* Conversation reads check workspace and creator and use the conversation/message index. Review queries currently materialize workspace history; partition and paginate before large deployments.

Use EXPLAIN on the deployed PostgreSQL workload to validate plans; only SQLite was exercised locally.
