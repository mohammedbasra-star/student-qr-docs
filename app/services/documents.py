import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.models import AppSetting, Document, DocumentType, Student, User
from app.services.audit import log_action
from app.services.pdf import render_pdf_bytes, save_document_pdf


def get_setting(db: Session, key: str, default: str) -> str:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    return row.value if row else default


def set_setting(db: Session, key: str, value: str) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))
    db.commit()


def _next_document_number(db: Session, year: int) -> str:
    prefix = f"DOC-{year}-"
    count = db.query(Document).filter(Document.document_number.like(f"{prefix}%")).count()
    seq = count + 1
    while True:
        candidate = f"{prefix}{seq:06d}"
        exists = db.query(Document.id).filter(Document.document_number == candidate).first()
        if not exists:
            return candidate
        seq += 1


def _student_snapshot(student: Student) -> dict[str, Any]:
    return {
        "student_number": student.student_number,
        "full_name": student.full_name,
        "department": student.department,
        "stage": student.stage,
        "study_type": student.study_type,
        "academic_year": student.academic_year,
    }


def issue_document(
    db: Session,
    *,
    student: Student,
    doc_type: DocumentType,
    extra_data: Optional[dict[str, Any]],
    user: User,
    batch_id: Optional[int] = None,
    replaces_document_id: Optional[int] = None,
    ip_address: Optional[str] = None,
) -> Document:
    now = datetime.now(timezone.utc)
    public_id = str(uuid.uuid4())
    doc_number = _next_document_number(db, now.year)
    snapshot = _student_snapshot(student)
    institution_name = get_setting(db, "INSTITUTION_NAME", settings.INSTITUTION_NAME)
    extra_fields_def = json.loads(doc_type.extra_fields) if doc_type.extra_fields else []

    pdf_bytes = render_pdf_bytes(
        institution_name=institution_name,
        document_title=doc_type.title_ar,
        document_number=doc_number,
        public_id=public_id,
        issue_date_str=now.strftime("%Y-%m-%d"),
        student_snapshot=snapshot,
        body_template=doc_type.body_template,
        extra_data=extra_data or {},
        extra_fields_def=extra_fields_def,
    )

    rel_path, sha256 = save_document_pdf(
        student_number=student.student_number,
        document_number=doc_number,
        issued_at=now,
        pdf_bytes=pdf_bytes,
    )

    try:
        doc = Document(
            public_id=public_id,
            document_number=doc_number,
            student_id=student.id,
            document_type_id=doc_type.id,
            batch_id=batch_id,
            status="valid",
            extra_data=json.dumps(extra_data, ensure_ascii=False) if extra_data else None,
            snapshot=json.dumps(snapshot, ensure_ascii=False),
            pdf_path=rel_path,
            pdf_sha256=sha256,
            issued_at=now,
            issued_by=user.id,
            replaces_document_id=replaces_document_id,
        )
        db.add(doc)
        db.commit()
        db.refresh(doc)
    except Exception:
        db.rollback()
        full_file = Path(settings.GENERATED_DIR) / rel_path
        if full_file.exists():
            full_file.unlink(missing_ok=True)
        raise

    log_action(
        db,
        user_id=user.id,
        action="document.issue",
        entity_type="document",
        entity_id=doc.id,
        details={"document_number": doc.document_number, "student_number": student.student_number},
        ip_address=ip_address,
    )
    return doc


def revoke_document(
    db: Session,
    *,
    doc: Document,
    reason: str,
    user: User,
    ip_address: Optional[str] = None,
) -> Document:
    if doc.status != "valid":
        raise ValueError("لا يمكن إلغاء وثيقة غير سارية.")
    doc.status = "revoked"
    doc.revoked_at = datetime.now(timezone.utc)
    doc.revoked_by = user.id
    doc.revoke_reason = reason.strip() or "إلغاء إداري"
    db.commit()
    db.refresh(doc)

    log_action(
        db,
        user_id=user.id,
        action="document.revoke",
        entity_type="document",
        entity_id=doc.id,
        details={"document_number": doc.document_number, "reason": doc.revoke_reason},
        ip_address=ip_address,
    )
    return doc


def reissue_document(
    db: Session,
    *,
    old_doc: Document,
    user: User,
    ip_address: Optional[str] = None,
) -> Document:
    if old_doc.status == "superseded":
        raise ValueError("تمت إعادة إصدار هذه الوثيقة مسبقاً.")
    student = db.query(Student).filter(Student.id == old_doc.student_id).first()
    doc_type = db.query(DocumentType).filter(DocumentType.id == old_doc.document_type_id).first()
    extra_data = json.loads(old_doc.extra_data) if old_doc.extra_data else {}

    new_doc = issue_document(
        db,
        student=student,
        doc_type=doc_type,
        extra_data=extra_data,
        user=user,
        replaces_document_id=old_doc.id,
        ip_address=ip_address,
    )
    old_doc.status = "superseded"
    db.commit()
    db.refresh(old_doc)

    log_action(
        db,
        user_id=user.id,
        action="document.reissue",
        entity_type="document",
        entity_id=new_doc.id,
        details={"old_document_number": old_doc.document_number, "new_document_number": new_doc.document_number},
        ip_address=ip_address,
    )
    return new_doc
