"""CS348 Stages 2-3 - Student Management System (Flask + SQLite)."""

import os
import secrets
import sqlite3
from contextlib import contextmanager

from flask import Flask, flash, g, redirect, render_template, request, url_for

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__)
# SECRET_KEY signs the session cookie that carries flash messages. A deployment
# must set it in the environment: the random fallback is only for local
# development, because it changes on every start and differs between Gunicorn
# worker processes (a message flashed by one worker would be lost by another).
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
if not os.environ.get("SECRET_KEY"):
    app.logger.warning("SECRET_KEY is not set; using a random development key.")

# STUDENTS_DB overrides where the database file lives: the tests use a temporary
# file, and the Lightsail deployment keeps it in /var/lib/cs348 (see deploy.sh).
app.config["DATABASE"] = os.environ.get(
    "STUDENTS_DB", os.path.join(BASE_DIR, "students.db")
)

# Busy timeout: how long a connection waits for another connection's lock
# before giving up with "database is locked".
BUSY_TIMEOUT_SECONDS = 5.0

AGE_MIN, AGE_MAX = 15, 100
GPA_MIN, GPA_MAX = 0.0, 4.0

SEED_COURSES = ["CS 180", "CS 240", "CS 251", "CS 348"]

# (name, age, gpa, course_name)
SEED_STUDENTS = [
    ("Alice Johnson", 19, 3.75, "CS 180"),
    ("Brian Chen", 21, 3.20, "CS 240"),
    ("Carmen Diaz", 20, 3.95, "CS 251"),
    ("David Patel", 22, 2.85, "CS 348"),
    ("Emily Nguyen", 18, 3.50, "CS 180"),
    ("Frank Miller", 24, 2.40, "CS 251"),
    ("Grace Kim", 20, 3.65, "CS 348"),
    ("Henry Okafor", 23, 3.05, "CS 240"),
]


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def open_connection(path):
    """Open a SQLite connection configured the same way for the app and init_db()."""
    # isolation_level=None turns off Python's implicit BEGIN, so the code below
    # decides every transaction boundary explicitly (BEGIN ... COMMIT/ROLLBACK).
    # timeout sets SQLite's busy timeout: wait for another connection's lock
    # instead of failing immediately.
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
    # SQLite leaves foreign key enforcement off unless enabled per connection.
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    """Return one SQLite connection per request, with foreign keys enabled."""
    if "db" not in g:
        g.db = open_connection(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@contextmanager
def write_transaction(db):
    """Run the enclosed statements as one atomic write transaction.

    BEGIN IMMEDIATE takes SQLite's write (RESERVED) lock at the start, so two
    writers can never both get halfway through a transaction. Other connections
    can still read the last committed data until this transaction commits.
    """
    db.execute("BEGIN IMMEDIATE")  # Transaction boundary: start
    try:
        yield db
        db.execute("COMMIT")  # Commit: every statement succeeded
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")  # Rollback: undo every statement in this block
        raise


@contextmanager
def read_transaction(db):
    """Run several SELECTs against one consistent snapshot of the database.

    A deferred BEGIN takes a SHARED lock at the first SELECT and keeps it until
    COMMIT, so no other connection can commit a change between our queries.
    """
    db.execute("BEGIN")  # Transaction boundary: start (read-only)
    try:
        yield db
        db.execute("COMMIT")  # Releases the SHARED lock
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS Courses (
        course_id   INTEGER PRIMARY KEY AUTOINCREMENT,
        course_name TEXT NOT NULL UNIQUE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS Students (
        student_id INTEGER PRIMARY KEY AUTOINCREMENT,
        name       TEXT NOT NULL,
        age        INTEGER NOT NULL,
        gpa        REAL NOT NULL,
        course_id  INTEGER NOT NULL,
        FOREIGN KEY (course_id) REFERENCES Courses(course_id)
    )
    """,
    # Report filter "course + age range" (equality column first, range column second).
    # Also serves course-only filters and the foreign key's child-key lookups.
    "CREATE INDEX IF NOT EXISTS idx_students_course_age ON Students(course_id, age)",
    # Report filters on GPA range (min GPA and/or max GPA).
    "CREATE INDEX IF NOT EXISTS idx_students_gpa ON Students(gpa)",
    # Report filters on age range without a course (the composite index above
    # cannot be searched by age alone because course_id is its first column).
    "CREATE INDEX IF NOT EXISTS idx_students_age ON Students(age)",
]


def init_db():
    """Database initialization: create tables and indexes, and seed only if empty."""
    conn = open_connection(app.config["DATABASE"])
    try:
        # One write transaction, so the "is it empty?" check and the seeding
        # happen atomically even if two processes start at the same time.
        with write_transaction(conn):
            for statement in SCHEMA_STATEMENTS:
                conn.execute(statement)

            if conn.execute("SELECT COUNT(*) FROM Courses").fetchone()[0] == 0:
                conn.executemany(
                    "INSERT INTO Courses (course_name) VALUES (?)",
                    [(name,) for name in SEED_COURSES],
                )

            if conn.execute("SELECT COUNT(*) FROM Students").fetchone()[0] == 0:
                course_ids = {
                    name: cid
                    for cid, name in conn.execute(
                        "SELECT course_id, course_name FROM Courses"
                    )
                }
                conn.executemany(
                    "INSERT INTO Students (name, age, gpa, course_id) VALUES (?, ?, ?, ?)",
                    [(n, a, gpa, course_ids[c]) for n, a, gpa, c in SEED_STUDENTS],
                )
    finally:
        conn.close()


def flash_db_error(action, exc):
    """Log a failed write and tell the user that nothing was saved.

    Returns the HTTP status code to use for the response.
    """
    app.logger.warning("Database error while trying to %s: %s", action, exc)
    if isinstance(exc, sqlite3.IntegrityError):
        flash(
            f"Could not {action}: the change violates a database constraint "
            "(for example, the selected course no longer exists). No changes were saved.",
            "error",
        )
        return 409
    flash(
        f"Could not {action} because the database is busy or unavailable. "
        "No changes were saved. Please try again.",
        "error",
    )
    return 503


def get_courses():
    """Query used to populate every course dropdown (never hard-coded in HTML)."""
    return get_db().execute(
        "SELECT course_id, course_name FROM Courses ORDER BY course_name"
    ).fetchall()


def get_all_students():
    return get_db().execute(
        """
        SELECT s.student_id, s.name, s.age, s.gpa, s.course_id, c.course_name
        FROM Students s
        JOIN Courses c ON s.course_id = c.course_id
        ORDER BY s.student_id
        """
    ).fetchall()


def validate_student(form):
    """Validate add/edit form input. Returns (clean_values, errors)."""
    errors = []
    name = form.get("name", "").strip()
    if not name:
        errors.append("Name is required.")
    elif len(name) > 100:
        errors.append("Name must be 100 characters or fewer.")

    age = None
    try:
        age = int(form.get("age", "").strip())
        if not AGE_MIN <= age <= AGE_MAX:
            errors.append(f"Age must be between {AGE_MIN} and {AGE_MAX}.")
    except ValueError:
        errors.append("Age must be a whole number.")

    gpa = None
    try:
        gpa = float(form.get("gpa", "").strip())
        if not GPA_MIN <= gpa <= GPA_MAX:
            errors.append(f"GPA must be between {GPA_MIN} and {GPA_MAX}.")
    except ValueError:
        errors.append("GPA must be a number.")

    course_id = None
    try:
        course_id = int(form.get("course_id", ""))
        # SQL injection protection: course_id is bound to ? (and already an int).
        exists = get_db().execute(
            "SELECT 1 FROM Courses WHERE course_id = ?", (course_id,)
        ).fetchone()
        if not exists:
            errors.append("Please select a valid course.")
    except ValueError:
        errors.append("Please select a course.")

    return {"name": name, "age": age, "gpa": gpa, "course_id": course_id}, errors


# ---------------------------------------------------------------------------
# Requirement 1: CRUD
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template(
        "index.html", students=get_all_students(), courses=get_courses(), form={}
    )


@app.route("/add", methods=["POST"])
def add_student():
    values, errors = validate_student(request.form)
    if errors:
        for err in errors:
            flash(err, "error")
        return render_template(
            "index.html",
            students=get_all_students(),
            courses=get_courses(),
            form=request.form,
        ), 400

    db = get_db()
    try:
        with write_transaction(db):
            # Insert query. SQL injection protection: values are bound to the
            # ? placeholders and are never formatted into the SQL text.
            db.execute(
                "INSERT INTO Students (name, age, gpa, course_id) VALUES (?, ?, ?, ?)",
                (values["name"], values["age"], values["gpa"], values["course_id"]),
            )
    except sqlite3.Error as exc:
        status = flash_db_error("add the student", exc)
        return render_template(
            "index.html",
            students=get_all_students(),
            courses=get_courses(),
            form=request.form,
        ), status

    flash(f"Student '{values['name']}' was added successfully.", "success")
    return redirect(url_for("index"))


@app.route("/edit/<int:student_id>", methods=["GET", "POST"])
def edit_student(student_id):
    db = get_db()
    # Primary key lookup (student_id is the rowid, so no extra index is needed).
    # SQL injection protection: student_id is bound to ?.
    student = db.execute(
        "SELECT student_id, name, age, gpa, course_id FROM Students WHERE student_id = ?",
        (student_id,),
    ).fetchone()
    if student is None:
        flash(f"Student #{student_id} does not exist.", "error")
        return redirect(url_for("index"))

    if request.method == "POST":
        values, errors = validate_student(request.form)
        if errors:
            for err in errors:
                flash(err, "error")
            return render_template(
                "edit.html",
                student_id=student_id,
                form=request.form,
                courses=get_courses(),
            ), 400

        try:
            with write_transaction(db):
                # Update query. SQL injection protection: all values, including
                # the student_id from the URL, are bound to ? placeholders.
                cur = db.execute(
                    """
                    UPDATE Students
                    SET name = ?, age = ?, gpa = ?, course_id = ?
                    WHERE student_id = ?
                    """,
                    (values["name"], values["age"], values["gpa"], values["course_id"], student_id),
                )
        except sqlite3.Error as exc:
            status = flash_db_error("update the student", exc)
            return render_template(
                "edit.html",
                student_id=student_id,
                form=request.form,
                courses=get_courses(),
            ), status

        if cur.rowcount == 0:
            # Another request deleted the student after the page was loaded.
            flash(f"Student #{student_id} does not exist.", "error")
            return redirect(url_for("index"))
        flash(f"Student '{values['name']}' was updated successfully.", "success")
        return redirect(url_for("index"))

    return render_template(
        "edit.html", student_id=student_id, form=student, courses=get_courses()
    )


@app.route("/delete/<int:student_id>", methods=["POST"])
def delete_student(student_id):
    db = get_db()
    try:
        with write_transaction(db):
            # Delete query. SQL injection protection: student_id is bound to ?.
            cur = db.execute("DELETE FROM Students WHERE student_id = ?", (student_id,))
    except sqlite3.Error as exc:
        flash_db_error("delete the student", exc)
        return redirect(url_for("index"))

    if cur.rowcount:
        flash(f"Student #{student_id} was deleted successfully.", "success")
    else:
        flash(f"Student #{student_id} does not exist.", "error")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Requirement 2: Filtered report
# ---------------------------------------------------------------------------

def parse_optional_number(raw, cast, label, errors):
    raw = (raw or "").strip()
    if raw == "":
        return None
    try:
        return cast(raw)
    except ValueError:
        errors.append(f"{label} must be a valid number.")
        return None


def build_report_queries(min_age, max_age, min_gpa, max_gpa, course_id):
    """Dynamic report query: build the SQL from predefined conditions only.

    SQL injection protection: user input never becomes SQL text. Each filter
    can only add its fixed condition string below, and its (already validated
    numeric) value is appended to params and bound to the matching ? placeholder.
    Returns (rows_sql, stats_sql, params).
    """
    conditions, params = [], []
    for value, condition in (
        (min_age, "s.age >= ?"),
        (max_age, "s.age <= ?"),
        (min_gpa, "s.gpa >= ?"),
        (max_gpa, "s.gpa <= ?"),
        (course_id, "s.course_id = ?"),
    ):
        if value is not None:
            conditions.append(condition)
            params.append(value)

    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    # The f-strings below only join the constant SQL fragments above.
    from_clause = "FROM Students s JOIN Courses c ON s.course_id = c.course_id" + where
    rows_sql = (
        f"SELECT s.student_id, s.name, s.age, s.gpa, c.course_name {from_clause} "
        "ORDER BY s.name"
    )
    stats_sql = f"SELECT COUNT(*) AS total, AVG(s.gpa) AS avg_gpa {from_clause}"
    return rows_sql, stats_sql, params


@app.route("/report")
def report():
    args = request.args
    errors = []
    min_age = parse_optional_number(args.get("min_age"), int, "Minimum age", errors)
    max_age = parse_optional_number(args.get("max_age"), int, "Maximum age", errors)
    min_gpa = parse_optional_number(args.get("min_gpa"), float, "Minimum GPA", errors)
    max_gpa = parse_optional_number(args.get("max_gpa"), float, "Maximum GPA", errors)
    course_id = parse_optional_number(args.get("course_id"), int, "Course", errors)

    if min_age is not None and max_age is not None and min_age > max_age:
        errors.append("Minimum age cannot be greater than maximum age.")
    if min_gpa is not None and max_gpa is not None and min_gpa > max_gpa:
        errors.append("Minimum GPA cannot be greater than maximum GPA.")

    submitted = "generate" in args
    students, total, avg_gpa = [], 0, None

    if submitted and not errors:
        rows_sql, stats_sql, params = build_report_queries(
            min_age, max_age, min_gpa, max_gpa, course_id
        )
        db = get_db()
        try:
            # One read transaction: the student list and COUNT/AVG are computed
            # from the same snapshot, so the totals always match the rows shown.
            with read_transaction(db):
                students = db.execute(rows_sql, params).fetchall()
                stats = db.execute(stats_sql, params).fetchone()
            total, avg_gpa = stats["total"], stats["avg_gpa"]
        except sqlite3.Error as exc:
            app.logger.warning("Database error while generating report: %s", exc)
            errors.append("The report could not be generated because the database "
                          "is busy or unavailable. Please try again.")
            students, total, avg_gpa = [], 0, None

    for err in errors:
        flash(err, "error")

    return render_template(
        "report.html",
        courses=get_courses(),
        filters=args,
        submitted=submitted and not errors,
        students=students,
        total=total,
        avg_gpa=avg_gpa,
    )


# ---------------------------------------------------------------------------
# Database design page
# ---------------------------------------------------------------------------

@app.route("/design")
def design():
    db = get_db()
    tables = []
    for table in ("Courses", "Students"):
        # SQL injection protection: the table-valued pragma functions accept the
        # table/index name as a bound ? parameter, so no name is put into SQL text.
        columns = db.execute(
            "SELECT * FROM pragma_table_info(?) ORDER BY cid", (table,)
        ).fetchall()
        foreign_keys = {
            fk["from"]: f"{fk['table']}({fk['to']})"
            for fk in db.execute("SELECT * FROM pragma_foreign_key_list(?)", (table,))
        }
        unique_columns = set()
        for idx in db.execute("SELECT * FROM pragma_index_list(?)", (table,)).fetchall():
            if idx["unique"] and idx["origin"] == "u":
                for col in db.execute("SELECT * FROM pragma_index_info(?)", (idx["name"],)):
                    unique_columns.add(col["name"])
        tables.append({
            "name": table,
            "columns": columns,
            "foreign_keys": foreign_keys,
            "unique_columns": unique_columns,
        })
    return render_template("design.html", tables=tables)


init_db()

if __name__ == "__main__":
    # Development server only (Gunicorn never runs this block). The interactive
    # debugger can execute code, so it is off unless FLASK_DEBUG=1 is set.
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
