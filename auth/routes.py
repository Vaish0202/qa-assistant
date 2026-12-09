from fastapi import APIRouter, HTTPException
from auth.models import LoginRequest, LoginResponse
from auth.security import create_access_token, hash_password, verify_password
from database import repo

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register")
def register(request: LoginRequest):
    username = request.username.strip()
    if not 3 <= len(username) <= 50:
        raise HTTPException(status_code=400, detail="Username must be 3-50 characters")
    # bcrypt only uses the first 72 bytes of a password
    if not 8 <= len(request.password.encode()) <= 72:
        raise HTTPException(status_code=400, detail="Password must be 8-72 characters")
    if not repo.create_user(username, hash_password(request.password)):
        raise HTTPException(status_code=400, detail="Username already exists")
    return {"message": f"User {username} registered successfully"}


@router.post("/login", response_model=LoginResponse)
def login(request: LoginRequest):
    user = repo.get_user_by_username(request.username.strip())
    ok, needs_rehash = verify_password(request.password, user["password"]) if user else (False, False)
    if not ok:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if needs_rehash:                      # old SHA-256 account -> upgrade to bcrypt
        repo.update_password(user["username"], hash_password(request.password))
    return LoginResponse(
        user_id=user["id"],
        username=user["username"],
        token=create_access_token(user["id"], user["username"]),
        message="Login successful"
    )