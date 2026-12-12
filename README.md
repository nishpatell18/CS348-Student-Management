# CS348 Project – Stages 2 & 3: Student Management System

A small web application built with **Python, Flask, SQLite, and Jinja/HTML/CSS**.
It manages students and the courses they are enrolled in, provides a filtered
report with statistics, and shows the database design.

Stage 3 adds SQL injection protection review, indexes, explicit transactions,
concurrency handling, and tests (see the sections after **Important SQL Queries**).
The UI and all Stage 2 features are unchanged.

## How to Run (Windows)

Open PowerShell or Command Prompt in this project folder and run:

1. `py -m pip install -r requirements.txt`
2. `py app.py`
3. Open http://127.0.0.1:5000

`requirements.txt` also lists Gunicorn for the Linux deployment. It installs on
Windows but is not used there; on Windows, `py app.py` runs Flask's
development server.

Debug mode is **off** by default. For local development with auto-reload and
the interactive debugger, run `$env:FLASK_DEBUG = "1"; py app.py` in
PowerShell. Never enable it on a public server, because the debugger can run code.

Flask signs flash messages with `SECRET_KEY`. Locally you can leave it unset:
the app then uses a random key for that run and logs a warning. The
deployment stores a permanent random key (see [DEPLOYMENT.md](DEPLOYMENT.md)).

The SQLite database file `students.db` is created automatically on first run and
seeded with 4 courses and 8 students. Seeding only happens when the tables are
empty, so restarting the app never duplicates data. To reset to the original
data, stop the app, delete `students.db`, and run `py app.py` again.

When an existing Stage 2 `students.db` is opened by the Stage 3 app, `init_db()`
adds the three new indexes with `CREATE INDEX IF NOT EXISTS`. Existing rows are
not changed.

### Stage 3 checks (Windows)

```powershell
py stage3_tests.py        # 28 automated tests on a temporary database
py verify_indexes.py      # EXPLAIN QUERY PLAN for the main queries (read-only)
```

`stage3_tests.py` never touches `students.db`: it points the app at a temporary
database through the `STUDENTS_DB` environment variable, and its last check
confirms that `students.db` is byte-for-byte unchanged. `verify_indexes.py`
opens `students.db` in read-only mode (`?mode=ro`). Run `py app.py` once
before it so the indexes exist; otherwise the script reports them as missing.
To check a different file, pass its path: `py verify_indexes.py other.db`.

## Deployment (AWS Lightsail)

The app is deployed with Gunicorn behind Nginx on Ubuntu 24.04, managed by
systemd. On a fresh instance, run `sudo bash deploy.sh` from the cloned
project. See [DEPLOYMENT.md](DEPLOYMENT.md) for the full steps and the
reasoning behind each one.

## Project Structure

```
app.py                 Flask app: database setup, indexes, transactions, routes, SQL queries
verify_indexes.py      Stage 3: shows EXPLAIN QUERY PLAN for the main queries (read-only)
stage3_tests.py        Stage 3: automated tests (unittest) on a temporary database
requirements.txt       Python dependencies (Flask; Gunicorn for deployment)
students.db            SQLite database (created automatically; not committed to Git)
deploy.sh              AWS Lightsail setup script (Gunicorn + Nginx + systemd)
DEPLOYMENT.md          Step-by-step Lightsail deployment guide
.gitignore             Keeps databases, keys, caches and venvs out of Git
.gitattributes         Keeps deploy.sh in Unix line endings
templates/base.html    Shared layout, navigation, flash messages
templates/index.html   Manage Students: list, add, edit/delete buttons
templates/edit.html    Edit a single student
templates/report.html  Filtered report with statistics
templates/design.html  Database design page
static/style.css       Plain CSS styling
```

## Database Design

### Courses

| Column      | Type    | Constraints                |
|-------------|---------|----------------------------|
| course_id   | INTEGER | PRIMARY KEY AUTOINCREMENT  |
| course_name | TEXT    | NOT NULL, UNIQUE           |

### Students

| Column     | Type    | Constraints                                     |
|------------|---------|-------------------------------------------------|
| student_id | INTEGER | PRIMARY KEY AUTOINCREMENT                       |
| name       | TEXT    | NOT NULL                                        |
| age        | INTEGER | NOT NULL                                        |
| gpa        | REAL    | NOT NULL                                        |
| course_id  | INTEGER | NOT NULL, FOREIGN KEY → Courses(course_id)      |

**Relationship:** `Students.course_id` references `Courses.course_id`.
One course can have many students; each student belongs to exactly one course.
Foreign key enforcement is enabled on every connection with
`PRAGMA foreign_keys = ON`, so a student cannot be assigned to a course that
does not exist.

Seed courses: CS 180, CS 240, CS 251, CS 348.

## Features

- **Manage Students (`/`)**
  - Table of all students showing ID, name, age, GPA, and course name (via a JOIN).
  - Add-student form.
  - Edit page for any student (`/edit/<id>`).
  - Delete button with a JavaScript confirmation dialog.
  - Server-side validation: name required, age 15–100, GPA 0.0–4.0, course must exist.
  - Clear green success messages and red error messages.
  - Every course dropdown is filled from the `Courses` table (nothing hard-coded).
- **Filtered Report (`/report`)**
  - Filters: minimum age, maximum age, minimum GPA, maximum GPA, course (with "All Courses").
  - The SQL `WHERE` clause is built dynamically from only the filters you fill in.
  - Shows matching students (name, age, GPA, course), total count, and average GPA.
  - Shows "No students match the selected filters." when nothing matches.
  - Validates inputs (e.g. minimum cannot be greater than maximum).
- **Database Design (`/design`)**
  - Lists both tables, their columns, types, primary keys, the foreign key,
    and an explanation of the relationship. Column information is read live
    from SQLite using the `pragma_table_info(?)` / `pragma_foreign_key_list(?)`
    table-valued functions.
- All SQL uses parameterized queries (`?` placeholders) to prevent SQL injection.

## Important SQL Queries

**Table creation (database initialization)**

```sql
CREATE TABLE IF NOT EXISTS Courses (
    course_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    course_name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS Students (
    student_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    age        INTEGER NOT NULL,
    gpa        REAL NOT NULL,
    course_id  INTEGER NOT NULL,
    FOREIGN KEY (course_id) REFERENCES Courses(course_id)
);
```

**Insert**

```sql
INSERT INTO Students (name, age, gpa, course_id) VALUES (?, ?, ?, ?)
```

**Update**

```sql
UPDATE Students
SET name = ?, age = ?, gpa = ?, course_id = ?
WHERE student_id = ?
```

**Delete**

```sql
DELETE FROM Students WHERE student_id = ?
```

**Dynamic dropdown generation** (used for every course dropdown)

```sql
SELECT course_id, course_name FROM Courses ORDER BY course_name
```

**Display all students**

```sql
SELECT s.student_id, s.name, s.age, s.gpa, s.course_id, c.course_name
FROM Students s
JOIN Courses c ON s.course_id = c.course_id
ORDER BY s.student_id
```

**Filtered report (built dynamically)**

The app starts with an empty list of conditions and adds one condition plus one
parameter for each filter the user fills in:

| Filter filled in | Condition added      |
|------------------|----------------------|
| Minimum age      | `s.age >= ?`         |
| Maximum age      | `s.age <= ?`         |
| Minimum GPA      | `s.gpa >= ?`         |
| Maximum GPA      | `s.gpa <= ?`         |
| Specific course  | `s.course_id = ?`    |

The conditions are joined with `AND`. For example, minimum age 20 and course
CS 348 produces:

```sql
SELECT s.student_id, s.name, s.age, s.gpa, c.course_name
FROM Students s JOIN Courses c ON s.course_id = c.course_id
WHERE s.age >= ? AND s.course_id = ?
ORDER BY s.name
-- parameters: [20, 4]
```

The statistics use the same `FROM ... WHERE` clause and parameters:

```sql
SELECT COUNT(*) AS total, AVG(s.gpa) AS avg_gpa
FROM Students s JOIN Courses c ON s.course_id = c.course_id
WHERE s.age >= ? AND s.course_id = ?
```

If no filters are filled in (and "All Courses" is selected), there is no
`WHERE` clause and every student is returned.

## SQL Injection Protection

SQL injection happens when user input is pasted into the SQL text itself, so
the input can change the meaning of the query. This app prevents it in three ways.

1. **Every value is a bound parameter.** Every query that uses a value from the
   user (form fields, the `student_id` in the URL, report filters) has a `?`
   placeholder, and the value is passed separately to `db.execute(sql, params)`.
   SQLite treats a bound value only as data, never as SQL. This applies to:
   - `INSERT` in `add_student()`
   - the lookup and `UPDATE` in `edit_student()`
   - `DELETE` in `delete_student()`
   - the course check in `validate_student()`
   - both report queries
   - the `pragma_*(?)` calls on the design page
2. **The report uses only predefined conditions.** `build_report_queries()` has a
   fixed list of five condition strings (`s.age >= ?`, `s.age <= ?`,
   `s.gpa >= ?`, `s.gpa <= ?`, `s.course_id = ?`). A filter can only decide
   *whether* its fixed condition is included; its value goes into `params`.
   Column names, operators and `ORDER BY` are never taken from the request.
3. **Validation still runs first.** Age, GPA and course must parse as numbers
   (`int()`/`float()`) and be in range before any query runs. Text such as
   `20 OR 1=1` in a report filter is rejected with
   "Minimum age must be a valid number."

**f-string review.** The only f-strings that produce SQL are in
`build_report_queries()`. They join constant fragments (the fixed conditions and
the fixed `FROM ... JOIN` clause) and never contain user input. In Stage 2 the
design page put the table name into `PRAGMA table_info({table})` with an
f-string. The table name was a constant, so it was safe, but Stage 3 replaced it
with `SELECT * FROM pragma_table_info(?)` so that no SQL in the app is built
from a variable. The other f-strings in `app.py` only build flash messages.

**Tested:** names like `Shaquille O'Neal` are inserted, updated and found by
the report correctly. The text `Robert'); DROP TABLE Students;--` is stored as
an ordinary name, and the `Students` table still exists afterwards (see
`SqlInjectionTests` in `stage3_tests.py`).

## Database Indexes and Supported Queries

`init_db()` creates the indexes with `CREATE INDEX IF NOT EXISTS`, so running
the app again (or on an existing Stage 2 database) never fails and never
duplicates them:

```sql
CREATE INDEX IF NOT EXISTS idx_students_course_age ON Students(course_id, age);
CREATE INDEX IF NOT EXISTS idx_students_gpa        ON Students(gpa);
CREATE INDEX IF NOT EXISTS idx_students_age        ON Students(age);
```

An index is a separate sorted B-tree containing the indexed column(s) plus the
row's `rowid`. SQLite can jump to the first matching entry and read only the
matching range instead of scanning every student.

### `idx_students_course_age` on `Students(course_id, age)`

- **Supports:** the report filtered by a course *and* an age range, for example
  `WHERE s.age >= ? AND s.age <= ? AND s.course_id = ?`. The same index is used
  by the matching `COUNT(*)/AVG(gpa)` statistics query.
- **Why `course_id` comes before `age`:** an index is sorted by its first
  column, then by the second column within equal first-column values. With
  `course_id` first, all students of course 4 are stored together and sorted by
  age, so SQLite seeks to `(course_id = 4, age = 20)` and reads forward until
  age 23. Every entry it reads is a match. The rule is: equality columns first,
  then the range column. If the order were `(age, course_id)`, SQLite could
  search only by the age range and would have to check `course_id` on every
  entry in that range, because a column after a range column cannot be used
  to narrow the search.
- **Extra uses:** because `course_id` is the leftmost column, the index also
  serves a course-only filter (`WHERE s.course_id = ?`). It also indexes the
  foreign key's child column. When a row in `Courses` is deleted or its key
  changes, SQLite must look up `Students WHERE course_id = ?` to enforce the
  foreign key, and the SQLite foreign key documentation recommends an index on
  the child key for exactly this lookup.

### `idx_students_gpa` on `Students(gpa)`

- **Supports:** the report filtered by a GPA range
  (`WHERE s.gpa >= ? AND s.gpa <= ?`, or only one of the two).

### `idx_students_age` on `Students(age)`

- **Supports:** the report filtered by an age range *without* a course.
- **Why it is needed in addition to the composite index:** the composite index
  is sorted by `course_id` first, so students of a given age are spread across
  every course's section of that index, and SQLite cannot seek to an age range in
  it. A separate index whose first column is `age` is needed for age-only filters.

### Queries that need no new index

- **Primary key lookups.** `student_id` and `course_id` are declared
  `INTEGER PRIMARY KEY`, which makes them aliases for SQLite's `rowid`. The table
  itself is a B-tree keyed by `rowid`, so these lookups are already direct
  searches:
  - `SELECT ... WHERE student_id = ?` in `edit_student()`, plus the `UPDATE`
    and `DELETE`
  - the `JOIN` lookup `Courses.course_id = s.course_id`

  An extra index on a primary key would only duplicate this.
- **`course_name` UNIQUE.** SQLite automatically creates the index
  `sqlite_autoindex_Courses_1` to enforce `UNIQUE`. The dropdown query
  `SELECT course_id, course_name FROM Courses ORDER BY course_name` (in
  `get_courses()`) uses it as a **covering index**. The index is already sorted
  by `course_name` and also stores `course_id` (the rowid), so SQLite reads only
  the index, skips the table and needs no sort step.
- **`ORDER BY s.name` in the report** still uses a temporary sort
  (`USE TEMP B-TREE FOR ORDER BY`). Only one index is used to search
  `Students` here, and it is chosen for the filter. The result sets are small,
  so sorting them is cheap, and no `name` index was added.

### Costs of indexes

- **Storage:** each index is an extra B-tree in `students.db` storing the indexed
  column(s) plus the `rowid` for every student.
- **Writes:** every `INSERT` and `DELETE` on `Students` must also update all
  three indexes. An `UPDATE` must update every index that contains a changed
  column: `age`, `gpa` or `course_id`.
- **Trade-off:** this app reads (report, list, dropdowns) more often than it
  writes, and each write is a single row, so the extra write work is small.
  Only indexes for actual report filters were added.

### EXPLAIN QUERY PLAN results (actual output)

`py verify_indexes.py` runs `EXPLAIN QUERY PLAN` on the exact SQL the app runs.
The script asserts nothing: it shows whatever plan SQLite actually chooses.
Output on this project's `students.db` (SQLite 3.50.4, 8 students, 4 courses):

```text
Report, course + age   SEARCH c USING INTEGER PRIMARY KEY (rowid=?)
                       SEARCH s USING INDEX idx_students_course_age (course_id=? AND age>? AND age<?)
                       USE TEMP B-TREE FOR ORDER BY
Report statistics      SEARCH c USING INTEGER PRIMARY KEY (rowid=?)
                       SEARCH s USING INDEX idx_students_course_age (course_id=? AND age>? AND age<?)
Report, GPA range      SEARCH s USING INDEX idx_students_gpa (gpa>? AND gpa<?)
                       SEARCH c USING INTEGER PRIMARY KEY (rowid=?)
                       USE TEMP B-TREE FOR ORDER BY
Report, age range      SEARCH s USING INDEX idx_students_age (age>? AND age<?)
                       SEARCH c USING INTEGER PRIMARY KEY (rowid=?)
                       USE TEMP B-TREE FOR ORDER BY
Course dropdown        SCAN Courses USING COVERING INDEX sqlite_autoindex_Courses_1
Student by id          SEARCH Students USING INTEGER PRIMARY KEY (rowid=?)
```

`SEARCH` means SQLite seeks into a B-tree; `SCAN` means it reads all entries.
SQLite prints range bounds as `>`/`<` in this output even though the queries
use `>=`/`<=`.

**Honest notes about these results:**

- With only 8 students, a full table scan would be about as fast. **No timing
  or benchmark was performed**, and no speed-up is claimed for this data size.
  The plans show what the indexes make *possible*; the benefit grows with the
  number of rows.
- No index usage is forced (no `INDEXED BY`). The database has no
  `sqlite_stat1` table (no `ANALYZE` was run), so the planner uses its built-in
  estimates. As an experiment, `ANALYZE` was run on a temporary *copy* of the
  database. SQLite 3.50.4 still chose the same indexes for these queries.
  Other SQLite versions or very different data could lead the planner to
  choose a scan, and that would be a correct decision for a tiny table.

## Transactions and Isolation Levels

### How transactions are controlled in `app.py`

- `open_connection()` opens every connection with `isolation_level=None`. In
  Python's `sqlite3` module this parameter does **not** set an SQL isolation
  level. It controls whether Python silently issues its own `BEGIN` before
  data-changing statements, and `None` turns that off. The app therefore writes every
  `BEGIN`, `COMMIT` and `ROLLBACK` itself, so the transaction boundaries are
  visible in the code.
- `write_transaction()` is used by `add_student()`, `edit_student()`,
  `delete_student()` and `init_db()`:
  ```text
  BEGIN IMMEDIATE          -- transaction boundary: start, take the write lock
    INSERT / UPDATE / DELETE
  COMMIT                   -- if every statement succeeded
  ROLLBACK                 -- if any exception happened: undo everything
  ```
  If SQLite raises an error (for example a foreign key violation, or the
  database stays locked longer than the busy timeout), the route catches
  `sqlite3.Error` and calls `flash_db_error()`. That function logs the error and
  shows "... No changes were saved." with HTTP status 409 (constraint) or
  503 (busy). The page and form are preserved. Input validation and the green
  and red flash messages are unchanged from Stage 2.
- `read_transaction()` is used by `report()`. The student list query and the
  `COUNT(*)/AVG(gpa)` query run between one `BEGIN` and `COMMIT`, so both read
  the same snapshot and the total always equals the number of rows shown.
- `init_db()` runs the "are the tables empty?" checks and the seeding in one
  write transaction. Two processes starting at the same moment therefore
  cannot both seed the data.
- Transactions are kept short. Validation happens before `BEGIN`, and no
  transaction ever waits for user input.

### SQLite's isolation level

- Transactions on **separate connections** in SQLite are **serializable**. The
  result is always as if the transactions ran one after another. A connection
  never sees another connection's uncommitted changes (no dirty reads), and a
  read transaction sees one consistent state of the database.
- A connection *does* see its own uncommitted changes.
- SQLite has **no** `SET TRANSACTION ISOLATION LEVEL` statement, and the app
  does not try to use one. SQLite cannot be switched to READ COMMITTED or
  REPEATABLE READ. The only related setting, `PRAGMA read_uncommitted`, applies
  only to connections in *shared-cache* mode, which this app does not use.

### `BEGIN IMMEDIATE` is a transaction mode, not an isolation level

`BEGIN DEFERRED` (the default), `BEGIN IMMEDIATE` and `BEGIN EXCLUSIVE` choose
**when locks are acquired**. All three give the same serializable isolation.

- `DEFERRED` takes no lock until the first read or write.
- `IMMEDIATE` takes the RESERVED (write) lock right at `BEGIN`. Other
  connections can still read, but no other connection can start writing.
- `EXCLUSIVE` (in rollback-journal mode) also stops other connections from
  reading until it ends. It is not needed here.

`BEGIN IMMEDIATE` is used for writes so that if another connection is already
writing, the wait happens at `BEGIN`, before any work is done. With a deferred
transaction that reads and then writes (as `init_db()` does), two connections
could both read and then both try to upgrade to a write lock. One would get
`database is locked` immediately, and the busy timeout cannot fix that.

## Concurrent Access

`students.db` uses SQLite's default **rollback journal** mode
(`journal_mode=delete`). SQLite coordinates connections with file locks:

| Lock      | Who holds it                    | Effect on others                          |
|-----------|---------------------------------|-------------------------------------------|
| SHARED    | Any connection that is reading  | Many readers at once are fine             |
| RESERVED  | The one connection that will write | Readers continue; other writers wait   |
| PENDING   | The writer, waiting to commit   | Existing readers finish; new readers wait |
| EXCLUSIVE | The writer while committing     | Nobody else reads or writes               |

What this means for the app:

- **Many readers at the same time:** list, report and design page requests can
  all run together.
- **One writer at a time:** `BEGIN IMMEDIATE` makes a second writer wait at
  `BEGIN`.
- **Readers and the writer's commit:** a writer's `COMMIT` must wait until
  current readers finish. This is why the report's read transaction is short.
- **Busy timeout:** connections are opened with `timeout=5.0`
  (`BUSY_TIMEOUT_SECONDS`), which sets SQLite's busy timeout to 5000 ms. A
  connection that hits a lock retries for up to 5 seconds instead of failing
  immediately. If the lock is still held after that, the user sees
  "database is busy or unavailable. No changes were saved. Please try again."
  and nothing is partly saved.
- **One connection per request:** Flask's development server handles each
  request in its own thread. `get_db()` stores the connection in `g`, so each
  request has its own connection, which is closed in `close_db()`. Foreign keys
  are enabled on every connection in `open_connection()`.
- **Races between requests:** if a student is deleted while someone is editing
  them, the `UPDATE` changes 0 rows and the user sees "does not exist". If a
  course disappeared, the foreign key rejects the write (409) and the
  transaction rolls back.
- **WAL mode (not enabled):** `PRAGMA journal_mode=WAL` would let readers and a
  writer run at the same time without blocking each other. It was **not**
  enabled because it permanently changes the database file's mode and adds
  `students.db-wal` / `students.db-shm` files. The rollback journal is enough for
  this project's load.

## Stage 3 Tests

`py stage3_tests.py` runs 28 `unittest` tests. Each test gets a fresh temporary
database created by `init_db()`. Covered:

- **Initialization and indexes:**
  - seeding and indexes are created
  - running `init_db()` twice duplicates nothing
  - an existing Stage 2 database gets the indexes with its data untouched
  - connections have `foreign_keys = 1`, `busy_timeout = 5000` and explicit
    transactions
  - the planner uses each index
- **`verify_indexes.py`:** its SQL is identical to what `report()` actually
  executes (captured with a trace), and it runs read-only.
- **SQL injection:**
  - apostrophes in insert, update and the report
  - the `DROP TABLE` payload stored as plain text
  - injection text in report filters rejected
  - the report built only from predefined conditions
- **CRUD and transactions:**
  - insert, update and delete with their success messages
  - Stage 2 validation messages preserved
  - a failed multi-statement transaction rolls back completely
  - a database-rejected insert rolls back and returns 409
  - a locked database returns a friendly 503 message
- **Foreign keys:**
  - unknown course rejected
  - a course with students cannot be deleted
  - without the PRAGMA, SQLite does not enforce foreign keys (why
    `open_connection()` enables them)
- **Concurrency:**
  - uncommitted and rolled-back changes are invisible to another connection
  - a second writer waits for the busy timeout and then fails
  - a second writer proceeds once the first commits (threads)
  - 10 simultaneous add requests all commit
- **Report:**
  - 9 filter combinations match direct SQL for rows, count and average
  - validation messages
  - both queries run inside one `BEGIN ... COMMIT`
  - a writer cannot commit in the middle of the report's snapshot

Actual result on Windows (Python 3.14.0, SQLite 3.50.4, Flask 3.1.3):

```text
Ran 28 tests in 2.142s

OK
```

The module's final step checks that the real `students.db` has the same SHA-256
hash as before the tests started.

## Official Documentation References

SQLite:

- Transactions (`BEGIN DEFERRED/IMMEDIATE/EXCLUSIVE`): https://www.sqlite.org/lang_transaction.html
- Isolation in SQLite (serializable): https://www.sqlite.org/isolation.html
- File locking and concurrency (SHARED/RESERVED/PENDING/EXCLUSIVE): https://www.sqlite.org/lockingv3.html
- `EXPLAIN QUERY PLAN`: https://www.sqlite.org/eqp.html
- How the query planner uses indexes: https://www.sqlite.org/queryplanner.html
- `CREATE INDEX`: https://www.sqlite.org/lang_createindex.html
- Foreign keys (enabling, and indexing child keys): https://www.sqlite.org/foreignkeys.html
- Busy timeout: https://www.sqlite.org/c3ref/busy_timeout.html
- PRAGMAs (`foreign_keys`, `busy_timeout`, `journal_mode`, `read_uncommitted`, table-valued pragma functions): https://www.sqlite.org/pragma.html
- `INTEGER PRIMARY KEY` and rowid: https://www.sqlite.org/lang_createtable.html#rowid
- Write-Ahead Logging: https://www.sqlite.org/wal.html

Python:

- `sqlite3` module: https://docs.python.org/3/library/sqlite3.html
  - Placeholders (how to use them to bind values): https://docs.python.org/3/library/sqlite3.html#sqlite3-placeholders
  - Transaction control (`isolation_level`, `in_transaction`): https://docs.python.org/3/library/sqlite3.html#sqlite3-transaction-control
- `contextlib.contextmanager`: https://docs.python.org/3/library/contextlib.html#contextlib.contextmanager
- `unittest`: https://docs.python.org/3/library/unittest.html

## AI Usage

*To be completed by the student. Describe honestly what each tool did and what
you did yourself.*

**Tools used:** ChatGPT, Cursor (AI agent in the Cursor editor)

**ChatGPT – how it assisted:**

- _[What you asked ChatGPT, e.g. drafting the requirements/prompts, explaining concepts]_
- _[Which parts of its output you used, changed, or rejected]_

**Cursor – how it assisted:**

- _[What you asked the Cursor agent to do, e.g. generate the Stage 2 app and UI,
  and implement the Stage 3 changes: parameterized-query audit, indexes,
  transactions, `verify_indexes.py`, `stage3_tests.py`, this README]_
- _[Any output you asked it to redo or that you corrected]_

**What I personally reviewed:**

- _[e.g. read every query in `app.py` and checked it uses `?` placeholders]_
- _[e.g. compared the `EXPLAIN QUERY PLAN` output with the index explanations]_

**What I personally modified:**

- _[List your own edits to the code or README, or write "none"]_

**What I personally verified:**

- _[e.g. ran `py stage3_tests.py` and saw the result; ran `py app.py` and tested
  add/edit/delete/report in the browser; checked the references above]_

**What I understand and can explain without AI:**

- _[e.g. why `course_id` is first in the composite index; what `BEGIN IMMEDIATE` does]_

## Demo Checklist (5–10 minutes)

1. **Intro (30 sec)** – Say what the app is and the tech stack (Flask, SQLite, Jinja, plain CSS).
2. **Run it (30 sec)** – In the terminal, run `py app.py` and open http://127.0.0.1:5000.
3. **Database design (1 min)** – Click **Database Design**. Point out both tables,
   the primary keys, and that `Students.course_id` references `Courses.course_id`.
   Then show the `init_db()` function in `app.py` (table creation, `PRAGMA foreign_keys = ON`,
   and seeding only when tables are empty).
4. **Display (30 sec)** – On **Manage Students**, show the student table with ID, name, age, GPA, and course name.
5. **Dynamic dropdown (1 min)** – Open the Course dropdown in the add form. Show the
   `get_courses()` function in `app.py` with `SELECT course_id, course_name FROM Courses`,
   and point out in `templates/index.html` that the `<option>` tags come from a Jinja `for` loop.
6. **Insert (1 min)** – Add a student (e.g. "Taylor Brooks", 20, 3.40, CS 348). Show the
   success message and the new row. Show the `INSERT` query in `add_student()`.
7. **Validation (45 sec)** – Try age 12 and then GPA 4.5; show the error messages.
8. **Update (1 min)** – Click **Edit** on the new student, change the GPA and course,
   save, and show the updated row. Show the `UPDATE` query in `edit_student()`.
9. **Delete (45 sec)** – Click **Delete**, show the JavaScript confirmation, click Cancel once
   (nothing happens), then Delete again and confirm. Show the `DELETE` query in `delete_student()`.
10. **Filtered report (2 min)** – Click **Filtered Report**:
    - Click **Generate Report** with no filters: all students, total, and average GPA.
    - Set min age 20, max age 22: fewer students; total and average update.
    - Set min GPA 3.5 and pick CS 348 from the course dropdown (also dynamically populated).
    - Enter filters that match nobody (e.g. min age 90) to show the "No students match" message.
    - Show `build_report_queries()` in `app.py` and explain how the `conditions` and
      `params` lists build the `WHERE` clause dynamically with `?` placeholders.
11. **Wrap up (15 sec)** – Mention that every query is parameterized and every page has the same navigation bar.
