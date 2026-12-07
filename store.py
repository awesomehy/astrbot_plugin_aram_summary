import sqlite3
from dataclasses import dataclass

from .matches import Account


@dataclass(frozen=True)
class Binding:
    chat: str
    sender: str
    umo: str
    account: Account
    riot_id: str
    bound_at: int
    auto_watch: bool = True


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS bindings (
                chat TEXT NOT NULL,
                sender TEXT NOT NULL,
                umo TEXT NOT NULL,
                area TEXT NOT NULL,
                puuid TEXT NOT NULL,
                riot_id TEXT NOT NULL,
                bound_at INTEGER NOT NULL,
                auto_watch INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (chat, sender)
            );
            CREATE TABLE IF NOT EXISTS deliveries (
                chat TEXT NOT NULL,
                game_id TEXT NOT NULL,
                status TEXT NOT NULL,
                PRIMARY KEY (chat, game_id)
            );
            CREATE INDEX IF NOT EXISTS deliveries_by_game ON deliveries(game_id);
            CREATE TABLE IF NOT EXISTS checked (
                area TEXT NOT NULL,
                puuid TEXT NOT NULL,
                timestamp INTEGER NOT NULL,
                PRIMARY KEY (area, puuid)
            );
        """)

        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in self.db.execute("PRAGMA table_info(bindings)")}
            if "auto_watch" not in columns:
                self.db.execute("ALTER TABLE bindings ADD COLUMN auto_watch INTEGER NOT NULL DEFAULT 1")

    def close(self):
        self.db.close()

    @staticmethod
    def _binding(row):
        return Binding(
            row["chat"], row["sender"], row["umo"], Account(row["puuid"], row["area"]),
            row["riot_id"], row["bound_at"], bool(row["auto_watch"]),
        )

    def get(self, chat, sender):
        row = self.db.execute("SELECT * FROM bindings WHERE chat = ? AND sender = ?", (chat, sender)).fetchone()
        return self._binding(row) if row else None

    def bindings(self, chat=None, *, watching=False):
        conditions = []
        args = ()
        if chat is not None:
            conditions.append("chat = ?")
            args = (chat,)
        if watching:
            conditions.append("auto_watch = 1")
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        rows = self.db.execute(f"SELECT * FROM bindings{where} ORDER BY bound_at DESC", args)
        return [self._binding(row) for row in rows]

    def put(self, binding):
        with self.db:
            self.db.execute("""
                INSERT INTO bindings (chat, sender, umo, area, puuid, riot_id, bound_at, auto_watch)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat, sender) DO UPDATE SET
                    umo = excluded.umo, area = excluded.area, puuid = excluded.puuid,
                    riot_id = excluded.riot_id, auto_watch = excluded.auto_watch,
                    bound_at = CASE
                        WHEN bindings.area = excluded.area AND bindings.puuid = excluded.puuid
                        THEN bindings.bound_at ELSE excluded.bound_at END
            """, (
                binding.chat, binding.sender, binding.umo, binding.account.area,
                binding.account.puuid, binding.riot_id, binding.bound_at, int(binding.auto_watch),
            ))

    def unbind(self, chat, sender):
        with self.db:
            change = self.db.execute("DELETE FROM bindings WHERE chat = ? AND sender = ?", (chat, sender))
            return bool(change.rowcount)

    def sent_to(self, game_id):
        rows = self.db.execute("SELECT chat FROM deliveries WHERE game_id = ?", (game_id,)).fetchall()
        return {row["chat"] for row in rows}

    def reserve(self, chat, game_id):
        with self.db:
            change = self.db.execute("INSERT OR IGNORE INTO deliveries VALUES (?, ?, 'sending')", (chat, game_id))
            return bool(change.rowcount)

    def finish(self, chat, game_id, status):
        with self.db:
            self.db.execute("UPDATE deliveries SET status = ? WHERE chat = ? AND game_id = ?", (status, chat, game_id))

    def release(self, chat, game_id):
        with self.db:
            self.db.execute("DELETE FROM deliveries WHERE chat = ? AND game_id = ?", (chat, game_id))

    def last_checked(self, account):
        row = self.db.execute(
            "SELECT timestamp FROM checked WHERE area = ? AND puuid = ?", (account.area, account.puuid),
        ).fetchone()
        return row["timestamp"] if row else 0

    def checked(self, account, at):
        with self.db:
            self.db.execute("""
                INSERT INTO checked VALUES (?, ?, ?) ON CONFLICT(area, puuid)
                DO UPDATE SET timestamp = MAX(checked.timestamp, excluded.timestamp)
            """, (account.area, account.puuid, at))
