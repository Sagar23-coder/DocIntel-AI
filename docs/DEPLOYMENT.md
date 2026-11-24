# Public deployment — V4.1 release candidate

## Local first

Use `START_DOCINTEL.bat` in a fresh folder. Do not migrate the previous shared single-user database into the public demo. Create a new account, opt into cloud processing if intended, verify guest and account behavior, and run `START_DOCINTEL.bat --test`.

## Mandatory pre-launch gate

Follow `PRELAUNCH_SECURITY.md`. The single launcher accepts `--audit`. A real npm lockfile and successful audit are required by the Docker build and CI. Complete the independent scans and staging tests before opening public access.

## Public single-host setup

Use a Linux host with Docker Engine and Compose, DNS name pointing to the host, sufficient RAM/disk for the app and optional embeddings, and a firewall. Only TCP 80/443 should be internet-facing; restrict SSH to administration. Do not publish 8000, 8001, 11434 or storage services. Use one app worker and one app replica; embedded Qdrant, filesystem storage and in-memory controls are not a distributed SaaS architecture.

1. Use a **new dedicated Groq key** and verify the provider's billing plan, limits and monitoring. Do not allow accidental paid consumption. Set restrictive application quotas. Copy `.env.example` to a private `.env` with owner-only permissions. Never upload that file.
2. Provision a host data directory on encrypted storage (e.g. a properly configured encrypted disk or managed encrypted volume). Restrict it to the app UID/GID 10001; ensure the host directory exists. Encrypted backups and restore testing are your responsibility. SQLite and Qdrant use normal files and are not application-level encrypted; the live server can read them. Disk encryption protects lost disks/backups, not a compromised live host.
3. Fill these settings locally; use the real domain (no scheme, path, or port) and real encrypted directory. Set the confirmation only after verifying encryption. Docker Compose intentionally refuses startup without a domain and data directory, and the app refuses public mode without the encrypted-storage confirmation and isolated parser.

```dotenv
DOCINTEL_DOMAIN=
DOCINTEL_DATA_DIR=
DOCINTEL_ENCRYPTED_STORAGE_CONFIRMED=false
GROQ_API_KEY=
DOCINTEL_ALLOW_CLOUD=false
```

4. Review image tags in `compose.yaml` and base images in `Dockerfile`. Resolve and pin tested immutable image digests before a production launch. Review Python and npm audits and commit the real frontend lockfile. The supplied tags and compose configuration have not been pulled or executed in this environment.
5. On the host, build and launch:

```sh
docker compose up -d --build
```

6. Optional semantic retrieval: install the Nomic embedding model on the internal Ollama service:

```sh
docker compose exec ollama ollama pull nomic-embed-text
```

Groq general chat and BM25 fallback work without embeddings. Public mode does not allow local generation or heavy reranker/benchmark experiments. Caddy obtains TLS certificates using the configured DNS name. Confirm certificate validation and HTTP-to-HTTPS redirect in a browser. Do not bypass TLS failures.

## Security boundaries

Caddy is the sole published gateway. The app only trusts a specific ingress IP, with `X-Real-IP` overwritten by that ingress. Uvicorn proxy-header interpretation is disabled. The app requires HTTPS in public mode and validates the exact host and Origin of writes. The parser container has an internal network, no key and no workspace volume. Docker restrictions limit process privileges and resource usage. Do not connect untrusted services to the private networks; if the network layout changes, explicitly review the trusted ingress address. Do not enable access/body/header logging, and verify hosting proxies do not retain sensitive request content. Do not expose Docker daemon access.

The app uses username/password accounts without email recovery or MFA; plan a secure account recovery policy if needed. Public anonymous registration is bounded by IP throttling and an account count cap, not CAPTCHA or a complete bot defense. For open registration at scale, add verified registration or an edge bot challenge, a distributed rate limiter and a formal security review.

## Pre-launch acceptance tests

- [ ] Local `START_DOCINTEL.bat --test` succeeds, full frontend build and dependency audits pass.
- [ ] Guest sends general query, attaches test PDF, receives grounded answer, refreshes, sees empty chat and attachments. No guest content in DB, logs, browser persistent storage or backups. Groq retention remains separate.
- [ ] Create two test users in separate browser profiles. Verify account A documents, chat IDs, saved memories, settings and usage are not accessible or deletable by account B, even using known resource IDs. Verify stale tabs cannot access a newly signed-in account.
- [ ] Account logout, expiry, deletion, cloud consent revocation, cross-chat memory and source deletion behave as documented. Verify backups follow retention/deletion policies.
- [ ] Guest pool, personal and global quotas stop requests before additional inference; provider 429 and connectivity failures are handled. No paid fallback. Verify live quota headers in local mode and personal public counters.
- [ ] Public domain redirects HTTP to HTTPS; cookies Secure/HttpOnly/SameSite; correct Origin/Host enforced; direct private ports unreachable; parser cannot access workspace or key. Check real external HTTPS and container configuration.
- [ ] Run a dependency/container scanner, independent secret scan and authorized application security assessment against staging. Resolve findings before opening public access.
- [ ] Verify encrypted data directory and encrypted backup policy; inspect permissions and data retention. Confirm no personal old data, credentials, or real user records in the Git repository or public demo.

## Operational limitations

Guest mode does not save content; aggregate usage metadata persists for safety. Browser/OS/provider retention cannot be guaranteed. Saved account deletion removes active workspace files and credentials; backups and Groq-retained copies must be handled separately. The app does not promise secure forensic erasure on SSDs. Provider quotas and usage outside this app are independent. Prompt injection cannot be fully prevented by prompts. No formal pentest, live container run, external TLS test or full dependency audit was performed in the source packaging environment. Use a staging deployment before production.
