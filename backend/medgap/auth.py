import hashlib
import logging
import secrets
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from bson import ObjectId
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr, Field

from .config import settings
from .db import mongo

log = logging.getLogger("medgap.auth")
router = APIRouter(prefix="/api/auth", tags=["authentication"])
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")
password_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
ALGORITHM = "HS256"


class RegisterInput(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginInput(BaseModel):
    email: EmailStr
    password: str


class ForgotInput(BaseModel):
    email: EmailStr


class ResetInput(BaseModel):
    token: str = Field(min_length=20)
    password: str = Field(min_length=8, max_length=128)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def public_user(user):
    return {"id": str(user["_id"]), "full_name": user.get("name") or user.get("full_name", ""), "email": user["email"], "email_verified": bool(user.get("email_verified", False)), "created_at": user.get("created_at")}


def issue_token(user):
    expiry = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes)
    return jwt.encode({"sub": str(user["_id"]), "exp": expiry}, settings.jwt_secret, algorithm=ALGORITHM)


def send_link(email: str, subject: str, url: str):
    if not settings.smtp_host:
        log.warning("Email delivery is not configured")
        return False
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.smtp_from
    message["To"] = email
    message.set_content(f"Open this one-time link to continue: {url}\n\nIf you did not request this, ignore this message.")
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=12) as server:
        if settings.smtp_starttls:
            server.starttls()
        if settings.smtp_user and settings.smtp_password:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(message)
    return True


async def current_user(token: str = Depends(oauth2_scheme)):
    error = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sign in to continue", headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if not user_id:
            raise error
    except JWTError:
        raise error
    user = mongo.users.find_one({"_id": user_id})
    if not user and ObjectId.is_valid(user_id):
        user = mongo.users.find_one({"_id": ObjectId(user_id)})
    if not user:
        raise error
    return user


@router.post("/register")
def register(body: RegisterInput):
    email = str(body.email).lower()
    if mongo.users.find_one({"email": email}):
        raise HTTPException(409, "An account with this email already exists")
    user = {"_id": f"USR-{secrets.token_hex(8)}", "name": body.full_name.strip(), "email": email,
            "password_hash": password_context.hash(body.password), "email_verified": False, "created_at": datetime.now(timezone.utc), "synthetic": False}
    try:
        mongo.users.insert_one(user)
    except Exception:
        raise HTTPException(409, "An account with this email already exists")
    return {"access_token": issue_token(user), "token_type": "bearer", "user": public_user(user)}


@router.post("/login")
def login(body: LoginInput):
    user = mongo.users.find_one({"email": str(body.email).lower()})
    if not user or not password_context.verify(body.password, user.get("password_hash", "")):
        raise HTTPException(401, "Email or password is incorrect")
    return {"access_token": issue_token(user), "token_type": "bearer", "user": public_user(user)}


@router.get("/me")
def me(user=Depends(current_user)):
    return public_user(user)


@router.post("/forgot-password")
def forgot_password(body: ForgotInput):
    email = str(body.email).lower()
    user = mongo.users.find_one({"email": email})
    if user:
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        mongo.password_resets.delete_many({"user_id": str(user["_id"])})
        mongo.password_resets.insert_one({"user_id": str(user["_id"]), "token_hash": digest(token), "created_at": now, "expires_at": now + timedelta(minutes=30)})
        url = f"{settings.frontend_url}/reset-password?token={token}"
        try:
            if not send_link(email, "Reset your MedGap password", url):
                raise RuntimeError("Email delivery is not configured")
        except Exception as exc:
            mongo.password_resets.delete_many({"user_id": str(user["_id"])})
            log.exception("Password reset email delivery failed: %s", exc)
            raise HTTPException(503, "The reset email could not be sent. Please try again later.")
    # Same message for known and unknown addresses to prevent email enumeration.
    return {"message": "If the account exists, password reset instructions have been sent."}


@router.post("/reset-password")
def reset_password(body: ResetInput):
    record = mongo.password_resets.find_one({"token_hash": digest(body.token), "expires_at": {"$gt": datetime.now(timezone.utc)}})
    if not record:
        raise HTTPException(400, "This reset link is invalid or expired")
    password_hash = password_context.hash(body.password)
    result = mongo.users.update_one({"_id": record["user_id"]}, {"$set": {"password_hash": password_hash}})
    if result.matched_count == 0 and ObjectId.is_valid(record["user_id"]):
        mongo.users.update_one({"_id": ObjectId(record["user_id"])}, {"$set": {"password_hash": password_hash}})
    mongo.password_resets.delete_many({"user_id": record["user_id"]})
    return {"message": "Password updated. You can now sign in."}
