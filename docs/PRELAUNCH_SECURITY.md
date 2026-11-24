# DocIntel AI V4.1 — seven-check pre-launch security review

Basis: the supplied nine-page **7 security checks before launch** PDF, following the priority order on page 9. The changes below were made on a fresh copy of V4.0, not on a user's live workspace. This is a release candidate, not a security certification.

## Findings and implemented changes

| PDF check | V4.0 finding | V4.1 change | Verification / remaining gate |
|---|---|---|---|
| 1. Secrets (p.4) | Environment-only Groq key; heuristic scanner; no independent history scan | Expanded key and credential-bearing URL patterns; staged/tracked scan; redacted Gitleaks directory and all-ref Git history scans in audit script / CI | Clean supplied source tree scanned. Independent Gitleaks and actual user's Git history pending. Revoke any key ever shared or committed. |
| 2. Access control (p.8) | Account-specific paths, session and workspace binding, private API default | Route inventory and additional cross-account tests for document reads/deletes/search and account preferences; guest routes stay temporary; invalid input rejected before workspace operations | Automated two-account tests pass; real two-browser staging tests required. SQLite/Qdrant, not Supabase; RLS instructions are not applicable. |
| 3. Packages (p.5) | No npm lockfile in V4.0; version ranges | Explicit Pydantic and Starlette dependencies, npm lifecycle scripts disabled during installation, CI/npm audit/lockfile gate and Python pip-audit gate; package inventory below | npm lockfile resolution failed (registry DNS); `npm audit` reported missing lockfile; pip-audit and Gitleaks unavailable locally. Generate real lockfile, audit exact dependency resolution, review vulnerabilities and pin audited Python/container artifacts before launch. |
| 4. Input validation (p.3) | Some models coerced values and ignored extras | Shared Pydantic input base forbids extras; strict primitive types; bounded document IDs, path IDs and guest nested data; rejects unexpected URL query params and bodies, wrong content types and extra multipart parts; schema errors 400 | Tests verify invalid types, oversized fields, unknown properties, malformed path IDs and multipart fields. SQL uses bound parameters; frontend renders untrusted Markdown as React text, not HTML. |
| 5. Rate limiting (p.2) | Broad IP and guest quotas, limited per-endpoint classes | All API routes have a rate class, expensive calls share buckets across equivalent routes, IP and account limits applied separately, 429 + Retry-After; provider quota errors return 429 on non-streaming routes | Regression tests cover account limits, shared IP limits, auth throttling, cloud quota and safe logs. Streaming responses that have already begun report an error event instead of changing HTTP status. Single-worker deployment only; shared distributed limiter needed before horizontal scaling. |
| 6. Uploads (p.7) | Size and parser isolation existed; incomplete real-content checks | PDF signature/end checks; UTF-8 and control-byte checks for text; DOCX ZIP structure checks, archive expansion, macro/embedded content and unsafe entry rejection. Exactly one file per upload; guest upload bytes capped at 5 MB. | Valid PDF/DOCX tests and invalid renamed/binary/archive tests pass. No uploaded original is stored or served, so random document UUIDs replace public filenames and no public/expiring download URLs are needed. Private extracted text is served only through account-authorized API. |
| 7. Errors (p.6) | Some provider exception strings could be shown | Fixed public error messages, safe reference IDs, status-only security events, generic 400/404/405/413/415/422 errors, custom 404 page, no raw provider bodies or validation input; framework debug disabled | Tests exercise provider errors and invalid requests; verify production logs/ingress settings manually. Raw request/response bodies, credentials, usernames and IPs are not logged by the application's security event logger. |

## Rate policy — exact route inventory

Values are rolling application safety limits, not a provider's promised free quota. The global IP limit is 240 requests/minute; provider request/token budgets and concurrency gates are independent. Limits can be tightened following abuse testing. Request counts reset on process restart; do not use multiple app replicas without a shared rate limiter. The cloud ledger persists separately.

| Rate class | IP allowance | Account allowance | Window |
|---|---:|---:|---|
| auth | 8 | 8 | 60 seconds |
| account_delete | 5 | 3 | 900 seconds |
| guest_chat | 12 | 12 | 3600 seconds |
| guest_upload | 6 | 6 | 3600 seconds |
| upload | 20 | 10 | 3600 seconds |
| ai | 30 | 15 | 60 seconds |
| search | 60 | 30 | 60 seconds |
| index | 8 | 4 | 60 seconds |
| evaluation | 4 | 2 | 60 seconds |
| read | 180 | 120 | 60 seconds |
| write | 60 | 40 | 60 seconds |
| health | 120 | 120 | 60 seconds |

Login also has a per-username throttle. The account limits are applied only with an authenticated session.

| Method | Route | Rate class | Access |
|---|---|---|---|
| GET | `/api/health` | health | Guest / session |
| GET | `/api/documents` | read | Authenticated workspace |
| POST | `/api/documents` | upload | Authenticated workspace |
| GET | `/api/documents/{ident}` | read | Authenticated workspace |
| DELETE | `/api/documents/{ident}` | write | Authenticated workspace |
| POST | `/api/search` | search | Authenticated workspace |
| GET | `/api/semantic/status` | read | Authenticated workspace |
| POST | `/api/semantic/index` | index | Authenticated workspace |
| GET | `/api/stats` | read | Authenticated workspace |
| GET | `/api/usage` | read | Guest / session |
| GET | `/api/generation/status` | read | Authenticated workspace |
| POST | `/api/research` | ai | Authenticated workspace |
| POST | `/api/research/auto` | ai | Authenticated workspace |
| GET | `/api/research/sessions` | read | Authenticated workspace |
| GET | `/api/research/sessions/{session}` | read | Authenticated workspace |
| DELETE | `/api/research/sessions/{session}` | write | Authenticated workspace |
| GET | `/api/knowledge-map` | index | Authenticated workspace |
| POST | `/api/playground` | ai | Authenticated workspace |
| POST | `/api/evaluation` | evaluation | Authenticated workspace |
| GET | `/api/evaluation/latest` | read | Authenticated workspace |
| GET | `/api/experiment/latest` | read | Authenticated workspace |
| POST | `/api/research/stream` | ai | Authenticated workspace |
| GET | `/api/memory` | read | Authenticated workspace |
| POST | `/api/memory` | write | Authenticated workspace |
| DELETE | `/api/memory/{ident}` | write | Authenticated workspace |
| DELETE | `/api/memory` | write | Authenticated workspace |
| PUT | `/api/memory/settings` | write | Authenticated workspace |
| PUT | `/api/model` | write | Authenticated workspace |
| GET | `/api/cloud-consent` | read | Authenticated workspace |
| PUT | `/api/cloud-consent` | write | Authenticated workspace |
| GET | `/api/account/me` | read | Guest / session |
| POST | `/api/account/register` | auth | Guest / session |
| POST | `/api/account/login` | auth | Guest / session |
| POST | `/api/account/logout` | write | Guest / session |
| DELETE | `/api/account` | account_delete | Authenticated workspace |
| POST | `/api/guest/extract` | guest_upload | Guest / session |
| POST | `/api/guest/chat` | guest_chat | Guest / session |

Private parser: `POST /extract/{extension}` is accessible only on the internal container network, one concurrent parse, bounded bytes and CPU/memory/time. Never publish its port.

## Request schema inventory

| Schema / input | Server enforcement |
|---|---|
| Credentials | username 3–32 allowed ASCII characters; password 12–128 chars; strict boolean consent; no extra fields |
| Account deletion | current password required, bounded string |
| Search / research / playground | query length 1–2,000; top-k integer 1–20; retrieval mode allowlist; bounded document/session IDs; strict boolean controls; bounded model name and numeric generation options |
| Automatic / stream | question 1–8,000; bounded session and document identifiers; no extra fields |
| Guest chat | question 1–8,000; max 3 documents, 8 history turns; validated UUIDs, unique IDs, page numbers and strict text fields; aggregate content caps; explicit boolean cloud consent |
| Guest extraction | bounded filename header; raw bytes ≤5 MiB; actual format validation |
| Registered extraction | exactly one multipart file, ≤20 MiB; actual format validation |
| Benchmark | allowed modes only; bounded list and top-k; strict boolean generation |
| Memory / consent / model settings | bounded text or strict boolean, model allowlist checked at service layer |
| Resource IDs | restricted path characters/length; numeric memory ID bounds; SQL parameter binding |
| No-body operations | unexpected bodies rejected; logout accepts empty JSON object; unknown query strings rejected |

## Ownership and storage inventory

`accounts.sqlite3` contains user identity, password hashes/salts and hashed session tokens; only authentication functions access it. Each authenticated account has its own `docintel.sqlite3` and Qdrant path under a server-generated account UUID. Tables `documents`, `chunks`, `research_turns`, `saved_memory`, `preferences`, `queries` are reached through this account-scoped store; no client-supplied owner ID is accepted. The Groq ledger tracks quota counts and token usage; user-facing snapshots are scoped, and public mode hides organization-wide provider headers. Guest chat uses request-local in-memory SQLite and browser RAM, not persistent content storage. The existing `docs/SECURITY_REVIEW.md` contains privacy and retention limitations. Public hosting requires encrypted volume/backups; no application-level database encryption or guarantee of forensic erasure.

## Dependency inventory

Direct dependencies retained because the project uses them: FastAPI / Starlette (HTTP), Uvicorn (server), Pydantic (schemas), python-multipart (uploads), PyMuPDF / python-docx (document parsing), HTTPX (provider/embedding HTTP), Qdrant client (vector storage), LangChain Core / Ollama (local generation), NumPy (PCA), python-dotenv (local config), pytest (tests). Their PyPI project pages exist. Frontend uses React, React DOM, Lucide React, Vite, TypeScript and React type declarations. Optional experiments use sentence-transformers, torch, transformers, peft and accelerate, which are not installed by the normal launcher. See each official registry package page; check publisher, repository, recent maintenance and exact resolved versions, including transitive and optional packages before enabling those experiments. This inventory is not a verified vulnerability or provenance report.

## Run the real independent checks before publishing

1. Extract a fresh copy; do not copy existing `.env`, `data/`, user documents or old `.git` history into the new public source folder. Back up the private project separately. Rotate any exposed Groq key in https://console.groq.com/keys first. Do not share it.
2. Run `START_DOCINTEL.bat` to install, generate `frontend/package-lock.json` from npm, build and locally launch. Stop the server before audits. Do not use a fabricated lockfile. The production Docker build and CI fail if the real lockfile is missing.
3. Stage only safe source (review the index before committing):

```powershell
git init
git check-ignore -v .env
git add .
python scripts/check_repository.py --staged
git diff --cached --name-only
```

Only after reviewing the staged files, make a local commit. Do not push before the following gates pass. On an existing repository use the existing Git history rather than reinitializing it to conceal a leak. If a secret was committed, revoke it first, then arrange safe history cleanup. Commit the generated npm lockfile.

4. Install Gitleaks from https://github.com/gitleaks/gitleaks/releases (verify the official release/checksum) and add it to PATH. Run the same single launcher in audit mode:

```powershell
.\START_DOCINTEL.bat --audit
```

It builds frontend, runs the source/staged check, independently scans tracked/nonignored source and all reachable Git refs using Gitleaks with redaction, runs `npm audit --audit-level=high`, `pip-audit` against Python requirements, `pip check`, and backend regression tests. It returns a failure status when required gates cannot run or fail. Review the reports locally; do not post raw findings or any credentials publicly. GitHub CI additionally runs these source/history, dependency and regression checks on a full checkout. Never automatically use `npm audit fix --force`. Review safe fixes, regenerate the lockfile and repeat tests. Python dependency and Docker image digest locking and a target-host vulnerability scan are still required for a reproducible production build. The environment used to create this ZIP cannot supply or verify those locks.

5. Test two separate browser profiles, guest refresh, direct resource IDs, logout, expired sessions, account deletion, abusive request throttling, oversized or invalid documents, HTML-like answers rendered as plain text, and errors with safe messages. Verify live Groq and Qdrant, encrypted host storage, TLS and actual Docker/ingress isolation. Follow `docs/DEPLOYMENT.md` before exposing a staging instance.

## Verification status in this source-packaging environment

- Backend regression suite: see final test result below. Cloud responses are mocked; no actual user credential is used.
- Source scanner: see final source-scan result below. No actual local user environment or Git history was provided.
- Gitleaks: executable unavailable; CI and local audit command prepared, not executed here.
- npm lockfile generation: failed with DNS resolution error to registry.npmjs.org; npm audit cannot run without the lockfile. No npm high/critical count is claimed. Full frontend build remains pending.
- pip-audit: executable/module unavailable. No vulnerability count is claimed. Qdrant/LangChain packages absent in packaging environment; live integrations remain to be verified.
- Docker, independent penetration testing, public TLS, encrypted storage and real cloud API: not verified. Do not describe this package as leak-proof or publicly production-approved.

### Before/after tests on disposable copies (no real accounts or documents)

| Synthetic request | V4.0 | V4.1 |
|---|---:|---:|
| Unknown extra JSON field | 200 | 400 |
| String instead of integer top-k | 200 | 400 |
| Unrecognized URL query parameter | 200 | 400 |
| Binary/control bytes disguised as text | 201 | 422 |

Final automated backend suite: **67 passed, 1 skipped** (Qdrant integration dependency unavailable). Source-tree heuristic scan: **71 files inspected, no matching secret/private artifact patterns**, before this documentation-only result update. Independent scanner results remain pending as described above.
