import os
import re
import shutil
import uuid
from fastapi import FastAPI, Request, Response, Depends, HTTPException, UploadFile, File, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from database import get_db, init_db
from auth import hash_password, verify_password, create_access_token, get_current_user_id

app = FastAPI(title="YoruNote - Kokoro Wall")

os.makedirs("static/avatars", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

@app.on_event("startup")
def on_startup():
    init_db()

class SignupData(BaseModel):
    user_handle: str
    username: str
    password: str

class LoginData(BaseModel):
    user_handle: str
    password: str

class PostData(BaseModel):
    content: str

class CommentData(BaseModel):
    content: str

class PasswordChangeData(BaseModel):
    old_password: str
    new_password: str

class ThemeData(BaseModel):
    theme: str

def get_optional_user(request: Request):
    try:
        user_id = get_current_user_id(request)
        db = get_db()
        user = db.execute("SELECT id, user_handle, username, bio, avatar_url, theme FROM users WHERE id = ?", (user_id,)).fetchone()
        db.close()
        return dict(user) if user else None
    except Exception:
        return None

# ==========================================
# 1. HTML PAGE ROUTES
# ==========================================

@app.get("/", response_class=HTMLResponse)
def root_page(request: Request):
    user = get_optional_user(request)
    if not user:
        return RedirectResponse(url="/auth", status_code=302)
    return RedirectResponse(url="/feed", status_code=302)

@app.get("/auth", response_class=HTMLResponse)
def auth_page(request: Request):
    user = get_optional_user(request)
    if user:
        return RedirectResponse(url="/feed", status_code=302)
    return templates.TemplateResponse(request=request, name="auth.html")

@app.get("/feed", response_class=HTMLResponse)
def feed_page(request: Request):
    user = get_optional_user(request)
    if not user:
        return RedirectResponse(url="/auth", status_code=302)
    return templates.TemplateResponse(request=request, name="feed.html", context={"user": user})

@app.get("/profile", response_class=HTMLResponse)
@app.get("/u/{handle}", response_class=HTMLResponse)
def profile_page(request: Request, handle: str = None):
    current_user = get_optional_user(request)
    if not current_user:
        return RedirectResponse(url="/auth", status_code=302)
    
    db = get_db()
    target_handle = handle.lower().lstrip("@") if handle else current_user["user_handle"]
    target_user = db.execute("SELECT id, user_handle, username, bio, avatar_url, theme FROM users WHERE user_handle = ?", (target_handle,)).fetchone()
    
    if not target_user:
        db.close()
        raise HTTPException(status_code=404, detail="User not found")
    
    target_user = dict(target_user)
    
    block_check = db.execute("""
        SELECT 1 FROM blocks 
        WHERE (blocker_id = ? AND blocked_id = ?) OR (blocker_id = ? AND blocked_id = ?)
    """, (current_user["id"], target_user["id"], target_user["id"], current_user["id"])).fetchone()
    
    is_blocked_by_me = db.execute("SELECT 1 FROM blocks WHERE blocker_id = ? AND blocked_id = ?", (current_user["id"], target_user["id"])).fetchone() is not None
    db.close()

    return templates.TemplateResponse(
        request=request,
        name="profile.html",
        context={
            "user": current_user,
            "profile": target_user,
            "is_own": current_user["id"] == target_user["id"],
            "is_blocked": block_check is not None,
            "is_blocked_by_me": is_blocked_by_me
        }
    )

# ==========================================
# 2. AUTHENTICATION APIs
# ==========================================

@app.post("/api/signup")
def signup(data: SignupData, response: Response):
    clean_handle = re.sub(r'[^a-zA-Z0-9_.]', '', data.user_handle.lower().lstrip("@"))
    if len(clean_handle) < 3:
        raise HTTPException(status_code=400, detail="User ID must be at least 3 characters long")
    if len(data.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters long")

    db = get_db()
    existing = db.execute("SELECT id FROM users WHERE user_handle = ?", (clean_handle,)).fetchone()
    if existing:
        db.close()
        raise HTTPException(status_code=400, detail="This User ID is already taken")

    hashed = hash_password(data.password)
    cur = db.execute(
        "INSERT INTO users (user_handle, username, password_hash) VALUES (?, ?, ?)",
        (clean_handle, data.username.strip() or clean_handle, hashed)
    )
    db.commit()
    user_id = cur.lastrowid
    db.close()

    token = create_access_token(user_id)
    response.set_cookie(key="access_token", value=token, httponly=True, samesite="lax", max_age=7*24*3600)
    return {"status": "success"}

@app.post("/api/login")
def login(data: LoginData, response: Response):
    clean_handle = data.user_handle.lower().lstrip("@").strip()
    db = get_db()
    user = db.execute("SELECT id, password_hash FROM users WHERE user_handle = ?", (clean_handle,)).fetchone()
    db.close()

    if not user or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid User ID or Password")

    token = create_access_token(user["id"])
    response.set_cookie(key="access_token", value=token, httponly=True, samesite="lax", max_age=7*24*3600)
    return {"status": "success"}

@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("access_token")
    return {"status": "logged_out"}

# ==========================================
# 3. TEXT-ONLY POSTS, LIKES & COMMENTS (NO WORD LIMIT)
# ==========================================

@app.post("/api/posts")
def create_post(data: PostData, user_id: int = Depends(get_current_user_id)):
    text = data.content.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Please write something before sharing")

    db = get_db()
    db.execute("INSERT INTO posts (user_id, content) VALUES (?, ?)", (user_id, text))
    db.commit()
    db.close()
    return {"status": "posted"}

@app.get("/api/posts")
def get_posts(filter_handle: str = None, search: str = None, trending: bool = False, user_id: int = Depends(get_current_user_id)):
    db = get_db()
    query = """
        SELECT p.id, p.user_id, p.content, p.created_at, u.user_handle,
               (SELECT COUNT(*) FROM likes WHERE post_id = p.id) as like_count,
               (SELECT COUNT(*) FROM comments WHERE post_id = p.id) as comment_count,
               EXISTS(SELECT 1 FROM likes WHERE post_id = p.id AND user_id = ?) as liked_by_me,
               ((SELECT COUNT(*) FROM likes WHERE post_id = p.id) * 2 + 
                (SELECT COUNT(*) FROM comments WHERE post_id = p.id) * 3) as viral_score
        FROM posts p
        JOIN users u ON p.user_id = u.id
        WHERE p.user_id NOT IN (
            SELECT blocked_id FROM blocks WHERE blocker_id = ?
            UNION
            SELECT blocker_id FROM blocks WHERE blocked_id = ?
        )
    """
    params = [user_id, user_id, user_id]

    if filter_handle:
        query += " AND u.user_handle = ?"
        params.append(filter_handle.lower().lstrip("@"))

    if search:
        query += " AND (p.content LIKE ? OR u.user_handle LIKE ?)"
        params.extend([f"%{search}%", f"%{search.lstrip('@')}%"])

    if trending:
        query += " ORDER BY viral_score DESC, p.created_at DESC LIMIT 20"
    else:
        query += " ORDER BY p.created_at DESC LIMIT 50"

    posts = [dict(row) for row in db.execute(query, params).fetchall()]
    db.close()
    return posts

@app.delete("/api/posts/{post_id}")
def delete_post(post_id: int, user_id: int = Depends(get_current_user_id)):
    db = get_db()
    post = db.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
    if not post:
        db.close()
        raise HTTPException(status_code=404, detail="Post not found")
    if post["user_id"] != user_id:
        db.close()
        raise HTTPException(status_code=403, detail="You can only delete your own posts")

    db.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    db.commit()
    db.close()
    return {"status": "deleted"}

@app.post("/api/posts/{post_id}/like")
def toggle_like(post_id: int, user_id: int = Depends(get_current_user_id)):
    db = get_db()
    existing = db.execute("SELECT 1 FROM likes WHERE user_id = ? AND post_id = ?", (user_id, post_id)).fetchone()
    if existing:
        db.execute("DELETE FROM likes WHERE user_id = ? AND post_id = ?", (user_id, post_id))
        liked = False
    else:
        db.execute("INSERT INTO likes (user_id, post_id) VALUES (?, ?)", (user_id, post_id))
        liked = True
    db.commit()
    count = db.execute("SELECT COUNT(*) FROM likes WHERE post_id = ?", (post_id,)).fetchone()[0]
    db.close()
    return {"liked": liked, "like_count": count}

@app.get("/api/posts/{post_id}/comments")
def get_comments(post_id: int, user_id: int = Depends(get_current_user_id)):
    db = get_db()
    post = db.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
    if not post:
        db.close()
        raise HTTPException(status_code=404, detail="Post not found")

    comments = db.execute("""
        SELECT c.id, c.user_id, c.content, c.created_at, u.user_handle
        FROM comments c
        JOIN users u ON c.user_id = u.id
        WHERE c.post_id = ?
        AND c.user_id NOT IN (
            SELECT blocked_id FROM blocks WHERE blocker_id = ?
            UNION
            SELECT blocker_id FROM blocks WHERE blocked_id = ?
        )
        ORDER BY c.created_at ASC
    """, (post_id, user_id, user_id)).fetchall()
    
    result = []
    for c in comments:
        c_dict = dict(c)
        c_dict["can_delete"] = (c_dict["user_id"] == user_id) or (post["user_id"] == user_id)
        result.append(c_dict)
    db.close()
    return result

@app.post("/api/posts/{post_id}/comments")
def add_comment(post_id: int, data: CommentData, user_id: int = Depends(get_current_user_id)):
    text = data.content.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Comment cannot be empty")
    db = get_db()
    db.execute("INSERT INTO comments (post_id, user_id, content) VALUES (?, ?, ?)", (post_id, user_id, text))
    db.commit()
    db.close()
    return {"status": "commented"}

@app.delete("/api/comments/{comment_id}")
def delete_comment(comment_id: int, user_id: int = Depends(get_current_user_id)):
    db = get_db()
    record = db.execute("""
        SELECT c.user_id as comment_owner, p.user_id as post_owner
        FROM comments c
        JOIN posts p ON c.post_id = p.id
        WHERE c.id = ?
    """, (comment_id,)).fetchone()

    if not record:
        db.close()
        raise HTTPException(status_code=404, detail="Comment not found")

    if user_id not in (record["comment_owner"], record["post_owner"]):
        db.close()
        raise HTTPException(status_code=403, detail="Not authorized to delete this comment")

    db.execute("DELETE FROM comments WHERE id = ?", (comment_id,))
    db.commit()
    db.close()
    return {"status": "deleted"}

# ==========================================
# 4. SEARCH USERS & TRENDING HASHTAGS
# ==========================================

@app.get("/api/search/users")
def search_users(q: str, user_id: int = Depends(get_current_user_id)):
    clean_q = q.lower().lstrip("@").strip()
    if not clean_q:
        return []
    db = get_db()
    users = db.execute("""
        SELECT id, user_handle, username, avatar_url, bio
        FROM users
        WHERE (user_handle LIKE ? OR username LIKE ?)
        AND id NOT IN (
            SELECT blocked_id FROM blocks WHERE blocker_id = ?
            UNION
            SELECT blocker_id FROM blocks WHERE blocked_id = ?
        )
        LIMIT 15
    """, (f"%{clean_q}%", f"%{clean_q}%", user_id, user_id)).fetchall()
    db.close()
    return [dict(u) for u in users]

@app.get("/api/trending/hashtags")
def trending_hashtags(user_id: int = Depends(get_current_user_id)):
    db = get_db()
    posts = db.execute("""
        SELECT content FROM posts
        WHERE user_id NOT IN (
            SELECT blocked_id FROM blocks WHERE blocker_id = ?
            UNION
            SELECT blocker_id FROM blocks WHERE blocked_id = ?
        )
        ORDER BY created_at DESC LIMIT 200
    """, (user_id, user_id)).fetchall()
    db.close()

    tag_counts = {}
    for row in posts:
        tags = re.findall(r'#[a-zA-Z0-9_]+', row["content"])
        for t in tags:
            low_t = t.lower()
            tag_counts[low_t] = tag_counts.get(low_t, 0) + 1

    sorted_tags = sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)[:10]
    return [{"tag": k, "count": v} for k, v in sorted_tags]

# ==========================================
# 5. PROFILE EDIT, SETTINGS, THEME & BLOCK
# ==========================================

@app.post("/api/profile/update")
async def update_profile(
    username: str = Form(...),
    user_handle: str = Form(...),
    bio: str = Form(""),
    avatar: UploadFile = File(None),
    user_id: int = Depends(get_current_user_id)
):
    clean_handle = re.sub(r'[^a-zA-Z0-9_.]', '', user_handle.lower().lstrip("@"))
    if len(clean_handle) < 3:
        raise HTTPException(status_code=400, detail="User ID must be at least 3 characters long")

    db = get_db()
    conflict = db.execute("SELECT id FROM users WHERE user_handle = ? AND id != ?", (clean_handle, user_id)).fetchone()
    if conflict:
        db.close()
        raise HTTPException(status_code=400, detail="This User ID is already taken")

    if avatar and avatar.filename:
        ext = os.path.splitext(avatar.filename)[1].lower()
        if ext not in [".png", ".jpg", ".jpeg", ".webp", ".gif"]:
            db.close()
            raise HTTPException(status_code=400, detail="Only PNG, JPG, WEBP, or GIF images are allowed")
        filename = f"{uuid.uuid4().hex}{ext}"
        filepath = os.path.join("static", "avatars", filename)
        with open(filepath, "wb") as buffer:
            shutil.copyfileobj(avatar.file, buffer)
        avatar_url = f"/static/avatars/{filename}"
        db.execute(
            "UPDATE users SET username = ?, user_handle = ?, bio = ?, avatar_url = ? WHERE id = ?",
            (username.strip(), clean_handle, bio.strip(), avatar_url, user_id)
        )
    else:
        db.execute(
            "UPDATE users SET username = ?, user_handle = ?, bio = ? WHERE id = ?",
            (username.strip(), clean_handle, bio.strip(), user_id)
        )

    db.commit()
    db.close()
    return {"status": "updated"}

@app.post("/api/settings/theme")
def update_theme(data: ThemeData, user_id: int = Depends(get_current_user_id)):
    if data.theme not in ("dark", "light"):
        raise HTTPException(status_code=400, detail="Invalid theme selected")
    db = get_db()
    db.execute("UPDATE users SET theme = ? WHERE id = ?", (data.theme, user_id))
    db.commit()
    db.close()
    return {"status": "theme_updated", "theme": data.theme}

@app.post("/api/settings/password")
def change_password(data: PasswordChangeData, user_id: int = Depends(get_current_user_id)):
    if len(data.new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters long")
    db = get_db()
    user = db.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
    if not verify_password(data.old_password, user["password_hash"]):
        db.close()
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(data.new_password), user_id))
    db.commit()
    db.close()
    return {"status": "password_changed"}

@app.post("/api/block/{target_id}")
def toggle_block(target_id: int, user_id: int = Depends(get_current_user_id)):
    if target_id == user_id:
        raise HTTPException(status_code=400, detail="You cannot block yourself")
    db = get_db()
    existing = db.execute("SELECT 1 FROM blocks WHERE blocker_id = ? AND blocked_id = ?", (user_id, target_id)).fetchone()
    if existing:
        db.execute("DELETE FROM blocks WHERE blocker_id = ? AND blocked_id = ?", (user_id, target_id))
        blocked = False
    else:
        db.execute("INSERT INTO blocks (blocker_id, blocked_id) VALUES (?, ?)", (user_id, target_id))
        blocked = True
    db.commit()
    db.close()
    return {"blocked": blocked}

@app.get("/api/settings/blocked")
def get_blocked_list(user_id: int = Depends(get_current_user_id)):
    db = get_db()
    rows = db.execute("""
        SELECT u.id, u.user_handle, u.username, u.avatar_url
        FROM blocks b
        JOIN users u ON b.blocked_id = u.id
        WHERE b.blocker_id = ?
    """, (user_id,)).fetchall()
    db.close()
    return [dict(r) for r in rows]