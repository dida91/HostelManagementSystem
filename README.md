# Kutumba 1 — AI-Powered Smart Hostel Management System

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js 15](https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![PostgreSQL 16 + pgvector](https://img.shields.io/badge/PostgreSQL%2016-pgvector-4169E1?logo=postgresql&logoColor=white)](https://github.com/pgvector/pgvector)
[![Redis 7](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)](https://redis.io/)
[![Ollama](https://img.shields.io/badge/Ollama-qwen2.5%3A3b%20%7C%20nomic--embed--text-111827)](https://ollama.com/)
[![scikit-learn](https://img.shields.io/badge/scikit--learn-TF--IDF%20%2B%20LogReg-F7931E?logo=scikitlearn&logoColor=white)](https://scikit-learn.org/)

An AI-powered hostel management and analytics platform built for **Kutumba 1 Girls Hostel, Pokhara**. It unifies day-to-day hostel administration—student records, room and bed allocation, fee billing and ledgers, leave approvals, complaints, mess schedules, notices, and PDF/Excel reporting—with a local Ollama-powered AI assistant, hybrid pgvector + full-text RAG with grounded citations, and a local scikit-learn complaint triage classifier.

> **Current Environment Note:** This system runs locally for development and verification and is not deployed to a public production host. Sample policy files in [`ai/sample_documents/`](ai/sample_documents/README.md) are **synthetic test documents** marked `[SAMPLE]` for RAG verification and are **not** official hostel rules or policies.

---

## Table of Contents

- [Project Overview](#project-overview)
- [Problem Statement](#problem-statement)
- [Project Objectives](#project-objectives)
- [Key Features](#key-features)
- [Student Functionalities](#student-functionalities)
- [Warden, Staff, and Admin Functionalities](#warden-staff-and-admin-functionalities)
- [AI-Powered Features](#ai-powered-features)
- [Technology Stack](#technology-stack)
- [System Architecture](#system-architecture)
- [AI Chatbot Architecture](#ai-chatbot-architecture)
- [RAG Workflow with Document Citations](#rag-workflow-with-document-citations)
- [Complaint Classification Workflow](#complaint-classification-workflow)
- [Database Overview](#database-overview)
- [Project Folder Structure](#project-folder-structure)
- [Prerequisites](#prerequisites)
- [Installation and Setup Instructions](#installation-and-setup-instructions)
- [Environment Variable Configuration](#environment-variable-configuration)
- [Running the Services](#running-the-services)
- [API Documentation and Testing](#api-documentation-and-testing)
- [Security and Privacy](#security-and-privacy)
- [Testing and Verification](#testing-and-verification)
- [Current Limitations](#current-limitations)
- [Future Enhancements](#future-enhancements)
- [Contributing](#contributing)
- [License](#license)
- [Author Information](#author-information)

---

## Project Overview

Kutumba 1 replaces fragmented spreadsheets, paper registers, and ad-hoc messaging with a single role-aware web platform backed by a typed FastAPI service, PostgreSQL (`pgvector` + `pg_trgm`), Redis, and Celery background workers.

The platform serves four user roles (`STUDENT`, `STAFF`, `WARDEN`, and `SUPER_ADMIN`) through a Next.js App Router frontend that communicates exclusively via a server-side Backend-for-Frontend (BFF) proxy, keeping authentication tokens in `httpOnly` cookies and enforcing authorization on every backend endpoint and AI tool call.

---

## Problem Statement

Traditional residential hostels often rely on manual logbooks and disconnected tools to track room occupancy, monthly fees, leave approvals, maintenance complaints, and hostel notices. This leads to:

- Delayed triage of urgent safety, electrical, or harassment complaints buried in uncategorized messages.
- Manual calculation errors or disputes over fee balances when balances are edited directly instead of derived from an immutable ledger.
- Repeated student inquiries about hostel rules, mess schedules, fee policies, and personal records with no cited source of truth.
- Risk of unauthorized access to resident financial or personal records when role boundaries are enforced only in the UI.

---

## Project Objectives

1. **Centralize hostel operations** across residents, blocks/rooms/beds, fees, leave, complaints, mess menus, and announcements in a transactional PostgreSQL database.
2. **Compute financial balances deterministically** from an append-only ledger (`student_ledger_entries`) rather than relying on mutable balance columns or LLM arithmetic.
3. **Automate initial complaint triage locally** using trained TF-IDF + LogisticRegression models paired with deterministic safety-keyword escalation rules so complaints never block on external APIs.
4. **Provide a local, privacy-preserving AI Assistant and Document Q&A** via Ollama (`qwen2.5:3b` and `nomic-embed-text`), hybrid pgvector + PostgreSQL full-text search, Reciprocal Rank Fusion (RRF), and verifiable source citations.
5. **Enforce server-side role-based access control (RBAC)** across both REST endpoints and LLM tool execution using server-injected caller identity.

---

## Key Features

- **Role-Based Web Portal (Next.js 15):** Separate resident and office workflows, TanStack Query server state, interactive Three.js / React Three Fiber 3D views (`components/three/`), and Devanagari-capable typography (`Anek Devanagari` + `Plus Jakarta Sans`).
- **Ledger-Derived Billing & Invoicing:** Monthly fee structures, bulk monthly invoice generation, partial/full payment recording (`CASH`, `BANK_TRANSFER`, `ESEWA`, `KHALTI`, `CHEQUE`), reversal support, and SQL-computed outstanding balances.
- **Room & Bed Lifecycle:** Block/floor/room/bed modeling (`SINGLE`, `DOUBLE`, `TRIPLE`, `DORMITORY`), allocation and vacation tracking, and occupancy analytics.
- **Automated Background Processing (Celery + Redis):** Asynchronous complaint classification, mess feedback sentiment analysis, document ingestion/embedding, email/SMS outbox delivery, and scheduled billing/leave/token cleanup jobs.
- **Multilingual Document & Report Support:** Hybrid search using PostgreSQL `'simple'` text-search configuration for mixed English and Nepali (Devanagari) documents, plus Excel (`.xlsx`) and Devanagari-shaped PDF exports (`reportlab` + `uharfbuzz`).
- **Auditability & AI Telemetry:** Dedicated `audit_logs`, `ai_operations`, and `rag_queries` tables tracking administrative changes, model latency, token counts, retries, and grounded citations.

---

## Student Functionalities

Verified from [`apps/web/app`](apps/web/app) (`(app)/`) and backend role checks:

- **Dashboard (`/dashboard`):** Personal summary of active room/bed assignment, outstanding fee balance, recent complaints, leave status, and active notices.
- **Complaints (`/complaints`):** Submit new maintenance, mess, security, or general complaints and track status transitions (`SUBMITTED`, `TRIAGED`, `IN_PROGRESS`, `RESOLVED`, `CLOSED`, `REJECTED`) for own submissions only.
- **Leave Requests (`/leave`):** Apply for leave (`HOME_VISIT`, `MEDICAL`, `ACADEMIC`, `EMERGENCY`, `OTHER`) with optional supporting documents and track warden decisions.
- **Fees & Ledger (`/fees`):** View own outstanding balance, issued invoices, line items, and full debit/credit ledger history.
- **Mess Menu & Feedback (`/mess`):** View the weekly meal schedule (`BREAKFAST`, `LUNCH`, `SNACKS`, `DINNER`) and submit meal ratings and comments.
- **Notices & Notifications (`/notices`, `/notifications`):** Read announcements visible to students and manage in-app notifications (mark read / mark all read).
- **AI Assistant (`/assistant`):**
  - *Your records* mode (`/api/v1/assistant/ask`): Query own profile, room assignment, fee balance, leave requests, complaint status, mess menu, and notices.
  - *Rules and policies* mode (`/api/v1/assistant/documents/ask`): Ask policy questions answered strictly from indexed hostel documents with citations.
- **Account (`/account`):** View profile, change password (revokes other sessions), and toggle reduced motion / 3D scene settings.

---

## Warden, Staff, and Admin Functionalities

Verified from [`apps/api/app/api/v1/`](apps/api/app/api/v1) (`STAFF`, `WARDEN`, `SUPER_ADMIN`):

- **Student Directory (`/admin/students`):** Search, filter, register (`STAFF`+), and update resident profiles; check out (`ALUMNI`), suspend, reactivate, and reset resident passwords (`WARDEN`+).
- **Rooms & Beds (`/admin/rooms`):** View occupancy and allocate/vacate beds (`STAFF`+); create, edit, and delete blocks/rooms and update bed statuses (`WARDEN`+).
- **Complaint Triage (`/admin/complaints`):** View all resident complaints, inspect local AI category/priority predictions and confidence scores, and override category, priority, department, location, summary, or status (`STAFF`+) while preserving the original AI prediction for agreement tracking.
- **Fees & Billing (`/admin/fees`):** View resident ledgers, issue individual invoices, and record/reverse payments (`STAFF`+); manage fee structures and trigger monthly bulk billing (`WARDEN`+).
- **Leave Management:** View all resident leave requests (`STAFF`+) and approve or reject requests (`WARDEN`+).
- **Mess & Notices Management:** Update the weekly mess menu and view meal feedback insights (`STAFF`+); publish, schedule, edit, and delete audience-scoped announcements (`WARDEN`+).
- **Document Knowledge Base (`/admin/documents`):** Upload PDF, Markdown, or plain-text documents, trigger re-indexing, inspect processing status (`UPLOADED`, `PROCESSING`, `INDEXED`, `FAILED`), and delete documents (`WARDEN`+).
- **Analytics & Reports (`/admin/analytics`, `/admin/reports`):** View SQL-computed occupancy, complaint, and fee metrics with optional AI narrative briefings (`STAFF`+); export audited Excel/PDF reports (`STAFF`+ for occupancy/complaints/leave; `WARDEN`+ for student directory and fee reports) and monitor/retry failed notification deliveries (`WARDEN`+).

---

## AI-Powered Features

| Feature | Provider / Model | Execution Path | Purpose |
|---|---|---|---|
| **Hostel Assistant (Tool Calling)** | Ollama (`qwen2.5:3b`, configurable; optional Gemini fallback) | Synchronous (`POST /api/v1/assistant/ask`) | Role-gated queries over live hostel records, mess menu, notices, occupancy, and policy documents |
| **Document Q&A (Hybrid RAG)** | Ollama (`nomic-embed-text` 768-dim + `qwen2.5:3b`) | Synchronous (`POST /api/v1/assistant/documents/ask`) & tool call | Retrieves indexed document chunks via dense + FTS + RRF and returns grounded answers with citations |
| **Complaint Classification & Priority** | Local scikit-learn (`TF-IDF + LogisticRegression`, `tfidf-logreg` `v4`) + regex safety rules | Asynchronous Celery task (`ai.analyse_complaint`) | Predicts category and priority locally with zero external API calls and flags urgent safety/low-confidence cases |
| **Mess Feedback Sentiment** | Configured `LLMProvider.generate_structured` (`fast_model`) | Asynchronous Celery task (`ai.analyse_mess_feedback`) | Extracts sentiment (`POSITIVE`, `NEUTRAL`, `NEGATIVE`, `MIXED`) and structured food themes |
| **Analytics Briefing Narration** | Configured `LLMProvider.generate_text` (`fast_model`) | Synchronous (`POST /api/v1/analytics/insights`) | Narrates SQL-computed metrics (never computes metrics in the LLM) |

---

## Technology Stack

| Layer | Technology | Details from Codebase |
|---|---|---|
| **Frontend** | Next.js 15, React 19, TypeScript | App Router, TanStack Query v5, Zustand v5, Tailwind CSS 3, Lucide icons, Three.js + `@react-three/fiber` |
| **Backend API** | FastAPI, Uvicorn, Pydantic v2 | Python 3.12, `pydantic-settings`, `structlog`, RFC 7807 `application/problem+json` error responses |
| **Database & Vector Store** | PostgreSQL 16 (`pgvector`, `pg_trgm`), SQLAlchemy 2.0, Alembic | Async `asyncpg` for API requests, sync `psycopg` for Celery workers, HNSW vector index (`vector_cosine_ops`) + GIN indexes |
| **Cache & Task Queue** | Redis 7, Celery 5 + Celery Beat | Rate limiting, distributed AI circuit breaker, task broker/result backend, scheduled billing/notification/cleanup jobs |
| **Local AI (Default)** | Ollama (`qwen2.5:3b`, `nomic-embed-text`) | `AI_PROVIDER=ollama` via `httpx` (`/api/chat`, `/api/embed`); optional `AI_PROVIDER=gemini` fallback via `google-genai` |
| **Local ML (Complaints)** | `scikit-learn`, `joblib` | Saved `TfidfVectorizer` + `LogisticRegression` pipelines (`category_model.joblib`, `priority_model.joblib`) |
| **Documents & Exports** | `pypdf`, `python-magic`, `openpyxl`, `reportlab`, `uharfbuzz` | Text/PDF extraction, MIME inspection, Excel & Devanagari-shaped PDF report generation |
| **Security** | `argon2-cffi`, `PyJWT` | Argon2 password hashing, HS256 short-lived access + hashed refresh tokens, `httpOnly` `SameSite=Strict` cookies |
| **Quality & CI** | `pytest`, `ruff`, `mypy`, `gitleaks` | GitHub Actions workflow validating lint, format, strict types, Alembic round-trip/drift, tests, Next.js build, and secrets |

---

## System Architecture

```mermaid
flowchart LR
    Browser["Browser Client"] -->|"fetch /api/bff/* (httpOnly cookies)"| NextBFF["Next.js 15 Web + BFF Proxy (:3000)"]
    NextBFF -->|"HTTP /api/v1/*"| FastAPI["FastAPI Backend (:8000)"]
    FastAPI -->|"asyncpg"| Postgres[("PostgreSQL 16 + pgvector + pg_trgm (:5434)")]
    FastAPI -->|"Rate limit / Circuit breaker / Queue"| Redis[("Redis 7 (:6380)")]
    Redis -->|"Broker & Schedule"| Celery["Celery Worker + Beat"]
    Celery -->|"psycopg"| Postgres
    FastAPI -->|"HTTP /api/chat & /api/embed"| Ollama["Local Ollama Server (:11434)\nqwen2.5:3b + nomic-embed-text"]
    Celery -->|"Document indexing & feedback"| Ollama
    Celery -->|"Complaint triage"| Sklearn["Local scikit-learn\nTF-IDF + LogisticRegression + Safety Rules"]
```

---

## AI Chatbot Architecture

Implemented in [`apps/api/app/ai/services/chat.py`](apps/api/app/ai/services/chat.py), [`apps/api/app/ai/tools/registry.py`](apps/api/app/ai/tools/registry.py), and [`apps/api/app/ai/tools/hostel_tools.py`](apps/api/app/ai/tools/hostel_tools.py):

```mermaid
sequenceDiagram
    participant U as Authenticated User
    participant API as FastAPI (/api/v1/assistant/ask)
    participant Guard as Privacy & Role Guards
    participant Reg as ToolRegistry (Principal-scoped)
    participant LLM as OllamaProvider (qwen2.5:3b)
    participant DB as PostgreSQL / Hybrid RAG

    U->>API: POST message (JWT / httpOnly cookie)
    API->>Guard: Resolve Principal from DB (user_id, role, student_id)
    alt Student asks about another student
        Guard-->>U: Refusal (cannot access another student's private info)
    else Non-student requests student-only balance/personal tool
        Guard-->>U: Polite role-restriction refusal
    else Allowed request
        Guard->>Reg: specs_for(principal, include_writes=False)
        loop Up to max_tool_iterations (default 5)
            Reg->>LLM: generate_with_tools(history, role_filtered_specs, system)
            alt Model requests tool call
                LLM-->>Reg: ToolCall(name, arguments)
                Reg->>Reg: Re-check allowed_roles & inject ctx.principal
                Reg->>DB: Execute SQL / search_hostel_documents
                DB-->>Reg: Structured facts or passages
            else Final answer ready
                LLM-->>API: Response text
            end
        end
        API->>API: Sanitize leaked tool names & attach matched citations
        API-->>U: AssistantReply(text, tool_calls, citations, iterations)
    end
```

Key architectural guarantees:
- **Server-injected identity:** Self-scoped student tools (`get_student_profile`, `get_room_assignment`, `get_fee_balance`, `get_leave_requests`, `get_complaint_status`, `create_complaint`, `create_leave_request`) accept **no** `student_id` or `user_id` parameter; identity comes strictly from `ctx.principal` resolved from the authenticated user.
- **Role-filtered tool specs + defense in depth:** `STUDENT_ROLES` tools are hidden from wardens/staff, and `STAFF_ROLES` tools (`get_occupancy_summary`) are hidden from students; `ToolRegistry.execute` independently raises `PermissionDeniedError` if an unauthorized tool is invoked.
- **Write-confirmation safeguard:** `allow_writes=False` by default on `/assistant/ask`, preventing write tools from auto-executing inside the model loop.

---

## RAG Workflow with Document Citations

Implemented in [`apps/api/app/ai/services/ingestion.py`](apps/api/app/ai/services/ingestion.py), [`chunking.py`](apps/api/app/ai/services/chunking.py), [`embeddings.py`](apps/api/app/ai/services/embeddings.py), [`retrieval.py`](apps/api/app/ai/services/retrieval.py), and [`rag.py`](apps/api/app/ai/services/rag.py):

```mermaid
flowchart TB
    Doc["Uploaded Document (PDF / Markdown / Text)"] --> Extract["Page Extraction (pypdf or UTF-8 decode)"]
    Extract --> Chunk["Structure-Aware Chunking\n(Heading/clause boundaries, 600 tokens, 15% overlap,\nDevanagari-aware token sizing)"]
    Chunk --> Store["Store DocumentChunk + PostgreSQL generated\ntsvector('simple', text)"]
    Store --> Embed["Ollama nomic-embed-text\nL2-normalized 768-dim vectors -> chunk_embeddings (HNSW)"]

    Query["User Policy Question"] --> QEmbed["Embed query via nomic-embed-text"]
    Query --> QLex["build_lexical_tsquery()\nStrip English/Nepali fillers, add singulars, OR-join"]
    QEmbed --> Dense["Dense Cosine Search (pgvector <=>) top 20"]
    QLex --> FTS["Lexical FTS Search (tsv @@ to_tsquery('simple', ...), ts_rank_cd) top 20"]
    Dense --> RRF["Reciprocal Rank Fusion (RRF_K = 60)\n+ Demote heading/boilerplate-only stubs"]
    FTS --> RRF
    RRF --> TopK["Top-K Passages [S1]..[Sk]"]
    TopK --> Gen["Ollama qwen2.5:3b generate_structured(GroundedAnswer)"]
    Gen --> Cite["Resolve [S#] Citations & Fallbacks\n(Empty citations if grounded=false)"]
```

- **Why hybrid retrieval:** Exact numbers, dates, and Nepali terms benefit from PostgreSQL full-text search (`'simple'` config avoids mangling Devanagari), while paraphrased questions benefit from 768-dim cosine similarity in pgvector.
- **Grounding & abstention:** If retrieval returns zero chunks, the model is not called and the service abstains. When `grounded=false`, citations remain empty; when `grounded=true`, `[S#]` tags are resolved back to `document_id`, `document_title`, `page_number`, `section_path`, `chunk_id`, and `quote` (with deterministic fallback extraction if a small local model places `[S#]` or section references in prose without populating the JSON `citations` array).
- **Sample documents vs. official policy:** Currently ingested documents in [`ai/sample_documents/`](ai/sample_documents/README.md) are clearly labeled `[SAMPLE]` synthetic test documents (`sample_hostel_rules.md`, `sample_mess_policy.md`, `sample_leave_policy.md`, `sample_fee_policy.md`).

---

## Complaint Classification Workflow

Implemented in [`apps/api/app/workers/tasks/ai_tasks.py`](apps/api/app/workers/tasks/ai_tasks.py), [`local_classification.py`](apps/api/app/ai/services/local_classification.py), and [`local_predictor.py`](apps/api/app/ai/services/local_predictor.py):

```mermaid
flowchart LR
    Submit["Student submits complaint (POST /api/v1/complaints)"] --> Save["Persist Complaint (SUBMITTED) + ComplaintEvent"]
    Save --> Commit["DB Commit -> after_commit hook"]
    Commit --> Queue["Celery Task: ai.analyse_complaint"]
    Queue --> ML["Saved joblib Pipelines (tfidf-logreg v4)\n- category_model: Word+Char TF-IDF + LogisticRegression\n- priority_model: Word TF-IDF + LogisticRegression"]
    ML --> Rules["Deterministic Regex Safety Overlay\n(SELF_HARM, HAZARD, CRISIS, DANGER -> URGENT;\nILLNESS, CONCERN -> at least HIGH)"]
    Rules --> Record["Persist ComplaintAIAnalysis\n(category, priority, confidence, safety_matches)"]
    Record --> Triage["Apply to Complaint if not overridden\n& transition SUBMITTED -> TRIAGED"]
```

- **Zero external API dependency:** Complaint triage runs completely locally using the saved scikit-learn models in `apps/api/ml/models/`—it does **not** use a fine-tuned transformer or external LLM API.
- **Human review & overrides:** Predictions with `min(category_confidence, priority_confidence) < 0.50`, safety pattern matches, `URGENT` priority, or `HARASSMENT`/`SECURITY` categories set `needs_human_review = True`. Staff/warden overrides update the `complaints` row and record `overridden_fields` while keeping `complaint_ai_analyses` intact.

---

## Database Overview

Defined across [`apps/api/app/models/`](apps/api/app/models) and Alembic migrations `0001_extensions` through `0005_complaint_categories` (31 tables total):

| Domain | Tables | Highlights |
|---|---|---|
| **Identity & Audit** | `users`, `refresh_tokens`, `students`, `audit_logs` | Argon2 password hashes, SHA-256 hashed refresh tokens, role enums, student codes (`KH-YYYY-NNN`), audit trail |
| **Hostel & Rooms** | `blocks`, `rooms`, `beds`, `bed_assignments` | Room types/capacities, bed statuses, active/ended/cancelled bed assignment history |
| **Finance & Ledger** | `fee_structures`, `fee_invoices`, `invoice_line_items`, `payments`, `student_ledger_entries` | Immutable `DEBIT`/`CREDIT` ledger entries from which balances are aggregated in SQL |
| **Complaints** | `complaints`, `complaint_ai_analyses`, `complaint_events` | Raw complaint text, local ML predictions (`raw_response` JSONB), admin overrides, status audit events |
| **Leave & Mess** | `leave_requests`, `leave_documents`, `mess_menus`, `mess_feedback`, `mess_feedback_ai`, `announcements` | Warden approval workflow, meal schedule (`0`–`6`), AI sentiment analysis, audience-filtered notices |
| **Documents & RAG** | `documents`, `document_chunks`, `chunk_embeddings` | SHA-256 deduplication, generated `tsv` (`GIN` index), pgvector `Vector(768)` (`HNSW` cosine index) |
| **AI Telemetry & Notifications** | `ai_operations`, `assistant_conversations`, `assistant_messages`, `rag_queries`, `notifications`, `notification_deliveries` | Operation latency/tokens/retries, RAG query logs, in-app notifications & email/SMS delivery outbox |

---

## Project Folder Structure

```text
Smart Hostel Management Syatem/
├── .github/workflows/ci.yml              # CI pipeline (ruff, mypy, alembic, pytest, next build, gitleaks)
├── ai/
│   ├── evaluation/
│   │   ├── datasets/                     # complaints.jsonl, rag_questions.jsonl
│   │   ├── reports/                      # Local evaluation report output directory
│   │   └── runners/                      # eval_complaints.py, eval_rag.py
│   └── sample_documents/                 # Synthetic [SAMPLE] Markdown policy documents + README.md
├── apps/
│   ├── api/
│   │   ├── alembic/                      # Migrations (0001_extensions .. 0005_complaint_categories)
│   │   ├── app/
│   │   │   ├── ai/
│   │   │   │   ├── prompts/              # Assistant, RAG, complaint, feedback, analytics prompts
│   │   │   │   ├── providers/            # Base protocols, OllamaProvider, GeminiProvider, registry
│   │   │   │   ├── schemas/              # Structured output Pydantic schemas (GroundedAnswer, etc.)
│   │   │   │   ├── services/             # chat, rag, retrieval, chunking, embeddings, ingestion, local ML
│   │   │   │   ├── telemetry/            # ai_span operation & cost/token logging
│   │   │   │   └── tools/                # Role-scoped ToolRegistry + 11 hostel tools
│   │   │   ├── api/v1/                   # 14 FastAPI routers (auth, assistant, documents, complaints, etc.)
│   │   │   ├── core/                     # config, db, security, errors, logging, ratelimit, clock
│   │   │   ├── integrations/             # SMTP email and Sparrow SMS senders
│   │   │   ├── models/                   # SQLAlchemy 2.0 ORM models & native PG enums
│   │   │   ├── reports/                  # Excel (openpyxl) and Nepali-safe PDF (reportlab + uharfbuzz)
│   │   │   ├── schemas/                  # API request/response schemas
│   │   │   ├── services/                 # Business services (auth, billing, rooms, complaints, etc.)
│   │   │   └── workers/                  # Celery app, beat schedule, async runtime bridge, tasks
│   │   ├── ml/                           # Training/eval scripts, CSV datasets, saved .joblib models
│   │   ├── tests/                        # Unit and PostgreSQL/Redis integration tests
│   │   ├── .env.example                  # Backend environment variable template
│   │   ├── pyproject.toml                # Python dependencies, ruff, mypy, pytest config
│   │   ├── scripts_ingest_samples.py     # Idempotent ingestion for ai/sample_documents/
│   │   └── scripts_seed.py               # Development seed data script
│   └── web/
│       ├── app/                          # Next.js App Router pages, (auth)/login, (app)/*, api/bff/*
│       ├── components/                   # UI primitives, domain widgets, charts, Three.js 3D scenes
│       ├── lib/                          # API client, typed schema, React Query hooks, permissions, store
│       ├── .env.example                  # Frontend environment variable template
│       └── package.json                  # Node scripts and dependencies
├── docs/                                 # Project docs (overview, features, getting started, API ref, ADRs)
├── infrastructure/
│   └── docker-compose.yml                # PostgreSQL 16 + pgvector (:5434) and Redis 7 (:6380)
├── Makefile                              # Local dev/test/lint shortcuts (bash)
├── DESIGN_SYSTEM.md                      # Frontend visual system reference
└── PROJECT_ARCHITECTURE.md               # Phase 1 architecture notes
```

---

## Prerequisites

- **Python:** 3.12+ (with `uv` recommended, or `python -m venv`)
- **Node.js & npm:** Node.js 22+ and `npm`
- **Docker:** Docker Desktop / Docker Engine with `docker compose` v2
- **Ollama:** [Ollama](https://ollama.com/) installed locally (required for the default `AI_PROVIDER=ollama` setup)
- **Optional:** Google Gemini API key (only if switching `AI_PROVIDER=gemini`) and a Devanagari TTF font (e.g., `NotoSansDevanagari-Regular.ttf`) for Nepali PDF report exports

---

## Installation and Setup Instructions

Run commands from the repository root unless noted otherwise.

### 1. Start PostgreSQL (pgvector) and Redis using Docker

```bash
docker compose -f infrastructure/docker-compose.yml up -d
docker compose -f infrastructure/docker-compose.yml ps
```

Verify both `hostel_db` (port `5434`) and `hostel_redis` (port `6380`) report `healthy`.

### 2. Configure and Run Ollama

Pull the chat and embedding models configured in `apps/api/app/core/config.py`:

```bash
ollama pull qwen2.5:3b
ollama pull nomic-embed-text
```

Ensure Ollama is running on `http://localhost:11434` and verify the installed models:

```bash
curl http://localhost:11434/api/tags
```

### 3. Install Backend Dependencies

**Windows (PowerShell):**

```powershell
cd apps/api
Copy-Item .env.example .env
uv venv --python 3.12
uv pip install -e ".[dev]"
```

**Linux / macOS (bash):**

```bash
cd apps/api
cp .env.example .env
uv venv --python 3.12
uv pip install -e ".[dev]"
```

> Edit `apps/api/.env` and set a strong `SECRET_KEY` (and update local database/Redis credentials if you changed `infrastructure/docker-compose.yml`). Never commit `.env`.

### 4. Run Database Migrations, Seed Data, and Ingest Sample Policy Documents

From `apps/api`:

**Windows (PowerShell):**

```powershell
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe scripts_seed.py
.\.venv\Scripts\python.exe scripts_ingest_samples.py
```

**Linux / macOS (bash):**

```bash
./.venv/bin/alembic upgrade head
./.venv/bin/python scripts_seed.py
./.venv/bin/python scripts_ingest_samples.py
```

`scripts_ingest_samples.py` is idempotent: it hashes each file with SHA-256 and skips documents already indexed for the active embedding model. Refer to `apps/api/scripts_seed.py` for the local development login accounts created for testing.

### 5. Install Frontend Dependencies

From `apps/web`:

**Windows (PowerShell):**

```powershell
cd apps/web
Copy-Item .env.example .env.local
npm install
```

**Linux / macOS (bash):**

```bash
cd apps/web
cp .env.example .env.local
npm install
```

---

## Environment Variable Configuration

All environment variables are documented in [`apps/api/.env.example`](apps/api/.env.example) and [`apps/web/.env.example`](apps/web/.env.example).

### Backend (`apps/api/.env.example`)

| Variable | Purpose | Default / Example |
|---|---|---|
| `APP_ENV`, `APP_DEBUG` | Runtime environment (`local`, `test`, `staging`, `production`) and debug logging | `local`, `true` |
| `SECRET_KEY` | JWT signing key (must be changed from default in production) | Placeholder string |
| `API_BASE_URL`, `CORS_ORIGINS` | Backend origin and allowed CORS origins | `http://localhost:8000`, `http://localhost:3000` |
| `DATABASE_URL`, `DATABASE_URL_SYNC` | Async (`asyncpg`) and sync (`psycopg`) PostgreSQL URLs | Local Docker PG on port `5434` |
| `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | Redis databases for rate limiting/breakers and Celery | Local Docker Redis on port `6380` |
| `ACCESS_TOKEN_TTL_MINUTES`, `REFRESH_TOKEN_TTL_DAYS` | JWT session lifetimes | `15`, `7` |
| `AI_PROVIDER`, `AI_REQUIRED` | Active AI backend (`ollama` or `gemini`) and startup enforcement | `ollama`, `true` |
| `OLLAMA_BASE_URL`, `OLLAMA_TEXT_MODEL`, `OLLAMA_FAST_MODEL` | Ollama endpoint and chat/fast model names | `http://localhost:11434`, `qwen2.5:3b` |
| `OLLAMA_EMBEDDING_MODEL`, `OLLAMA_EMBEDDING_DIM` | Embedding model and vector size matching `Vector(768)` | `nomic-embed-text`, `768` |
| `OLLAMA_TIMEOUT_SECONDS`, `OLLAMA_MAX_RETRIES`, `OLLAMA_MAX_TOOL_ITERATIONS` | HTTP timeout, retry cap (`0`–`5`), and tool-loop cap | `120`, `2`, `5` |
| `GEMINI_API_KEY`, `GEMINI_*` | Optional Gemini fallback settings (only used when `AI_PROVIDER=gemini`) | Placeholder |
| `STORAGE_DIR`, `MAX_UPLOAD_BYTES` | Local document/leave attachment storage path and size cap | `./storage`, `20971520` |
| `HOSTEL_TIMEZONE`, `WEB_BASE_URL` | Hostel local calendar timezone and web URL for email links | `Asia/Kathmandu`, `http://localhost:3000` |
| `AUTO_GENERATE_MONTHLY_INVOICES`, `INVOICE_DUE_DAY`, `FEE_REMINDER_DAYS_BEFORE_DUE` | Monthly billing schedule settings | `true`, `10`, `3` |
| `SMTP_*`, `EMAIL_FROM`, `SMS_PROVIDER`, `SPARROW_SMS_*` | Optional outbound email and Sparrow SMS adapters | Disabled unless configured |

### Frontend (`apps/web/.env.example`)

| Variable | Purpose | Default |
|---|---|---|
| `API_INTERNAL_URL` | Server-side FastAPI target used by `app/api/bff/[...path]/route.ts` | `http://localhost:8000` |

---

## Running the Services

Always start the backend and worker from inside `apps/api` so `.env` resolves properly.

### Start the FastAPI Backend (`:8000`)

**Windows (PowerShell):**

```powershell
cd apps/api
.\.venv\Scripts\uvicorn.exe app.main:app --reload
```

**Linux / macOS (bash):**

```bash
cd apps/api
./.venv/bin/uvicorn app.main:app --reload
```

### Start the Celery Worker + Beat Scheduler

Required for asynchronous complaint triage, mess feedback analysis, document upload indexing, notifications, and scheduled billing jobs:

**Windows (PowerShell):**

```powershell
cd apps/api
.\.venv\Scripts\celery.exe -A app.workers.celery_app.celery_app worker -B -l info --pool=solo
```

*(On Windows, `--pool=solo` is recommended for Celery; on Linux/macOS omit `--pool=solo` or use `make worker`.)*

### Start the Next.js Frontend (`:3000`)

```bash
cd apps/web
npm run dev
```

Open `http://localhost:3000` in your browser.

---

## API Documentation and Testing

- **Interactive Swagger UI:** `http://localhost:8000/docs` (enabled whenever `APP_ENV != "production"`)
- **OpenAPI Schema:** `http://localhost:8000/openapi.json`
- **Health Endpoints:**
  - `GET /api/v1/health/live` — liveness probe
  - `GET /api/v1/health/ready` — verifies PostgreSQL, Redis, and `ai_configured` status

### Example Verification Requests

**1. Check readiness:**

```bash
curl http://127.0.0.1:8000/api/v1/health/ready
```

**2. Authenticate and query RAG Document Q&A / Assistant (replace with a local test account from `scripts_seed.py`):**

```bash
curl -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"<user-email>","password":"<user-password>"}'

curl -X POST http://127.0.0.1:8000/api/v1/assistant/documents/ask \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"question":"What are the rules and policies of hostel?"}'

curl -X POST http://127.0.0.1:8000/api/v1/assistant/ask \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"message":"What are the rules and policies of hostel?"}'
```

---

## Security and Privacy

- **Password & Token Hygiene:** Passwords require at least 10 characters and are hashed with Argon2. Refresh tokens are stored as SHA-256 digests (`refresh_tokens`) so leaked rows cannot mint sessions.
- **httpOnly BFF Cookie Architecture:** The Next.js BFF proxies requests to FastAPI and stores access/refresh tokens in `httpOnly`, `SameSite=Strict` cookies (`secure=true` outside `local`).
- **Role-Based Access Control:** Every endpoint enforces `CurrentUser`, `RequireStaff`, `RequireWarden`, or `RequireAdmin` in [`deps.py`](apps/api/app/api/deps.py).
- **Student Data Isolation:** Students accessing another student's complaint or profile receive `404 Not Found` (preventing record enumeration). In the AI assistant, cross-student queries and non-student requests for student-only personal tools are intercepted before tool execution, and student tools expose no `student_id` or `user_id` parameters.
- **Rate Limiting & Circuit Breakers:** Redis-backed fixed-window rate limits (`auth`: 10/min, `ai`: 20/min, `default`: 120/min; fails open if Redis is unreachable) and shared Redis circuit breakers protect upstream model calls.
- **Safe Error & Log Handling:** All errors return RFC 7807 `application/problem+json` without leaking internal SQL or stack traces, and `structlog` redacts sensitive fields.

---

## Testing and Verification

### Backend Unit & Integration Tests

Run from `apps/api`:

```powershell
# Unit tests (no external AI service required)
.\.venv\Scripts\pytest.exe tests/unit -q

# Full test suite (requires PostgreSQL + Redis running)
.\.venv\Scripts\pytest.exe tests/ -q
```

### Linting, Formatting, Types & Migration Checks

```powershell
cd apps/api
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\ruff.exe format --check app tests
.\.venv\Scripts\mypy.exe app
.\.venv\Scripts\alembic.exe check
```

### Frontend Typecheck & Build

```bash
cd apps/web
npm run typecheck
npm run lint
npm run build
```

### Offline AI & ML Evaluation Scripts

- **RAG evaluation (`ai/evaluation/runners/eval_rag.py`):** Evaluates retrieval recall@k, MRR, grounding/abstention accuracy, citation validity, and latency against `ai/evaluation/datasets/rag_questions.jsonl`.
- **Complaint LLM evaluation (`ai/evaluation/runners/eval_complaints.py`):** Evaluates structured complaint analysis against `ai/evaluation/datasets/complaints.jsonl`.
- **Local TF-IDF + LogisticRegression evaluation (`apps/api/ml/evaluate_independent.py`, `apps/api/ml/eval_safety.py`):** Evaluates the local classifier and safety overlay on `independent_test.csv` and `safety_test.csv`.

---

## Current Limitations

- **Local Development Setup Only:** The system is configured for local Docker + local process execution and is not deployed to production infrastructure.
- **CPU Inference Latency for Local LLM:** On machines without GPU VRAM offloading (`size_vram: 0`), `qwen2.5:3b` responses can be slow (tens of seconds to ~2–3 minutes depending on CPU load), so short client timeouts may expire during local chat/RAG calls.
- **Synthetic Sample Policy Corpus:** The 4 pre-ingested Markdown documents in [`ai/sample_documents/`](ai/sample_documents/README.md) are test fixtures labeled `[SAMPLE]` and must be replaced with verified official hostel documents before operational use.
- **Scanned PDF OCR Fallback:** `OllamaProvider` does not implement `DocumentUnderstandingProvider`, so multimodal OCR extraction for image-only/scanned PDFs (`MIN_CHARS_PER_PAGE = 120`) only runs when using `GeminiProvider`; text-native PDFs, Markdown, and plain-text files work fully locally.
- **Single-Turn Assistant UI:** `/api/v1/assistant/ask` accepts stateless messages on the current UI screen (`AssistantView`), and write tools are disabled (`allow_writes=False`) by default in `AssistantService.respond`.
- **English-Only Complaint Safety Rules:** The deterministic regex safety rules in `apps/api/app/ai/services/local_predictor.py` only cover English (plus a few transliterated phrases), not full Devanagari text.
- **Legacy Gemini Reference in Unused LLM Complaint Service:** Active complaint triage in `ai_tasks.py` uses `LocalComplaintAnalysisService`; the alternative LLM-based `ComplaintAnalysisService` in `classification.py` still references `gemini_fast_model`.
- **Staff/Warden Provisioning:** There is no self-service or UI screen to create `STAFF`, `WARDEN`, or `SUPER_ADMIN` accounts (see [`docs/03-getting-started.md`](docs/03-getting-started.md)).

---

## Future Enhancements

- Replace sample `[SAMPLE]` policy documents with verified official hostel rulebooks, fee schedules, and Nepali translations.
- Add multi-turn conversation persistence in the assistant UI backed by the existing `assistant_conversations` and `assistant_messages` tables, plus confirmation flows for write tools (`create_complaint`, `create_leave_request`).
- Add Nepali/Devanagari complaint training samples and safety patterns to `apps/api/ml/` and `local_predictor.py`.
- Support local vision/OCR models in `OllamaProvider` for scanned PDF ingestion.
- Add production deployment manifests, HTTPS reverse-proxy configuration, and automated database backup/restore scripts.

---

## Contributing

1. Create a feature branch from `main`.
2. Keep provider SDK imports isolated to `apps/api/app/ai/providers/` (enforced by Ruff `banned-api`).
3. Ensure backend checks (`ruff check`, `ruff format --check`, `mypy app`, `alembic check`, `pytest`) and frontend checks (`tsc --noEmit`, `npm run build`) pass before opening a pull request.
4. Never commit `.env` files, secrets, or real resident PII.

---

## License

No `LICENSE` file is currently included in this repository. All rights remain with the project authors unless a license is added.

---

## Author Information

Developed by the **Kutumba 1** project team:

- **Dida Dhungana** — Repository Owner ([dida91/HostelManagementSystem](https://github.com/dida91/HostelManagementSystem))
- **Saki Sarika Shrestha** — Project Contributor
- **Sabiya Awale** — Project Contributor
