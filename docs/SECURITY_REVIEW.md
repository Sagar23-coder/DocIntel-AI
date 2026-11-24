# Security design and remaining risk (V4.1 addendum)

## Threat model

An unauthenticated internet visitor, authenticated malicious account, malicious uploaded document, compromised dependency, leaked provider credential, stale browser session, or misconfigured deployment could threaten availability and confidentiality. Source visibility is not a security boundary. The host operator, Docker administrator, reverse proxy, provider and encrypted-volume administrator remain trusted.

| V3.1 risk | V4.0 control | Remaining limitations |
| --- | --- | --- |
| Shared workspace | Hashed expiring session, mandatory account identity on saved endpoints, account-specific SQLite/Qdrant paths, per-tab binding | Single host/worker; no external identity provider/MFA/recovery |
| Unauthenticated data access | Explicit guest allowlist, session-based account authorization, cross-account tests | External penetration test still required |
| Quota exhaustion | Per-IP memory limits, persisted per-account/global rolling caps, bounded concurrent work and token reservation | Distributed bots, external provider usage, cost-plan changes; edge abuse protection still needed |
| API secret exposure | Backend-only `.env`, fixed provider endpoint, no raw provider errors, outbound credential-pattern redaction, no browser key | Host compromise, user-pasted secrets, provider compromise; scanner not exhaustive |
| Data-at-rest exposure | Account folders restricted, SQLite secure_delete, operator-required encrypted volume and encrypted backups | No application-layer encryption; live host compromise still exposes decrypted data |
| Insecure transport | Public TLS/Host/Origin gate, Caddy ingress, secure cookies, no private port publishing | Target-host configuration and TLS must be independently verified |
| Malicious uploads | Size/page/text/chunk limits, public isolated parser container, local subprocess timeout, restricted resource limits | Not a formally verified sandbox; parser/dependency vulnerabilities remain possible |
| Prompt injection | Treat document content as untrusted; bounded evidence, source IDs, no external tools/filesystem access | Model can still give misleading answers; factual verification needed |
| Data retention | Guest browser RAM and per-request in-memory DB, no content retention; active account deletion; bounded saved history and memory; document deletion clears related snapshots/memory; memory deletion disables cross-chat recall | Old transcripts/backups/provider records separate; no guaranteed forensic erasure |
| Dependency supply chain | CI dependency audit hooks, no `latest` Ollama default, source scanner | No fully resolved dependency lock or verified image digests from packaging environment; require audit/build before deployment |

## Tests

V4.0 baseline: 53 backend tests passed (one Qdrant integration test skipped), including guest persistence checks with mocked Groq, outbound credential redaction, account isolation, stale-tab rejection, auth throttling, session hashes/expiry/logout, HTTPS/CSRF, quota and deletion tests. This is an engineering regression suite, not a vulnerability certification. Live cloud, full frontend build, Docker runtime, external ingress and independent penetration testing remain required.

## Guest privacy details

Guest files are submitted as raw bytes, not multipart uploads that can spool to disk. PDF/DOCX parsing in public mode occurs in a container with no workspace storage or secret environment. Extracted text is returned to browser memory, then resubmitted in bounded form with the next question. A request-local in-memory SQLite database is closed after answering. Guest documents are not indexed into persistent Qdrant and guest memory cannot be saved. Refresh/close clears browser state; restored back-forward cached guest pages clear their state as well. A shared aggregate Groq ledger stores counts, timestamps, status and token usage, not messages, filenames or IPs. No provider key is included in prompt data. The provider's privacy/retention rules still apply to cloud requests.

Do not advertise "zero leak", "hack-proof", "zero retention everywhere", or "production certified". Disclose cloud processing, limits, active storage deletion behavior and residual risks.

See [PRELAUNCH_SECURITY.md](PRELAUNCH_SECURITY.md) for the V4.1 PDF-based review and current test status.
