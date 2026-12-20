# MeetIntel

MeetIntel turns meeting recordings and transcripts into searchable workspace history. Teams can find the evidence behind decisions, track commitments and review what changed across meetings.

## Architecture

| Component | Implementation |
| --- | --- |
| Interface | Streamlit dashboard, uploads, cross-meeting questions and workspace administration |
| API | FastAPI with workspace roles, authenticated source access and rate limits |
| Persistence | PostgreSQL in Docker Compose and SQLite for local development |
| Background processing | SQL jobs with leases and retries, with Redis/RQ wakeups in Compose |
| Transcription | FFmpeg and local Whisper for English, with optional Sarvam for Hinglish |
| Search | Multilingual MiniLM embeddings and BM25 combined by reciprocal rank fusion |
| Reranking | Multilingual mMARCO cross-encoder on complex queries |
| Question answering | Bounded LangGraph workflow with verified transcript excerpts and optional Mistral |
| Observability | Readiness checks, Prometheus metrics and optional OpenTelemetry |

The worker transcribes recordings, splits the text, extracts decision and action records, and publishes searchable transcript versions. The default extractor recognizes explicit `Decision:` and `Action:` annotations. Optional Mistral extraction can propose records from free-form text. Users confirm decision links and update commitment status. Whisper provides transcription and speaker attribution requires labeled source text.

## Run with Docker Compose

From the repository root, with Docker Compose and Python 3.11 available:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install python-dotenv
python -m meetintel init-dev
docker compose --env-file .meetintel.env up --build --wait
```

For an existing `.meetintel.env`, keep the current signing keys and set `POSTGRES_PASSWORD` to a URL-safe password. If a PostgreSQL volume already exists, use its existing password or rotate the database credential before changing the file.

Open the [workspace](http://127.0.0.1:8501), create an account and load fictional meetings under **Add meeting → Try a fictional sample**. Then open **Ask** to run hybrid retrieval and inspect its source excerpts. The [API reference](http://127.0.0.1:8000/docs) is available on the host. The first upload and query can download the models. Text processing and English transcription work without a paid API key. The full app accepts uploads up to 50 MiB and recordings up to 60 minutes.

For a laptop run without Docker, use Python 3.11 and install FFmpeg for audio:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-platform.txt
python -m meetintel init-dev
python -m alembic upgrade head
```

Start each command in its own terminal with the same virtual environment active.

| Service | Command |
| --- | --- |
| API | `uvicorn meetintel.api:app --host 127.0.0.1 --port 8000 --no-access-log` |
| Worker | `python -m meetintel.worker` |
| UI | `streamlit run meetintel_ui.py --server.address 127.0.0.1` |

## Deployment and validation

Compose starts PostgreSQL, Redis, migrations, the API, an independent worker and the UI. PostgreSQL and Redis have no published ports. App ports bind to localhost for an HTTPS reverse proxy or private access. The default vector path scores SQL-backed embeddings directly. The API and worker also support an operator-provided private Chroma endpoint. See the deployment and data-handling notes before operating the app with real meeting data. [Architecture](docs/ARCHITECTURE.md) · [Security](docs/SECURITY.md) · [Configuration](.meetintel.env.example)

```bash
python -m pip install -r requirements-dev.txt
python -m pytest tests
node --test tests/demo-search.test.mjs
```

CI exercises a disposable Compose stack over HTTP, covering migration readiness, uploads, worker publication, extraction, cited search, tenant access and deletion. The retrieval benchmark uses synthetic meetings. Hybrid search reached 92.13% Recall@5 on 72 answerable held-out questions. Reranking improved MRR@10 from 0.859 to 0.886 and increased latency. Real speech accuracy, semantic faithfulness and production capacity remain unmeasured. [Benchmark and limitations](evaluation/reports/benchmark_report.md)

The optional public preview uses keyword search and browser transcription on sample data. [Open the preview](https://meetintel-demo-anuj.newoatmeal7.chatgpt.site/)
