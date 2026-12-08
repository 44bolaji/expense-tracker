# Expense Tracker

A small web app for logging daily spending, built with Flask and PostgreSQL and deployed on Kubernetes.

## Features
- Add expenses with amount, category, date and a note
- Monthly total, optional monthly budget with a progress bar
- Breakdown by category
- Browse previous months, delete entries, export a month to CSV
- **Apple Pay auto-logging:** an iPhone Shortcuts "Wallet" automation posts each tap-to-pay purchase to `POST /api/expenses` (token-protected); the merchant name picks the category

## Security
Rate-limited login, CSRF tokens, strict Content-Security-Policy and security headers, HTTPS-only cookies + HSTS, secrets in Kubernetes Secrets, non-root container, least-privilege IAM. See [SECURITY.md](SECURITY.md) for the threat model, risk register and roadmap.

## Tech
- **Backend:** Python, Flask, SQLAlchemy, gunicorn
- **Database:** PostgreSQL (SQLite when run locally without a database)
- **Infrastructure:** Docker, Kubernetes (kind), PersistentVolumeClaim, ConfigMap, Secret, readiness and liveness probes

## Project layout
```
app.py              Flask app: routes, database model, health checks
templates/          HTML page
static/style.css    Styling
Dockerfile          Builds the container image
gunicorn.conf.py    Production web server settings
SECURITY.md         Threat model, risk register, roadmap
kind-config.yaml    Local cluster config: maps localhost:8081 to the app
k8s/postgres.yaml   Database: storage, Deployment, Service
k8s/app.yaml        App: settings (ConfigMap), Deployment (2 replicas), Service
```

## Run on Kubernetes (kind)
```bash
docker build -t expense-tracker:v1 .
kind create cluster --config kind-config.yaml   # maps localhost:8081 into the cluster
kind load docker-image expense-tracker:v1 --name dev

kubectl create secret generic expense-db \
  --from-literal=username=expenses \
  --from-literal=password=<choose-a-password> \
  --from-literal=secret-key=<any-long-random-string>

kubectl apply -f k8s/postgres.yaml
kubectl rollout status deployment/postgres
kubectl apply -f k8s/app.yaml
docker update --restart=unless-stopped dev-control-plane   # bring the cluster back after reboots
```
Open http://localhost:8081 (no port-forward needed)

The database password lives in a Kubernetes Secret created on the command line, so it never appears in this repository.
