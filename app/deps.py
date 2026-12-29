from typing import Optional
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request, status
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import BASE_DIR, settings
from app.db import get_db
from app.models import User
from app.security import decode_session_token, generate_csrf_token, verify_csrf_token

templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def get_current_user_optional(
    request: Request,
    db: Session = Depends(get_db),
) -> Optional[User]:
    token = request.cookies.get(settings.SESSION_COOKIE_NAME)
    if not token:
        return None
    uid = decode_session_token(token)
    if not uid:
        return None
    user = db.query(User).filter(User.id == uid, User.is_active == True).first()
    return user


def require_user(
    request: Request,
    user: Optional[User] = Depends(get_current_user_optional),
) -> User:
    if not user:
        next_url = quote(str(request.url.path), safe="/")
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": f"/login?next={next_url}"},
        )
    return user


def require_role(*roles: str):
    def _checker(user: User = Depends(require_user)) -> User:
        if user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="ليس لديك صلاحية للوصول إلى هذه الصفحة أو تنفيذ هذا الإجراء.",
            )
        return user
    return _checker


def check_csrf(csrf_token: str) -> None:
    if not verify_csrf_token(csrf_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="انتهت صلاحية نموذج الحماية (CSRF). يرجى تحديث الصفحة والمحاولة مجدداً.",
        )


def render_template(
    request: Request,
    template_name: str,
    context: dict,
    status_code: int = 200,
):
    ctx = {
        "request": request,
        "csrf_token": generate_csrf_token(),
        "institution_name": settings.INSTITUTION_NAME,
        **context,
    }
    return templates.TemplateResponse(request, template_name, ctx, status_code=status_code)
