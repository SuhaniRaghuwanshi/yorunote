from contextlib import contextmanager
import os
import secrets
import sqlite3
import threading
import warnings

IS_VERCEL = os.environ.get("VERCEL", "").lower() in ("1", "true")

_init_lock = threading.Lock()
_initialized_target = None
_cached_jwt_secret = None


def _get_postgres_url():
    return (
        os.environ.get("DATABASE_URL")
        or os.environ.get("POSTGRES_URL")
        or os.environ.get("POSTGRES_URL_NON_POOLING")
        or ""
    ).strip()


def using_postgres() -> bool:
    return bool(_get_postgres_url())


def _current_target_key() -> str:
    pg_url = _get_postgres_url()
    if pg_url:
        return f"pg:{pg_url}"
    default_path = "/tmp/feelings.db" if IS_VERCEL else "feelings.db"
    return f"sqlite:{os.environ.get('DATABASE_PATH', default_path)}"


class _DualRow(dict):
    """Dict row that also supports integer index access like sqlite3.Row."""

    def __init__(self, columns, values):
        super().__init__(zip(columns, values))
        self._values = tuple(values)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


def _dual_row_factory(cursor):
    cols = [col.name for col in cursor.description] if cursor.description else []
    return lambda values: _DualRow(cols, values)


class _CompatDB:
    """Thin wrapper giving sqlite3 and psycopg (PostgreSQL) a unified interface."""

    def __init__(self, conn, is_pg: bool):
        self._conn = conn
        self.is_pg = is_pg

    def _sql(self, query: str) -> str:
        if not self.is_pg:
            return query
        return query.replace("?", "%s")

    def execute(self, query: str, params=()):
        sql = self._sql(query)
        if self.is_pg:
            cur = self._conn.cursor()
            cur.execute(sql, params)
            return cur
        return self._conn.execute(sql, params)

    def insert_returning_id(self, query: str, params=()) -> int:
        if self.is_pg:
            sql = self._sql(query).rstrip().rstrip(";") + " RETURNING id"
            cur = self._conn.cursor()
            cur.execute(sql, params)
            row = cur.fetchone()
            return int(row["id"])
        cur = self._conn.execute(query, params)
        return int(cur.lastrowid)

    def insert_ignore(self, table: str, columns: tuple, values: tuple):
        cols = ", ".join(columns)
        placeholders = ", ".join("?" for _ in columns)
        if self.is_pg:
            sql = f"INSERT INTO {table} ({cols}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"
        else:
            sql = f"INSERT OR IGNORE INTO {table} ({cols}) VALUES ({placeholders})"
        return self.execute(sql, values)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        try:
            self._conn.rollback()
        except Exception:
            pass

    def close(self):
        self._conn.close()


def is_integrity_error(exc: Exception) -> bool:
    if isinstance(exc, sqlite3.IntegrityError):
        return True
    cls_name = type(exc).__name__
    module = type(exc).__module__ or ""
    return "psycopg" in module and cls_name in ("IntegrityError", "UniqueViolation")


@contextmanager
def get_db_ctx():
    db = get_db()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_db() -> _CompatDB:
    pg_url = _get_postgres_url()
    if pg_url:
        import psycopg

        if "sslmode=" not in pg_url and "localhost" not in pg_url and "127.0.0.1" not in pg_url:
            sep = "&" if "?" in pg_url else "?"
            pg_url = f"{pg_url}{sep}sslmode=require"
        conn = psycopg.connect(pg_url, row_factory=_dual_row_factory, autocommit=False)
        return _CompatDB(conn, is_pg=True)

    if IS_VERCEL:
        warnings.warn(
            "DATABASE_URL is not set on Vercel. Using ephemeral /tmp/feelings.db — connect Neon Postgres for persistent storage.",
            RuntimeWarning,
        )
    default_path = "/tmp/feelings.db" if IS_VERCEL else "feelings.db"
    db_path = os.environ.get("DATABASE_PATH", default_path)
    db_dir = os.path.dirname(os.path.abspath(db_path))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return _CompatDB(conn, is_pg=False)


def _init_postgres(db: _CompatDB):
    # Prevent concurrent serverless cold starts from colliding on CREATE TABLE IF NOT EXISTS
    try:
        db.execute("SELECT pg_advisory_xact_lock(72819403)")
    except Exception:
        pass

    db.execute("""
    CREATE TABLE IF NOT EXISTS app_config (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        user_handle TEXT UNIQUE NOT NULL,
        username TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        bio TEXT DEFAULT 'Cozy thoughts in the night',
        avatar_url TEXT DEFAULT '/static/avatars/default.png',
        theme TEXT DEFAULT 'dark',
        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS posts (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        content TEXT NOT NULL,
        mood TEXT DEFAULT '',
        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS likes (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, post_id)
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS reposts (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, post_id)
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS bookmarks (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, post_id)
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS comments (
        id SERIAL PRIMARY KEY,
        post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        content TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS follows (
        follower_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        following_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (follower_id, following_id)
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS blocks (
        blocker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        blocked_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (blocker_id, blocked_id)
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS notifications (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        actor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        type TEXT NOT NULL,
        post_id INTEGER REFERENCES posts(id) ON DELETE CASCADE,
        message TEXT DEFAULT '',
        is_read INTEGER DEFAULT 0,
        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS chat_messages (
        id SERIAL PRIMARY KEY,
        room_key TEXT NOT NULL,
        sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        recipient_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        content TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
    )
    """)

    db.execute("CREATE INDEX IF NOT EXISTS idx_posts_created ON posts(created_at DESC)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_posts_user ON posts(user_id)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(post_id)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, is_read, created_at DESC)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_chat_room ON chat_messages(room_key, id DESC)")


def _init_sqlite(db: _CompatDB):
    try:
        db.execute("PRAGMA journal_mode = WAL")
    except sqlite3.OperationalError:
        pass

    db.execute("""
    CREATE TABLE IF NOT EXISTS app_config (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_handle TEXT UNIQUE NOT NULL,
        username TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        bio TEXT DEFAULT 'Cozy thoughts in the night',
        avatar_url TEXT DEFAULT '/static/avatars/default.png',
        theme TEXT DEFAULT 'dark',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        content TEXT NOT NULL,
        mood TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """)

    post_cols = [r["name"] for r in db.execute("PRAGMA table_info(posts)").fetchall()]
    if "mood" not in post_cols:
        db.execute("ALTER TABLE posts ADD COLUMN mood TEXT DEFAULT ''")

    db.execute("""
    CREATE TABLE IF NOT EXISTS likes (
        user_id INTEGER NOT NULL,
        post_id INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, post_id),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS reposts (
        user_id INTEGER NOT NULL,
        post_id INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, post_id),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS bookmarks (
        user_id INTEGER NOT NULL,
        post_id INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, post_id),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS comments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        post_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        content TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS follows (
        follower_id INTEGER NOT NULL,
        following_id INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (follower_id, following_id),
        FOREIGN KEY (follower_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (following_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS blocks (
        blocker_id INTEGER NOT NULL,
        blocked_id INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (blocker_id, blocked_id),
        FOREIGN KEY (blocker_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (blocked_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        actor_id INTEGER NOT NULL,
        type TEXT NOT NULL,
        post_id INTEGER,
        message TEXT DEFAULT '',
        is_read INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (actor_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS chat_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_key TEXT NOT NULL,
        sender_id INTEGER NOT NULL,
        recipient_id INTEGER,
        content TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (recipient_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """)

    db.execute("CREATE INDEX IF NOT EXISTS idx_posts_created ON posts(created_at DESC)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_posts_user ON posts(user_id)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(post_id)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, is_read, created_at DESC)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_chat_room ON chat_messages(room_key, id DESC)")

    db.execute("DELETE FROM likes WHERE post_id NOT IN (SELECT id FROM posts) OR user_id NOT IN (SELECT id FROM users)")
    db.execute("DELETE FROM comments WHERE post_id NOT IN (SELECT id FROM posts) OR user_id NOT IN (SELECT id FROM users)")
    db.execute("DELETE FROM blocks WHERE blocker_id NOT IN (SELECT id FROM users) OR blocked_id NOT IN (SELECT id FROM users)")


def init_db():
    global _initialized_target
    target = _current_target_key()
    db = get_db()
    try:
        if db.is_pg:
            _init_postgres(db)
        else:
            _init_sqlite(db)
        db.commit()
        _initialized_target = target
    finally:
        db.close()


def ensure_initialized():
    """Guarantees schema exists even when serverless lifespan hooks are skipped."""
    global _initialized_target
    target = _current_target_key()
    if _initialized_target == target:
        return
    with _init_lock:
        if _initialized_target == target:
            return
        init_db()


def is_initialized() -> bool:
    return _initialized_target == _current_target_key()


def ping_db() -> dict:
    info = {
        "database": "postgres" if using_postgres() else "sqlite",
        "db_ok": False,
        "db_error_type": None,
        "db_error": None,
    }
    try:
        ensure_initialized()
        db = get_db()
        try:
            row = db.execute("SELECT COUNT(*) FROM users").fetchone()
            info["db_ok"] = True
            info["users_count"] = int(row[0]) if row is not None else 0
        finally:
            db.close()
    except Exception as exc:
        info["db_error_type"] = type(exc).__name__
        info["db_error"] = str(exc)[:180]
    return info


def get_or_create_jwt_secret() -> str:
    """Returns a stable JWT signing key shared across all server instances."""
    global _cached_jwt_secret
    env_secret = (os.environ.get("SECRET_KEY") or "").strip()
    if env_secret:
        return env_secret
    if _cached_jwt_secret:
        return _cached_jwt_secret

    ensure_initialized()
    db = get_db()
    try:
        row = db.execute("SELECT value FROM app_config WHERE key = ?", ("jwt_secret",)).fetchone()
        if row and row["value"]:
            _cached_jwt_secret = row["value"]
            return _cached_jwt_secret

        generated = secrets.token_hex(32)
        if db.is_pg:
            db.execute(
                "INSERT INTO app_config (key, value) VALUES (?, ?) ON CONFLICT (key) DO NOTHING",
                ("jwt_secret", generated),
            )
        else:
            db.execute(
                "INSERT OR IGNORE INTO app_config (key, value) VALUES (?, ?)",
                ("jwt_secret", generated),
            )
        db.commit()
        row = db.execute("SELECT value FROM app_config WHERE key = ?", ("jwt_secret",)).fetchone()
        _cached_jwt_secret = row["value"] if row else generated
        return _cached_jwt_secret
    finally:
        db.close()
