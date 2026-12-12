"""Show how SQLite executes the application's main queries (read-only).

Usage (Windows):
    py verify_indexes.py                 # inspects students.db
    py verify_indexes.py other.db        # inspects another database file

The database is opened with mode=ro, so this script cannot change any data or
schema. Run `py app.py` once first so init_db() has created the indexes.

The SQL below is copied exactly from app.py (stage3_tests.py checks that the
copies still match the application).
"""

import os
import sqlite3
import sys
from pathlib import Path

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STAGE3_INDEXES = ["idx_students_course_age", "idx_students_gpa", "idx_students_age"]

REPORT_FROM = "FROM Students s JOIN Courses c ON s.course_id = c.course_id"
REPORT_ROWS = "SELECT s.student_id, s.name, s.age, s.gpa, c.course_name {from_clause} ORDER BY s.name"
REPORT_STATS = "SELECT COUNT(*) AS total, AVG(s.gpa) AS avg_gpa {from_clause}"


def report_sql(template, where):
    return template.format(from_clause=f"{REPORT_FROM} WHERE {where}")


# (title, application source, SQL, example parameters)
QUERIES = [
    (
        "Report filtered by course and age range",
        "app.py report() via build_report_queries(min_age=20, max_age=23, course_id=4)",
        report_sql(REPORT_ROWS, "s.age >= ? AND s.age <= ? AND s.course_id = ?"),
        (20, 23, 4),
    ),
    (
        "Report statistics (COUNT/AVG) for the same course and age filter",
        "app.py report() via build_report_queries(min_age=20, max_age=23, course_id=4)",
        report_sql(REPORT_STATS, "s.age >= ? AND s.age <= ? AND s.course_id = ?"),
        (20, 23, 4),
    ),
    (
        "Report filtered by GPA range",
        "app.py report() via build_report_queries(min_gpa=3.0, max_gpa=4.0)",
        report_sql(REPORT_ROWS, "s.gpa >= ? AND s.gpa <= ?"),
        (3.0, 4.0),
    ),
    (
        "Report filtered by age range only",
        "app.py report() via build_report_queries(min_age=20, max_age=22)",
        report_sql(REPORT_ROWS, "s.age >= ? AND s.age <= ?"),
        (20, 22),
    ),
    (
        "Course dropdown (courses ordered by name)",
        "app.py get_courses()",
        "SELECT course_id, course_name FROM Courses ORDER BY course_name",
        (),
    ),
    (
        "Look up one student by student_id",
        "app.py edit_student()",
        "SELECT student_id, name, age, gpa, course_id FROM Students WHERE student_id = ?",
        (1,),
    ),
]


def open_read_only(path):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def plan_lines(conn, sql, params):
    """Return EXPLAIN QUERY PLAN output as indented lines (SQLite's tree format)."""
    rows = conn.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
    depth = {0: -1}
    lines = []
    for node_id, parent, _unused, detail in rows:
        depth[node_id] = depth.get(parent, -1) + 1
        lines.append("    " + "   " * depth[node_id] + detail)
    return lines, [r[3] for r in rows]


def describe(details):
    """Summarize the actual plan text; nothing here is assumed in advance."""
    notes = []
    for d in details:
        if " USING COVERING INDEX " in d:
            notes.append(f"reads only the index ({d.split(' USING COVERING INDEX ')[1]}); the table is not touched")
        elif " USING INDEX " in d:
            notes.append(f"uses index {d.split(' USING INDEX ')[1]}")
        elif "USING INTEGER PRIMARY KEY" in d:
            notes.append(f"direct rowid/primary-key lookup ({d})")
        elif d.startswith("SCAN "):
            notes.append(f"full scan: {d}")
        elif "TEMP B-TREE" in d:
            notes.append(f"extra sorting step: {d}")
    return notes


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(BASE_DIR, "students.db")
    if not os.path.exists(path):
        print(f"Database not found: {path}\nRun `py app.py` once to create it.")
        return 1

    conn = open_read_only(path)
    print(f"Database: {path} (opened read-only)")
    print(f"SQLite version: {sqlite3.sqlite_version}")
    print(f"Rows: Students={conn.execute('SELECT COUNT(*) FROM Students').fetchone()[0]}, "
          f"Courses={conn.execute('SELECT COUNT(*) FROM Courses').fetchone()[0]}")

    indexes = conn.execute(
        "SELECT name, tbl_name, COALESCE(sql, '(automatic index for a UNIQUE constraint)') "
        "FROM sqlite_master WHERE type = 'index' ORDER BY tbl_name, name"
    ).fetchall()
    print("\nIndexes in this database:")
    for name, table, sql in indexes:
        print(f"  {table}.{name}: {sql}")
    missing = [i for i in STAGE3_INDEXES if i not in {row[0] for row in indexes}]
    if missing:
        print(f"\nNOTE: missing Stage 3 indexes {missing}. Run `py app.py` once so "
              "init_db() creates them, then run this script again.")

    has_stats = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat1'"
    ).fetchone()
    print("\nPlanner statistics (sqlite_stat1 from ANALYZE): "
          + ("present" if has_stats else "not present; SQLite uses built-in size estimates"))

    for number, (title, source, sql, params) in enumerate(QUERIES, start=1):
        print("\n" + "=" * 78)
        print(f"{number}. {title}")
        print(f"   Source: {source}")
        print(f"   SQL:    {sql}")
        print(f"   Params: {params}")
        lines, details = plan_lines(conn, sql, params)
        print("   Plan:")
        print("\n".join(lines))
        for note in describe(details):
            print(f"   -> {note}")

    print("\n" + "=" * 78)
    print("These plans are SQLite's real choices for this database file. With very few")
    print("rows a full scan can be just as fast, and after ANALYZE the planner may choose")
    print("a scan instead of an index. No index usage is forced by this script.")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
