"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, *modules):
        """Open one write transaction over one or more modules.

        Loading several modules in the same transaction is what lets a routing
        decision write the assessment candidate, the review candidate and the
        triage todo atomically instead of leaving half a decision behind.
        """
        current = self.active.get()
        if current is not None:
            # Nested edits join the outer transaction; only the outer one persists.
            db, loaded = current
            for module in modules:
                if module not in loaded:
                    loaded[module] = self.read(db, module)
            yield
            return
        modules = tuple(dict.fromkeys(modules))
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            loaded = {module: self.read(db, module) for module in modules}
            token = self.active.set((db, loaded))
            try:
                yield
                for module, records in loaded.items():
                    db.execute(
                        "INSERT INTO modules(name, records) VALUES (?, ?) "
                        "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                        (module, json.dumps(records, ensure_ascii=False)),
                    )
            finally:
                self.active.reset(token)

    @contextmanager
    def transaction(self, *modules: str):
        """加入已开启的事务；没有事务时新开一个。"""
        with self.edit(*modules):
            yield

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def in_transaction(self) -> bool:
        return self.active.get() is not None

    def rows(self, module):
        active = self.active.get()
        if active:
            db, loaded = active
            if module in loaded:
                return loaded[module]
            # A module outside the write set is readable through the same
            # connection. Mutating it here is intentionally not persisted.
            return self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
