
import os
import re
import sqlite3

from flask import (
    Flask, render_template, request,
    redirect, url_for, session, flash
)

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from werkzeug.utils import secure_filename

from database import get_db_connection, init_db


# ==================================
# FLASK CONFIGURATION
# ==================================

app = Flask(__name__)

app.secret_key = os.environ.get(
    "SECRET_KEY",
    "campusconnect-development-key"
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

UPLOAD_FOLDER = os.path.join(
    BASE_DIR, "static", "uploads"
)

ALLOWED_EXTENSIONS = {
    "png", "jpg", "jpeg", "gif", "webp"
}

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

os.makedirs(UPLOAD_FOLDER, exist_ok=True)


# ==================================
# IMAGE VALIDATION
# ==================================

def allowed_file(filename):
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower()
        in ALLOWED_EXTENSIONS
    )


# ==================================
# SMART MATCHING
# ==================================

def get_words(text):
    return set(
        re.findall(r"\b\w+\b", (text or "").lower())
    )


def similarity(text1, text2):

    words1 = get_words(text1)
    words2 = get_words(text2)

    if not words1 or not words2:
        return 0

    common = words1.intersection(words2)
    total = words1.union(words2)

    return len(common) / len(total) * 100


def calculate_match_score(item1, item2):

    title_score = similarity(
        item1["title"], item2["title"]
    )

    description_score = similarity(
        item1["description"], item2["description"]
    )

    category_score = (
        100
        if item1["category"]
        and item2["category"]
        and item1["category"].lower() == item2["category"].lower()
        else 0
    )

    location_score = similarity(
        item1["location"], item2["location"]
    )

    score = (
        title_score * 0.40
        + description_score * 0.30
        + category_score * 0.20
        + location_score * 0.10
    )

    return round(score, 2)


def find_matches(item):

    conn = get_db_connection()

    try:
        opposite_type = (
            "found"
            if item["item_type"] == "lost"
            else "lost"
        )

        opposite_items = conn.execute("""
            SELECT *
            FROM items
            WHERE item_type = ?
            AND status = 'Available'
            AND item_id != ?
        """, (
            opposite_type,
            item["item_id"]
        )).fetchall()

    finally:
        conn.close()

    matches = []

    for other in opposite_items:

        score = calculate_match_score(item, other)

        if score >= 15:
            matches.append({
                "item": other,
                "score": score
            })

    matches.sort(
        key=lambda x: x["score"],
        reverse=True
    )

    return matches


# ==================================
# HOME PAGE
# ==================================

@app.route("/")
def index():
    return render_template("index.html")


# ==================================
# REGISTER
# ==================================

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        name = request.form.get(
            "name", ""
        ).strip()

        email = request.form.get(
            "email", ""
        ).strip().lower()

        password = request.form.get("password", "")

        if not name or not email or len(password) < 6:

            flash(
                "Enter your name, email and a password of at least 6 characters.",
                "warning"
            )

            return redirect(url_for("register"))

        hashed_password = generate_password_hash(password)

        conn = get_db_connection()

        try:
            conn.execute("""
                INSERT INTO users (
                    name, email, password
                )
                VALUES (?, ?, ?)
            """, (
                name,
                email,
                hashed_password
            ))

            conn.commit()

            flash(
                "Registration successful. Please login.",
                "success"
            )

            return redirect(url_for("login"))

        except sqlite3.IntegrityError:

            flash(
                "Email already registered.",
                "danger"
            )

        finally:
            conn.close()

    return render_template("register.html")


# ==================================
# LOGIN
# ==================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form.get(
            "email", ""
        ).strip().lower()

        password = request.form.get("password", "")

        conn = get_db_connection()

        try:
            user = conn.execute("""
                SELECT *
                FROM users
                WHERE email = ?
            """, (email,)).fetchone()

        finally:
            conn.close()

        if user:

            stored_password = user["password"]

            if check_password_hash(
                stored_password, password
            ):

                session.clear()

                session["user_id"] = user["user_id"]
                session["name"] = user["name"]
                session["role"] = user["role"]

                flash("Login successful!", "success")

                return redirect(url_for("dashboard"))

        flash(
            "Invalid email or password.",
            "danger"
        )

    return render_template("login.html")


# ==================================
# LOGOUT
# ==================================

@app.route("/logout")
def logout():

    session.clear()

    flash("You have logged out.", "info")

    return redirect(url_for("login"))


# ==================================
# DASHBOARD
# ==================================

@app.route("/dashboard")
def dashboard():

    if "user_id" not in session:
        return redirect(url_for("login"))

    conn = get_db_connection()

    try:
        total_lost = conn.execute("""
            SELECT COUNT(*)
            FROM items
            WHERE item_type = 'lost'
        """).fetchone()[0]

        total_found = conn.execute("""
            SELECT COUNT(*)
            FROM items
            WHERE item_type = 'found'
        """).fetchone()[0]

        my_items = conn.execute("""
            SELECT *
            FROM items
            WHERE user_id = ?
            ORDER BY item_id DESC
        """, (
            session["user_id"],
        )).fetchall()

        pending_claims = conn.execute("""
            SELECT COUNT(*)
            FROM claims
            JOIN items
                ON claims.item_id = items.item_id
            WHERE items.user_id = ?
            AND claims.claim_status = 'Pending'
        """, (
            session["user_id"],
        )).fetchone()[0]

    finally:
        conn.close()

    return render_template(
        "dashboard.html",
        total_lost=total_lost,
        total_found=total_found,
        my_items=my_items,
        pending_claims=pending_claims
    )


# ==================================
# REPORT LOST / FOUND ITEMS
# ==================================

@app.route(
    "/report/<item_type>",
    methods=["GET", "POST"]
)
def report_item(item_type):

    if "user_id" not in session:
        return redirect(url_for("login"))

    if item_type not in ["lost", "found"]:

        flash("Invalid item type.", "danger")

        return redirect(url_for("dashboard"))

    if request.method == "POST":

        title = request.form.get(
            "title", ""
        ).strip()

        category = request.form.get(
            "category", ""
        ).strip()

        description = request.form.get(
            "description", ""
        ).strip()

        location = request.form.get(
            "location", ""
        ).strip()

        item_date = request.form.get("date", "")

        image_name = None
        image = request.files.get("image")

        if not title or not description or not location:

            flash(
                "Please complete all required fields.",
                "warning"
            )

            return redirect(
                url_for(
                    "report_item",
                    item_type=item_type
                )
            )

        if image and image.filename:

            if not allowed_file(image.filename):

                flash(
                    "Unsupported image format.",
                    "danger"
                )

                return redirect(
                    url_for(
                        "report_item",
                        item_type=item_type
                    )
                )

            original_name = secure_filename(image.filename)

            base, extension = os.path.splitext(original_name)

            image_name = (
                f"{base}_{session['user_id']}_"
                f"{os.urandom(4).hex()}{extension}"
            )

            image.save(
                os.path.join(
                    app.config["UPLOAD_FOLDER"],
                    image_name
                )
            )

        conn = get_db_connection()

        try:
            conn.execute("""
                INSERT INTO items (
                    title,
                    category,
                    description,
                    location,
                    date,
                    image,
                    item_type,
                    status,
                    user_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'Available', ?)
            """, (
                title,
                category,
                description,
                location,
                item_date,
                image_name,
                item_type,
                session["user_id"]
            ))

            conn.commit()

        except sqlite3.Error:

            conn.rollback()

            app.logger.exception("Item report failed")

            flash(
                "Unable to report item.",
                "danger"
            )

            return redirect(url_for("dashboard"))

        finally:
            conn.close()

        flash(
            f"{item_type.capitalize()} item reported successfully!",
            "success"
        )

        return redirect(url_for("dashboard"))

    template = (
        "report_lost.html"
        if item_type == "lost"
        else "report_found.html"
    )

    return render_template(template)


# ==================================
# SEARCH AND FILTERS
# ==================================

@app.route("/search", methods=["GET", "POST"])
def search():

    if "user_id" not in session:
        return redirect(url_for("login"))

    keyword = request.values.get(
        "keyword", ""
    ).strip()

    category = request.values.get(
        "category", ""
    ).strip()

    item_type = request.values.get(
        "item_type", ""
    ).strip()

    query = """
        SELECT *
        FROM items
        WHERE 1=1
    """

    params = []

    if keyword:

        query += """
            AND (
                title LIKE ?
                OR description LIKE ?
                OR location LIKE ?
            )
        """

        search_value = f"%{keyword}%"

        params.extend([
            search_value,
            search_value,
            search_value
        ])

    if category:

        query += " AND category = ?"

        params.append(category)

    if item_type in ["lost", "found"]:

        query += " AND item_type = ?"

        params.append(item_type)

    query += " ORDER BY item_id DESC"

    conn = get_db_connection()

    try:
        items = conn.execute(
            query, params
        ).fetchall()

        categories = conn.execute("""
            SELECT DISTINCT category
            FROM items
            WHERE category IS NOT NULL
            AND category != ''
            ORDER BY category
        """).fetchall()

    finally:
        conn.close()

    return render_template(
        "search.html",
        items=items,
        categories=categories,
        keyword=keyword,
        selected_category=category,
        selected_type=item_type
    )


# ==================================
# SMART MATCHES
# ==================================

@app.route("/matches/<int:item_id>")
def matches(item_id):

    if "user_id" not in session:
        return redirect(url_for("login"))

    conn = get_db_connection()

    try:
        item = conn.execute("""
            SELECT *
            FROM items
            WHERE item_id = ?
        """, (item_id,)).fetchone()

    finally:
        conn.close()

    if item is None:

        flash("Item not found.", "danger")

        return redirect(url_for("search"))

    results = find_matches(item)

    return render_template(
        "search.html",
        items=[result["item"] for result in results],
        categories=[],
        keyword="",
        selected_category="",
        selected_type="",
        matches=results
    )


# ==================================
# STEP 6: SUBMIT CLAIM
# ==================================

@app.route(
    "/claim/<int:item_id>",
    methods=["GET", "POST"]
)
def submit_claim(item_id):

    if "user_id" not in session:
        return redirect(url_for("login"))

    conn = get_db_connection()

    try:
        item = conn.execute("""
            SELECT *
            FROM items
            WHERE item_id = ?
        """, (item_id,)).fetchone()

        if item is None:

            flash("Item not found.", "danger")

            return redirect(url_for("search"))

        if item["item_type"].lower() != "found":

            flash(
                "Only found items can be claimed.",
                "warning"
            )

            return redirect(url_for("search"))

        if item["user_id"] == session["user_id"]:

            flash(
                "You cannot claim your own found item.",
                "warning"
            )

            return redirect(url_for("search"))

        if item["status"].lower() == "returned":

            flash(
                "This item has already been returned.",
                "warning"
            )

            return redirect(url_for("search"))

        if request.method == "POST":

            claim_message = request.form.get(
                "claim_message", ""
            ).strip()

            if len(claim_message) < 10:

                flash(
                    "Please provide at least 10 characters of proof.",
                    "warning"
                )

                return redirect(
                    url_for(
                        "submit_claim",
                        item_id=item_id
                    )
                )

            existing_claim = conn.execute("""
                SELECT claim_id
                FROM claims
                WHERE item_id = ?
                AND claimant_id = ?
                AND claim_status = 'Pending'
            """, (
                item_id,
                session["user_id"]
            )).fetchone()

            if existing_claim:

                flash(
                    "You already have a pending claim.",
                    "warning"
                )

                return redirect(url_for("my_claims"))

            conn.execute("""
                INSERT INTO claims (
                    item_id,
                    claimant_id,
                    claim_message,
                    claim_status
                )
                VALUES (?, ?, ?, 'Pending')
            """, (
                item_id,
                session["user_id"],
                claim_message
            ))

            conn.commit()

            flash(
                "Claim submitted successfully!",
                "success"
            )

            return redirect(url_for("my_claims"))

        return render_template(
            "submit_claim.html",
            item=item
        )

    except sqlite3.Error:

        conn.rollback()

        app.logger.exception("Claim submission failed")

        flash(
            "Unable to submit claim. Please try again.",
            "danger"
        )

        return redirect(url_for("search"))

    finally:
        conn.close()


# ==================================
# STEP 6: MANAGE CLAIMS
# ==================================

@app.route("/manage-claims")
def manage_claims():

    if "user_id" not in session:
        return redirect(url_for("login"))

    conn = get_db_connection()

    try:
        claims = conn.execute("""
            SELECT
                claims.claim_id,
                claims.item_id,
                claims.claim_message,
                claims.claim_status,
                claims.created_at,
                items.title,
                items.image,
                items.status AS item_status,
                users.name AS claimant_name,
                users.email AS claimant_email

            FROM claims

            INNER JOIN items
                ON claims.item_id = items.item_id

            INNER JOIN users
                ON claims.claimant_id = users.user_id

            WHERE items.user_id = ?

            ORDER BY claims.claim_id DESC
        """, (
            session["user_id"],
        )).fetchall()

        print(
            "Finder ID:",
            session["user_id"],
            "| Claims found:",
            len(claims)
        )

        return render_template(
            "manage_claims.html",
            claims=claims
        )

    except sqlite3.Error:

        app.logger.exception("Manage claims failed")

        flash(
            "Unable to load claims.",
            "danger"
        )

        return redirect(url_for("dashboard"))

    finally:
        conn.close()


# ==================================
# STEP 6: APPROVE / REJECT CLAIM
# ==================================

@app.route(
    "/update-claim/<int:claim_id>/<action>",
    methods=["POST"]
)
def update_claim(claim_id, action):

    if "user_id" not in session:
        return redirect(url_for("login"))

    if action not in ["approve", "reject"]:

        flash("Invalid action.", "danger")

        return redirect(url_for("manage_claims"))

    conn = get_db_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        claim = conn.execute("""
            SELECT
                claims.claim_id,
                claims.item_id,
                claims.claim_status,
                items.user_id AS reporter_id,
                items.status AS item_status,
                items.item_type

            FROM claims

            INNER JOIN items
                ON claims.item_id = items.item_id

            WHERE claims.claim_id = ?
        """, (claim_id,)).fetchone()

        if claim is None:

            conn.rollback()

            flash("Claim not found.", "danger")

        elif claim["reporter_id"] != session["user_id"]:

            conn.rollback()

            flash(
                "You are not authorized to manage this claim.",
                "danger"
            )

        elif claim["item_type"] != "found":

            conn.rollback()

            flash(
                "This is not a found item claim.",
                "danger"
            )

        elif claim["claim_status"] != "Pending":

            conn.rollback()

            flash(
                "This claim has already been processed.",
                "warning"
            )

        elif claim["item_status"].lower() == "returned":

            conn.rollback()

            flash(
                "This item has already been returned.",
                "warning"
            )

        elif action == "approve":

            conn.execute("""
                UPDATE claims
                SET claim_status = 'Approved'
                WHERE claim_id = ?
            """, (claim_id,))

            conn.execute("""
                UPDATE items
                SET status = 'Returned'
                WHERE item_id = ?
            """, (claim["item_id"],))

            # Reject other pending claims for the same item
            conn.execute("""
                UPDATE claims
                SET claim_status = 'Rejected'
                WHERE item_id = ?
                AND claim_id != ?
                AND claim_status = 'Pending'
            """, (
                claim["item_id"],
                claim_id
            ))

            conn.commit()

            flash(
                "Claim approved! Item marked as returned.",
                "success"
            )

        else:

            conn.execute("""
                UPDATE claims
                SET claim_status = 'Rejected'
                WHERE claim_id = ?
            """, (claim_id,))

            conn.commit()

            flash(
                "Claim rejected successfully.",
                "info"
            )

    except sqlite3.Error:

        conn.rollback()

        app.logger.exception("Claim update failed")

        flash(
            "Unable to update claim. Please try again.",
            "danger"
        )

    finally:
        conn.close()

    return redirect(url_for("manage_claims"))


# ==================================
# STEP 6: MY CLAIMS
# ==================================

@app.route("/my-claims")
def my_claims():

    if "user_id" not in session:
        return redirect(url_for("login"))

    conn = get_db_connection()

    try:
        claims = conn.execute("""
            SELECT
                claims.claim_id,
                claims.claim_message,
                claims.claim_status,
                claims.created_at,
                items.title,
                items.category,
                items.location,
                items.image,
                items.status AS item_status,
                users.name AS reporter_name

            FROM claims

            INNER JOIN items
                ON claims.item_id = items.item_id

            INNER JOIN users
                ON items.user_id = users.user_id

            WHERE claims.claimant_id = ?

            ORDER BY claims.claim_id DESC
        """, (
            session["user_id"],
        )).fetchall()

        return render_template(
            "my_claims.html",
            claims=claims
        )

    except sqlite3.Error:

        app.logger.exception("My claims retrieval failed")

        flash(
            "Unable to load your claims.",
            "danger"
        )

        return redirect(url_for("dashboard"))

    finally:
        conn.close()


# ==================================
# ERROR HANDLER
# ==================================

@app.errorhandler(413)
def file_too_large(error):

    flash(
        "Image is too large. Maximum size is 5 MB.",
        "danger"
    )

    return redirect(url_for("dashboard"))


# ==================================
# RUN APPLICATION
# ==================================

if __name__ == "__main__":

    init_db()

    app.run(
        debug=True
    )
