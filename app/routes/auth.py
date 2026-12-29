from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.deps import check_csrf, get_client_ip, get_current_user_optional, render_template, require_user
from app.models import Batch, Document, Student, User
from app.security import (
    clear_login_failures,
    create_session_token,
    is_login_locked,
    record_login_failure,
    verify_password,
)
from app.services.audit import log_action

router = APIRouter()


@router.get("/")
def dashboard(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    total_students = db.query(Student).filter(Student.is_active == True).count()
    valid_docs = db.query(Document).filter(Document.status == "valid").count()
    revoked_docs = db.query(Document).filter(Document.status == "revoked").count()
    recent_batches = db.query(Batch).order_by(Batch.id.desc()).limit(5).all()
    return render_template(
        request,
        "dashboard.html",
        {
            "user": user,
            "total_students": total_students,
            "valid_docs": valid_docs,
            "revoked_docs": revoked_docs,
            "recent_batches": recent_batches,
        },
    )


@router.get("/login")
def login_page(
    request: Request,
    next: str = "/",
    user: Optional[User] = Depends(get_current_user_optional),
):
    if user:
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    return render_template(request, "login.html", {"user": None, "next": next, "error": None})


@router.post("/login")
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next: str = Form("/"),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    check_csrf(csrf_token)
    ip = get_client_ip(request)
    lock_key = f"{ip}:{username.strip().lower()}"

    if is_login_locked(lock_key):
        return render_template(
            request,
            "login.html",
            {
                "user": None,
                "next": next,
                "error": "تم قفل تسجيل الدخول مؤقتاً بسبب تكرار المحاولات الفاشلة. يرجى المحاولة بعد دقائق.",
            },
            status_code=429,
        )

    user = db.query(User).filter(User.username == username.strip()).first()
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        record_login_failure(lock_key)
        return render_template(
            request,
            "login.html",
            {
                "user": None,
                "next": next,
                "error": "اسم المستخدم أو كلمة المرور غير صحيحة.",
            },
            status_code=401,
        )

    clear_login_failures(lock_key)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    log_action(db, user_id=user.id, action="auth.login", entity_type="user", entity_id=user.id, ip_address=ip)

    target = next if next.startswith("/") and not next.startswith("//") else "/"
    resp = RedirectResponse(url=target, status_code=status.HTTP_303_SEE_OTHER)
    resp.set_cookie(
        key=settings.SESSION_COOKIE_NAME,
        value=create_session_token(user.id),
        httponly=True,
        samesite="lax",
        max_age=86400 * 7,
    )
    return resp


@router.post("/logout")
def logout(
    request: Request,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    user: Optional[User] = Depends(get_current_user_optional),
):
    check_csrf(csrf_token)
    if user:
        log_action(db, user_id=user.id, action="auth.logout", entity_type="user", entity_id=user.id, ip_address=get_client_ip(request))
    resp = RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    resp.delete_cookie(settings.SESSION_COOKIE_NAME)
    return resp
