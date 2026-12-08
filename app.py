"""Expense tracker: a small Flask app backed by a SQL database."""
import csv
import hmac
import io
import os
import re
import time
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from flask import Flask, Response, flash, jsonify, redirect, render_template, request, session, url_for
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix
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
TIMEZONE = ZoneInfo(os.getenv("TIMEZONE", "America/Halifax"))  # "today" means today where you live
API_TOKEN = os.getenv("API_TOKEN", "")  # lets your iPhone add expenses automatically
MONTHLY_BUDGET = Decimal(os.getenv("MONTHLY_BUDGET", "0") or "0")
CATEGORIES = [
    "Food & Groceries", "Eating Out", "Transport", "Rent & Bills",
    "Shopping", "Entertainment", "Health & Fitness", "Education", "Other",
]

db = SQLAlchemy(app)

# --- Security layers (defense in depth) --------------------------------------
# Behind Google's load balancer the visitor's real IP is in X-Forwarded-For.
# PROXY_HOPS=2 on GKE (client IP, then the load balancer); 0 when running locally.
PROXY_HOPS = int(os.getenv("PROXY_HOPS", "0"))
if PROXY_HOPS:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=PROXY_HOPS, x_proto=1)

# Rate limiting with a proven library (Flask-Limiter). Limits are per IP address.
limiter = Limiter(get_remote_address, app=app, storage_uri="memory://", default_limits=[])

# CSRF protection: every form carries a secret token that other websites can't know.
app.config["WTF_CSRF_TIME_LIMIT"] = None  # token lasts as long as the login session
csrf = CSRFProtect(app)

SECURE_HEADERS = {
    # Only load scripts, styles and images from this site; never allow framing.
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "form-action 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
}


@app.after_request
def add_security_headers(response):
    for name, value in SECURE_HEADERS.items():
        response.headers.setdefault(name, value)
    if app.config["SESSION_COOKIE_SECURE"]:
        # Tell browsers: only ever use HTTPS for this site, for the next year.
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.endpoint not in ("static",):
        response.headers["Cache-Control"] = "no-store"  # don't keep financial pages in caches
    return response


@app.errorhandler(CSRFError)
def csrf_failed(err):
    flash("Your session expired. Please try again.", "error")
    return redirect(url_for("login" if APP_PASSWORD and not session.get("logged_in") else "index"))


@app.errorhandler(429)
def too_many_requests(err):
    if request.path.startswith("/api/"):
        return jsonify(error="too many requests, slow down"), 429
    flash("Too many attempts. Wait 15 minutes and try again.", "error")
    return render_template("login.html"), 429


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
def today():
    """Today's date in your time zone (the server itself runs on UTC)."""
    return datetime.now(TIMEZONE).date()


# Merchant name -> category, checked in order (first match wins).
CATEGORY_RULES = [
    ("Eating Out", ["uber eats", "doordash", "skipthedishes", "skip the dishes", "tim hortons",
                    "starbucks", "mcdonald", "subway", "a&w", "wendy", "burger", "pizza", "kfc",
                    "popeyes", "restaurant", "cafe", "coffee", "sushi", "bar & grill", "pub"]),
    ("Food & Groceries", ["sobeys", "superstore", "no frills", "nofrills", "loblaw", "walmart",
                          "costco", "food basics", "foodland", "save easy", "metro", "farm",
                          "grocery", "market", "bulk barn"]),
    ("Transport", ["uber", "lyft", "esso", "irving", "petro", "shell", "ultramar", "gas",
                   "transit", "parking", "air canada", "westjet", "via rail", "maritime bus"]),
    ("Rent & Bills", ["rogers", "bell", "fido", "koodo", "virgin", "telus", "freedom",
                      "nova scotia power", "eastlink", "insurance", "rent"]),
    ("Health & Fitness", ["shoppers drug", "lawtons", "pharma", "goodlife", "fit4less",
                          "gym", "dental", "clinic", "sport chek"]),
    ("Entertainment", ["netflix", "spotify", "disney", "cineplex", "steam", "playstation",
                       "xbox", "nintendo", "apple music", "youtube", "ticketmaster"]),
    ("Education", ["udemy", "coursera", "chapters", "indigo", "bookstore", "university", "college"]),
    ("Shopping", ["amazon", "best buy", "winners", "canadian tire", "ikea", "h&m", "zara",
                  "dollarama", "apple.com", "apple store", "the bay", "old navy", "nike", "adidas"]),
]


def guess_category(merchant):
    name = (merchant or "").lower()
    for category, keywords in CATEGORY_RULES:
        if any(k in name for k in keywords):
            return category
    return "Other"


def parse_amount(value):
    """Turn '$12.34', 'CA$1,234.50', '12,34' or 12.34 into Decimal('12.34')."""
    text = str(value).strip()
    text = re.sub(r"[^0-9,.\-]", "", text)          # drop currency symbols, letters, spaces
    if "," in text and "." in text:
        text = text.replace(",", "")                   # 1,234.50 -> 1234.50
    elif "," in text:
        whole, _, frac = text.rpartition(",")
        text = f"{whole.replace(',', '')}.{frac}" if len(frac) == 2 else text.replace(",", "")
    amount = abs(Decimal(text)).quantize(Decimal("0.01"))
    if amount <= 0:
        raise InvalidOperation
    return amount


def parse_month(value):
    """'2026-12' -> date(2026, 12, 1). Falls back to the current month."""
    try:
        return datetime.strptime(value, "%Y-%m").date().replace(day=1)
    except (TypeError, ValueError):
        return today().replace(day=1)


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
    if request.endpoint in ("login", "healthz", "readyz", "static", "api_add_expense"):
        return None  # the API checks its own token instead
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
@limiter.limit("5 per 15 minutes", methods=["POST"])  # lockout after 5 failed tries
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
        time.sleep(1)  # slow down password guessing even more
        app.logger.warning("Failed login from %s", request.remote_addr)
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
        today=today().isoformat(),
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
        spent_on = today()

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


# --- API for the iPhone Shortcut ---------------------------------------------
@app.route("/api/expenses", methods=["POST"])
@csrf.exempt                      # the API uses its own token instead of a form token
@limiter.limit("60 per hour")
def api_add_expense():
    """Called by the iPhone Shortcuts "Wallet" automation after each Apple Pay tap.

    Expects:  Authorization: Bearer <API_TOKEN>
    JSON:     {"merchant": "Sobeys", "amount": "$12.34"}
    """
    if not API_TOKEN:
        return jsonify(error="API is turned off (no API_TOKEN set)"), 503
    sent = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(sent.encode(), API_TOKEN.encode()):
        time.sleep(1)
        app.logger.warning("Rejected API call from %s", request.remote_addr)
        return jsonify(error="unauthorized"), 401

    data = request.get_json(silent=True) or request.form.to_dict()
    try:
        amount = parse_amount(data.get("amount", ""))
    except (InvalidOperation, ValueError):
        return jsonify(error="amount missing or not a number", received=data.get("amount")), 400

    merchant = str(data.get("merchant") or "Unknown").strip()[:120]
    category = data.get("category") if data.get("category") in CATEGORIES else guess_category(merchant)
    note = f"{merchant} · Apple Pay"   # data minimization: the card used is not stored

    expense = Expense(amount=amount, category=category, spent_on=today(), note=note[:200])
    db.session.add(expense)
    db.session.commit()
    return jsonify(ok=True, id=expense.id, amount=str(amount), category=category, merchant=merchant), 201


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
