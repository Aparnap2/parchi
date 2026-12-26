# Security Policy

## Reporting a Vulnerability
Do **not** open a public GitHub issue for security vulnerabilities, credential leaks, or authorization bypasses.

Use GitHub's private vulnerability reporting (**Security → Report a vulnerability**) on this repository, with:
- Steps to reproduce or minimal test case.
- Affected files/endpoints.
- Impact assessment (tenant isolation, owner approval bypass, financial tampering, secret exposure).

## Scope
See [docs/security.md](docs/security.md) and [docs/evidence/security-checks.md](docs/evidence/security-checks.md) for the security model (forced PostgreSQL RLS, non-owner `parchi_app`, single-use hashed callback tokens, webhook secret verification, append-only audit log, and Semgrep CE gates).
