# MeetIntel — Meeting Intelligence & Decision Tracking

MeetIntel turns meeting recordings and transcripts into a searchable workspace. Find decisions across meetings, track owners and deadlines, and open the transcript excerpts behind each answer.

[Try the free live demo](https://meetintel-demo-anuj.newoatmeal7.chatgpt.site). Explore the fictional meetings or use **Add meeting** to transcribe an English recording, paste a transcript, or save a meeting link. Search and transcription run in your browser without an account or API key. Recordings must be browser-decodable and at most 25 MB and 15 minutes. Direct recording URLs must permit cross-origin access. Live meeting rooms and protected pages can be saved as links, with a pasted transcript for searching. Additions last until refresh. The full application adds persistent workspaces, background processing, and hybrid search.

For an interview, choose a scenario under **Try a sample** and select **Run sample**. The flow shows the browser loading sources, parsing the question, retrieving evidence, and linking citations. The percentage counts completed stages. Open **How this maps to the full backend** to explain the equivalent FastAPI, worker, and LangGraph workflow. Use the theme picker for System, Light, or Night mode.

## Workflow

The diagram shows the full MeetIntel application.

~~~mermaid
flowchart LR
    subgraph Ingest["Process a meeting"]
        A["Upload a recording or transcript"] --> B["FastAPI queues a job"]
        B --> C["Worker transcribes audio and splits text into excerpts"]
        C --> D["Store the transcript and extract decision and action records"]
        D --> E["Index excerpts and publish the transcript version"]
    end
    subgraph Ask["Ask across meetings"]
        F["Ask a question in Streamlit"] --> G["LangGraph runs keyword and semantic search"]
        G --> H["Rank results and verify source quotes"]
        H --> I["Return an answer with transcript citations"]
    end
    E --> G
~~~

FastAPI checks workspace access before accepting uploads or answering questions. The worker retries failed jobs and publishes a new transcript version after indexing succeeds. Retrieval combines dense embeddings with BM25 and can rerank results or run an additional search on complex questions. Decision and action records keep their original sources. Possible changes and contradictions are flagged for review.

## What changed from the original AI Meeting Assistant

| Area | Original AI Meeting Assistant | MeetIntel |
| --- | --- | --- |
| Main purpose | Summarize a recording and ask questions about its transcript | Search across meetings and track decisions and commitments |
| Search | Vector search over a single meeting | Workspace search combining keywords and meaning, with optional reranking |
| Decisions | Key decisions appeared in meeting notes | Persistent decision history with source excerpts and possible contradictions flagged for review |
| Follow-ups | Action items appeared in the summary | Owners, deadlines, and status history are stored in the workspace |
| Processing | The Streamlit app coordinated analysis | FastAPI accepts uploads and an independent worker processes retryable jobs |
| Access | Single-user Streamlit workflow | Separate workspaces with viewer, editor, and admin roles |

The [legacy Streamlit demo and screenshots](docs/legacy-run.md) are kept for reference.

## Live demo screenshots

**Workspace overview**

![MeetIntel live demo with meeting search, the decision timeline, and commitments](docs/screenshots/meetintel-live-overview.jpg)

**Interview sample and processing progress**

![Completed sample workflow with four stages, 100 percent progress, and the full backend explanation](docs/screenshots/meetintel-live-workflow.jpg)

### Add meeting

**Audio file (WAV)**

![MeetIntel Add meeting form with a WAV recording selected](docs/screenshots/meetintel-add-meeting-audio.jpg)

**Video file (MP4)**

![MeetIntel Add meeting form with an MP4 recording selected](docs/screenshots/meetintel-add-meeting-video.jpg)

**Meeting link with a pasted transcript**

![MeetIntel Add meeting form with a sample meeting URL and transcript](docs/screenshots/meetintel-add-meeting-link.jpg)

## Run the full application locally

Use Python 3.11. FFmpeg is required for audio and video files. Text uploads and excerpt-based answers work without provider keys. The first search or indexing run may download the embedding model.

~~~bash
python3.11 -m venv .venv-meetintel
source .venv-meetintel/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-platform.txt
python -m meetintel init-dev
python -m alembic upgrade head
~~~

Activate the same virtual environment in each terminal, then start the services from the repository root.

| Service | Command |
| --- | --- |
| API | `uvicorn meetintel.api:app --host 127.0.0.1 --port 8000 --no-access-log` |
| Worker | `python -m meetintel.worker` |
| UI | `streamlit run meetintel_ui.py --server.address 127.0.0.1` |

Open [the local workspace](http://127.0.0.1:8501), create a workspace, then select **Add meeting → Try a fictional sample → Add sample meetings**. When the jobs finish, open **Dashboard** or **Ask**.

### Runtime options

- **Local storage.** SQLite and exact vector search are the defaults. The [Compose stack](compose.yaml) adds PostgreSQL, Redis, and a private Chroma server.
- **Transcription.** English audio uses local Whisper. Hinglish audio uses Sarvam and requires `SARVAM_API_KEY`.
- **Model options.** Excerpt-based answers are the default. Mistral generation is opt-in and requires `MISTRAL_API_KEY`. Set `MEETINTEL_EXTRACT_WITH_MODEL=1` to enable model-based extraction from transcripts. The default extractor reads explicit decision and action annotations.
- **Settings.** Use the ignored `.meetintel.env` file for local configuration. The [example file](.meetintel.env.example) lists available settings. Keep provider keys and signing secrets out of Git.

### Docker Compose and operations

After creating `.meetintel.env` with `python -m meetintel init-dev`, run `docker compose up --build` and open the UI on port 8501. The Compose configuration was validated locally. Container startup and PostgreSQL and Redis integration remain unverified. Resolve the Chroma advisory in the [security review](docs/SECURITY.md) before exposing a deployment.

For local metrics, run `streamlit run meetintel_ops.py --server.address 127.0.0.1 --server.port 8502`. The metrics endpoint uses a separate operator token. The [architecture guide](docs/ARCHITECTURE.md) covers storage, index publication, retries, and deployment. For optional tracing, install `requirements-otel.txt` and configure `MEETINTEL_OTEL_ENDPOINT`.

## Evaluation and engineering notes

The [benchmark report](evaluation/reports/benchmark_report.md) covers the original baseline, retrieval experiments, and synthetic load runs. The documented regression run passed 158 tests and skipped one optional live provider check. See the [test summary](evaluation/reports/test_summary.json) and [security review](docs/SECURITY.md) for scope and limitations.

Install `requirements-dev.txt` in the platform environment and run `python -m pytest tests`. GitHub Actions is configured to run lint, tests, security scans, and an image build. The isolated baseline and Chroma benchmarks use a separate environment with `requirements-evaluation.txt`. Reproduction commands are in the benchmark report.

See the [engineering decisions](docs/DECISIONS.md), [implementation progress](docs/PROGRESS.md), and [résumé metrics](docs/RESUME_METRICS.md).
