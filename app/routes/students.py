import csv
import io
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.deps import check_csrf, get_client_ip, render_template, require_role, require_user
from app.models import Student, User
from app.services.audit import log_action
from app.services.import_excel import commit_import, generate_template_xlsx, preview_import

router = APIRouter(prefix="/students")

UPLOAD_TMP_DIR = Path(settings.GENERATED_DIR) / "tmp_imports"


@router.get("")
def list_students(
    request: Request,
    q: str = Query(""),
    department: str = Query(""),
    stage: str = Query(""),
    page: int = Query(1, ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    query = db.query(Student)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(or_(Student.full_name.ilike(like), Student.student_number.ilike(like)))
    if department.strip():
        query = query.filter(Student.department == department.strip())
    if stage.strip():
        query = query.filter(Student.stage == stage.strip())

    per_page = 25
    total = query.count()
    students = query.order_by(Student.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
    total_pages = max(1, (total + per_page - 1) // per_page)

    departments = [r[0] for r in db.query(Student.department).distinct().order_by(Student.department).all()]
    stages = [r[0] for r in db.query(Student.stage).distinct().order_by(Student.stage).all()]

    return render_template(
        request,
        "students_list.html",
        {
            "user": user,
            "students": students,
            "q": q,
            "department": department,
            "stage": stage,
            "departments": departments,
            "stages": stages,
            "page": page,
            "total_pages": total_pages,
            "total": total,
        },
    )


@router.get("/new")
def new_student_form(
    request: Request,
    user: User = Depends(require_role("admin", "issuer")),
):
    return render_template(request, "student_form.html", {"user": user, "student": None, "error": None})


@router.post("/new")
def create_student(
    request: Request,
    student_number: str = Form(...),
    full_name: str = Form(...),
    department: str = Form(...),
    stage: str = Form(...),
    study_type: str = Form(""),
    academic_year: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
    notes: str = Form(""),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    check_csrf(csrf_token)
    snum = student_number.strip()
    if not snum or " " in snum or not (3 <= len(snum) <= 30):
        return render_template(
            request,
            "student_form.html",
            {"user": user, "student": None, "error": "الرقم الجامعي يجب أن يكون 3–30 حرفاً بدون مسافات."},
            status_code=400,
        )
    if db.query(Student).filter(Student.student_number == snum).first():
        return render_template(
            request,
            "student_form.html",
            {"user": user, "student": None, "error": "الرقم الجامعي مسجل مسبقاً."},
            status_code=400,
        )

    student = Student(
        student_number=snum,
        full_name=full_name.strip(),
        department=department.strip(),
        stage=stage.strip(),
        study_type=study_type.strip() or None,
        academic_year=academic_year.strip() or None,
        phone=phone.strip() or None,
        email=email.strip() or None,
        notes=notes.strip() or None,
        created_by=user.id,
    )
    db.add(student)
    db.commit()
    db.refresh(student)
    log_action(
        db,
        user_id=user.id,
        action="student.create",
        entity_type="student",
        entity_id=student.id,
        details={"student_number": student.student_number},
        ip_address=get_client_ip(request),
    )
    return RedirectResponse(url="/students", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/{student_id}/edit")
def edit_student_form(
    request: Request,
    student_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    student = db.query(Student).filter(Student.id == student_id).first()
    if not student:
        raise HTTPException(status_code=404, detail="الطالب غير موجود.")
    return render_template(request, "student_form.html", {"user": user, "student": student, "error": None})


@router.post("/{student_id}/edit")
def update_student(
    request: Request,
    student_id: int,
    full_name: str = Form(...),
    department: str = Form(...),
    stage: str = Form(...),
    study_type: str = Form(""),
    academic_year: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
    notes: str = Form(""),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    check_csrf(csrf_token)
    student = db.query(Student).filter(Student.id == student_id).first()
    if not student:
        raise HTTPException(status_code=404, detail="الطالب غير موجود.")

    student.full_name = full_name.strip()
    student.department = department.strip()
    student.stage = stage.strip()
    student.study_type = study_type.strip() or None
    student.academic_year = academic_year.strip() or None
    student.phone = phone.strip() or None
    student.email = email.strip() or None
    student.notes = notes.strip() or None
    db.commit()
    log_action(
        db,
        user_id=user.id,
        action="student.update",
        entity_type="student",
        entity_id=student.id,
        details={"student_number": student.student_number},
        ip_address=get_client_ip(request),
    )
    return RedirectResponse(url="/students", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/{student_id}/toggle")
def toggle_student(
    request: Request,
    student_id: int,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    check_csrf(csrf_token)
    student = db.query(Student).filter(Student.id == student_id).first()
    if not student:
        raise HTTPException(status_code=404, detail="الطالب غير موجود.")
    student.is_active = not student.is_active
    db.commit()
    log_action(
        db,
        user_id=user.id,
        action="student.toggle",
        entity_type="student",
        entity_id=student.id,
        details={"is_active": student.is_active},
        ip_address=get_client_ip(request),
    )
    return RedirectResponse(url="/students", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/import/template")
def download_template(user: User = Depends(require_role("admin", "issuer"))):
    data = generate_template_xlsx()
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="students_template.xlsx"'},
    )


@router.get("/import")
def import_page(
    request: Request,
    user: User = Depends(require_role("admin", "issuer")),
):
    return render_template(
        request,
        "students_import.html",
        {"user": user, "preview": None, "report": None, "token": None, "filename": None},
    )


@router.post("/import")
async def import_submit(
    request: Request,
    csrf_token: str = Form(...),
    action: str = Form("preview"),
    token: str = Form(""),
    filename_hidden: str = Form(""),
    mode: str = Form("skip"),
    file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    check_csrf(csrf_token)
    UPLOAD_TMP_DIR.mkdir(parents=True, exist_ok=True)

    if action == "preview":
        if not file or not file.filename:
            return render_template(
                request,
                "students_import.html",
                {"user": user, "preview": None, "report": None, "token": None, "error": "يرجى اختيار ملف أولاً."},
                status_code=400,
            )
        ext = Path(file.filename).suffix.lower()
        if ext not in (".xlsx", ".csv"):
            return render_template(
                request,
                "students_import.html",
                {"user": user, "preview": None, "report": None, "token": None, "error": "يُسمح بملفات .xlsx أو .csv فقط."},
                status_code=400,
            )
        content = await file.read()
        preview = preview_import(db, file.filename, content)
        tok = f"{uuid.uuid4().hex}{ext}"
        (UPLOAD_TMP_DIR / tok).write_bytes(content)
        return render_template(
            request,
            "students_import.html",
            {
                "user": user,
                "preview": preview,
                "report": None,
                "token": tok,
                "filename": file.filename,
                "error": None,
            },
        )

    # Confirm commit
    safe_tok = Path(token).name
    tmp_path = UPLOAD_TMP_DIR / safe_tok
    if not safe_tok or not tmp_path.exists():
        return render_template(
            request,
            "students_import.html",
            {"user": user, "preview": None, "report": None, "token": None, "error": "انتهت صلاحية المعاينة، يرجى رفع الملف مجدداً."},
            status_code=400,
        )
    content = tmp_path.read_bytes()
    preview = preview_import(db, filename_hidden or safe_tok, content)
    report = commit_import(db, preview, mode=mode, user=user, ip_address=get_client_ip(request))
    tmp_path.unlink(missing_ok=True)
    return render_template(
        request,
        "students_import.html",
        {"user": user, "preview": None, "report": report, "token": None, "filename": filename_hidden, "error": None},
    )
