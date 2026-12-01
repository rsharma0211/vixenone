# GEMINI.md — VixenOne

Rulebook for coding agents working in this repo (Antigravity, Gemini CLI).
Read this file fully before every task. If a task conflicts with this file, stop and report the conflict.

---

## 1. Purpose

VixenOne is an AI-powered vendor-proposal evaluator for facilities / housekeeping services.
A user uploads one requirements document and 2–3 vendor proposals. The system returns:

- an evidence-backed compliance matrix (requirement × vendor)
- gaps and risks (exclusions, omissions, ambiguity, contradictions, unknown costs)
- a cost comparison in INR on a common monthly basis
- deterministic weighted scores
- clarification questions linked to gaps
- a recommendation (which may be "insufficient information")
- a printable report

**Product principle:** never just say which vendor looks best. Show what each vendor explicitly
committed to, what is unknown, what is risky, and what must be clarified.

Prototype for the AI Builder Cup. Demo: 18 October 2026. Demo setting: Mumbai office,
monthly housekeeping contract, INR, GST shown separately.

---

## 2. Non-negotiables

Breaking any of these is a failed task, even if tests pass.

1. **No invented facts.** No price, quantity, SLA, or commitment may appear unless it is in a source document.
   Unquantified costs are `unknown`, never estimated.
2. **Every finding is evidence-verified in code.** A finding's quote must exist (normalised whitespace,
   case-insensitive) inside the segment it cites. If not, the finding is downgraded to `Not evidenced`
   and flagged `needs_review`. The model's own confidence is never the check.
3. **Scoring is deterministic Python.** No model call participates in any score, weight, total, or ranking.
   Same inputs + same weights = same output, always.
4. **Mandatory failures are never hidden.** They are reported separately from the total score.
   A vendor with a mandatory failure cannot be recommended without that failure shown next to it.
5. **Every data access is scoped to the signed-in user.** Every API route requires a verified Firebase ID
   token, except the public routes listed in section 7. Every database query filters by the authenticated
   Firebase uid. Public routes never read or return user or company data. Repositories use SQLAlchemy sessions.
   No route returns another user's data.
6. **Fact vs inference is explicit.** Any statement not directly quoted is labelled `inference`.
7. **Failures are visible.** Extraction or analysis failures are surfaced to the user. Nothing fails silently.
8. **Google products only** for runtime and cloud services. Open-source libraries are fine.
   Never add a non-Google cloud service or API.
9. **Data layer integrity.** PostgreSQL 18, async SQLAlchemy 2 with psycopg 3. All schema changes via
   Alembic migrations only. Repositories use SQLAlchemy sessions.
10. **Storage isolation.** Files are accessed only through the storage service interface (`StorageService`).
    Never touch the filesystem directly from routes.
11. **Environment-driven auth.** Firebase Auth only. Emulator locally, real Firebase in deploy, switched
    purely by environment. No service account key files ever.
12. **AI stack rules.** Gemini via the official Google GenAI SDK (`google-genai`). Developer API key from
    environment (`GEMINI_API_KEY`), model name from environment (`GEMINI_MODEL`). Gemini extracts and analyses;
    scoring is deterministic Python, never model output.
13. **Asynchronous processing.** Long-running work (extraction, analysis) runs as background jobs with status
    persisted in PostgreSQL; UI polls.

---

## 3. Tech stack

| Layer | Choice |
| --- | --- |
| Frontend | React, Vite, TypeScript, Tailwind CSS, shadcn/ui, React Router, TanStack Query, Firebase JS SDK |
| Frontend serving | nginx (serves build, proxies `/api` to backend) |
| Backend | Python 3.12, FastAPI, Pydantic v2, Uvicorn |
| Document parsing | PyMuPDF (PDF), python-docx (DOCX) |
| AI | Gemini via official Google GenAI SDK (`google-genai`), Developer API key from environment (`GEMINI_API_KEY`), model from environment (`GEMINI_MODEL`) |
| Auth | Firebase Authentication (emulator locally, real Firebase in deploy via ADC, switched purely by environment; no service account keys) |
| Data | PostgreSQL 18, async SQLAlchemy 2 with psycopg 3, Alembic migrations only |
| Storage | Swappable `StorageService` interface (`LocalStorageService` locally; cloud storage adapter in deploy) |
| Background jobs | Background jobs with execution state and status persisted in PostgreSQL; UI polls |
| Local stack | Docker Compose: `web`, `api`, `postgres`, `firebase-auth-emulator` only |
| Cloud | Cloud Run (2 services), Cloud SQL (PostgreSQL 18), Artifact Registry, Secret Manager, Cloud Build |
| Tests | pytest (backend), recorded Gemini fixtures |

Do not add dependencies without recording the reason in `docs/context/decisions.md`.

---

## 4. Repository layout

```
/
├── GEMINI.md                 # this file (single complete rulebook)
├── AGENTS.md                 # points to GEMINI.md
├── Makefile
├── docker-compose.yml
├── .env.example              # template; real .env never committed
├── firebase.json             # auth emulator config
├── infra/
│   └── docker/
│       └── firebase/         # Firebase Auth emulator Dockerfile
├── frontend/
│   ├── Dockerfile
│   ├── nginx.conf
│   └── src/
│       ├── pages/            # one folder per screen
│       ├── components/       # shared components
│       ├── components/ui/    # shadcn/ui primitives
│       ├── lib/api/          # API client
│       ├── lib/auth/         # Firebase auth wrapper
│       └── lib/types/        # GENERATED from backend OpenAPI — never hand-edit
├── backend/
│   ├── Dockerfile
│   ├── entrypoint.sh
│   ├── alembic.ini
│   ├── alembic/              # Alembic migrations (single source of truth for schema)
│   ├── app/
│   │   ├── main.py
│   │   ├── api/              # FastAPI routers only; thin
│   │   ├── core/             # config, auth dependency, database, errors, logging
│   │   ├── schemas/          # Pydantic models — single source of truth
│   │   ├── services/         # ingestion, requirements, analysis, verification, costs, scoring, synthesis, storage
│   │   ├── llm/              # the ONLY place that calls Gemini
│   │   │   └── prompts/      # versioned prompt files
│   │   └── repositories/     # SQLAlchemy sessions & queries only (scoped by user uid)
│   ├── tests/
│   │   ├── unit/
│   │   └── fixtures/llm/     # recorded Gemini responses
│   └── dataset/              # test-pack files
│       ├── requirements/
│       ├── proposals/
│       └── expected/         # ground truth — READ ONLY for agents
├── eval/                     # eval harness vs ground truth
├── uploads/                  # local file storage (gitignored)
└── docs/
    ├── context/
    │   ├── implementation-map.md
    │   ├── architecture.md
    │   └── decisions.md
    └── submission/
```

Keep this layout. If a new top-level folder is needed, record why in `decisions.md`.

---

## 5. Commands

| Command | Does |
| --- | --- |
| `make up` | Start full local stack (`web`, `api`, `postgres`, `firebase-auth-emulator`) |
| `make down` | Stop local stack |
| `make test` | Run backend unit tests (no live model calls) |
| `make eval` | Run pipeline on `backend/dataset/` with live Gemini; compare to `backend/dataset/expected/` |
| `make types` | Regenerate frontend types from backend OpenAPI |
| `make lint` | Lint backend and frontend |
| `make seed` | Create demo user in Auth emulator |
| `make migrate` | Run Alembic database migrations |

Every task ends with `make test` passing. Tasks touching schemas also run `make types`.

---

## 6. Domain rules

### Compliance statuses (exact values)
`Compliant` · `Non-compliant` · `Partially compliant` · `Not evidenced`

- `Compliant` — proposal explicitly supports the requirement. Evidence required.
- `Non-compliant` — proposal explicitly conflicts. Show both the requirement and the conflicting quote.
- `Partially compliant` — some elements covered. List covered and uncovered elements.
- `Not evidenced` — not enough information. Never assume either way. Always generates a clarification question.

### Risk / finding types (exact values)
`Exclusion` · `Omission` · `Ambiguity` · `Contradiction` · `Unknown cost`

- `Contradiction` shows both passages and is always `needs_review`.
- `Unknown cost` never carries an amount.

### Costs
- Currency INR. Common basis: **monthly**.
- Annual ÷ 12. Quarterly ÷ 3. Per-visit / per-unit with no stated frequency → `unknown`.
- GST always separate from base amount. Tax status: `inclusive` · `exclusive` · `not stated`.
- Each cost item is `included` · `excluded` · `optional` · `unknown`.
- Normalisation is Python code, not a model output.

### Scoring
- Criteria and default weights live in config, not code constants scattered around.
- Weights must sum to 100; otherwise normalise and report that normalisation happened.
- Output per vendor: each criterion score, its weight, its contribution, the total, and mandatory failures (separate list).
- Store the weights used with every result.
- Every scoring function has unit tests. Changing scoring without tests is forbidden.

### Evidence references
- Documents are split into segments with stable IDs: `{document_id}:{segment_index}`.
- Each segment stores `page` (PDF) or `section` (DOCX heading path).
- The model cites segment IDs only. Verification code resolves them.

---

## 7. Code rules

### Backend
- Routers are thin: validate input, call a service, return a schema. No business logic in routers.
- Every route depends on the auth dependency, except the public routes. Public routes: `/api/health`, `/health`, and the free trial enquiry endpoint `POST /api/trial-enquiries`. Any other public route needs a change to this rulebook first.
- Admin routes live in the /api/admin router, which sets the admin check once; the guard test asserts the route count.
- Data layer: PostgreSQL 18, async SQLAlchemy 2 with psycopg 3. All schema changes via Alembic migrations only. Repositories use SQLAlchemy sessions.
- Data isolation: every query filters by the authenticated Firebase uid. No route returns another user's data.
- Files: only accessed through the storage service interface (`StorageService`). Never touch the filesystem directly from routes.
- Auth: Firebase Auth only. Emulator locally, real Firebase in deploy, switched purely by environment. No service account key files ever.
- All Gemini calls go through `app/llm/`. Nothing else imports the Gemini SDK.
- AI: Gemini via official Google GenAI SDK (`google-genai`). Developer API key from environment (`GEMINI_API_KEY`), model name from environment (`GEMINI_MODEL`). Gemini extracts and analyses; scoring is deterministic Python, never model output.
- Long-running work (extraction, analysis) runs as background jobs with status persisted in PostgreSQL; UI polls.
- Model output is always schema-enforced (response schema = Pydantic model).
- Temperature ≤ 0.2. Bounded retries: max 2 on invalid output, then a visible error.
- Prompts are files in `app/llm/prompts/`, with a version header. Changing a prompt bumps its version.
- Never log document text or full model responses. Log IDs, counts, durations, error types.
- Each pipeline step is its own endpoint and is idempotent (re-run replaces that step's results).
- Editing requirements marks downstream results `stale`.

### Frontend
- Types come only from `lib/types/` (generated). Never hand-write API types.
- All API calls go through `lib/api/`, which attaches the Firebase ID token.
- Use shadcn/ui components and Tailwind tokens. No inline hex colours; colours live in the Tailwind theme.
- Every data view handles four states: loading, empty, error, success.
- Status and risk values render from the exact enum values above. One colour per status, defined once.

### Naming
- Name files and components by function; design screen IDs only in comments.

### Config and secrets
- All config via environment variables, documented in `.env.example`.
- Never commit secrets, keys, tokens, or real `.env` files.
- Locally `.env`; on Cloud Run, Secret Manager.

### Tests
- `make test` must not call Gemini live. Use recorded fixtures in `tests/fixtures/llm/`.
- Required test coverage: scoring, cost normalisation, quote verification, auth dependency, user scoping.

---

## 8. Forbidden

- Deleting files or folders unless the task explicitly says so.
- Editing anything in `backend/dataset/expected/`.
- Hand-editing `frontend/src/lib/types/`.
- Changing a schema without running `make types` and updating every call site and test mock.
- Calling Gemini outside `app/llm/`.
- Letting a model produce or adjust a score.
- Adding non-Google cloud services, analytics, or telemetry.
- Database migrations, data deletion, or anything touching real cloud resources unless the task explicitly says so.
- Force-pushing, rewriting history, or committing to anything other than the instructed branch.
- Using `rg`. Use `grep` for all searches.
- Guessing when the task is ambiguous. Do the unambiguous part, then list the ambiguity under Open issues.
- Using unapproved databases or bypassing PostgreSQL.
- Touching the filesystem directly from routes (always use `StorageService`).
- Hardcoding service account keys or committing JSON credentials.

---

## 9. Before changing a function signature

1. `grep` every call site, including tests and mocks (`monkeypatch.setattr`, `MagicMock`, lambda fakes, fixtures).
2. Update all of them in the same task.
3. List them in the change summary.

---

## 10. After every task (mandatory)

1. Run `make test` (and `make types` if schemas changed). Fix failures before finishing.
2. Update `docs/context/implementation-map.md` — what exists now, where, and its status.
3. Update `docs/context/architecture.md` if flow, services, or data shapes changed.
4. Append to `docs/context/decisions.md` — one dated line per decision: `YYYY-MM-DD — decision — reason`.
5. Commit with message: `P<n>: <short summary>`.
6. Output the change summary below, exactly in this format.

### Change summary format

```
## Change summary — P<n>

### Files
- added: ...
- modified: ...
- deleted: ... (only if instructed)

### Endpoints
- METHOD /api/... — purpose — new | changed | unchanged

### Schemas
- ModelName — new | changed (fields) | unchanged

### Tests
- make test: PASS | FAIL (count passed / failed)
- new tests: ...

### Docs updated
- implementation-map | architecture | decisions

### Expected outcome check
- <expected outcome from the prompt> — MET | NOT MET (why)

### Open issues
- ...
```

---

## 11. Context docs

`docs/context/` is the shared memory between humans, the reviewer, and agents.

- **implementation-map.md** — per component: responsibility, location, status (`done` · `partial` · `stub`), known gaps.
- **architecture.md** — containers, services, pipeline steps, data model, auth flow.
- **decisions.md** — append-only log. Never rewrite past entries; add a superseding entry instead.

Read all three at the start of every task.


## 12. Execution and verification (mandatory)

- Execute directly. No plan document, no approval step, unless the prompt says "plan first".
- Grep first and open only the matched lines. Do not read whole files.
- Type-check once at the end of the task, not after every edit.
- Never run a production web build in a task. Production builds happen only in make deploy. Web tasks verify with type-check only.
- Api tasks: run only affected tests while working, then the full test suite once at the end.
- No browser automation, no headless Chrome, no screenshots. The human does UI checks manually.
- Verify only with: unit/integration tests, type-check, lint, curl against running services, grep.
- If a check fails, fix and re-run that check only. Stop after 3 failed attempts and report.
- Commit only files this task created or changed, listed explicitly. Never stage everything. If git reports a lock, wait 30 seconds and retry, up to 3 times.
- Never revert files this task did not change; stop and report.
- Two lanes may run in parallel: api container and frontend container. Never edit files in the other lane's container. While another lane is running, do not edit the Makefile, compose file, Docker images, rulebook or docs, and do not build, start, stop or restart containers.
- Never edit files in the docs design folder. The design spec and screenshots are read-only inputs.
- Do not update context docs in a task unless the prompt asks; docs are synced at phase end.
- Seed and migrate only via Makefile targets.
- Never run any command that changes cloud resources. The human runs deploys.

## 13. UI and api consistency (free trial phase onward)

### 13.1 UI
1. Use the existing shadcn/ui components: Dialog, Input, Textarea, Select, Switch, Button, the shared confirm dialog. For a checkbox, use the shared native checkbox component. Do not add a UI library or a UI package.
2. Validate forms with plain React state, the same as existing forms. Do not add a form library.
3. Use theme tokens only. Do not write raw hex colours in components.
4. Primary buttons: orange with navy label. Text and links: navy. Never use orange for errors or status.
5. Errors: red text under the field, with an icon. Colour always comes with text.
6. Labels sit above the fields. Use a native label element linked to the field. Mark mandatory fields with an asterisk.
7. Use placeholders only. Never give form fields default values.
8. Put all user-facing trial copy and trial facts (14 days, 5 evaluations, support email) in one shared trial configuration. Do not repeat these literals in components.
9. Read the support email from configuration. Do not hard-code it.
10. Mobile: full-screen modal below 640 px, scrollable body, fixed action bar, touch targets 44 px or more.
11. Accessibility: focus trap in the modal, Esc closes, aria-invalid and aria-describedby on fields, focus moves to the first invalid field on submit.
12. Name files and components by function. Screen IDs go in comments only.
13. Do not change landing-page layout or sections outside the story.

### 13.2 Api
1. Follow the existing api layering: thin route, logic in a service, database access in a repository with async SQLAlchemy. Copy the pattern of the company "add location" route.
2. Use Pydantic schemas for every request and response. Trim strings. Lower-case emails.
3. The api owns validation rules. Web copies the same limits for early feedback only.
4. Errors use FastAPI HTTPException with detail. For trial errors, detail is an object with code and message. Do not add a global error handler.
5. Use Alembic only. Run migrations through the Makefile. One migration per phase if possible.
6. Read configuration from typed settings. Secrets use SecretStr. No hard-coded emails, limits, or hosts.
7. Never log secrets or full request bodies with personal data.
8. Public routes are listed in section 7 only. Every other endpoint stays sign-in only through the existing current-user dependency.
9. Put trial enforcement in one service function. Evaluation create, extraction start, and analysis start call it. Ask Vixen reaches it through the same service functions.
10. Read the visitor IP through one helper only.
11. Store times in UTC with time zone. Convert to IST only for display and email.
12. Write funnel events in the same transaction as the state change.
13. Use the standard library for SMTP. A new dependency follows section 3 and is also listed in the report.
14. Tests: fake mail sender, no real SMTP. Fakes decide by content, never by call order. Test exact edges: day 14 end, 5th versus 6th evaluation, duplicate inside and outside 24 hours, two creates at the same time.
15. Run affected tests while working, then the full suite once. Report passed, skipped, and failed separately.
