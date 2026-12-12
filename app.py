import os
import re
import secrets
import sqlite3
from datetime import date
from io import BytesIO
from pathlib import Path

from flask import (
    Flask, Response, abort, flash, g, redirect, render_template, request, session, url_for
)
from flask_wtf.csrf import CSRFProtect
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("CAMPUS_SHARE_SECRET_KEY")
app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024
CSRFProtect(app)

database_path = Path(app.instance_path) / "campus_share.sqlite3"
CATEGORIES = ("Calculators", "Books", "Sports", "Electronics", "Tools", "Other")
PHOTO_LIMIT = 5 * 1024 * 1024
PHOTO_FORMATS = ("JPEG", "PNG", "WEBP")

OVERDUE_BORROWERS_SQL = """
    SELECT borrower_id
    FROM borrow_requests
    WHERE status = 'collected' AND due_date < :today
"""


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(database_path)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@app.cli.command("init-db")
def init_db():
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with app.open_resource("schema.sql") as schema_file:
        get_db().executescript(schema_file.read().decode("utf-8"))
    print("Database initialized.")


@app.get("/")
def home():
    user = None
    user_id = session.get("user_id")
    if user_id is not None:
        user = get_db().execute(
            "SELECT id, name FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    return render_template("home.html", user=user)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not name or "@" not in email or len(password) < 8:
            flash("Enter your name, an email address, and a password of at least 8 characters.")
            return render_template("auth.html", registering=True), 400

        password_hash = generate_password_hash(password)
        db = get_db()
        try:
            with db:
                db.execute(
                    "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                    (name, email, password_hash),
                )
        except sqlite3.IntegrityError:
            flash("This email is already registered.")
            return render_template("auth.html", registering=True), 409

        flash("Account created. You can now log in.")
        return redirect(url_for("login"))

    return render_template("auth.html", registering=True)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = get_db().execute(
            "SELECT id, password_hash FROM users WHERE email = ?", (email,)
        ).fetchone()

        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Email or password is incorrect.")
            return render_template("auth.html", registering=False), 401

        session.clear()
        session["user_id"] = user["id"]
        return redirect(url_for("home"))

    return render_template("auth.html", registering=False)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


@app.get("/items")
def browse_items():
    query = request.args.get("q", "").strip()
    category = request.args.get("category", "")
    item_id = request.args.get("item", type=int)

    if category not in CATEGORIES:
        category = ""
    if item_id is not None and not 0 < item_id <= 2**63 - 1:
        abort(404)

    items = get_db().execute(
        """
        SELECT items.*, users.name AS owner_name,
            item_photos.item_id IS NOT NULL AS has_photo,
            CASE active_loan.status
                WHEN 'approved' THEN 'Reserved'
                WHEN 'collected' THEN 'On loan'
                ELSE 'Available'
            END AS availability
        FROM items
        JOIN users ON users.id = items.owner_id
        LEFT JOIN item_photos ON item_photos.item_id = items.id
        LEFT JOIN borrow_requests AS active_loan
            ON active_loan.item_id = items.id
            AND active_loan.status IN ('approved', 'collected')
        WHERE (instr(lower(items.title), lower(?)) > 0
            OR instr(lower(items.description), lower(?)) > 0)
            AND (? = '' OR items.category = ?)
            AND (? IS NULL OR items.id = ?)
        ORDER BY items.id DESC
        """,
        (query, query, category, category, item_id, item_id),
    ).fetchall()

    return render_template(
        "items.html",
        items=items,
        categories=CATEGORIES,
        query=query,
        category=category,
        item_id=item_id,
        today=date.today().isoformat(),
    )


def normalize_photo(upload):
    data = upload.stream.read(PHOTO_LIMIT + 1)
    if len(data) > PHOTO_LIMIT:
        raise ValueError("Choose a photo that is 5 MB or smaller.")

    try:
        with Image.open(BytesIO(data), formats=PHOTO_FORMATS) as source:
            if source.width * source.height > 24_000_000:
                raise ValueError("Choose a photo with 24 megapixels or fewer.")

            photo = ImageOps.exif_transpose(source)
            photo.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
            # Build a fresh RGB image so the stored file has no upload metadata.
            rgba = photo.convert("RGBA")
            rgb = Image.new("RGB", rgba.size, "white")
            rgb.paste(rgba, mask=rgba.getchannel("A"))
            output = BytesIO()
            rgb.save(output, format="JPEG", quality=85, optimize=True)
            return output.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError):
        raise ValueError("Choose a valid JPG, PNG, or WebP image.") from None


@app.errorhandler(413)
def request_too_large(error):
    if request.endpoint != "new_item" or session.get("user_id") is None:
        return error
    return render_template(
        "new_item.html",
        categories=CATEGORIES,
        form={},
        error="The upload is too large. Choose a photo that is 5 MB or smaller.",
    ), 413


def valid_listing_text(title, description):
    return 1 <= len(title) <= 80 and 1 <= len(description) <= 500


@app.route("/items/new", methods=["GET", "POST"])
def new_item():
    user_id = session.get("user_id")
    if user_id is None:
        flash("Log in to list an item.")
        return redirect(url_for("login"))

    if request.method == "GET":
        return render_template("new_item.html", categories=CATEGORIES, form={})

    form = request.form
    title = form.get("title", "").strip()
    category = form.get("category", "")
    description = form.get("description", "").strip()
    pickup_location = form.get("pickup_location", "").strip()

    if (
        not valid_listing_text(title, description)
        or category not in CATEGORIES
        or not 1 <= len(pickup_location) <= 100
    ):
        return render_template(
            "new_item.html",
            categories=CATEGORIES,
            form=form,
            error="Complete the required fields, choose a category, and check the character limits.",
        ), 400

    photo = None
    upload = request.files.get("photo")
    if upload and upload.filename:
        try:
            photo = normalize_photo(upload)
        except ValueError as error:
            return render_template(
                "new_item.html", categories=CATEGORIES, form=form, error=str(error)
            ), 400

    db = get_db()
    with db:
        listing = db.execute(
            """
            INSERT INTO items (owner_id, title, category, description, pickup_location)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, title, category, description, pickup_location),
        )
        if photo is not None:
            db.execute(
                "INSERT INTO item_photos (item_id, jpeg) VALUES (?, ?)",
                (listing.lastrowid, photo),
            )

    flash("Your item is listed.")
    return redirect(url_for("browse_items"))


@app.route("/items/<int:item_id>/edit", methods=["GET", "POST"])
def edit_item(item_id):
    user_id = session.get("user_id")
    if user_id is None:
        flash("Log in to edit an item.")
        return redirect(url_for("login"))

    if not 0 < item_id <= 2**63 - 1:
        abort(404)

    db = get_db()
    item = db.execute(
        "SELECT title, description FROM items WHERE id = ? AND owner_id = ?",
        (item_id, user_id),
    ).fetchone()
    if item is None:
        abort(404)

    if request.method == "GET":
        return render_template(
            "edit_item.html", item_id=item_id,
            title=item["title"], description=item["description"],
        )

    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    if not valid_listing_text(title, description):
        return render_template(
            "edit_item.html", item_id=item_id,
            title=title, description=description,
            error="Enter an item name of 1–80 characters and a description of 1–500 characters.",
        ), 400

    with db:
        updated = db.execute(
            """
            UPDATE items
            SET title = ?, description = ?
            WHERE id = ? AND owner_id = ?
            """,
            (title, description, item_id, user_id),
        )
        if updated.rowcount == 0:
            abort(404)

    flash("Your listing was updated.")
    return redirect(url_for("browse_items", item=item_id))


@app.get("/items/<int:item_id>/photo")
def item_photo(item_id):
    if not 0 < item_id <= 2**63 - 1:
        abort(404)
    photo = get_db().execute(
        "SELECT jpeg FROM item_photos WHERE item_id = ?", (item_id,)
    ).fetchone()
    if photo is None:
        abort(404)
    return Response(
        photo["jpeg"], mimetype="image/jpeg",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@app.post("/items/<int:item_id>/borrow")
def request_borrow(item_id):
    user_id = session.get("user_id")
    if user_id is None:
        flash("Log in to request an item.")
        return redirect(url_for("login"))

    try:
        due_date = date.fromisoformat(request.form.get("due_date", ""))
    except ValueError:
        flash("Choose a valid return date.")
        return redirect(url_for("browse_items"))

    today = date.today()
    if due_date < today:
        flash("Choose a return date of today or later.")
        return redirect(url_for("browse_items"))

    db = get_db()
    params = {
        "borrower_id": user_id,
        "item_id": item_id,
        "due_date": due_date.isoformat(),
        "today": today.isoformat(),
    }

    on_hold = False
    with db:
        result = db.execute(
            f"""
            INSERT INTO borrow_requests (item_id, borrower_id, due_date)
            SELECT items.id, :borrower_id, :due_date
            FROM items
            WHERE items.id = :item_id
                AND items.owner_id <> :borrower_id
                AND :borrower_id NOT IN ({OVERDUE_BORROWERS_SQL})
                AND NOT EXISTS (
                    SELECT 1
                    FROM borrow_requests
                    WHERE borrow_requests.item_id = items.id
                        AND (
                            status IN ('approved', 'collected')
                            OR (status = 'pending' AND borrower_id = :borrower_id)
                        )
                )
            """,
            params,
        ).rowcount

        if result == 0:
            on_hold = db.execute(
                f"SELECT :borrower_id IN ({OVERDUE_BORROWERS_SQL})", params
            ).fetchone()[0]

    if on_hold:
        flash("Return all overdue items before requesting another item.")
        return redirect(url_for("activity"))

    if result == 0:
        flash("This item is unavailable, is yours, or already has a pending request from you.")
        return redirect(url_for("browse_items"))

    flash("Borrow request sent. The owner can review it in My Activity.")
    return redirect(url_for("activity"))


@app.get("/activity")
def activity():
    user_id = session.get("user_id")
    if user_id is None:
        flash("Log in to view your activity.")
        return redirect(url_for("login"))

    requests = get_db().execute(
        """
        SELECT borrow_requests.id, borrow_requests.borrower_id,
            borrow_requests.due_date, borrow_requests.status,
            CASE
                WHEN borrow_requests.borrower_id = ?
                    AND borrow_requests.status = 'approved'
                THEN borrow_requests.pickup_code
            END AS pickup_code,
            items.title, items.owner_id, items.pickup_location,
            borrower.name AS borrower_name, owner.name AS owner_name
        FROM borrow_requests
        JOIN items ON items.id = borrow_requests.item_id
        JOIN users AS borrower ON borrower.id = borrow_requests.borrower_id
        JOIN users AS owner ON owner.id = items.owner_id
        WHERE borrow_requests.borrower_id = ? OR items.owner_id = ?
        ORDER BY borrow_requests.id DESC
        """,
        (user_id, user_id, user_id),
    ).fetchall()

    return render_template(
        "activity.html",
        borrowing=[loan for loan in requests if loan["borrower_id"] == user_id],
        lending=[loan for loan in requests if loan["owner_id"] == user_id],
        today=date.today().isoformat(),
    )


@app.post("/requests/<int:request_id>/<decision>")
def decide_request(request_id, decision):
    user_id = session.get("user_id")
    if user_id is None:
        flash("Log in to manage borrow requests.")
        return redirect(url_for("login"))

    if decision not in ("approve", "decline"):
        abort(404)

    if decision == "approve":
        status = "approved"
        pickup_code = f"{secrets.randbelow(1_000_000):06d}"
    else:
        status = "declined"
        pickup_code = None

    db = get_db()
    params = {
        "status": status,
        "pickup_code": pickup_code,
        "request_id": request_id,
        "owner_id": user_id,
        "today": date.today().isoformat(),
    }
    on_hold = False

    try:
        with db:
            result = db.execute(
                f"""
                UPDATE borrow_requests
                SET status = :status, pickup_code = :pickup_code
                WHERE id = :request_id AND status = 'pending'
                    AND item_id IN (SELECT id FROM items WHERE owner_id = :owner_id)
                    AND (
                        :status = 'declined'
                        OR (
                            due_date >= :today
                            AND borrower_id NOT IN ({OVERDUE_BORROWERS_SQL})
                        )
                    )
                """,
                params,
            ).rowcount

            if result == 0 and decision == "approve":
                on_hold = db.execute(
                    f"""
                    SELECT 1
                    FROM borrow_requests AS target
                    JOIN items ON items.id = target.item_id
                    WHERE target.id = :request_id AND target.status = 'pending'
                        AND items.owner_id = :owner_id AND target.due_date >= :today
                        AND target.borrower_id IN ({OVERDUE_BORROWERS_SQL})
                    """,
                    params,
                ).fetchone() is not None
    except sqlite3.IntegrityError:
        flash("This item already has an approved request or is out on loan.")
        return redirect(url_for("activity"))

    if on_hold:
        flash("This request stays pending until the borrower returns all overdue items.")
    elif result == 0:
        flash("This request could not be updated. It may have expired or already been handled.")
    elif decision == "approve":
        flash("Request approved. The item is now reserved.")
    else:
        flash("Request declined.")

    return redirect(url_for("activity"))


@app.post("/loans/<int:request_id>/pickup")
def confirm_pickup(request_id):
    user_id = session.get("user_id")
    if user_id is None:
        flash("Log in to confirm pickup.")
        return redirect(url_for("login"))

    code = request.form.get("pickup_code", "").strip()
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        flash("Enter the six-digit code shown by the borrower.")
        return redirect(url_for("activity"))

    db = get_db()
    with db:
        result = db.execute(
            """
            UPDATE borrow_requests
            SET status = 'collected', pickup_code = NULL
            WHERE id = ? AND status = 'approved' AND pickup_code = ?
                AND item_id IN (SELECT id FROM items WHERE owner_id = ?)
            """,
            (request_id, code, user_id),
        )

    if result.rowcount == 1:
        flash("Pickup confirmed. The item is now on loan.")
    else:
        flash("Pickup could not be confirmed. Check the code and the loan status.")

    return redirect(url_for("activity"))


@app.post("/loans/<int:request_id>/return")
def confirm_return(request_id):
    user_id = session.get("user_id")
    if user_id is None:
        flash("Log in to confirm a return.")
        return redirect(url_for("login"))

    db = get_db()
    with db:
        result = db.execute(
            """
            UPDATE borrow_requests
            SET status = 'returned'
            WHERE id = ? AND status = 'collected'
                AND item_id IN (SELECT id FROM items WHERE owner_id = ?)
            """,
            (request_id, user_id),
        )

    if result.rowcount == 1:
        flash("Return confirmed. The item is available to borrow again.")
    else:
        flash("This return could not be confirmed. Refresh and check the loan status.")

    return redirect(url_for("activity"))


def item_keywords(title):
    words = re.findall(r"[^\W_]+", title.casefold())
    common_words = {"and", "for", "need", "needed", "the", "with", "please"}
    return {word for word in words if len(word) >= 2 and word not in common_words}


@app.get("/wanted")
def wanted_board():
    user_id = session.get("user_id")
    today = date.today().isoformat()
    db = get_db()

    posts = db.execute(
        """
        SELECT wanted_posts.*, users.name AS poster_name
        FROM wanted_posts
        JOIN users ON users.id = wanted_posts.posted_by
        WHERE wanted_posts.closed_at IS NULL AND wanted_posts.needed_by >= ?
        ORDER BY wanted_posts.needed_by, wanted_posts.id DESC
        """,
        (today,),
    ).fetchall()

    matches = {}
    own_posts = [post for post in posts if post["posted_by"] == user_id]

    if own_posts:
        candidates = db.execute(
            """
            SELECT items.id, items.title, items.category
            FROM items
            WHERE items.owner_id <> ?
                AND NOT EXISTS (
                    SELECT 1 FROM borrow_requests
                    WHERE borrow_requests.item_id = items.id
                        AND borrow_requests.status IN ('approved', 'collected')
                )
            ORDER BY items.id DESC
            """,
            (user_id,),
        ).fetchall()

        candidate_keywords = [(item, item_keywords(item["title"])) for item in candidates]
        for post in own_posts:
            keywords = item_keywords(post["title"])
            scored = []
            for item, words in candidate_keywords:
                if item["category"] == post["category"]:
                    shared_count = len(keywords & words)
                    if shared_count:
                        scored.append((shared_count, item))

            scored.sort(key=lambda match: match[0], reverse=True)
            matches[post["id"]] = [item for _, item in scored[:3]]

    return render_template(
        "wanted.html", posts=posts, matches=matches, categories=CATEGORIES, today=today
    )


@app.post("/wanted")
def create_wanted_post():
    user_id = session.get("user_id")
    if user_id is None:
        flash("Log in to post an item you need.")
        return redirect(url_for("login"))

    title = request.form.get("title", "").strip()
    category = request.form.get("category", "")
    raw_date = request.form.get("needed_by", "")

    if not 2 <= len(title) <= 80 or not item_keywords(title) or category not in CATEGORIES:
        flash("Enter a specific item name and choose a category.")
        return redirect(url_for("wanted_board", q=title[:80], category=category))

    try:
        needed_by = date.fromisoformat(raw_date)
    except ValueError:
        flash("Choose a valid date for when you need the item.")
        return redirect(url_for("wanted_board", q=title, category=category))

    if needed_by < date.today():
        flash("Choose a needed-by date of today or later.")
        return redirect(url_for("wanted_board", q=title, category=category))

    db = get_db()
    with db:
        db.execute(
            """
            INSERT INTO wanted_posts (posted_by, title, category, needed_by)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, title, category, needed_by.isoformat()),
        )

    flash("Your wanted post is live.")
    return redirect(url_for("wanted_board"))


@app.post("/wanted/<int:post_id>/close")
def close_wanted_post(post_id):
    user_id = session.get("user_id")
    if user_id is None:
        flash("Log in to manage your wanted posts.")
        return redirect(url_for("login"))

    db = get_db()
    with db:
        result = db.execute(
            """
            UPDATE wanted_posts
            SET closed_at = CURRENT_TIMESTAMP
            WHERE id = ? AND posted_by = ? AND closed_at IS NULL
            """,
            (post_id, user_id),
        )

    if result.rowcount == 1:
        flash("Your wanted post is closed.")
    else:
        flash("This wanted post could not be closed.")

    return redirect(url_for("wanted_board"))
