"""Stage 3 tests: SQL injection protection, indexes, transactions, concurrency.

Run on Windows from the project folder:
    py stage3_tests.py

Every test uses a fresh temporary database. The real students.db is never
opened; the last check confirms its contents are byte-for-byte unchanged.
"""

import hashlib
import io
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
REAL_DB = os.path.join(PROJECT_DIR, "students.db")
TEST_DIR = tempfile.mkdtemp(prefix="cs348_stage3_tests_")


def file_hash(path):
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


REAL_DB_HASH_BEFORE = file_hash(REAL_DB)

# app.py runs init_db() on import, so point it at a temporary file first.
os.environ["STUDENTS_DB"] = os.path.join(TEST_DIR, "import.db")
import app as appmod  # noqa: E402
import verify_indexes  # noqa: E402

assert os.path.abspath(appmod.app.config["DATABASE"]) != os.path.abspath(REAL_DB)

STAGE3_INDEXES = {
    "idx_students_course_age": ["course_id", "age"],
    "idx_students_gpa": ["gpa"],
    "idx_students_age": ["age"],
}


def stat(html, element_id):
    match = re.search(rf'id="{element_id}">([^<]+)<', html)
    return match.group(1) if match else None


class Stage3TestCase(unittest.TestCase):
    """Creates a fresh, seeded temporary database for every test."""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", dir=TEST_DIR)
        os.close(fd)
        os.remove(self.db_path)  # let init_db() create it from scratch
        appmod.app.config.update(DATABASE=self.db_path, TESTING=True)
        appmod.init_db()
        self.client = appmod.app.test_client()
        self._connections = []

    def tearDown(self):
        for conn in self._connections:
            conn.close()

    def connect(self, timeout=0.2):
        """An independent connection, like a second user or process."""
        conn = sqlite3.connect(self.db_path, timeout=timeout, isolation_level=None,
                               check_same_thread=False)
        conn.execute("PRAGMA foreign_keys = ON")
        self._connections.append(conn)
        return conn

    def query(self, sql, params=()):
        conn = self.connect()
        return conn.execute(sql, params).fetchall()

    def student_count(self):
        return self.query("SELECT COUNT(*) FROM Students")[0][0]

    def add(self, name="Test Student", age="20", gpa="3.0", course_id="1", **kw):
        return self.client.post("/add", data={"name": name, "age": age, "gpa": gpa,
                                              "course_id": course_id}, **kw)


# ---------------------------------------------------------------------------
# Database initialization and indexes
# ---------------------------------------------------------------------------

class InitializationAndIndexTests(Stage3TestCase):

    def test_tables_seed_data_and_indexes_are_created(self):
        self.assertEqual(self.query("SELECT COUNT(*) FROM Courses")[0][0], 4)
        self.assertEqual(self.student_count(), 8)
        for index, columns in STAGE3_INDEXES.items():
            actual = [r[0] for r in self.query(
                "SELECT name FROM pragma_index_info(?) ORDER BY seqno", (index,))]
            self.assertEqual(actual, columns, index)

    def test_init_db_twice_does_not_duplicate_data_or_indexes(self):
        appmod.init_db()
        self.assertEqual(self.query("SELECT COUNT(*) FROM Courses")[0][0], 4)
        self.assertEqual(self.student_count(), 8)
        names = [r[0] for r in self.query(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'Students'")]
        self.assertEqual(sorted(names), sorted(STAGE3_INDEXES))

    def test_init_db_adds_indexes_to_existing_stage2_database_without_touching_data(self):
        stage2_path = os.path.join(TEST_DIR, "stage2_copy.db")
        conn = sqlite3.connect(stage2_path)
        conn.executescript("""
            CREATE TABLE Courses (course_id INTEGER PRIMARY KEY AUTOINCREMENT,
                                  course_name TEXT NOT NULL UNIQUE);
            CREATE TABLE Students (student_id INTEGER PRIMARY KEY AUTOINCREMENT,
                                   name TEXT NOT NULL, age INTEGER NOT NULL,
                                   gpa REAL NOT NULL, course_id INTEGER NOT NULL,
                                   FOREIGN KEY (course_id) REFERENCES Courses(course_id));
            INSERT INTO Courses (course_name) VALUES ('CS 999');
            INSERT INTO Students (name, age, gpa, course_id) VALUES ('Existing Student', 30, 2.5, 1);
        """)
        conn.close()

        appmod.app.config["DATABASE"] = stage2_path
        appmod.init_db()

        conn = sqlite3.connect(stage2_path)
        self.assertEqual(conn.execute("SELECT name, age, gpa FROM Students").fetchall(),
                         [("Existing Student", 30, 2.5)])
        self.assertEqual(conn.execute("SELECT course_name FROM Courses").fetchall(), [("CS 999",)])
        indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        self.assertTrue(set(STAGE3_INDEXES) <= indexes)
        conn.close()

    def test_app_connections_enable_foreign_keys_busy_timeout_and_explicit_transactions(self):
        with appmod.app.app_context():
            db = appmod.get_db()
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0],
                             int(appmod.BUSY_TIMEOUT_SECONDS * 1000))
            self.assertIsNone(db.isolation_level)
            self.assertFalse(db.in_transaction)

    def test_query_planner_uses_each_index_for_its_report_query(self):
        """Real EXPLAIN QUERY PLAN output from this SQLite version (no forced indexes)."""
        conn = self.connect()
        expected = {
            "Report filtered by course and age range": "idx_students_course_age",
            "Report filtered by GPA range": "idx_students_gpa",
            "Report filtered by age range only": "idx_students_age",
            "Course dropdown (courses ordered by name)": "sqlite_autoindex_Courses_1",
            "Look up one student by student_id": "INTEGER PRIMARY KEY",
        }
        for title, _source, sql, params in verify_indexes.QUERIES:
            if title in expected:
                plan = " | ".join(r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, params))
                self.assertIn(expected[title], plan, f"{title}: SQLite chose {plan}")


class VerifyIndexesScriptTests(Stage3TestCase):

    def test_script_queries_are_the_queries_the_app_runs(self):
        queries = {title: sql for title, _s, sql, _p in verify_indexes.QUERIES}
        rows, stats, _ = appmod.build_report_queries(20, 23, None, None, 4)
        self.assertEqual(queries["Report filtered by course and age range"], rows)
        self.assertEqual(queries["Report statistics (COUNT/AVG) for the same course and age filter"], stats)
        self.assertEqual(queries["Report filtered by GPA range"],
                         appmod.build_report_queries(None, None, 3.0, 4.0, None)[0])
        self.assertEqual(queries["Report filtered by age range only"],
                         appmod.build_report_queries(20, 22, None, None, None)[0])

        executed = []
        original_open = appmod.open_connection

        def traced_open(path):
            conn = original_open(path)
            conn.set_trace_callback(executed.append)  # shows SQL with values filled in
            return conn

        with mock.patch.object(appmod, "open_connection", traced_open):
            self.client.get("/edit/1")
        self.assertIn(queries["Course dropdown (courses ordered by name)"], executed)
        self.assertIn(queries["Look up one student by student_id"].replace("?", "1"), executed)

    def test_script_runs_read_only(self):
        before = file_hash(self.db_path)
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["verify_indexes.py", self.db_path]), redirect_stdout(output):
            self.assertEqual(verify_indexes.main(), 0)
        text = output.getvalue()
        self.assertEqual(text.count("   Plan:"), len(verify_indexes.QUERIES))
        self.assertEqual(file_hash(self.db_path), before)

        ro = verify_indexes.open_read_only(self.db_path)
        with self.assertRaises(sqlite3.OperationalError):
            ro.execute("DELETE FROM Students")
        ro.close()


# ---------------------------------------------------------------------------
# SQL injection protection
# ---------------------------------------------------------------------------

class SqlInjectionTests(Stage3TestCase):

    def test_names_with_apostrophes_insert_update_and_report(self):
        response = self.add(name="Conan O'Brien", age="21", gpa="3.3", course_id="2",
                            follow_redirects=True)
        self.assertIn("Student &#39;Conan O&#39;Brien&#39; was added successfully.",
                      response.get_data(as_text=True))
        sid = self.query("SELECT student_id FROM Students WHERE name = ?", ("Conan O'Brien",))[0][0]

        self.client.post(f"/edit/{sid}", data={"name": "D'Angelo O'Neil", "age": "22",
                                                "gpa": "3.4", "course_id": "2"})
        self.assertEqual(self.query("SELECT name FROM Students WHERE student_id = ?", (sid,))[0][0],
                         "D'Angelo O'Neil")

        html = self.client.get("/report?course_id=2&generate=1").get_data(as_text=True)
        self.assertIn("D&#39;Angelo O&#39;Neil", html)

    def test_sql_injection_payload_is_stored_as_plain_text(self):
        payload = "Robert'); DROP TABLE Students;--"
        self.assertEqual(self.add(name=payload).status_code, 302)
        self.assertEqual(self.query("SELECT name FROM Students WHERE name = ?", (payload,))[0][0], payload)
        self.assertEqual(self.student_count(), 9)  # table still exists, one row added

    def test_injection_text_in_report_filters_is_rejected(self):
        for args in ("min_age=1%20OR%201=1", "course_id=1;%20DROP%20TABLE%20Students",
                     "max_gpa=4)%20OR%20(1=1"):
            html = self.client.get(f"/report?{args}&generate=1").get_data(as_text=True)
            self.assertIn("must be a valid number", html, args)
            self.assertIsNone(stat(html, "total-students"), args)
        self.assertEqual(self.student_count(), 8)

    def test_report_sql_is_built_only_from_predefined_conditions(self):
        rows_sql, stats_sql, params = appmod.build_report_queries(17, 99, 1.25, 3.75, 4)
        self.assertEqual(params, [17, 99, 1.25, 3.75, 4])
        where = "WHERE s.age >= ? AND s.age <= ? AND s.gpa >= ? AND s.gpa <= ? AND s.course_id = ?"
        self.assertIn(where, rows_sql)
        self.assertIn(where, stats_sql)
        for value in ("17", "99", "1.25", "3.75"):
            self.assertNotIn(value, rows_sql)

        rows_sql, _, params = appmod.build_report_queries(None, None, None, None, None)
        self.assertNotIn("WHERE", rows_sql)
        self.assertEqual(params, [])


# ---------------------------------------------------------------------------
# CRUD transactions, commit and rollback
# ---------------------------------------------------------------------------

class CrudTransactionTests(Stage3TestCase):

    def test_successful_insert_update_and_delete(self):
        response = self.add(name="Taylor Brooks", age="20", gpa="3.40", course_id="4",
                            follow_redirects=True)
        self.assertIn("was added successfully", response.get_data(as_text=True))
        sid, = self.query("SELECT student_id FROM Students WHERE name = 'Taylor Brooks'")[0]

        response = self.client.post(f"/edit/{sid}", data={"name": "Taylor Brooks", "age": "21",
                                                         "gpa": "3.90", "course_id": "2"},
                                    follow_redirects=True)
        self.assertIn("was updated successfully", response.get_data(as_text=True))
        self.assertEqual(self.query("SELECT age, gpa, course_id FROM Students WHERE student_id = ?",
                                    (sid,)), [(21, 3.9, 2)])

        response = self.client.post(f"/delete/{sid}", follow_redirects=True)
        self.assertIn(f"Student #{sid} was deleted successfully.", response.get_data(as_text=True))
        self.assertEqual(self.query("SELECT COUNT(*) FROM Students WHERE student_id = ?", (sid,))[0][0], 0)

    def test_existing_validation_and_messages_are_preserved(self):
        for data, message in (({"age": "14"}, "Age must be between 15 and 100."),
                              ({"gpa": "4.5"}, "GPA must be between 0.0 and 4.0."),
                              ({"name": " "}, "Name is required."),
                              ({"course_id": "999"}, "Please select a valid course.")):
            response = self.add(**data)
            self.assertEqual(response.status_code, 400)
            self.assertIn(message, response.get_data(as_text=True))
        self.assertEqual(self.student_count(), 8)

    def test_failed_transaction_rolls_back_every_statement(self):
        conn = appmod.open_connection(self.db_path)
        self._connections.append(conn)
        with self.assertRaises(sqlite3.IntegrityError):
            with appmod.write_transaction(conn):
                conn.execute("INSERT INTO Students (name, age, gpa, course_id) VALUES ('Valid Row', 20, 3.0, 1)")
                conn.execute("INSERT INTO Students (name, age, gpa, course_id) VALUES ('Bad Row', 20, 3.0, 999)")
        self.assertFalse(conn.in_transaction)
        self.assertEqual(self.student_count(), 8)  # 'Valid Row' was rolled back too
        self.assertEqual(self.query("SELECT COUNT(*) FROM Students WHERE name = 'Valid Row'")[0][0], 0)

    def test_route_rolls_back_and_reports_error_when_database_rejects_insert(self):
        """Simulates the course being deleted between validation and the INSERT."""
        bypass = mock.patch.object(appmod, "validate_student", return_value=(
            {"name": "Ghost", "age": 20, "gpa": 3.0, "course_id": 999}, []))
        with bypass, self.assertLogs(appmod.app.logger, "WARNING"):
            response = self.add(name="Ghost")
        self.assertEqual(response.status_code, 409)
        self.assertIn("No changes were saved", response.get_data(as_text=True))
        self.assertEqual(self.student_count(), 8)

    def test_busy_database_is_handled_gracefully(self):
        holder = self.connect()
        holder.execute("BEGIN IMMEDIATE")  # another writer holds the write lock
        with mock.patch.object(appmod, "BUSY_TIMEOUT_SECONDS", 0.2), \
                self.assertLogs(appmod.app.logger, "WARNING"):
            add = self.add(name="Blocked Insert")
            delete = self.client.post("/delete/1", follow_redirects=True)
        holder.execute("ROLLBACK")

        self.assertEqual(add.status_code, 503)
        self.assertIn("database is busy", add.get_data(as_text=True))
        self.assertIn("database is busy", delete.get_data(as_text=True))
        self.assertEqual(self.student_count(), 8)
        self.assertEqual(self.query("SELECT COUNT(*) FROM Students WHERE student_id = 1")[0][0], 1)


# ---------------------------------------------------------------------------
# Foreign keys
# ---------------------------------------------------------------------------

class ForeignKeyTests(Stage3TestCase):

    def test_app_connection_rejects_student_with_unknown_course(self):
        conn = appmod.open_connection(self.db_path)
        self._connections.append(conn)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO Students (name, age, gpa, course_id) VALUES ('X', 20, 3.0, 999)")

    def test_course_with_students_cannot_be_deleted(self):
        conn = appmod.open_connection(self.db_path)
        self._connections.append(conn)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM Courses WHERE course_id = 1")

    def test_foreign_keys_are_off_without_the_pragma(self):
        """Shows why open_connection() runs PRAGMA foreign_keys = ON every time."""
        plain = sqlite3.connect(self.db_path, isolation_level=None)
        self._connections.append(plain)
        plain.execute("BEGIN")
        plain.execute("INSERT INTO Students (name, age, gpa, course_id) VALUES ('X', 20, 3.0, 999)")
        plain.execute("ROLLBACK")


# ---------------------------------------------------------------------------
# Concurrency and isolation
# ---------------------------------------------------------------------------

class ConcurrencyTests(Stage3TestCase):

    def test_uncommitted_changes_are_not_visible_to_another_connection(self):
        writer, reader = self.connect(), self.connect()
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO Students (name, age, gpa, course_id) VALUES ('Pending', 20, 3.0, 1)")
        self.assertEqual(writer.execute("SELECT COUNT(*) FROM Students").fetchone()[0], 9)
        self.assertEqual(reader.execute("SELECT COUNT(*) FROM Students").fetchone()[0], 8)
        writer.execute("COMMIT")
        self.assertEqual(reader.execute("SELECT COUNT(*) FROM Students").fetchone()[0], 9)

    def test_rolled_back_changes_are_never_visible(self):
        writer, reader = self.connect(), self.connect()
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("DELETE FROM Students")
        writer.execute("ROLLBACK")
        self.assertEqual(reader.execute("SELECT COUNT(*) FROM Students").fetchone()[0], 8)

    def test_second_writer_waits_for_busy_timeout_then_fails(self):
        first, second, reader = self.connect(), self.connect(timeout=0.3), self.connect()
        first.execute("BEGIN IMMEDIATE")
        self.assertEqual(reader.execute("SELECT COUNT(*) FROM Students").fetchone()[0], 8)  # reads still work
        start = time.perf_counter()
        with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
            second.execute("BEGIN IMMEDIATE")
        self.assertGreaterEqual(time.perf_counter() - start, 0.25)  # it waited, then gave up
        first.execute("ROLLBACK")

    def test_busy_timeout_lets_second_writer_proceed_after_first_commits(self):
        started = threading.Event()

        def first_writer():
            conn = sqlite3.connect(self.db_path, timeout=5, isolation_level=None)
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT INTO Students (name, age, gpa, course_id) VALUES ('First', 20, 3.0, 1)")
            started.set()
            time.sleep(0.3)
            conn.execute("COMMIT")
            conn.close()

        thread = threading.Thread(target=first_writer)
        thread.start()
        started.wait(5)
        second = self.connect(timeout=5)
        start = time.perf_counter()
        second.execute("BEGIN IMMEDIATE")  # blocks until the first writer commits
        waited = time.perf_counter() - start
        second.execute("INSERT INTO Students (name, age, gpa, course_id) VALUES ('Second', 21, 3.1, 1)")
        second.execute("COMMIT")
        thread.join()

        self.assertGreater(waited, 0.1)
        self.assertEqual(self.query("SELECT name FROM Students WHERE name IN ('First', 'Second') "
                                    "ORDER BY student_id"), [("First",), ("Second",)])

    def test_concurrent_add_requests_all_commit(self):
        statuses = []

        def post(n):
            client = appmod.app.test_client()
            statuses.append(client.post("/add", data={"name": f"Concurrent {n}", "age": "20",
                                                      "gpa": "3.0", "course_id": "1"}).status_code)

        threads = [threading.Thread(target=post, args=(n,)) for n in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(statuses, [302] * 10)
        self.assertEqual(self.student_count(), 18)


# ---------------------------------------------------------------------------
# Report filters, statistics and consistency
# ---------------------------------------------------------------------------

class ReportTests(Stage3TestCase):

    FILTERS = [
        ({}, ""),
        ({"min_age": "21"}, "WHERE s.age >= 21"),
        ({"min_age": "20", "max_age": "22"}, "WHERE s.age BETWEEN 20 AND 22"),
        ({"min_gpa": "3.5"}, "WHERE s.gpa >= 3.5"),
        ({"max_gpa": "3.0"}, "WHERE s.gpa <= 3.0"),
        ({"course_id": "1"}, "WHERE s.course_id = 1"),
        ({"course_id": "4", "min_gpa": "3.0"}, "WHERE s.course_id = 4 AND s.gpa >= 3.0"),
        ({"min_age": "19", "max_age": "23", "min_gpa": "2.5", "max_gpa": "4", "course_id": "3"},
         "WHERE s.age BETWEEN 19 AND 23 AND s.gpa BETWEEN 2.5 AND 4 AND s.course_id = 3"),
        ({"min_age": "90"}, "WHERE s.age >= 90"),
    ]

    def test_report_filters_and_statistics_match_direct_sql(self):
        for args, where in self.FILTERS:
            query = "&".join(f"{k}={v}" for k, v in args.items())
            html = self.client.get(f"/report?{query}&generate=1").get_data(as_text=True)
            expected = self.query(
                f"SELECT s.name, s.gpa FROM Students s JOIN Courses c ON s.course_id = c.course_id {where}")
            self.assertEqual(stat(html, "total-students"), str(len(expected)), args)
            average = f"{sum(g for _, g in expected) / len(expected):.2f}" if expected else "N/A"
            self.assertEqual(stat(html, "average-gpa"), average, args)
            for name, _ in expected:
                self.assertIn(name, html)
            if not expected:
                self.assertIn("No students match the selected filters.", html)

    def test_report_validation_messages_are_preserved(self):
        html = self.client.get("/report?min_age=30&max_age=20&generate=1").get_data(as_text=True)
        self.assertIn("Minimum age cannot be greater than maximum age.", html)
        html = self.client.get("/report?min_gpa=3.9&max_gpa=1&generate=1").get_data(as_text=True)
        self.assertIn("Minimum GPA cannot be greater than maximum GPA.", html)

    def test_report_route_runs_both_queries_inside_one_transaction(self):
        executed = []
        original_open = appmod.open_connection

        def traced_open(path):
            conn = original_open(path)
            conn.set_trace_callback(executed.append)
            return conn

        with mock.patch.object(appmod, "open_connection", traced_open):
            self.client.get("/report?min_age=20&generate=1")
        begin = executed.index("BEGIN")
        self.assertTrue(executed[begin + 1].startswith("SELECT s.student_id"))
        self.assertTrue(executed[begin + 2].startswith("SELECT COUNT(*)"))
        self.assertEqual(executed[begin + 3], "COMMIT")

    def test_report_queries_see_one_consistent_snapshot(self):
        rows_sql, stats_sql, params = appmod.build_report_queries(None, None, None, None, None)
        reader = appmod.open_connection(self.db_path)
        writer = self.connect(timeout=0.2)
        self._connections.append(reader)

        with appmod.read_transaction(reader):
            rows = reader.execute(rows_sql, params).fetchall()
            # Another user inserts and tries to commit between the two report queries.
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("INSERT INTO Students (name, age, gpa, course_id) VALUES ('Late', 20, 1.0, 1)")
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                writer.execute("COMMIT")  # cannot commit while the report holds its read lock
            total, avg = reader.execute(stats_sql, params).fetchone()

        self.assertEqual(total, len(rows))
        self.assertAlmostEqual(avg, sum(r[3] for r in rows) / len(rows))

        writer.execute("COMMIT")  # succeeds once the report's transaction has ended
        self.assertEqual(self.student_count(), len(rows) + 1)


def tearDownModule():
    shutil.rmtree(TEST_DIR, ignore_errors=True)
    if file_hash(REAL_DB) != REAL_DB_HASH_BEFORE:
        raise AssertionError("students.db changed during the tests (was the app running "
                             "and in use at the same time?)")


if __name__ == "__main__":
    unittest.main(verbosity=2)
