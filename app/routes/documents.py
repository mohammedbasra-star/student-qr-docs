import json
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.deps import check_csrf, get_client_ip, render_template, require_role, require_user
from app.models import Batch, Document, DocumentType, Student, User
from app.services.batch import issue_batch
from app.services.documents import issue_document, reissue_document, revoke_document
from app.services.qr import build_verify_url

router = APIRouter()


@router.get("/documents")
def list_documents(
    request: Request,
    q: str = Query(""),
    doc_status: str = Query(""),
    doc_type_id: str = Query(""),
    page: int = Query(1, ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    query = db.query(Document).join(Student)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Document.document_number.ilike(like),
                Student.student_number.ilike(like),
                Student.full_name.ilike(like),
            )
        )
    if doc_status.strip():
        query = query.filter(Document.status == doc_status.strip())
    if doc_type_id.strip().isdigit():
        query = query.filter(Document.document_type_id == int(doc_type_id.strip()))

    per_page = 25
    total = query.count()
    docs = query.order_by(Document.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
    total_pages = max(1, (total + per_page - 1) // per_page)
    doc_types = db.query(DocumentType).filter(DocumentType.is_active == True).all()

    docs_with_urls = [
        {
            "doc": d,
            "verify_url": build_verify_url(d.public_id),
            "snapshot": json.loads(d.snapshot),
        }
        for d in docs
    ]

    return render_template(
        request,
        "documents_list.html",
        {
            "user": user,
            "docs": docs_with_urls,
            "doc_types": doc_types,
            "q": q,
            "doc_status": doc_status,
            "doc_type_id": doc_type_id,
            "page": page,
            "total_pages": total_pages,
            "total": total,
        },
    )


@router.get("/documents/issue")
def issue_single_page(
    request: Request,
    student_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    students = db.query(Student).filter(Student.is_active == True).order_by(Student.full_name).limit(200).all()
    doc_types = db.query(DocumentType).filter(DocumentType.is_active == True).all()
    return render_template(
        request,
        "document_issue.html",
        {
            "user": user,
            "students": students,
            "doc_types": doc_types,
            "selected_student_id": student_id,
            "issued_doc": None,
            "verify_url": None,
            "error": None,
        },
    )


@router.post("/documents/issue")
def issue_single_submit(
    request: Request,
    student_id: int = Form(...),
    document_type_id: int = Form(...),
    extra_subject: str = Form(""),
    extra_grade: str = Form(""),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    check_csrf(csrf_token)
    student = db.query(Student).filter(Student.id == student_id, Student.is_active == True).first()
    doc_type = db.query(DocumentType).filter(DocumentType.id == document_type_id, DocumentType.is_active == True).first()
    if not student or not doc_type:
        raise HTTPException(status_code=404, detail="الطالب أو نوع الوثيقة غير موجود.")

    extra_data = {}
    if extra_subject.strip():
        extra_data["subject"] = extra_subject.strip()
    if extra_grade.strip():
        extra_data["grade"] = extra_grade.strip()

    doc = issue_document(
        db,
        student=student,
        doc_type=doc_type,
        extra_data=extra_data,
        user=user,
        ip_address=get_client_ip(request),
    )

    students = db.query(Student).filter(Student.is_active == True).order_by(Student.full_name).limit(200).all()
    doc_types = db.query(DocumentType).filter(DocumentType.is_active == True).all()
    return render_template(
        request,
        "document_issue.html",
        {
            "user": user,
            "students": students,
            "doc_types": doc_types,
            "selected_student_id": student.id,
            "issued_doc": doc,
            "verify_url": build_verify_url(doc.public_id),
            "error": None,
        },
    )


@router.get("/documents/batch")
def batch_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    doc_types = db.query(DocumentType).filter(DocumentType.is_active == True).all()
    departments = [r[0] for r in db.query(Student.department).filter(Student.is_active == True).distinct().all()]
    stages = [r[0] for r in db.query(Student.stage).filter(Student.is_active == True).distinct().all()]
    batches = db.query(Batch).order_by(Batch.id.desc()).limit(10).all()
    return render_template(
        request,
        "document_batch.html",
        {
            "user": user,
            "doc_types": doc_types,
            "departments": departments,
            "stages": stages,
            "batches": batches,
            "preview_count": None,
            "existing_count": None,
            "batch_result": None,
            "error": None,
        },
    )


@router.post("/documents/batch")
def batch_submit(
    request: Request,
    document_type_id: int = Form(...),
    selection_mode: str = Form("all"),  # all, filter, numbers
    department: str = Form(""),
    stage: str = Form(""),
    student_numbers: str = Form(""),
    skip_existing: str = Form("1"),
    action: str = Form("preview"),  # preview or execute
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    check_csrf(csrf_token)
    doc_type = db.query(DocumentType).filter(DocumentType.id == document_type_id, DocumentType.is_active == True).first()
    if not doc_type:
        raise HTTPException(status_code=404, detail="نوع الوثيقة غير موجود.")

    query = db.query(Student).filter(Student.is_active == True)
    if selection_mode == "filter":
        if department.strip():
            query = query.filter(Student.department == department.strip())
        if stage.strip():
            query = query.filter(Student.stage == stage.strip())
    elif selection_mode == "numbers":
        nums = [n.strip() for n in student_numbers.replace(",", "\n").splitlines() if n.strip()]
        query = query.filter(Student.student_number.in_(nums)) if nums else query.filter(Student.id == -1)

    target_students = query.all()
    student_ids = [s.id for s in target_students]

    doc_types = db.query(DocumentType).filter(DocumentType.is_active == True).all()
    departments = [r[0] for r in db.query(Student.department).filter(Student.is_active == True).distinct().all()]
    stages = [r[0] for r in db.query(Student.stage).filter(Student.is_active == True).distinct().all()]
    batches = db.query(Batch).order_by(Batch.id.desc()).limit(10).all()

    if action == "preview":
        existing_count = (
            db.query(Document.student_id)
            .filter(
                Document.student_id.in_(student_ids) if student_ids else Document.id == -1,
                Document.document_type_id == doc_type.id,
                Document.status == "valid",
            )
            .distinct()
            .count()
        )
        return render_template(
            request,
            "document_batch.html",
            {
                "user": user,
                "doc_types": doc_types,
                "departments": departments,
                "stages": stages,
                "batches": batches,
                "preview_count": len(student_ids),
                "existing_count": existing_count,
                "batch_result": None,
                "form_state": {
                    "document_type_id": document_type_id,
                    "selection_mode": selection_mode,
                    "department": department,
                    "stage": stage,
                    "student_numbers": student_numbers,
                    "skip_existing": skip_existing,
                },
                "error": None,
            },
        )

    batch = issue_batch(
        db,
        student_ids=student_ids,
        doc_type=doc_type,
        skip_existing=(skip_existing == "1"),
        user=user,
        ip_address=get_client_ip(request),
    )
    batches = db.query(Batch).order_by(Batch.id.desc()).limit(10).all()
    return render_template(
        request,
        "document_batch.html",
        {
            "user": user,
            "doc_types": doc_types,
            "departments": departments,
            "stages": stages,
            "batches": batches,
            "preview_count": None,
            "existing_count": None,
            "batch_result": batch,
            "error": None,
        },
    )


@router.get("/documents/{doc_id}/download")
def download_document_pdf(
    doc_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="الوثيقة غير موجودة.")
    full_path = Path(settings.GENERATED_DIR) / doc.pdf_path
    if not full_path.exists():
        raise HTTPException(status_code=404, detail="ملف PDF غير موجود على القرص.")
    return FileResponse(
        path=str(full_path),
        media_type="application/pdf",
        filename=full_path.name,
    )


@router.post("/documents/{doc_id}/revoke")
def revoke_document_route(
    request: Request,
    doc_id: int,
    reason: str = Form("إلغاء إداري"),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    check_csrf(csrf_token)
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="الوثيقة غير موجودة.")
    revoke_document(db, doc=doc, reason=reason, user=user, ip_address=get_client_ip(request))
    return RedirectResponse(url="/documents", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/documents/{doc_id}/reissue")
def reissue_document_route(
    request: Request,
    doc_id: int,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    check_csrf(csrf_token)
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="الوثيقة غير موجودة.")
    reissue_document(db, old_doc=doc, user=user, ip_address=get_client_ip(request))
    return RedirectResponse(url="/documents", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/batches/{batch_id}/download")
def download_batch_zip(
    batch_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "issuer")),
):
    batch = db.query(Batch).filter(Batch.id == batch_id).first()
    if not batch or not batch.zip_path:
        raise HTTPException(status_code=404, detail="ملف الدفعة غير موجود.")
    full_path = Path(settings.GENERATED_DIR) / batch.zip_path
    if not full_path.exists():
        raise HTTPException(status_code=404, detail="ملف ZIP غير موجود على القرص.")
    return FileResponse(
        path=str(full_path),
        media_type="application/zip",
        filename=full_path.name,
    )
