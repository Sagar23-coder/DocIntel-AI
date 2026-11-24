# DocIntel AI — Secure Workspace

**Beyond the written word.** A premium conversational AI and document research workspace with automatic source routing, guest privacy, isolated accounts and transparent usage limits.

> V4.1 public-deployment release candidate. The source package is prepared for GitHub and a single-host HTTPS deployment. It is not a security certification or a guarantee of leak-free operation. Complete the deployment checklist before opening the service to strangers.

## Two ways to use DocIntel

| Guest (no login) | Saved workspace (account) |
| --- | --- |
| Ask general questions or attach temporary PDFs, DOCX, TXT and Markdown | Sign in using a username and password; no email or real name required |
| Browser memory only; refresh/close clears guest conversation and attachments | Persistent, account-isolated chats, documents, vectors and explicitly saved memory |
| Bounded context is resubmitted each turn; server uses a per-request in-memory SQLite database, not a guest data directory | BM25, Nomic/Qdrant semantic retrieval and RRF hybrid search; automatic general/document routing |
| Guest document retrieval uses BM25 and document overview sampling; no persistent vector indexing | Evidence Lens, model playground, retrieval trace and knowledge map |
| Guest AI answers are non-streaming; no cross-visit memory | General AI streams; document answers are returned after citation validation |

**Privacy:** Guest content is not saved by DocIntel. The shared guest pool stores only aggregate call timestamps/status/token counts and provider quota metadata for up to eight days; no guest account, IP, prompt, filename, document text or answer is recorded in that ledger. IP-derived rate buckets are process-memory-only. Groq may process and retain sent content under its own policies. Browser RAM, OS swap, reverse-proxy settings, cloud-provider retention and host backups are outside the application's guarantee. Never upload highly confidential material to an unreviewed deployment.

## Local quick start (Windows)

Prerequisites: Node.js 22 and npm. The Windows launcher detects Python 3.12 or 3.11 (including an existing compatible virtual environment). If neither is available, it offers to install Python 3.12 via Windows Package Manager (`winget`) after confirmation. Python 3.14 is not removed. If `winget` is unavailable, install Python 3.12 manually from python.org. Install Ollama separately for semantic indexing or offline generation. Groq cloud general chat and lexical document retrieval work without Ollama. Model downloads:

```powershell
ollama pull nomic-embed-text
# Optional offline model:
ollama pull qwen2.5:1.5b
```

Extract into a fresh folder and run the only Windows launcher:

```powershell
.\START_DOCINTEL.bat
```

It preserves an incompatible `.venv` as an ignored `.venv-incompatible-*` backup, creates a compatible environment, creates `.env` from `.env.example` if missing, opens it for editing, installs Python and frontend dependencies, builds React, then starts one loopback-only FastAPI server on `http://127.0.0.1:8000`. If using Groq, create a **new** key at https://console.groq.com/keys, configure it in `.env` on your own machine and enable `DOCINTEL_ALLOW_CLOUD=true`. Each user must also consent before using the cloud. Never paste the key into chat, UI or Git. Leave cloud disabled to use local models (where installed). Ctrl+C stops the application.

Run tests and build using the same launcher:

```powershell
.\START_DOCINTEL.bat --test
```

## Architecture

```mermaid
flowchart TD
  UI[React chat interface] --> B[Host / HTTPS / request boundary]
  B --> G[Guest request: in-memory SQLite]
  B --> A[Account session + tab binding]
  A --> S[Per-account SQLite + Qdrant directory]
  G --> R[Automatic intent routing and lexical retrieval]
  S --> R2[Automatic routing and hybrid retrieval]
  R --> Q[Server-side Groq quota gate]
  R2 --> Q
  Q --> L[Groq GPT-OSS 120B]
  R2 --> O[Optional local Ollama in local mode]
  G --> P[Bounded parser]
  S --> P
```

- Passwords are salted and hashed using scrypt. Sessions use random 256-bit tokens, hashed in the account registry, with expiry and logout. Public cookies are Secure, HttpOnly and SameSite=Strict. A per-tab binding prevents stale tabs from operating on a different account after a cookie changes.
- Workspace identity comes only from validated server-side sessions; callers cannot select a tenant by submitting an account identifier. Each account has a separate directory for SQLite and embedded Qdrant. No shared document collection.
- Cloud API secrets stay on the server, with outbound known-credential redaction as defense in depth. The browser never receives the provider credential. User and global budgets are reserved before each provider call, including routing/rewrite/repair calls.
- Guest abuse controls include per-IP process-memory rate limits and a shared persisted aggregate quota; account calls have separate personal rolling limits. The application is designed for one server process, not multiple replicas.
- Public Docker setup isolates PDF/DOCX parsing in a restricted, non-public container with no workspace volume or API key; local parsing uses a timeout-bounded subprocess. Plain text parsing is bounded. Content is untrusted and prompt injection protections are imperfect; models have no filesystem or execution tools.
- Public mode requires explicit allowed hostnames, verified TLS via a trusted ingress, operator-confirmed encrypted storage, and an isolated parser. See [deployment guide](docs/DEPLOYMENT.md) and [security notes](docs/SECURITY_REVIEW.md).

## API usage

Default application caps: 40 Groq calls per signed-in account in a rolling 24-hour window; 60 calls shared across all guests in a rolling 24-hour window; 800 global calls/day, 180,000 global tokens/day, 20 global calls/minute and 7,500 global reserved tokens/minute. Guest requests are also rate-limited per connection IP (12 chat requests/hour, 6 attachment extractions/hour). These are configurable application safeguards, **not guaranteed free provider quotas**. One chat can use multiple LLM calls, and long contexts can hit the conservative reservation cap. The sidebar shows personal or shared guest-pool remaining calls and rolling 24-hour/7-day usage. There is no invented weekly provider quota. Local signed-in mode can display last-reported Groq account headers; public mode hides those cross-user activity details. Check the provider's actual billing plan and quota independently.

## GitHub source release

This ZIP contains no live `.env`, API key, uploaded documents, saved memory, personal database, model weights, dependency folders or build output. Create your own `.env` locally. Never publish the old personal workspace's `data/` directory or Git history containing secrets.

```powershell
git init
git check-ignore -v .env
git add .
python scripts/check_repository.py --staged
git diff --cached --name-only
```

Review the staged file list and content before committing. CI runs the scanner, Python tests, dependency audits and frontend build. Commit the genuine npm-generated `frontend/package-lock.json` after installing dependencies; do not create a fake lockfile. Use an independent secret scanner and review dependency audit results. If any key was previously exposed, rotate it first.

## Public deployment

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). Use a fresh encrypted data directory and a dedicated Groq key with restrictive provider billing settings. Docker Compose supplies Caddy TLS ingress, app, isolated parser and Ollama; only gateway ports are published. The storage confirmation flag is an operator attestation, not an encryption verifier. No direct application-level encryption or formal penetration test is supplied. Do not make the service public until target-host tests pass. The public deployment uses Groq for generation, optional local Ollama embeddings, and excludes expensive evaluation/fine-tuning/reranking execution. The local Research Lab remains available for engineering experiments.

## Optional experiments (local only)

Install `backend/requirements-reranker.txt` into the local virtual environment for cross-encoder reranking. The `fine_tuning/` scripts and small synthetic dataset allow a separate LoRA experiment; training has not been performed and does not alter the Groq-hosted model. Retrieval benchmarks are fixture-based, not broad proof of factual accuracy.

## Release validation

The V4.1 release reported 67 automated backend tests passed; one real Qdrant test skipped because its dependency was unavailable in the build environment. Model-dependent tests used test doubles. The supplied source was scanned for common credential/private-artifact patterns, and TypeScript syntax was checked. Full npm dependency installation/build, live Groq inference, live Qdrant, Docker/TLS, dependency audits and external security testing must be completed on the target environment. AI accuracy and citation IDs do not guarantee factual correctness.

## V4.1 security review

Read `docs/PRELAUNCH_SECURITY.md` before publishing. Run the single launcher with `--test` for regression checks and `--audit` for independent security gates. The first successful npm install creates the real `frontend/package-lock.json`; commit it after review. CI and the Docker build intentionally require that lockfile. The original package does not include an invented lockfile.

### Windows launcher compatibility patch

This patch changes only local setup and this README. The V4.1 backend, frontend, deployment settings and security audit gates are unchanged. The Windows launcher flow has been reviewed but not executed on Windows in the packaging environment. If the old `.venv` is in use, stop its Python processes before retrying. Do not publish any `.venv-incompatible-*` backup. A fresh GitHub source tree should not contain local secrets or runtime data.
