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
        # 事务令牌统一为 (db, records_map)：单模块事务的 map 只含一个键，
        # 合批签收这类跨“样品台账 + 收样台账”的流程可用 edit_many 一次提交。
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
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
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, {module: records}))
            try:
                yield records
                self._flush(db, {module: records})
            finally:
                self.active.reset(token)

    @contextmanager
    def edit_many(self, *modules):
        """同一连接、同一写事务内载入并提交多个模块的记录，保证跨模块业务原子性。"""
        if not modules:
            raise ValueError("edit_many 至少需要一个模块")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records_map = {module: self.read(db, module) for module in modules}
            token = self.active.set((db, records_map))
            try:
                yield records_map
                self._flush(db, records_map)
            finally:
                self.active.reset(token)

    @staticmethod
    def _flush(db, records_map):
        for module, records in records_map.items():
            # UPSERT：内部台账模块（如 sample_receipt）不必出现在 SEED_ROWS 中，
            # 首次写入时自动建出行；业务模块的既有行则原地更新。
            db.execute(
                "INSERT INTO modules (name, records) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                (module, json.dumps(records, ensure_ascii=False)),
            )

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, records_map = active
            if module in records_map:
                return records_map[module]
            # 事务内读取未被本事务持有的其他模块：走同一连接读取已提交数据。
            return self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            # 只汇总 SEED_ROWS 登记的 18 个业务模块；sample_receipt 等内部台账
            # 即使已落库也不出现在运营概览中。
            for key in self.module_names():
                rows = self.read(db, key)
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
