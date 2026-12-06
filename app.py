"""Expense tracker: a small Flask app backed by a SQL database."""
import csv
import hmac
import io
import os
import time
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from flask import Flask, Response, flash, redirect, render_template, request, session, url_for
from urllib.parse import quote_plus

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func, text
from sqlalchemy.exc import SQLAlchemyError

app = Flask(__name__)

# --- Settings (Kubernetes passes these in as environment variables) ---------
def database_url():
    """On Kubernetes, DB_HOST/DB_USER/DB_PASSWORD/DB_NAME point at Postgres.
    Locally, with none of them set, the app falls back to a SQLite file."""
    if os.getenv("DATABASE_URL"):
        return os.getenv("DATABASE_URL")
    if os.getenv("DB_HOST"):
        user = quote_plus(os.getenv("DB_USER", "postgres"))
        password = quote_plus(os.getenv("DB_PASSWORD", ""))
        host = os.getenv("DB_HOST")
        port = os.getenv("DB_PORT", "5432")
        name = os.getenv("DB_NAME", "expenses")
        return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{name}"
    return "sqlite:///expenses.db"


app.config["SQLALCHEMY_DATABASE_URI"] = database_url()
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-only-change-me")

# --- Login -------------------------------------------------------------------
# If APP_PASSWORD is set (it is on the cloud), every page needs a login.
# If it's empty (e.g. running on your laptop), the app stays open.
APP_PASSWORD = os.getenv("APP_PASSWORD", "")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,          # JavaScript can't read the login cookie
    SESSION_COOKIE_SAMESITE="Lax",         # other websites can't submit forms as you
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "false").lower() == "true",  # HTTPS-only cookie
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),  # stay logged in for 30 days
)

CURRENCY = os.getenv("CURRENCY", "$")
MONTHLY_BUDGET = Decimal(os.getenv("MONTHLY_BUDGET", "0") or "0")
CATEGORIES = [
    "Food & Groceries", "Eating Out", "Transport", "Rent & Bills",
    "Shopping", "Entertainment", "Health & Fitness", "Education", "Other",
]

db = SQLAlchemy(app)


class Expense(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    amount = db.Column(db.Numeric(10, 2), nullable=False)
    category = db.Column(db.String(40), nullable=False)
    spent_on = db.Column(db.Date, nullable=False, index=True)
    note = db.Column(db.String(200), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


def init_db(retries=15, delay=3):
    """Create tables, retrying while the database is still starting up."""
    for attempt in range(1, retries + 1):
        try:
            with app.app_context():
                db.create_all()
            print("Database ready.", flush=True)
            return
        except SQLAlchemyError as exc:
            print(f"Database not ready (attempt {attempt}/{retries}): {exc.__class__.__name__}", flush=True)
            time.sleep(delay)
    raise RuntimeError("Could not connect to the database.")


# --- Helpers -----------------------------------------------------------------
def parse_month(value):
    """'2026-12' -> date(2026, 12, 1). Falls back to the current month."""
    try:
        return datetime.strptime(value, "%Y-%m").date().replace(day=1)
    except (TypeError, ValueError):
        return date.today().replace(day=1)


def shift_month(first_day, step):
    month = first_day.month - 1 + step
    return date(first_day.year + month // 12, month % 12 + 1, 1)


def month_expenses(first_day):
    return Expense.query.filter(
        Expense.spent_on >= first_day,
        Expense.spent_on < shift_month(first_day, 1),
    )


@app.before_request
def require_login():
    if not APP_PASSWORD:
        return None
    if request.endpoint in ("login", "healthz", "readyz", "static"):
        return None
    if not session.get("logged_in"):
        return redirect(url_for("login", next=request.full_path if request.method == "GET" else None))
    return None


@app.context_processor
def inject_login_state():
    return {"login_enabled": bool(APP_PASSWORD)}


@app.template_filter("money")
def money(value):
    return f"{CURRENCY}{Decimal(value or 0):,.2f}"


# --- Pages -------------------------------------------------------------------
@app.route("/login", methods=["GET", "POST"])
def login():
    if not APP_PASSWORD:
        return redirect(url_for("index"))
    if request.method == "POST":
        attempt = request.form.get("password", "")
        if hmac.compare_digest(attempt.encode(), APP_PASSWORD.encode()):
            session.clear()
            session["logged_in"] = True
            session.permanent = True
            target = request.args.get("next") or ""
            # only follow links back into this site
            if not target.startswith("/") or target.startswith("//"):
                target = url_for("index")
            return redirect(target)
        time.sleep(1)  # slow down password guessing
        flash("Wrong password.", "error")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
def index():
    first_day = parse_month(request.args.get("month"))
    query = month_expenses(first_day)
    expenses = query.order_by(Expense.spent_on.desc(), Expense.id.desc()).all()

    by_category = (
        query.with_entities(Expense.category, func.sum(Expense.amount))
        .group_by(Expense.category)
        .order_by(func.sum(Expense.amount).desc())
        .all()
    )
    total = sum((Decimal(amount) for _, amount in by_category), Decimal("0"))
    biggest = max((Decimal(amount) for _, amount in by_category), default=Decimal("0"))

    return render_template(
        "index.html",
        expenses=expenses,
        by_category=[(c, Decimal(a)) for c, a in by_category],
        total=total,
        biggest=biggest,
        budget=MONTHLY_BUDGET,
        categories=CATEGORIES,
        month=first_day,
        prev_month=shift_month(first_day, -1).strftime("%Y-%m"),
        next_month=shift_month(first_day, 1).strftime("%Y-%m"),
        today=date.today().isoformat(),
        pod=os.getenv("HOSTNAME", "local"),
    )


@app.route("/add", methods=["POST"])
def add():
    try:
        amount = Decimal(request.form.get("amount", "").strip()).quantize(Decimal("0.01"))
        if amount <= 0:
            raise InvalidOperation
    except InvalidOperation:
        flash("Enter an amount greater than zero.", "error")
        return redirect(url_for("index"))

    category = request.form.get("category")
    if category not in CATEGORIES:
        flash("Pick a category from the list.", "error")
        return redirect(url_for("index"))

    try:
        spent_on = date.fromisoformat(request.form.get("spent_on", ""))
    except ValueError:
        spent_on = date.today()

    note = request.form.get("note", "").strip()[:200]
    db.session.add(Expense(amount=amount, category=category, spent_on=spent_on, note=note))
    db.session.commit()
    flash(f"Added {money(amount)} for {category}.", "ok")
    return redirect(url_for("index", month=spent_on.strftime("%Y-%m")))


@app.route("/delete/<int:expense_id>", methods=["POST"])
def delete(expense_id):
    expense = db.session.get(Expense, expense_id)
    month = request.form.get("month")
    if expense:
        db.session.delete(expense)
        db.session.commit()
        flash("Expense deleted.", "ok")
    return redirect(url_for("index", month=month))


@app.route("/export.csv")
def export_csv():
    first_day = parse_month(request.args.get("month"))
    rows = month_expenses(first_day).order_by(Expense.spent_on).all()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Date", "Category", "Amount", "Note"])
    for e in rows:
        writer.writerow([e.spent_on.isoformat(), e.category, f"{e.amount:.2f}", e.note])
    filename = f"expenses-{first_day:%Y-%m}.csv"
    return Response(
        buffer.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# --- Health checks used by Kubernetes ---------------------------------------
@app.route("/healthz")
def healthz():
    """Liveness: is the app process alive? (Doesn't touch the database.)"""
    return "ok", 200


@app.route("/readyz")
def readyz():
    """Readiness: can the app reach the database right now?"""
    try:
        db.session.execute(text("SELECT 1"))
        return "ready", 200
    except SQLAlchemyError:
        db.session.rollback()
        return "database unavailable", 503


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)
