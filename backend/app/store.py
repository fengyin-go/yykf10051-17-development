"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from app.seed import SEED_ROWS

# 分样子系统使用的内部台账集合：不进 18 个业务模块的概览卡片，由分样服务自行汇总。
LEDGER_MODULES = {"split_batch", "split_meta"}


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 活动事务形如 (db_connection, {module: records_list})，支持一个事务内写多个集合。
        self.active = ContextVar("workbench_transaction", default=None)
        self._bootstrap()

    def _bootstrap(self) -> None:
        """建表并把种子集合以 INSERT OR IGNORE 写入；新增集合对已有库也会补齐。"""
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

    def switch_database(self, path: str | os.PathLike[str]) -> None:
        """测试辅助：切换到另一个 sqlite 文件并载入种子，得到隔离的全新仓库。"""
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active.set(None)
        self._bootstrap()

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        """单集合写事务；等价于 edit_many(module)，产出该集合的 records 列表。"""
        with self.edit_many(module) as records_map:
            yield records_map[module]

    @contextmanager
    def edit_many(self, *modules: str):
        """多集合写事务：同一连接内 BEGIN IMMEDIATE，退出时统一落盘。

        已在活动事务中时加入该事务（基类的单模块 edit 内调用分样服务也能原子提交），
        内层上下文不负责提交，由最外层事务统一写入全部被改动的集合。
        """
        tx = self.active.get()
        if tx is not None:
            db, records_map = tx
            for module in modules:
                if module not in records_map:
                    records_map[module] = self.read(db, module)
            yield records_map
            return

        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records_map: dict[str, list[dict[str, Any]]] = {
                module: self.read(db, module) for module in modules
            }
            token = self.active.set((db, records_map))
            try:
                yield records_map
            finally:
                self.active.reset(token)
            for module, records in records_map.items():
                db.execute(
                    "INSERT INTO modules(name, records) VALUES(?,?) "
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
        return sorted(name for name in SEED_ROWS if name not in LEDGER_MODULES)

    def rows(self, module):
        tx = self.active.get()
        if tx is not None:
            db, records_map = tx
            if module in records_map:
                return records_map[module]
            return self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                if key in LEDGER_MODULES:
                    continue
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
