import os
from datetime import datetime, timedelta, timezone
from fastapi import Request, HTTPException, WebSocket
import bcrypt
import jwt

from database import get_or_create_jwt_secret

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_DAYS = 7
IS_PROD = (
    os.environ.get("ENVIRONMENT", "").lower() == "production"
    or os.environ.get("VERCEL_ENV", "").lower() == "production"
    or os.environ.get("VERCEL", "").lower() in ("1", "true")
)
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "true" if IS_PROD else "false").lower() == "true"


def get_secret_key() -> str:
    return get_or_create_jwt_secret()


def hash_password(password: str) -> str:
    pwd_bytes = password.encode("utf-8")[:72]
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(pwd_bytes, salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        pwd_bytes = plain_password.encode("utf-8")[:72]
        return bcrypt.checkpw(pwd_bytes, hashed_password.encode("utf-8"))
    except Exception:
        return False


def create_access_token(user_id: int) -> str:
    expire = datetime.now(timezone.utc) + timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS)
    payload = {"sub": str(user_id), "exp": expire}
    return jwt.encode(payload, get_secret_key(), algorithm=ALGORITHM)


def decode_token(token: str) -> int:
    try:
        payload = jwt.decode(token, get_secret_key(), algorithms=[ALGORITHM])
        sub = payload.get("sub")
        if sub is None:
            raise HTTPException(status_code=401, detail="Invalid authentication token")
        return int(sub)
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Session expired, please log in again")
    except (jwt.PyJWTError, ValueError, TypeError):
        raise HTTPException(status_code=401, detail="Invalid authentication token")


def get_current_user_id(request: Request) -> int:
    token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return decode_token(token)


def get_ws_user_id(websocket: WebSocket):
    token = websocket.cookies.get("access_token")
    if not token:
        return None
    try:
        return decode_token(token)
    except HTTPException:
        return None
