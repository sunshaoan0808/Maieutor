<div align="center">

**English** · [中文](README.md)

<img src="frontend/public/favicon.svg" alt="Maieutor logo" width="68" />

# Maieutor · 启问

**Learn how to learn.** · *不替你学，教你会学*

**An open-source, self-hosted AI learning coach (formerly Mnemox) uniting private hybrid RAG, Socratic coaching, Feynman checks, adaptive roadmaps, Pomodoro focus, FSRS flashcards, and a Knowledge Nebula.**

[![License: MIT](https://img.shields.io/badge/License-MIT-2f6f4e.svg)](LICENSE)
[![Docker](https://img.shields.io/badge/Docker-GHCR%20Prebuilt-2496ed.svg)](#self-host-in-5-minutes)
[![Backend](https://img.shields.io/badge/Backend-FastAPI%20%2B%20SQLAlchemy%202-009688.svg)](#architecture--tech-stack)
[![Frontend](https://img.shields.io/badge/Frontend-React%2018%20%2B%20TypeScript-3178c6.svg)](#architecture--tech-stack)

[Live Demo](https://maieutor.com) · [Windows Desktop (.exe)](https://github.com/wlohf/Maieutor/releases/latest) · [Features & Screenshots](#features--screenshots) · [Architecture](#architecture--tech-stack) · [Self-Host](#self-host-in-5-minutes) · [Docs](docs/README.md)

<br />

<img src="docs/assets/maieutor-landing.png" alt="Maieutor landing page and four-act learning loop showcase" width="96%" />

</div>

---

## Why Maieutor?

Generic AI chats hand out fluent answers that easily create an **illusion of competence**. Maieutor encodes evidence-based cognitive science directly into its product interactions and data loop:

- **Questions before ready-made answers:** built-in Socratic coaching (`/socratic`), Feynman plain-language checks (`/feynman`), and progressive quizzes (`/quiz`) expose conceptual gaps first, then confirm mastery only through independent answers and delayed retests.
- **Traceable suggestions, confirm-before-write:** every daily recommendation links back to your real materials, mistakes, focus logs, and review records; notes, tasks, wrong questions, flashcards, and roadmap edits are always **drafted first and saved only after your confirmation**.
- **Side clarification threads keep the main flow clean:** highlight any unfamiliar term in chat or source reading to open an isolated side clarification drawer; a fast model distills the blind spot and sends it straight to your FSRS flashcard inbox.
- **Cross-tool learning middle layer with full ownership:** connect **ChatGPT via MCP / OAuth**, schedule **Obsidian** sync, or run locally with **Ollama / LM Studio**. Licensed under MIT, all data lives strictly in your own database and volumes.

---

## Features & Screenshots

> All screenshots below are captured from an isolated demo environment populated with synthetic multi-domain study data (zero real learner data). Maieutor supports **Warm Paper** and **Dark Ink** themes along with bilingual Chinese/English UI.

### 1. AI Learning Coach, Built-in Skills, Mindmap Canvas & Side-Thread Clarifications

- **10+ Built-in Learning Skills & Custom Import:** type `/` to invoke `/mindmap`, `/diagram`, `/deepread`, `/socratic`, `/feynman`, `/compare`, `/quiz`, `/roadmap`, `/review`, and `/plan`, or drag-and-drop local `.md/.json` custom Skills.
- **Interactive Visual Rendering:** native interactive Mindmap Canvas (zoom, layout switching, SVG export, save to notes), Mermaid diagrams, and sandboxed HTML/SVG visual cards.
- **Mid-stream Turn Steering & Project Workspaces:** steer generation mid-flight, organize chats and source files by study project, customize coach personas with scene quotes, and access quick guidance from the floating coach orb.
- **Temporary Side-Thread Clarifications:** branch off to clarify unfamiliar concepts without polluting the main conversation; distill the exact misconception and turn it into an Anki card in one click.

<p align="center">
  <img src="docs/assets/maieutor-coach.png" alt="Maieutor AI Coach with interactive mindmap canvas and side-thread clarification drawer" width="96%" />
</p>

### 2. Daily Action Focus & Adaptive Learning Roadmaps

- **Today's Priority Action:** synthesizes due reviews, active roadmap milestones, focus rhythm, and mistake patterns into one clear next action with traceable reasoning.
- **Diagnostic Roadmap Canvas:** import structured outlines or AI-coached plans as drafts, refine stages, prerequisites, and independent exit criteria, then track progress with five-dimensional evidence and delayed retests.

<p align="center">
  <img src="docs/assets/maieutor-today.png" alt="Maieutor Today dashboard and prioritized action" width="49%" />
  <img src="docs/assets/maieutor-roadmap.png" alt="Maieutor adaptive learning roadmap canvas" width="49%" />
</p>

### 3. Multi-Format Materials Library, Hybrid RAG & Page-Linked Close Reading

- **Bulk Import & Safe Web Clipping:** drag and drop files, nested folders, or `.zip` archives (**PDF, DOCX, PPTX, EPUB, Markdown, HTML, TXT, and source code**), or clip public web URLs into Markdown with built-in SSRF protection.
- **Hybrid Retrieval Pipeline:** semantic chunking + PostgreSQL `pg_trgm` sparse prefiltering + ChromaDB dense vector recall + Reciprocal Rank Fusion (RRF) + optional Cross-Encoder reranking.
- **Side-by-Side Source Reader:** open a resizable PDF or Markdown reader next to your coaching thread with clickable `[P.N]` page citation jumps and selection-triggered clarifications.

<p align="center">
  <img src="docs/assets/maieutor-materials.png" alt="Maieutor materials library and chapter mastery outline" width="96%" />
</p>

### 4. Inkstone Pomodoro Focus & FSRS Spaced Flashcards

- **Focus Instruments:** switch between **Inkstone Sundial** and **Liquid Hourglass** focus modes, bind timers directly to today's tasks, and review daily/weekly/lifetime focus statistics.
- **FSRS Active Recall Loop:** schedule flashcards and mistake reviews via the FSRS spaced-repetition algorithm, with an integrated inbox that converts side-thread blind spots into flashcards in one click.

<p align="center">
  <img src="docs/assets/maieutor-focus.png" alt="Maieutor Inkstone Pomodoro timer and focus checklist" width="49%" />
  <img src="docs/assets/maieutor-cards.png" alt="Maieutor FSRS flashcards and side-thread blindspot inbox" width="49%" />
</p>

### 5. Knowledge Nebula & Dynamic Learning Insights

- **Multi-Domain Knowledge Nebula:** visualize concepts, prerequisite chains, and cross-domain bridges extracted from your materials and practice; switch between mastery coloring and material-nebula clustering to spot weak or unconfirmed concepts immediately.
- **Analytics & Long-Term Memory Governance:** track peak study windows, completion rates, and rhythm trends; inspect, confirm, lock, or correct staged long-term memories before they influence coaching.

<p align="center">
  <img src="docs/assets/maieutor-graph.png" alt="Maieutor Knowledge Nebula interactive concept graph" width="49%" />
  <img src="docs/assets/maieutor-report.png" alt="Maieutor dynamic learning report and focus analytics" width="49%" />
</p>

---

## Architecture & Tech Stack

### Layered System Architecture

```mermaid
flowchart TB
    subgraph Client["Clients & External Entry Points"]
        Web["Web Workspace<br/>React 18 · TypeScript · Vite · IndexedDB Offline Sync"]
        Desktop["Windows Desktop App<br/>Electron · Splash Screen · Auto-Updater · Bundled Backend"]
        Ext["External Ecosystem<br/>ChatGPT MCP / OAuth · Scheduled Obsidian Sync"]
    end

    subgraph Gateway["API & Protocol Gateway (FastAPI · Uvicorn)"]
        REST["REST API & SSE Streaming Engine<br/>JWT Auth · Rate Limiting · Mid-Stream Turn Steering"]
        MCP["Streamable HTTP MCP Server<br/>OAuth 2.0 / PAT · External Memory Bridge"]
    end

    subgraph Core["Core Intelligence & Pedagogy Engine (app/services & app/agents)"]
        Coach["Proactive Learning Coach Agent<br/>Policy Engine · Personas · Redline Guardrails · Draft Confirmation"]
        Skills["Skills & Side-Thread Runtime<br/>10+ Slash Skills · Isolated Concept Drawers · Fast Distillation"]
        RAG["Hybrid RAG Pipeline<br/>Semantic Chunking · pg_trgm Sparse Filter · Dense Recall · RRF · Rerank"]
        Loop["Learning Loop & Scheduling<br/>Roadmap Canvas · FSRS Scheduler · Delayed Retests · 5D Evidence"]
    end

    subgraph AI["Model & Tool Routing Layer (app/ai)"]
        Router["Role-Based Tool Router<br/>Dedicated Models for Chat / Fast Distill / Embedding / Rerank"]
        Providers["Multi-Protocol Provider Codecs<br/>OpenAI · Claude · Gemini · DeepSeek · SiliconFlow · Ollama / LM Studio"]
        WebTools["Safe External Tools<br/>Multi-Provider Web Search · Cache · SSRF-Safe Web Fetch"]
    end

    subgraph Storage["Canonical Storage & Async Projection"]
        SQL[("Canonical SQL Database<br/>SQLite (Local) / PostgreSQL 16 (Prod)<br/>88 Alembic Revisions")]
        Vector[("Vector & File Store<br/>ChromaDB · Local Upload Volumes")]
        Outbox["Projection Outbox & Workers<br/>Retrieval Projection · Memory Consolidation · Digests · External Inbox"]
        Graph[("Optional Graph Backends<br/>Neo4j Path Traversal · Graphiti Temporal Slice")]
    end

    Web -->|REST / SSE| REST
    Desktop -->|Loopback| Web
    Ext -->|MCP / OAuth| MCP

    REST --> Coach
    REST --> Skills
    REST --> RAG
    REST --> Loop
    MCP --> Coach
    MCP --> Loop

    Coach --> Router
    Skills --> Router
    RAG --> Router
    Router --> Providers
    Coach --> WebTools

    Coach --> SQL
    Loop --> SQL
    RAG --> SQL
    RAG --> Vector
    SQL --> Outbox
    Outbox --> Vector
    Outbox -.->|Optional Rollout| Graph
```

### Core Learning Loop & Data Flow

```mermaid
flowchart LR
    A["1. Ingest Sources<br/>PDF / Office / ZIP / Web Clip / Obsidian"] --> B["2. Knowledge Indexing<br/>Chunking · Hybrid RAG · Concept Extraction"]
    B --> C["3. Guided Study<br/>Socratic & Feynman Coach<br/>Mindmaps + Side Clarifications"]
    C --> D["4. Confirm-Before-Write<br/>Drafts -> User Approval<br/>Notes / Mistakes / Cards / Roadmaps"]
    D --> E["5. Focus & Active Recall<br/>Pomodoro · FSRS Reviews<br/>Delayed Independent Retests"]
    E --> F["6. Evidence Feedback<br/>Update Mastery & Nebula<br/>Power Tomorrow's Priority Action"]
    F -.->|Closed Loop| C
```

### Tech Stack

| Layer | Technologies |
| --- | --- |
| **Frontend** | React 18, TypeScript 5, Vite, React Router 6, TanStack Query, Zustand, CSS Modules + Design Tokens |
| **Visuals & Offline** | Custom MindmapCanvas, Mermaid, Sandboxed HTML/SVG, PDF.js, ECharts, KaTeX, Toast UI Editor, Dexie (IndexedDB Sync) |
| **Backend** | Python 3.10+, FastAPI, Uvicorn, Pydantic Settings, MCP Streamable HTTP |
| **Data & Retrieval** | SQLAlchemy 2 Async, SQLite (local) / PostgreSQL 16 + `pg_trgm` (production), Alembic, ChromaDB, optional Neo4j / Graphiti |
| **AI Providers** | Unified codecs for OpenAI (Chat / Responses), Anthropic Messages, Google Gemini, DeepSeek, SiliconFlow, Ollama, LM Studio |
| **Desktop & Ops** | Electron (splash screen, rotating logs, auto-update), Docker Compose, GHCR prebuilt images, GitHub Actions CI & Secret Scan |

### Repository Layout

```text
Maieutor/
├── backend/                  # FastAPI API, learning services, hybrid RAG, MCP server, Alembic migrations
│   ├── app/ai/               # Multi-protocol model codecs, catalog, tool routing, RAG service
│   ├── app/agents/           # Agent kernel and study plan execution runtime
│   ├── app/mcp/              # ChatGPT MCP server, OAuth auth, and learning import bridge
│   ├── app/models/           # Canonical SQLAlchemy domain models
│   ├── app/routers/          # Domain-scoped REST & SSE API routes
│   ├── app/services/         # Coach policy, hybrid retrieval, FSRS, roadmaps, side threads, outbox workers
│   └── alembic/versions/     # Unified SQLite / PostgreSQL schema migrations
├── frontend/                 # React + TypeScript learning workspace and Landing Page
│   └── src/features/         # Domain modules: landing, today, coach, roadmap, materials, focus, cards, graph, report, memory, settings
├── desktop/                  # Windows Electron shell, backend lifecycle manager, auto-updater
├── integrations/             # External ecosystem plugins (e.g., DSH-Maieutor MCP bridge)
├── docs/                     # ADRs, technical baseline, deployment & backup guides, visual assets
└── docker-compose*.yml       # Local, prebuilt GHCR, and public reverse-proxy Compose definitions
```

---

## Self-Host in 5 Minutes

### Option 1: Windows Desktop Installer (Zero Setup)

Download the latest **`Maieutor-Setup-x.y.z.exe`** from [GitHub Releases](https://github.com/wlohf/Maieutor/releases/latest) and run it locally with bundled SQLite and backend (no Python, Node.js, or Docker required).

### Option 2: Prebuilt Docker Images (Recommended, no local build)

```bash
git clone https://github.com/wlohf/Maieutor.git && cd Maieutor
cp .env.example .env && nano .env
docker compose -f docker-compose.yml -f docker-compose.prebuilt.yml -f docker-compose.local.yml up -d
```

### Option 3: Build from Source

```bash
git clone https://github.com/wlohf/Maieutor.git && cd Maieutor
cp .env.example .env && nano .env
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
```

Replace **`DB_PASSWORD`** with a strong random password and **`SECRET_KEY`** with a random string of at least 32 characters (`python -c "import secrets; print(secrets.token_urlsafe(48))"`). **Never commit `.env`.**

Open [http://localhost](http://localhost) and create your account (the first user on a fresh installation automatically becomes an administrator).

### Option 4: Local Development Setup

```bash
# 1. Start backend (uses local SQLite with automatic migrations by default)
cd backend && python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# 2. Start frontend in a second terminal
cd frontend && npm install && npm run dev
```

### Configure AI Models & Tool Routing in the Web App

- **One-Click Presets:** open onboarding or **Settings → AI Models** to pick **DeepSeek, OpenAI, Claude, SiliconFlow, Ollama, or LM Studio**, paste your API key (or local URL), and verify connectivity.
- **Role-Based Routing:** assign separate models or direct credentials for primary coaching, fast side-thread distillation/digests, vector embeddings, and Cross-Encoder reranking.
- **Docker + Host Ollama / LM Studio:** set the endpoint to `http://host.docker.internal:11434/v1` and enable `ALLOW_PRIVATE_AI_ENDPOINTS=true` in `.env`.

See the [Deployment Guide](docs/deployment.md) and [Backup & Recovery](docs/daily-backup.md) for public HTTPS hosting, security hardening, and upgrades.

---

## FAQ

<details>
<summary><strong>1. Do I need an API key to use Maieutor?</strong></summary>

No. Materials, PDF/Markdown close reading, planning, Pomodoro focus, mistake notebook, FSRS flashcards, Knowledge Nebula, and demo exploration all work without a model key. You only need an AI provider for native coaching, semantic vector search, or fast distillation; you can also reuse ChatGPT through the MCP bridge.
</details>

<details>
<summary><strong>2. Who becomes administrator, and how are sign-ups controlled?</strong></summary>

On a fresh install, the first registered account becomes an administrator. Existing instances **never auto-promote** users; explicitly run `python -m app.cli.accounts promote <username>` on the server. Administrators can then toggle open, invite-only, or closed registration and issue invite codes or one-time reset links in **Settings → User administration** (no SMTP required).
</details>

<details>
<summary><strong>3. Forgot password or want email verification?</strong></summary>

- **Without SMTP:** ask an administrator to generate a one-time reset link in **Settings → User administration**. Administrators can run `docker compose exec backend python -m app.cli.accounts reset-link <username>` or `set-password <username>` on the server. All prior sessions are revoked after a reset.
- **With SMTP (optional):** configure `SMTP_HOST`, `SMTP_FROM`, `PUBLIC_BASE_URL`, plus `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, and `SMTP_SECURITY` (`starttls`, `ssl`, or `none`) in `.env` and restart the backend.
</details>

<details>
<summary><strong>4. How do data export and account deletion work?</strong></summary>

Under **Settings → Account → Your data**, export learning records, notes, and original uploads as a ZIP (available for 24 hours; excludes passwords and API keys).

Account deletion disables sign-in immediately and runs a durable, retryable cleanup across SQL rows, vector/graph projections, and uploads. Keep the independent `data/account_deletions.jsonl` journal outside database snapshot restores and run `python -m app.cli.accounts reapply-deletions` after any restore; see [Backup & Recovery](docs/daily-backup.md).
</details>

<details>
<summary><strong>5. Where is my data stored?</strong></summary>

Everything stays in your own database and volumes. Backups, access control, and upgrades are under your control; see [Deployment Guide](docs/deployment.md). Missing release manifests on private forks are handled quietly without disrupting any feature.
</details>

---

## Documentation & Contributing

- [Docs Index](docs/README.md) · [Technical Baseline](docs/technical.md) · [Deployment Guide](docs/deployment.md) · [Security](docs/security.md) · [Contributing](CONTRIBUTING.md)

## License

Released under the [MIT License](LICENSE): free to use, modify, copy, distribute, and use commercially while retaining copyright and license notices, with no network copyleft requirement.

> **About the name:** **启 (Qǐ)** draws on Confucius's *"do not enlighten until the learner strives to understand"*; **Maieutor** alludes to Socratic *maieutics*—helping learners give birth to genuine understanding through thoughtful questions.
