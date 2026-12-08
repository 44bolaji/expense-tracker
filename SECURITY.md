# Security

How the Expense Tracker is protected, what risks remain, and what's planned.
Last reviewed: 8 December 2026 (v1.1.0).

## 1. What we're protecting (assets)
| Asset | Why it matters |
|---|---|
| Expense records (amounts, dates, merchant notes) | Personal financial data; merchant names can reveal routines and location (PII-adjacent) |
| App login password | The only key to the web app |
| API token | Lets the iPhone Shortcut add expenses |
| Database password, Flask secret key | Access to the database / ability to forge sessions |
| Google Cloud account | Control of all infrastructure and billing |

## 2. How it's built (trust boundaries)
```
Internet ──HTTPS──> Google load balancer (Ingress, managed TLS cert)
                         │  only public entry point
                         ▼
                  Flask app × 2 (non-root, GKE Autopilot)
                         │  internal only (ClusterIP)
                         ▼
                  PostgreSQL + persistent disk (encrypted at rest by Google)
```
Entry points: the web pages (password login), `POST /api/expenses` (bearer token), Google Cloud console / kubectl (Google account).

## 3. Threat model (STRIDE)
| Threat | Example | Controls in place |
|---|---|---|
| **Spoofing** | Guessing the login password or API token | Server-side checks only; constant-time comparison; rate limit 5 login attempts / 15 min per IP; 60 API calls / hour; failed attempts logged |
| **Tampering** | Another site submits a form as you (CSRF); SQL injection | CSRF tokens on every form (Flask-WTF) + SameSite cookies; parameterized SQL (SQLAlchemy) |
| **Repudiation** | Not knowing who tried to get in | Failed logins and rejected API calls logged with IP (GKE logs) |
| **Information disclosure** | Traffic sniffing; XSS stealing the session; leaking versions | HTTPS + HSTS; Secure/HttpOnly cookies; Content-Security-Policy (no inline scripts); Jinja auto-escaping; `no-store` caching; server version hidden; secrets in Kubernetes Secrets, never in code or the browser |
| **Denial of service** | Flooding the site | Google load balancer; rate limits; 2 replicas; health checks restart failed pods |
| **Elevation of privilege** | Escaping the container; abusing cloud permissions | Container runs as non-root; cluster has read-only access to one image repository (least privilege); database not reachable from the internet |

## 4. Risk register (likelihood × impact, each 1–5)
| # | Risk | L | I | Score | Control / plan | Residual |
|---|---|---|---|---|---|---|
| R1 | Password guessed or reused from a breach | 2 | 5 | 10 | Rate limiting, long password. **Plan:** Identity-Aware Proxy (Google sign-in + 2FA) | Medium until IAP |
| R2 | Data loss (disk failure, accidental deletion) | 2 | 5 | 10 | **Plan:** daily disk snapshots | High until backups |
| R3 | Vulnerable dependency (e.g. Flask CVE) | 3 | 3 | 9 | Pinned versions. **Plan:** pip-audit + Dependabot in CI | Medium |
| R4 | API token leaked from the phone | 2 | 2 | 4 | Token can only *add* expenses; rotate with `kubectl patch secret` | Low |
| R5 | Web attacks (SQLi/XSS) | 2 | 4 | 8 | Framework protections + CSP. **Plan:** Cloud Armor WAF (weigh cost vs. benefit) | Low |
| R6 | Cloud account compromise | 1 | 5 | 5 | Google account 2FA, budget alert | Low |

Notes: rate limits are counted per app replica (2 replicas ⇒ up to 2× the limit); accepted as residual risk until limits move to a shared store or the edge (Cloud Armor).

## 5. Patch management
1. Dependabot / `pip-audit` flags an update → 2. test locally (kind) → 3. build a new version tag →
4. rolling update on GKE → 5. watch `kubectl rollout status`; `kubectl rollout undo` if anything breaks.
GKE Autopilot patches the cluster and nodes automatically.

## 6. Privacy
- Data stored: amount, category, date, optional note (merchant name for Apple Pay entries). No card numbers or card names.
- Where: PostgreSQL on Google Cloud, Montréal region (northamerica-northeast1).
- Single user today. **Before anyone else uses the app:** privacy notice (what/where/why/how long), retention policy, "delete my data", per-user isolation, and a fresh threat model.

## 7. Roadmap
- [x] v1.1.0: rate limiting, CSRF tokens, security headers + CSP, hidden server version, data minimization, this document
- [ ] Identity-Aware Proxy (proven sign-in + 2FA)
- [ ] Daily database backups
- [ ] CI: bandit (security linting), pip-audit, Dependabot
- [ ] OWASP ZAP baseline scan of the live site
- [ ] Cloud Armor WAF (cost review first)
