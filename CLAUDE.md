# CLAUDE.md: Expense Tracker

Personal expense tracker built by Bolaji (developer intern, learning Kubernetes and cloud).
Live at https://expenses.bolajiowola.dev. Code: github.com/44bolaji/expense-tracker.

## How to work with me
- I'm learning. Explain what each change does and why, in plain language, before or alongside the code.
- Keep changes small and focused. Tell me which files you changed.
- I work on Windows (PowerShell). Give commands in PowerShell syntax unless we're in Cloud Shell.
- Ask before anything that touches the live cluster, deletes data, or costs money.

## Architecture
```
Browser / iPhone Shortcut
  → Cloudflare DNS (expenses.bolajiowola.dev → static IP 8.232.233.9, "DNS only")
  → GKE Ingress (Google HTTPS load balancer, managed certificate, HTTP→HTTPS redirect)
  → Flask app × 2 (gunicorn, non-root container)  [Service: ClusterIP]
  → PostgreSQL 17 + 1 Gi PersistentVolumeClaim     [Service: ClusterIP, never public]
```
- Google Cloud project `project-a6f5f71f-c47b-4954-8c8`, region `northamerica-northeast1`,
  GKE Autopilot cluster `expense-cluster`, kubectl context name `cloud`.
- Images: `northamerica-northeast1-docker.pkg.dev/project-a6f5f71f-c47b-4954-8c8/expense/expense-tracker:<version>`
- Secrets live only in the Kubernetes Secret `expense-db`
  (keys: `username`, `password`, `secret-key`, `app-password`, `api-token`).
- Settings live in the ConfigMap `expense-config` (currency, budget, time zone, proxy hops, cookie security).

## Project layout
- `app.py`: Flask routes, SQLAlchemy model, login, `/api/expenses` (Apple Pay Shortcut), health checks (`/healthz`, `/readyz`)
- `templates/`, `static/`: HTML (Jinja), CSS, `app.js` (no inline JS/CSS: strict CSP)
- `Dockerfile`, `gunicorn.conf.py`: container image and production server
- `k8s/`: local kind cluster manifests (no login). `kind-config.yaml`: local cluster
- `k8s-gke/`: production manifests (`postgres.yaml`, `app.yaml`, `https.yaml`)
- `SECURITY.md`: threat model, risk register, roadmap. **Update it when security-relevant things change.**

## Commands
```powershell
# Run locally without Kubernetes (uses SQLite, no login)
pip install -r requirements.txt; python app.py           # http://localhost:8080

# Release a new version to GKE (replace X.Y.Z)
kubectl config use-context cloud
$IMG = "northamerica-northeast1-docker.pkg.dev/project-a6f5f71f-c47b-4954-8c8/expense/expense-tracker:X.Y.Z"
docker build -t $IMG . ; docker push $IMG
# set the same tag in k8s-gke/app.yaml, then:
kubectl apply -f k8s-gke/app.yaml
kubectl rollout status deployment/expense-tracker
kubectl rollout undo deployment/expense-tracker          # roll back if needed

# Save to GitHub
git add . ; git commit -m "vX.Y.Z: <what changed>" ; git tag vX.Y.Z ; git push ; git push --tags
```

## Conventions
- Semantic versioning: MAJOR (breaking), MINOR (new feature), PATCH (fix). Image tag = `X.Y.Z`, git tag = `vX.Y.Z`.
- Never reuse an image tag. Bump the version for every deploy.
- Pin dependency versions in `requirements.txt`.
- Database schema: `db.create_all()` only creates new tables, it does NOT alter existing ones.
  Adding or changing columns needs a migration plan (Alembic) before deploy. Flag this to me.

## Security rules (from my Secure Software Architecture course): always follow
1. **Least privilege.** Grant the smallest permission that works (IAM roles scoped to one resource, non-root containers, read-only where possible).
2. **Defense in depth.** Keep multiple layers: HTTPS + HSTS, login, rate limiting, CSRF tokens, CSP/security headers, server-side validation.
3. **Open design.** Security must not depend on hiding how the app works. The repo is public. Hiding versions/details is only an *extra* layer.
4. **Never trust the browser.** No secrets, tokens or the only copy of a security check in HTML/JS. Validate every input on the server.
5. **Secrets never go in code, git, images, logs, URLs or chat output.** Use the Kubernetes Secret; read them from environment variables.
6. **Use proven libraries for auth and crypto** (Flask-Limiter, Flask-WTF, Werkzeug, `hmac.compare_digest`, Google IAP). Don't hand-roll.
7. **Rate-limit and log** authentication and API endpoints. Prefer long passwords and 2FA over complexity rules.
8. **Reduce attack surface.** Don't expose new ports, services or public endpoints without a reason; the database stays internal.
9. **Keep the CSP strict.** No inline `<script>`, `onclick=`, or `style=` attributes; put JS in `static/app.js`, CSS in `static/style.css`.
10. **Use parameterized queries only** (SQLAlchemy). Never build SQL with string formatting. Keep Jinja auto-escaping on (no `|safe` on user data).
11. **Threat-model before building** a significant feature (what could go wrong, likelihood × impact) and note residual risk in `SECURITY.md`.
12. **Patch safely.** Test locally first, deploy with a rolling update, keep a rollback path. Don't rush untested patches to production.

## Privacy rules
- **Data minimization.** Store only what a feature needs (e.g. no card names/numbers from Apple Pay).
- Treat merchant names and notes as personal data. Don't log them.
- Before any multi-user feature: privacy notice (what, where, why, how long), retention policy, delete-my-data, strict per-user data isolation.

## Never do without asking me first
- `kind delete cluster`, deleting the PVC/disk, or anything that could lose expense data
- Changing IAM permissions, DNS, the static IP, or anything with a monthly cost (e.g. Cloud Armor)
- Running commands against the `cloud` context without checking `kubectl config get-contexts` first
