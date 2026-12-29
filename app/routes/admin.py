import json
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.deps import check_csrf, get_client_ip, render_template, require_role
from app.models import AuditLog, DocumentType, User
from app.security import hash_password
from app.services.audit import log_action
from app.services.documents import get_setting, set_setting
from app.services.pdf import validate_template_placeholders

router = APIRouter(prefix="/admin")


@router.get("/users")
def admin_users(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin")),
):
    users = db.query(User).order_by(User.id.asc()).all()
    return render_template(request, "admin_users.html", {"user": user, "users": users, "error": None})


@router.post("/users")
def admin_users_action(
    request: Request,
    action: str = Form(...),
    user_id: int = Form(0),
    username: str = Form(""),
    full_name: str = Form(""),
    role: str = Form("viewer"),
    password: str = Form(""),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    admin: User = Depends(require_role("admin")),
):
    check_csrf(csrf_token)
    if action == "create":
        uname = username.strip()
        if len(uname) < 3 or len(password) < 8:
            users = db.query(User).order_by(User.id.asc()).all()
            return render_template(
                request,
                "admin_users.html",
                {"user": admin, "users": users, "error": "اسم المستخدم 3 أحرف على الأقل وكلمة المرور 8 أحرف على الأقل."},
                status_code=400,
            )
        if db.query(User).filter(User.username == uname).first():
            users = db.query(User).order_by(User.id.asc()).all()
            return render_template(
                request,
                "admin_users.html",
                {"user": admin, "users": users, "error": "اسم المستخدم موجود مسبقاً."},
                status_code=400,
            )
        new_u = User(
            username=uname,
            full_name=full_name.strip() or uname,
            role=role if role in ("admin", "issuer", "viewer") else "viewer",
            password_hash=hash_password(password),
        )
        db.add(new_u)
        db.commit()
        db.refresh(new_u)
        log_action(db, user_id=admin.id, action="user.create", entity_type="user", entity_id=new_u.id, ip_address=get_client_ip(request))
    elif action == "toggle" and user_id:
        target = db.query(User).filter(User.id == user_id).first()
        if target and target.id != admin.id:
            target.is_active = not target.is_active
            db.commit()
            log_action(db, user_id=admin.id, action="user.toggle", entity_type="user", entity_id=target.id, ip_address=get_client_ip(request))
    elif action == "reset_password" and user_id:
        target = db.query(User).filter(User.id == user_id).first()
        if target and len(password) >= 8:
            target.password_hash = hash_password(password)
            db.commit()
            log_action(db, user_id=admin.id, action="user.reset_password", entity_type="user", entity_id=target.id, ip_address=get_client_ip(request))

    return RedirectResponse(url="/admin/users", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/document-types")
def admin_doc_types(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin")),
):
    doc_types = db.query(DocumentType).order_by(DocumentType.id.asc()).all()
    return render_template(request, "admin_doc_types.html", {"user": user, "doc_types": doc_types, "error": None})


@router.post("/document-types")
def admin_doc_types_save(
    request: Request,
    doc_type_id: int = Form(0),
    code: str = Form(""),
    title_ar: str = Form(...),
    body_template: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    admin: User = Depends(require_role("admin")),
):
    check_csrf(csrf_token)
    unknown = validate_template_placeholders(body_template)
    if unknown:
        doc_types = db.query(DocumentType).order_by(DocumentType.id.asc()).all()
        return render_template(
            request,
            "admin_doc_types.html",
            {
                "user": admin,
                "doc_types": doc_types,
                "error": "عناصر نائبة غير معروفة في نص القالب: " + "، ".join(unknown),
            },
            status_code=400,
        )

    if doc_type_id:
        dt = db.query(DocumentType).filter(DocumentType.id == doc_type_id).first()
        if not dt:
            raise HTTPException(status_code=404, detail="نوع الوثيقة غير موجود.")
        dt.title_ar = title_ar.strip()
        dt.body_template = body_template
        db.commit()
        log_action(db, user_id=admin.id, action="doc_type.update", entity_type="document_type", entity_id=dt.id, ip_address=get_client_ip(request))
    else:
        dt = DocumentType(
            code=code.strip().upper(),
            title_ar=title_ar.strip(),
            body_template=body_template,
            is_active=True,
        )
        db.add(dt)
        db.commit()
        db.refresh(dt)
        log_action(db, user_id=admin.id, action="doc_type.create", entity_type="document_type", entity_id=dt.id, ip_address=get_client_ip(request))

    return RedirectResponse(url="/admin/document-types", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/audit")
def admin_audit(
    request: Request,
    action_filter: str = Query(""),
    page: int = Query(1, ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin")),
):
    query = db.query(AuditLog)
    if action_filter.strip():
        query = query.filter(AuditLog.action.ilike(f"%{action_filter.strip()}%"))
    per_page = 40
    total = query.count()
    logs = query.order_by(AuditLog.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
    total_pages = max(1, (total + per_page - 1) // per_page)
    return render_template(
        request,
        "admin_audit.html",
        {
            "user": user,
            "logs": logs,
            "action_filter": action_filter,
            "page": page,
            "total_pages": total_pages,
        },
    )


@router.get("/settings")
def admin_settings(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin")),
):
    return render_template(
        request,
        "admin_settings.html",
        {
            "user": user,
            "institution_name_val": get_setting(db, "INSTITUTION_NAME", settings.INSTITUTION_NAME),
            "document_title_val": get_setting(db, "DOCUMENT_TITLE", settings.DOCUMENT_TITLE),
            "base_url_val": settings.BASE_URL,
            "saved": False,
        },
    )


@router.post("/settings")
def admin_settings_save(
    request: Request,
    institution_name_val: str = Form(...),
    document_title_val: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    admin: User = Depends(require_role("admin")),
):
    check_csrf(csrf_token)
    set_setting(db, "INSTITUTION_NAME", institution_name_val.strip())
    set_setting(db, "DOCUMENT_TITLE", document_title_val.strip())
    log_action(db, user_id=admin.id, action="settings.update", ip_address=get_client_ip(request))
    return render_template(
        request,
        "admin_settings.html",
        {
            "user": admin,
            "institution_name_val": institution_name_val.strip(),
            "document_title_val": document_title_val.strip(),
            "base_url_val": settings.BASE_URL,
            "saved": True,
        },
    )
