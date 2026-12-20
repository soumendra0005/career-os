"""SQLite operations for goals and tasks. Only internal field names enter SQL."""

from sqlite3 import Connection

FIELDS = {
    "goals": ("title", "description", "status", "target_date"),
    "tasks": ("title", "description", "status", "priority", "due_date", "goal_id",
              "completed_at"),
}
ORDER = {
    "goals": "target_date IS NULL, target_date, id",
    "tasks": """due_date IS NULL, due_date,
                CASE priority WHEN 'urgent' THEN 1 WHEN 'high' THEN 2
                              WHEN 'medium' THEN 3 ELSE 4 END, id""",
}


def fetch(conn: Connection, table: str, record_id: int) -> dict:
    if table not in FIELDS:
        raise ValueError("Unknown record type.")
    row = conn.execute(
        f"SELECT * FROM {table} WHERE id = ?", (record_id,)
    ).fetchone()
    if row is None:
        raise LookupError(f"{table[:-1].capitalize()} #{record_id} does not exist.")
    return dict(row)


def find(conn: Connection, table: str, filters: dict) -> list[dict]:
    order = ORDER[table]
    keys = [key for key in FIELDS[table] if key in filters]
    where = " AND ".join(f"{key} IS ?" for key in keys) or "1"
    rows = conn.execute(
        f"SELECT * FROM {table} WHERE {where} ORDER BY {order}",
        tuple(filters[key] for key in keys),
    )
    return [dict(row) for row in rows]


def save(conn: Connection, table: str, values: dict, record_id: int | None) -> dict:
    keys = (*FIELDS[table], "updated_at")
    if record_id is None:
        keys += ("created_at",)
        placeholders = ", ".join("?" for _ in keys)
        cursor = conn.execute(
            f"INSERT INTO {table} ({', '.join(keys)}) VALUES ({placeholders})",
            tuple(values[key] for key in keys),
        )
        record_id = cursor.lastrowid
    else:
        assignments = ", ".join(f"{key} = ?" for key in keys)
        conn.execute(
            f"UPDATE {table} SET {assignments} WHERE id = ?",
            (*[values[key] for key in keys], record_id),
        )
    return fetch(conn, table, record_id)
