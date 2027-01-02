import asyncio
import json
import os
import re
import urllib.error
import urllib.request
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Dict, List, Optional, Set

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from auth import (
    COOKIE_SECURE,
    create_access_token,
    get_current_user_id,
    get_ws_user_id,
    hash_password,
    verify_password,
)
from database import (
    IS_VERCEL,
    ensure_initialized,
    get_db,
    get_db_ctx,
    init_db,
    is_initialized,
    is_integrity_error,
    ping_db,
    using_postgres,
)

# Validation constants
HANDLE_PATTERN = re.compile(r"^[a-z0-9_.]{3,24}$")
MAX_POST_LEN = 1000
MAX_COMMENT_LEN = 500
MAX_CHAT_LEN = 600
MAX_BIO_LEN = 160
MAX_NAME_LEN = 40
MAX_AVATAR_BYTES = 5 * 1024 * 1024  # 5 MB
ALLOWED_MOODS = {"", "dreamy", "soft", "cozy", "heart", "midnight", "rainy"}

PUBLIC_ROOMS = {
    "night-lounge": {
        "key": "night-lounge",
        "name": "Night Lounge",
        "desc": "Soft late-night conversations & gentle vibes",
    },
    "soft-rants": {
        "key": "soft-rants",
        "name": "Safe Space",
        "desc": "Let your heart out freely — be kind always",
    },
    "music-corner": {
        "key": "music-corner",
        "name": "Playlist & Tea",
        "desc": "Share comfort songs, books & cozy recs",
    },
}

if not IS_VERCEL:
    os.makedirs("static/avatars", exist_ok=True)
    os.makedirs("static/images", exist_ok=True)


def serialize_row(row) -> dict:
    d = dict(row)
    for k, v in d.items():
        if isinstance(v, datetime):
            d[k] = v.isoformat()
    return d


def upload_to_vercel_blob(filename: str, data: bytes, content_type: str) -> str:
    token = os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip()
    if not token:
        raise HTTPException(
            status_code=503,
            detail="Avatar uploads require Vercel Blob (connect a Blob store in Vercel Storage).",
        )
    url = f"https://blob.vercel-storage.com/avatars/{filename}"
    req = urllib.request.Request(
        url,
        data=data,
        method="PUT",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": content_type,
            "x-api-version": "7",
            "x-content-type": content_type,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            return payload["url"]
    except (urllib.error.URLError, KeyError, ValueError):
        raise HTTPException(status_code=502, detail="Could not upload avatar to storage.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        init_db()
    except Exception:
        # Don't block cold start crash reporting; errors surface on first request
        pass
    yield


app = FastAPI(title="YoruNote — Cozy · Comfort · Safe", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


# ==========================================
# REAL-TIME WEBSOCKET CONNECTION MANAGER
# ==========================================
class ChatManager:
    def __init__(self):
        # room_key -> set of (websocket, user_id, user_handle)
        self.rooms: Dict[str, List[dict]] = {}

    async def connect(self, room_key: str, websocket: WebSocket, user_id: int, handle: str):
        await websocket.accept()
        self.rooms.setdefault(room_key, []).append(
            {"ws": websocket, "user_id": user_id, "handle": handle}
        )
        await self.broadcast_presence(room_key)

    async def disconnect(self, room_key: str, websocket: WebSocket):
        conns = self.rooms.get(room_key, [])
        self.rooms[room_key] = [c for c in conns if c["ws"] is not websocket]
        if not self.rooms[room_key]:
            self.rooms.pop(room_key, None)
        else:
            await self.broadcast_presence(room_key)

    def online_users(self, room_key: str) -> List[str]:
        seen: Set[int] = set()
        handles: List[str] = []
        for c in self.rooms.get(room_key, []):
            if c["user_id"] not in seen:
                seen.add(c["user_id"])
                handles.append(c["handle"])
        return handles

    def total_online_count(self) -> int:
        seen: Set[int] = set()
        for conns in self.rooms.values():
            for c in conns:
                seen.add(c["user_id"])
        return len(seen)

    async def broadcast(self, room_key: str, payload: dict, exclude_ws: Optional[WebSocket] = None):
        dead = []
        for c in list(self.rooms.get(room_key, [])):
            if exclude_ws is not None and c["ws"] is exclude_ws:
                continue
            try:
                await c["ws"].send_json(payload)
            except Exception:
                dead.append(c["ws"])
        for ws in dead:
            await self.disconnect(room_key, ws)

    async def broadcast_presence(self, room_key: str):
        handles = self.online_users(room_key)
        await self.broadcast(
            room_key,
            {"type": "presence", "online_count": len(handles), "handles": handles},
        )


chat_manager = ChatManager()


# ==========================================
# PYDANTIC MODELS
# ==========================================
class SignupData(BaseModel):
    user_handle: str
    username: str
    password: str


class LoginData(BaseModel):
    user_handle: str
    password: str


class PostData(BaseModel):
    content: str
    mood: str = ""


class CommentData(BaseModel):
    content: str


class PasswordChangeData(BaseModel):
    old_password: str
    new_password: str


class ThemeData(BaseModel):
    theme: str


class ChatMessageData(BaseModel):
    content: str


# ==========================================
# HELPERS
# ==========================================
def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def validate_handle(raw: str) -> str:
    clean = (raw or "").strip().lower().lstrip("@")
    if not HANDLE_PATTERN.match(clean):
        raise HTTPException(
            status_code=400,
            detail="User ID must be 3–24 characters using only letters, numbers, dots (.) or underscores (_).",
        )
    return clean


@app.middleware("http")
async def ensure_schema_middleware(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/static/") and path != "/health":
        ensure_initialized()
    return await call_next(request)


def set_auth_cookie(response: Response, user_id: int, request: Request = None):
    token = create_access_token(user_id)
    is_https = COOKIE_SECURE
    if request is not None:
        forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
        if forwarded_proto == "https" or request.url.scheme == "https":
            is_https = True
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        max_age=7 * 24 * 3600,
        path="/",
    )


def get_optional_user(request: Request):
    try:
        user_id = get_current_user_id(request)
    except HTTPException:
        return None
    with get_db_ctx() as db:
        user = db.execute(
            "SELECT id, user_handle, username, bio, avatar_url, theme FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not user:
            return None
        user_dict = serialize_row(user)
        unread = db.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0",
            (user_id,),
        ).fetchone()[0]
        user_dict["unread_notifications"] = unread
        return user_dict


def is_blocked_between(db, user_a: int, user_b: int) -> bool:
    row = db.execute(
        """
        SELECT 1 FROM blocks
        WHERE (blocker_id = ? AND blocked_id = ?)
           OR (blocker_id = ? AND blocked_id = ?)
        """,
        (user_a, user_b, user_b, user_a),
    ).fetchone()
    return row is not None


def create_notification(db, target_user_id: int, actor_id: int, notif_type: str, post_id: int = None, message: str = ""):
    if target_user_id == actor_id:
        return
    if is_blocked_between(db, target_user_id, actor_id):
        return
    # Avoid duplicate like/repost/follow notifications spamming the bell
    if notif_type in ("like", "repost", "follow"):
        existing = db.execute(
            """
            SELECT 1 FROM notifications
            WHERE user_id = ? AND actor_id = ? AND type = ? AND COALESCE(post_id, 0) = COALESCE(?, 0)
            """,
            (target_user_id, actor_id, notif_type, post_id),
        ).fetchone()
        if existing:
            return
    db.execute(
        """
        INSERT INTO notifications (user_id, actor_id, type, post_id, message)
        VALUES (?, ?, ?, ?, ?)
        """,
        (target_user_id, actor_id, notif_type, post_id, message[:140]),
    )


def notify_mentions(db, text: str, actor_id: int, post_id: int):
    handles = set(m.lower() for m in re.findall(r"@([a-zA-Z0-9_.]{3,24})", text))
    for h in handles:
        row = db.execute("SELECT id FROM users WHERE user_handle = ?", (h,)).fetchone()
        if row:
            create_notification(db, row["id"], actor_id, "mention", post_id, text[:90])


def make_dm_room(uid_a: int, uid_b: int) -> str:
    lo, hi = sorted([int(uid_a), int(uid_b)])
    return f"dm:{lo}_{hi}"


def parse_and_authorize_room(db, room_key: str, user_id: int):
    if room_key in PUBLIC_ROOMS:
        return {"type": "public", "room_key": room_key, "recipient_id": None}
    m = re.match(r"^dm:(\d+)_(\d+)$", room_key)
    if not m:
        raise HTTPException(status_code=404, detail="Chat room not found")
    a, b = int(m.group(1)), int(m.group(2))
    if user_id not in (a, b) or a == b:
        raise HTTPException(status_code=403, detail="You don't have access to this conversation")
    other_id = b if user_id == a else a
    other_user = db.execute(
        "SELECT id, user_handle, username, avatar_url FROM users WHERE id = ?",
        (other_id,),
    ).fetchone()
    if not other_user:
        raise HTTPException(status_code=404, detail="User not found")
    if is_blocked_between(db, user_id, other_id):
        raise HTTPException(status_code=403, detail="Messaging is unavailable because of a block")
    return {
        "type": "dm",
        "room_key": make_dm_room(a, b),
        "recipient_id": other_id,
        "other_user": dict(other_user),
    }


def is_valid_image_magic(head: bytes, ext: str) -> bool:
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".gif":
        return head.startswith((b"GIF87a", b"GIF89a"))
    if ext == ".webp":
        return head.startswith(b"RIFF") and head[8:12] == b"WEBP"
    return False


def render_not_found(request: Request, user, message: str = "We couldn't find that page."):
    return templates.TemplateResponse(
        request=request,
        name="404.html",
        context={"user": user, "message": message},
        status_code=404,
    )


def enrich_posts_sql(extra_where: str = "", order_by: str = "p.id DESC", limit: int = 20):
    return f"""
        SELECT p.id, p.user_id, p.content, p.mood, p.created_at,
               u.user_handle, u.username, u.avatar_url,
               (SELECT COUNT(*) FROM likes WHERE post_id = p.id) AS like_count,
               (SELECT COUNT(*) FROM comments WHERE post_id = p.id) AS comment_count,
               (SELECT COUNT(*) FROM reposts WHERE post_id = p.id) AS repost_count,
               EXISTS(SELECT 1 FROM likes WHERE post_id = p.id AND user_id = ?) AS liked_by_me,
               EXISTS(SELECT 1 FROM reposts WHERE post_id = p.id AND user_id = ?) AS reposted_by_me,
               EXISTS(SELECT 1 FROM bookmarks WHERE post_id = p.id AND user_id = ?) AS bookmarked_by_me,
               ((SELECT COUNT(*) FROM likes WHERE post_id = p.id) * 2 +
                (SELECT COUNT(*) FROM comments WHERE post_id = p.id) * 3 +
                (SELECT COUNT(*) FROM reposts WHERE post_id = p.id) * 4) AS viral_score
        FROM posts p
        JOIN users u ON p.user_id = u.id
        WHERE p.user_id NOT IN (
            SELECT blocked_id FROM blocks WHERE blocker_id = ?
            UNION
            SELECT blocker_id FROM blocks WHERE blocked_id = ?
        )
        {extra_where}
        ORDER BY {order_by}
        LIMIT {int(limit)}
    """


def format_post_row(row) -> dict:
    d = serialize_row(row)
    d["liked_by_me"] = bool(d.get("liked_by_me"))
    d["reposted_by_me"] = bool(d.get("reposted_by_me"))
    d["bookmarked_by_me"] = bool(d.get("bookmarked_by_me"))
    d["avatar_url"] = d.get("avatar_url") or "/static/avatars/default.png"
    d["mood"] = d.get("mood") or ""
    return d


# ==========================================
# 1. HTML PAGE ROUTES
# ==========================================
@app.get("/", response_class=HTMLResponse)
def root_page(request: Request):
    user = get_optional_user(request)
    return RedirectResponse(url="/feed" if user else "/auth", status_code=302)


@app.get("/auth", response_class=HTMLResponse)
def auth_page(request: Request):
    user = get_optional_user(request)
    if user:
        return RedirectResponse(url="/feed", status_code=302)
    db_warning = ""
    if IS_VERCEL and not using_postgres():
        db_warning = "Connect Neon Postgres in Vercel Storage so accounts and sessions stay saved across requests."
    return templates.TemplateResponse(
        request=request,
        name="auth.html",
        context={"db_warning": db_warning},
    )


@app.get("/feed", response_class=HTMLResponse)
def feed_page(request: Request):
    user = get_optional_user(request)
    if not user:
        return RedirectResponse(url="/auth", status_code=302)
    return templates.TemplateResponse(
        request=request,
        name="feed.html",
        context={
            "user": user,
            "active_nav": "home",
            "online_count": chat_manager.total_online_count(),
        },
    )


@app.get("/explore", response_class=HTMLResponse)
def explore_page(request: Request):
    user = get_optional_user(request)
    if not user:
        return RedirectResponse(url="/auth", status_code=302)
    return templates.TemplateResponse(
        request=request,
        name="feed.html",
        context={
            "user": user,
            "active_nav": "explore",
            "start_explore": True,
            "online_count": chat_manager.total_online_count(),
        },
    )


@app.get("/bookmarks", response_class=HTMLResponse)
def bookmarks_page(request: Request):
    user = get_optional_user(request)
    if not user:
        return RedirectResponse(url="/auth", status_code=302)
    return templates.TemplateResponse(
        request=request,
        name="bookmarks.html",
        context={"user": user, "active_nav": "bookmarks"},
    )


@app.get("/notifications", response_class=HTMLResponse)
def notifications_page(request: Request):
    user = get_optional_user(request)
    if not user:
        return RedirectResponse(url="/auth", status_code=302)
    return templates.TemplateResponse(
        request=request,
        name="notifications.html",
        context={"user": user, "active_nav": "notifications"},
    )


@app.get("/chat", response_class=HTMLResponse)
def chat_page(request: Request):
    user = get_optional_user(request)
    if not user:
        return RedirectResponse(url="/auth", status_code=302)
    return templates.TemplateResponse(
        request=request,
        name="chat.html",
        context={
            "user": user,
            "active_nav": "chat",
            "rooms": list(PUBLIC_ROOMS.values()),
        },
    )


@app.get("/p/{post_id}", response_class=HTMLResponse)
def post_detail_page(request: Request, post_id: int):
    user = get_optional_user(request)
    if not user:
        return RedirectResponse(url="/auth", status_code=302)

    with get_db_ctx() as db:
        row = db.execute(
            enrich_posts_sql("AND p.id = ?", "p.id DESC", 1),
            (user["id"], user["id"], user["id"], user["id"], user["id"], post_id),
        ).fetchone()

    if not row:
        return render_not_found(request, user, "This note is no longer available.")

    return templates.TemplateResponse(
        request=request,
        name="post.html",
        context={"user": user, "post": format_post_row(row), "active_nav": "home"},
    )


@app.get("/profile", response_class=HTMLResponse)
@app.get("/u/{handle}", response_class=HTMLResponse)
def profile_page(request: Request, handle: str = None):
    current_user = get_optional_user(request)
    if not current_user:
        return RedirectResponse(url="/auth", status_code=302)

    target_handle = (handle or current_user["user_handle"]).strip().lower().lstrip("@")
    with get_db_ctx() as db:
        target_user = db.execute(
            "SELECT id, user_handle, username, bio, avatar_url, theme, created_at FROM users WHERE user_handle = ?",
            (target_handle,),
        ).fetchone()

        if not target_user:
            return render_not_found(request, current_user, f"No soul found with @{target_handle}.")

        target = serialize_row(target_user)
        is_blocked = is_blocked_between(db, current_user["id"], target["id"])
        is_blocked_by_me = (
            db.execute(
                "SELECT 1 FROM blocks WHERE blocker_id = ? AND blocked_id = ?",
                (current_user["id"], target["id"]),
            ).fetchone()
            is not None
        )
        is_following = (
            db.execute(
                "SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?",
                (current_user["id"], target["id"]),
            ).fetchone()
            is not None
        )
        posts_count = db.execute(
            "SELECT COUNT(*) FROM posts WHERE user_id = ?", (target["id"],)
        ).fetchone()[0]
        followers_count = db.execute(
            "SELECT COUNT(*) FROM follows WHERE following_id = ?", (target["id"],)
        ).fetchone()[0]
        following_count = db.execute(
            "SELECT COUNT(*) FROM follows WHERE follower_id = ?", (target["id"],)
        ).fetchone()[0]

    return templates.TemplateResponse(
        request=request,
        name="profile.html",
        context={
            "user": current_user,
            "profile": target,
            "is_own": current_user["id"] == target["id"],
            "is_blocked": is_blocked,
            "is_blocked_by_me": is_blocked_by_me,
            "is_following": is_following,
            "posts_count": posts_count,
            "followers_count": followers_count,
            "following_count": following_count,
            "dm_room": make_dm_room(current_user["id"], target["id"]),
            "active_nav": "profile" if current_user["id"] == target["id"] else "",
        },
    )


# ==========================================
# 2. AUTHENTICATION APIs
# ==========================================
@app.post("/api/signup")
def signup(data: SignupData, request: Request, response: Response):
    clean_handle = validate_handle(data.user_handle)
    clean_name = (data.username or "").strip() or clean_handle
    if len(clean_name) > MAX_NAME_LEN:
        raise HTTPException(status_code=400, detail=f"Display name must be under {MAX_NAME_LEN} characters.")
    if len(data.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters long.")
    if len(data.password) > 128:
        raise HTTPException(status_code=400, detail="Password is too long.")

    with get_db_ctx() as db:
        existing = db.execute("SELECT id FROM users WHERE user_handle = ?", (clean_handle,)).fetchone()
        if existing:
            raise HTTPException(status_code=400, detail="This User ID is already taken.")

        hashed = hash_password(data.password)
        try:
            user_id = db.insert_returning_id(
                "INSERT INTO users (user_handle, username, password_hash) VALUES (?, ?, ?)",
                (clean_handle, clean_name, hashed),
            )
            db.commit()
        except Exception as exc:
            if is_integrity_error(exc):
                raise HTTPException(status_code=400, detail="This User ID is already taken.")
            raise

    set_auth_cookie(response, user_id, request)
    return {"status": "success", "user_handle": clean_handle}


@app.post("/api/login")
def login(data: LoginData, request: Request, response: Response):
    clean_handle = (data.user_handle or "").strip().lower().lstrip("@")
    if not clean_handle or not data.password:
        raise HTTPException(status_code=400, detail="Please enter both your User ID and password.")

    with get_db_ctx() as db:
        user = db.execute(
            "SELECT id, password_hash, theme FROM users WHERE user_handle = ?",
            (clean_handle,),
        ).fetchone()

    if not user or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid User ID or password.")

    set_auth_cookie(response, user["id"], request)
    return {"status": "success", "theme": user["theme"]}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("access_token", path="/")
    return {"status": "logged_out"}


# ==========================================
# 3. NOTES, LIKES, REPOSTS, BOOKMARKS & REPLIES
# ==========================================
@app.post("/api/posts")
def create_post(data: PostData, user_id: int = Depends(get_current_user_id)):
    text = (data.content or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Write a little thought before sharing.")
    if len(text) > MAX_POST_LEN:
        raise HTTPException(status_code=400, detail=f"Notes can be up to {MAX_POST_LEN} characters.")
    mood = (data.mood or "").strip().lower()
    if mood not in ALLOWED_MOODS:
        mood = ""

    with get_db_ctx() as db:
        post_id = db.insert_returning_id(
            "INSERT INTO posts (user_id, content, mood) VALUES (?, ?, ?)",
            (user_id, text, mood),
        )
        notify_mentions(db, text, user_id, post_id)
        db.commit()

        row = db.execute(
            enrich_posts_sql("AND p.id = ?", "p.id DESC", 1),
            (user_id, user_id, user_id, user_id, user_id, post_id),
        ).fetchone()
    return {"status": "posted", "post": format_post_row(row)}


@app.get("/api/posts")
def get_posts(
    filter_handle: Optional[str] = None,
    search: Optional[str] = None,
    tab: str = "foryou",
    trending: bool = False,
    before_id: Optional[int] = None,
    limit: int = 20,
    user_id: int = Depends(get_current_user_id),
):
    limit = max(1, min(limit, 50))
    with get_db_ctx() as db:
        clauses = []
        params: list = [user_id, user_id, user_id, user_id, user_id]

        if before_id:
            clauses.append("p.id < ?")
            params.append(before_id)

        if filter_handle and tab != "liked":
            clauses.append("u.user_handle = ?")
            params.append(filter_handle.strip().lower().lstrip("@"))

        if tab == "following":
            clauses.append(
                "(p.user_id = ? OR p.user_id IN (SELECT following_id FROM follows WHERE follower_id = ?))"
            )
            params.extend([user_id, user_id])
        elif tab == "bookmarks":
            clauses.append("EXISTS(SELECT 1 FROM bookmarks WHERE post_id = p.id AND user_id = ?)")
            params.append(user_id)
        elif tab == "liked" and filter_handle:
            target = db.execute(
                "SELECT id FROM users WHERE user_handle = ?",
                (filter_handle.strip().lower().lstrip("@"),),
            ).fetchone()
            if not target:
                return []
            clauses.append("EXISTS(SELECT 1 FROM likes WHERE post_id = p.id AND user_id = ?)")
            params.append(target["id"])

        if search:
            raw_q = search.strip()
            if raw_q.startswith("#") and len(raw_q) > 1:
                # Exact hashtag matching happens safely in Python below to prevent #art matching #artist
                tag_target = raw_q.lower()
                esc = escape_like(tag_target)
                clauses.append("LOWER(p.content) LIKE ? ESCAPE '\\'")
                params.append(f"%{esc}%")
            elif raw_q.startswith("@") and len(raw_q) > 1:
                esc = escape_like(raw_q[1:].lower())
                clauses.append("(LOWER(u.user_handle) LIKE ? ESCAPE '\\' OR LOWER(p.content) LIKE ? ESCAPE '\\')")
                params.extend([f"%{esc}%", f"%@{esc}%"])
            else:
                esc = escape_like(raw_q.lower())
                clauses.append(
                    "(LOWER(p.content) LIKE ? ESCAPE '\\' OR LOWER(u.user_handle) LIKE ? ESCAPE '\\' OR LOWER(u.username) LIKE ? ESCAPE '\\')"
                )
                params.extend([f"%{esc}%", f"%{esc}%", f"%{esc}%"])

        extra_where = ("AND " + " AND ".join(clauses)) if clauses else ""
        order_by = "viral_score DESC, p.id DESC" if trending else "p.id DESC"
        sql = enrich_posts_sql(extra_where, order_by, limit)
        rows = [format_post_row(r) for r in db.execute(sql, params).fetchall()]

    # Exact word-boundary filter for #hashtag queries
    if search and search.strip().startswith("#") and len(search.strip()) > 1:
        tag_regex = re.compile(re.escape(search.strip().lower()) + r"(?![a-z0-9_])", re.IGNORECASE)
        rows = [r for r in rows if tag_regex.search(r["content"])]

    return rows


@app.delete("/api/posts/{post_id}")
def delete_post(post_id: int, user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        post = db.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Note not found.")
        if post["user_id"] != user_id:
            raise HTTPException(status_code=403, detail="You can only delete your own notes.")

        db.execute("DELETE FROM posts WHERE id = ?", (post_id,))
        db.commit()
    return {"status": "deleted"}


@app.post("/api/posts/{post_id}/like")
def toggle_like(post_id: int, user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        post = db.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Note not found.")
        if is_blocked_between(db, user_id, post["user_id"]):
            raise HTTPException(status_code=403, detail="Action unavailable.")

        existing = db.execute(
            "SELECT 1 FROM likes WHERE user_id = ? AND post_id = ?", (user_id, post_id)
        ).fetchone()
        if existing:
            db.execute("DELETE FROM likes WHERE user_id = ? AND post_id = ?", (user_id, post_id))
            liked = False
        else:
            db.insert_ignore("likes", ("user_id", "post_id"), (user_id, post_id))
            create_notification(db, post["user_id"], user_id, "like", post_id, "liked your note")
            liked = True
        db.commit()
        count = db.execute("SELECT COUNT(*) FROM likes WHERE post_id = ?", (post_id,)).fetchone()[0]
    return {"liked": liked, "like_count": count}


@app.post("/api/posts/{post_id}/repost")
def toggle_repost(post_id: int, user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        post = db.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Note not found.")
        if is_blocked_between(db, user_id, post["user_id"]):
            raise HTTPException(status_code=403, detail="Action unavailable.")

        existing = db.execute(
            "SELECT 1 FROM reposts WHERE user_id = ? AND post_id = ?", (user_id, post_id)
        ).fetchone()
        if existing:
            db.execute("DELETE FROM reposts WHERE user_id = ? AND post_id = ?", (user_id, post_id))
            reposted = False
        else:
            db.insert_ignore("reposts", ("user_id", "post_id"), (user_id, post_id))
            create_notification(db, post["user_id"], user_id, "repost", post_id, "echoed your note")
            reposted = True
        db.commit()
        count = db.execute("SELECT COUNT(*) FROM reposts WHERE post_id = ?", (post_id,)).fetchone()[0]
    return {"reposted": reposted, "repost_count": count}


@app.post("/api/posts/{post_id}/bookmark")
def toggle_bookmark(post_id: int, user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        post = db.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Note not found.")
        if is_blocked_between(db, user_id, post["user_id"]):
            raise HTTPException(status_code=403, detail="Action unavailable.")

        existing = db.execute(
            "SELECT 1 FROM bookmarks WHERE user_id = ? AND post_id = ?", (user_id, post_id)
        ).fetchone()
        if existing:
            db.execute("DELETE FROM bookmarks WHERE user_id = ? AND post_id = ?", (user_id, post_id))
            bookmarked = False
        else:
            db.insert_ignore("bookmarks", ("user_id", "post_id"), (user_id, post_id))
            bookmarked = True
        db.commit()
    return {"bookmarked": bookmarked}


@app.get("/api/posts/{post_id}/comments")
def get_comments(post_id: int, user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        post = db.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Note not found.")
        if is_blocked_between(db, user_id, post["user_id"]):
            raise HTTPException(status_code=403, detail="Replies are unavailable.")

        comments = db.execute(
            """
            SELECT c.id, c.user_id, c.content, c.created_at,
                   u.user_handle, u.username, u.avatar_url
            FROM comments c
            JOIN users u ON c.user_id = u.id
            WHERE c.post_id = ?
              AND c.user_id NOT IN (
                  SELECT blocked_id FROM blocks WHERE blocker_id = ?
                  UNION
                  SELECT blocker_id FROM blocks WHERE blocked_id = ?
              )
            ORDER BY c.id ASC
            """,
            (post_id, user_id, user_id),
        ).fetchall()

    result = []
    for c in comments:
        cd = serialize_row(c)
        cd["avatar_url"] = cd.get("avatar_url") or "/static/avatars/default.png"
        cd["can_delete"] = (cd["user_id"] == user_id) or (post["user_id"] == user_id)
        result.append(cd)
    return result


@app.post("/api/posts/{post_id}/comments")
def add_comment(post_id: int, data: CommentData, user_id: int = Depends(get_current_user_id)):
    text = (data.content or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Reply cannot be empty.")
    if len(text) > MAX_COMMENT_LEN:
        raise HTTPException(status_code=400, detail=f"Replies can be up to {MAX_COMMENT_LEN} characters.")

    with get_db_ctx() as db:
        post = db.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Note not found.")
        if is_blocked_between(db, user_id, post["user_id"]):
            raise HTTPException(status_code=403, detail="You cannot reply to this note.")

        db.execute("INSERT INTO comments (post_id, user_id, content) VALUES (?, ?, ?)", (post_id, user_id, text))
        create_notification(db, post["user_id"], user_id, "reply", post_id, text[:90])
        notify_mentions(db, text, user_id, post_id)
        db.commit()
    return {"status": "commented"}


@app.delete("/api/comments/{comment_id}")
def delete_comment(comment_id: int, user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        record = db.execute(
            """
            SELECT c.user_id AS comment_owner, p.user_id AS post_owner
            FROM comments c
            JOIN posts p ON c.post_id = p.id
            WHERE c.id = ?
            """,
            (comment_id,),
        ).fetchone()
        if not record:
            raise HTTPException(status_code=404, detail="Reply not found.")
        if user_id not in (record["comment_owner"], record["post_owner"]):
            raise HTTPException(status_code=403, detail="Not authorized to delete this reply.")

        db.execute("DELETE FROM comments WHERE id = ?", (comment_id,))
        db.commit()
    return {"status": "deleted"}


# ==========================================
# 4. FOLLOWS, SUGGESTIONS, SEARCH & TRENDING
# ==========================================
@app.post("/api/users/{target_id}/follow")
def toggle_follow(target_id: int, user_id: int = Depends(get_current_user_id)):
    if target_id == user_id:
        raise HTTPException(status_code=400, detail="You cannot follow yourself.")
    with get_db_ctx() as db:
        target = db.execute("SELECT id FROM users WHERE id = ?", (target_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="User not found.")
        if is_blocked_between(db, user_id, target_id):
            raise HTTPException(status_code=403, detail="Follow unavailable because of a block.")

        existing = db.execute(
            "SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?",
            (user_id, target_id),
        ).fetchone()
        if existing:
            db.execute(
                "DELETE FROM follows WHERE follower_id = ? AND following_id = ?",
                (user_id, target_id),
            )
            following = False
        else:
            db.insert_ignore("follows", ("follower_id", "following_id"), (user_id, target_id))
            create_notification(db, target_id, user_id, "follow", None, "started following you")
            following = True
        db.commit()
        followers_count = db.execute(
            "SELECT COUNT(*) FROM follows WHERE following_id = ?", (target_id,)
        ).fetchone()[0]
    return {"following": following, "followers_count": followers_count}


@app.get("/api/users/suggested")
def suggested_users(user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        rows = db.execute(
            """
            SELECT u.id, u.user_handle, u.username, u.avatar_url, u.bio,
                   (SELECT COUNT(*) FROM follows WHERE following_id = u.id) AS followers_count,
                   EXISTS(SELECT 1 FROM follows WHERE follower_id = ? AND following_id = u.id) AS is_following
            FROM users u
            WHERE u.id != ?
              AND u.id NOT IN (
                  SELECT blocked_id FROM blocks WHERE blocker_id = ?
                  UNION
                  SELECT blocker_id FROM blocks WHERE blocked_id = ?
              )
              AND u.id NOT IN (
                  SELECT following_id FROM follows WHERE follower_id = ?
              )
            ORDER BY followers_count DESC, u.id DESC
            LIMIT 5
            """,
            (user_id, user_id, user_id, user_id, user_id),
        ).fetchall()
    return [serialize_row(r) for r in rows]


@app.get("/api/search/users")
def search_users(q: str, user_id: int = Depends(get_current_user_id)):
    clean_q = (q or "").strip().lower().lstrip("@")
    if not clean_q:
        return []
    esc = escape_like(clean_q)
    with get_db_ctx() as db:
        users = db.execute(
            """
            SELECT u.id, u.user_handle, u.username, u.avatar_url, u.bio,
                   EXISTS(SELECT 1 FROM follows WHERE follower_id = ? AND following_id = u.id) AS is_following
            FROM users u
            WHERE (LOWER(u.user_handle) LIKE ? ESCAPE '\\' OR LOWER(u.username) LIKE ? ESCAPE '\\')
              AND u.id NOT IN (
                  SELECT blocked_id FROM blocks WHERE blocker_id = ?
                  UNION
                  SELECT blocker_id FROM blocks WHERE blocked_id = ?
              )
            LIMIT 15
            """,
            (user_id, f"%{esc}%", f"%{esc}%", user_id, user_id),
        ).fetchall()
    return [serialize_row(u) for u in users]


@app.get("/api/trending/hashtags")
def trending_hashtags(user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        posts = db.execute(
            """
            SELECT content FROM posts
            WHERE user_id NOT IN (
                SELECT blocked_id FROM blocks WHERE blocker_id = ?
                UNION
                SELECT blocker_id FROM blocks WHERE blocked_id = ?
            )
            ORDER BY id DESC LIMIT 400
            """,
            (user_id, user_id),
        ).fetchall()

    tag_counts: Dict[str, int] = {}
    for row in posts:
        for t in set(m.lower() for m in re.findall(r"#[a-zA-Z0-9_]+", row["content"])):
            tag_counts[t] = tag_counts.get(t, 0) + 1

    sorted_tags = sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)[:8]
    return [{"tag": k, "count": v} for k, v in sorted_tags]


# ==========================================
# 5. NOTIFICATIONS APIs
# ==========================================
@app.get("/api/notifications")
def get_notifications(user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        rows = db.execute(
            """
            SELECT n.id, n.type, n.post_id, n.message, n.is_read, n.created_at,
                   u.user_handle, u.username, u.avatar_url
            FROM notifications n
            JOIN users u ON n.actor_id = u.id
            WHERE n.user_id = ?
              AND n.actor_id NOT IN (
                  SELECT blocked_id FROM blocks WHERE blocker_id = ?
                  UNION
                  SELECT blocker_id FROM blocks WHERE blocked_id = ?
              )
            ORDER BY n.id DESC
            LIMIT 50
            """,
            (user_id, user_id, user_id),
        ).fetchall()
    return [serialize_row(r) for r in rows]


@app.post("/api/notifications/read-all")
def mark_notifications_read(user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        db.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (user_id,))
        db.commit()
    return {"status": "ok"}


@app.get("/api/notifications/unread-count")
def notifications_unread_count(user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        count = db.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0",
            (user_id,),
        ).fetchone()[0]
    return {"count": count}


# ==========================================
# 6. LIVE CHAT APIs + WEBSOCKETS
# ==========================================
@app.get("/api/chat/rooms")
def list_chat_rooms(user_id: int = Depends(get_current_user_id)):
    rooms = []
    for r in PUBLIC_ROOMS.values():
        rooms.append({**r, "online_count": len(chat_manager.online_users(r["key"]))})

    dms = []
    with get_db_ctx() as db:
        dm_rows = db.execute(
            """
            SELECT room_key, MAX(id) AS last_id
            FROM chat_messages
            WHERE room_key LIKE ?
              AND (sender_id = ? OR recipient_id = ?)
            GROUP BY room_key
            ORDER BY last_id DESC
            LIMIT 30
            """,
            ("dm:%", user_id, user_id),
        ).fetchall()

        for dr in dm_rows:
            m = re.match(r"^dm:(\d+)_(\d+)$", dr["room_key"])
            if not m:
                continue
            other_id = int(m.group(2)) if int(m.group(1)) == user_id else int(m.group(1))
            if is_blocked_between(db, user_id, other_id):
                continue
            other = db.execute(
                "SELECT id, user_handle, username, avatar_url FROM users WHERE id = ?",
                (other_id,),
            ).fetchone()
            last_msg = db.execute(
                "SELECT content, created_at, sender_id FROM chat_messages WHERE id = ?",
                (dr["last_id"],),
            ).fetchone()
            if other and last_msg:
                dms.append(
                    {
                        "room_key": dr["room_key"],
                        "user": serialize_row(other),
                        "last_message": last_msg["content"],
                        "last_at": serialize_row(last_msg)["created_at"],
                        "online": other["user_handle"] in chat_manager.online_users(dr["room_key"]),
                    }
                )
    return {"rooms": rooms, "dms": dms}


@app.get("/api/chat/{room_key}/messages")
def get_chat_messages(
    room_key: str,
    after_id: int = 0,
    user_id: int = Depends(get_current_user_id),
):
    with get_db_ctx() as db:
        parse_and_authorize_room(db, room_key, user_id)

        if after_id > 0:
            rows = db.execute(
                """
                SELECT m.id, m.room_key, m.sender_id, m.content, m.created_at,
                       u.user_handle, u.username, u.avatar_url
                FROM chat_messages m
                JOIN users u ON m.sender_id = u.id
                WHERE m.room_key = ? AND m.id > ?
                  AND m.sender_id NOT IN (
                      SELECT blocked_id FROM blocks WHERE blocker_id = ?
                      UNION
                      SELECT blocker_id FROM blocks WHERE blocked_id = ?
                  )
                ORDER BY m.id ASC
                LIMIT 80
                """,
                (room_key, after_id, user_id, user_id),
            ).fetchall()
        else:
            rows = db.execute(
                """
                SELECT * FROM (
                    SELECT m.id, m.room_key, m.sender_id, m.content, m.created_at,
                           u.user_handle, u.username, u.avatar_url
                    FROM chat_messages m
                    JOIN users u ON m.sender_id = u.id
                    WHERE m.room_key = ?
                      AND m.sender_id NOT IN (
                          SELECT blocked_id FROM blocks WHERE blocker_id = ?
                          UNION
                          SELECT blocker_id FROM blocks WHERE blocked_id = ?
                      )
                    ORDER BY m.id DESC
                    LIMIT 80
                ) sub
                ORDER BY sub.id ASC
                """,
                (room_key, user_id, user_id),
            ).fetchall()
    return {
        "messages": [serialize_row(r) for r in rows],
        "online_handles": chat_manager.online_users(room_key),
    }


@app.post("/api/chat/{room_key}/messages")
async def send_chat_message_http(
    room_key: str,
    data: ChatMessageData,
    user_id: int = Depends(get_current_user_id),
):
    text = (data.content or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")
    if len(text) > MAX_CHAT_LEN:
        raise HTTPException(status_code=400, detail=f"Messages can be up to {MAX_CHAT_LEN} characters.")

    with get_db_ctx() as db:
        room_info = parse_and_authorize_room(db, room_key, user_id)
        msg_id = db.insert_returning_id(
            "INSERT INTO chat_messages (room_key, sender_id, recipient_id, content) VALUES (?, ?, ?, ?)",
            (room_key, user_id, room_info["recipient_id"], text),
        )
        if room_info["type"] == "dm" and room_info["recipient_id"]:
            create_notification(db, room_info["recipient_id"], user_id, "dm", None, text[:80])
        row = db.execute(
            """
            SELECT m.id, m.room_key, m.sender_id, m.content, m.created_at,
                   u.user_handle, u.username, u.avatar_url
            FROM chat_messages m
            JOIN users u ON m.sender_id = u.id
            WHERE m.id = ?
            """,
            (msg_id,),
        ).fetchone()
        db.commit()

    msg_dict = serialize_row(row)
    payload = {"type": "message", "message": msg_dict}
    await chat_manager.broadcast(room_key, payload)
    return msg_dict


@app.delete("/api/chat/messages/{msg_id}")
async def delete_chat_message(msg_id: int, user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        msg = db.execute(
            "SELECT id, room_key, sender_id FROM chat_messages WHERE id = ?", (msg_id,)
        ).fetchone()
        if not msg:
            raise HTTPException(status_code=404, detail="Message not found.")
        if msg["sender_id"] != user_id:
            raise HTTPException(status_code=403, detail="You can only delete your own messages.")

        db.execute("DELETE FROM chat_messages WHERE id = ?", (msg_id,))
        db.commit()

    await chat_manager.broadcast(msg["room_key"], {"type": "delete", "id": msg_id})
    return {"status": "deleted"}


@app.websocket("/ws/chat/{room_key}")
async def websocket_chat(websocket: WebSocket, room_key: str):
    user_id = get_ws_user_id(websocket)
    if not user_id:
        await websocket.close(code=1008)
        return

    with get_db_ctx() as db:
        user = db.execute(
            "SELECT id, user_handle, username, avatar_url FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if not user:
            await websocket.close(code=1008)
            return
        try:
            room_info = parse_and_authorize_room(db, room_key, user_id)
        except HTTPException:
            await websocket.close(code=1008)
            return

    user_dict = serialize_row(user)
    await chat_manager.connect(room_key, websocket, user_id, user_dict["user_handle"])

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            kind = data.get("type")
            if kind == "typing":
                await chat_manager.broadcast(
                    room_key,
                    {
                        "type": "typing",
                        "user_id": user_id,
                        "handle": user_dict["user_handle"],
                        "is_typing": bool(data.get("is_typing")),
                    },
                    exclude_ws=websocket,
                )
            elif kind == "message":
                text = str(data.get("content", "")).strip()
                if not text or len(text) > MAX_CHAT_LEN:
                    continue
                with get_db_ctx() as db:
                    # Re-verify block state on every DM send
                    if room_info["type"] == "dm" and is_blocked_between(db, user_id, room_info["recipient_id"]):
                        await websocket.send_json({"type": "error", "detail": "Messaging unavailable."})
                        continue
                    msg_id = db.insert_returning_id(
                        "INSERT INTO chat_messages (room_key, sender_id, recipient_id, content) VALUES (?, ?, ?, ?)",
                        (room_key, user_id, room_info["recipient_id"], text),
                    )
                    if room_info["type"] == "dm" and room_info["recipient_id"]:
                        create_notification(db, room_info["recipient_id"], user_id, "dm", None, text[:80])
                    row = db.execute(
                        """
                        SELECT m.id, m.room_key, m.sender_id, m.content, m.created_at,
                               u.user_handle, u.username, u.avatar_url
                        FROM chat_messages m
                        JOIN users u ON m.sender_id = u.id
                        WHERE m.id = ?
                        """,
                        (msg_id,),
                    ).fetchone()
                    db.commit()
                await chat_manager.broadcast(room_key, {"type": "message", "message": serialize_row(row)})
            elif kind == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        await chat_manager.disconnect(room_key, websocket)
    except Exception:
        await chat_manager.disconnect(room_key, websocket)


# ==========================================
# 7. PROFILE EDIT, SETTINGS, THEME & BLOCK
# ==========================================
@app.post("/api/profile/update")
async def update_profile(
    username: str = Form(...),
    user_handle: str = Form(...),
    bio: str = Form(""),
    avatar: UploadFile = File(None),
    user_id: int = Depends(get_current_user_id),
):
    clean_handle = validate_handle(user_handle)
    clean_name = (username or "").strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Display name cannot be empty.")
    if len(clean_name) > MAX_NAME_LEN:
        raise HTTPException(status_code=400, detail=f"Display name must be under {MAX_NAME_LEN} characters.")
    clean_bio = (bio or "").strip()
    if len(clean_bio) > MAX_BIO_LEN:
        raise HTTPException(status_code=400, detail=f"Bio must be under {MAX_BIO_LEN} characters.")

    with get_db_ctx() as db:
        conflict = db.execute(
            "SELECT id FROM users WHERE user_handle = ? AND id != ?",
            (clean_handle, user_id),
        ).fetchone()
        if conflict:
            raise HTTPException(status_code=400, detail="This User ID is already taken.")

        old_user = db.execute("SELECT avatar_url FROM users WHERE id = ?", (user_id,)).fetchone()
        old_avatar = old_user["avatar_url"] if old_user else ""

        if avatar and avatar.filename:
            ext = os.path.splitext(avatar.filename)[1].lower()
            if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                raise HTTPException(status_code=400, detail="Only PNG, JPG, WEBP, or GIF images are allowed.")
            data = await avatar.read(MAX_AVATAR_BYTES + 1)
            if len(data) > MAX_AVATAR_BYTES:
                raise HTTPException(status_code=400, detail="Avatar image must be smaller than 5 MB.")
            if not is_valid_image_magic(data[:16], ext):
                raise HTTPException(status_code=400, detail="Uploaded file does not appear to be a valid image.")

            filename = f"{uuid.uuid4().hex}{ext}"
            mime_map = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
                ".gif": "image/gif",
            }
            if IS_VERCEL or os.environ.get("BLOB_READ_WRITE_TOKEN"):
                avatar_url = upload_to_vercel_blob(filename, data, mime_map[ext])
            else:
                os.makedirs(os.path.join("static", "avatars"), exist_ok=True)
                filepath = os.path.join("static", "avatars", filename)
                with open(filepath, "wb") as f:
                    f.write(data)
                avatar_url = f"/static/avatars/{filename}"

                # Clean up previous local custom avatar file
                if old_avatar and old_avatar.startswith("/static/avatars/") and not old_avatar.endswith("default.png"):
                    old_path = os.path.join("static", "avatars", os.path.basename(old_avatar))
                    if os.path.isfile(old_path):
                        try:
                            os.remove(old_path)
                        except OSError:
                            pass

            db.execute(
                "UPDATE users SET username = ?, user_handle = ?, bio = ?, avatar_url = ? WHERE id = ?",
                (clean_name, clean_handle, clean_bio, avatar_url, user_id),
            )
        else:
            db.execute(
                "UPDATE users SET username = ?, user_handle = ?, bio = ? WHERE id = ?",
                (clean_name, clean_handle, clean_bio, user_id),
            )

        db.commit()
    return {"status": "updated", "user_handle": clean_handle}


@app.post("/api/settings/theme")
def update_theme(data: ThemeData, user_id: int = Depends(get_current_user_id)):
    if data.theme not in ("dark", "light"):
        raise HTTPException(status_code=400, detail="Invalid theme selected.")
    with get_db_ctx() as db:
        db.execute("UPDATE users SET theme = ? WHERE id = ?", (data.theme, user_id))
        db.commit()
    return {"status": "theme_updated", "theme": data.theme}


@app.post("/api/settings/password")
def change_password(data: PasswordChangeData, user_id: int = Depends(get_current_user_id)):
    if len(data.new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters long.")
    if len(data.new_password) > 128:
        raise HTTPException(status_code=400, detail="New password is too long.")
    with get_db_ctx() as db:
        user = db.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
        if not verify_password(data.old_password, user["password_hash"]):
            raise HTTPException(status_code=400, detail="Current password is incorrect.")
        db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(data.new_password), user_id))
        db.commit()
    return {"status": "password_changed"}


@app.post("/api/block/{target_id}")
def toggle_block(target_id: int, user_id: int = Depends(get_current_user_id)):
    if target_id == user_id:
        raise HTTPException(status_code=400, detail="You cannot block yourself.")
    with get_db_ctx() as db:
        target = db.execute("SELECT id FROM users WHERE id = ?", (target_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="User not found.")

        existing = db.execute(
            "SELECT 1 FROM blocks WHERE blocker_id = ? AND blocked_id = ?",
            (user_id, target_id),
        ).fetchone()
        if existing:
            db.execute("DELETE FROM blocks WHERE blocker_id = ? AND blocked_id = ?", (user_id, target_id))
            blocked = False
        else:
            db.insert_ignore("blocks", ("blocker_id", "blocked_id"), (user_id, target_id))
            # Remove mutual follows when blocking
            db.execute(
                "DELETE FROM follows WHERE (follower_id = ? AND following_id = ?) OR (follower_id = ? AND following_id = ?)",
                (user_id, target_id, target_id, user_id),
            )
            blocked = True
        db.commit()
    return {"blocked": blocked}


@app.get("/api/settings/blocked")
def get_blocked_list(user_id: int = Depends(get_current_user_id)):
    with get_db_ctx() as db:
        rows = db.execute(
            """
            SELECT u.id, u.user_handle, u.username, u.avatar_url
            FROM blocks b
            JOIN users u ON b.blocked_id = u.id
            WHERE b.blocker_id = ?
            """,
            (user_id,),
        ).fetchall()
    return [serialize_row(r) for r in rows]


@app.get("/health")
def health_check():
    db_info = ping_db()
    return {
        "status": "ok" if db_info["db_ok"] else "degraded",
        "platform": "vercel" if IS_VERCEL else "local",
        "db_initialized": is_initialized(),
        "has_secret_key_env": bool(os.environ.get("SECRET_KEY")),
        "has_blob_token": bool(os.environ.get("BLOB_READ_WRITE_TOKEN")),
        "online_chat_users": chat_manager.total_online_count(),
        **db_info,
    }
