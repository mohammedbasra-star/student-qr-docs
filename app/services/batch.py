import csv
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.models import Batch, Document, DocumentType, Student, User
from app.services.audit import log_action
from app.services.documents import issue_document


def issue_batch(
    db: Session,
    *,
    student_ids: list[int],
    doc_type: DocumentType,
    skip_existing: bool,
    user: User,
    ip_address: Optional[str] = None,
) -> Batch:
    if len(student_ids) > settings.MAX_BATCH_SIZE:
        raise ValueError(f"الحد الأقصى للدفعة الواحدة هو {settings.MAX_BATCH_SIZE} طالب.")

    now = datetime.now(timezone.utc)
    batch = Batch(
        document_type_id=doc_type.id,
        total_count=len(student_ids),
        success_count=0,
        failed_count=0,
        status="running",
        created_by=user.id,
        created_at=now,
    )
    db.add(batch)
    db.commit()
    db.refresh(batch)

    issued_docs: list[tuple[Student, Document]] = []
    errors: list[dict[str, str]] = []

    for sid in student_ids:
        student = db.query(Student).filter(Student.id == sid, Student.is_active == True).first()
        if not student:
            errors.append({"student_number": str(sid), "full_name": "—", "reason": "الطالب غير موجود أو معطل"})
            batch.failed_count += 1
            continue

        if skip_existing:
            existing_valid = (
                db.query(Document)
                .filter(
                    Document.student_id == student.id,
                    Document.document_type_id == doc_type.id,
                    Document.status == "valid",
                )
                .first()
            )
            if existing_valid:
                errors.append({
                    "student_number": student.student_number,
                    "full_name": student.full_name,
                    "reason": f"تم التخطي: لديه وثيقة سارية ({existing_valid.document_number})",
                })
                batch.failed_count += 1
                continue

        try:
            doc = issue_document(
                db,
                student=student,
                doc_type=doc_type,
                extra_data={},
                user=user,
                batch_id=batch.id,
                ip_address=ip_address,
            )
            issued_docs.append((student, doc))
            batch.success_count += 1
        except Exception as exc:
            errors.append({
                "student_number": student.student_number,
                "full_name": student.full_name,
                "reason": f"فشل التوليد: {str(exc)[:120]}",
            })
            batch.failed_count += 1

    # Build ZIP
    ts = now.strftime("%Y%m%d_%H%M")
    zip_filename = f"documents_{doc_type.code}_{ts}_batch{batch.id}.zip"
    batches_dir = Path(settings.GENERATED_DIR) / "batches"
    batches_dir.mkdir(parents=True, exist_ok=True)
    zip_full_path = batches_dir / zip_filename
    inner_folder = f"batch_{batch.id}"

    with zipfile.ZipFile(zip_full_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # index.csv with UTF-8 BOM
        idx_buf = io.StringIO()
        writer = csv.writer(idx_buf)
        writer.writerow(["الرقم الجامعي", "الاسم الكامل", "رقم الوثيقة", "اسم الملف", "تاريخ الإصدار", "الحالة"])
        for student, doc in issued_docs:
            pdf_full = Path(settings.GENERATED_DIR) / doc.pdf_path
            pdf_name = pdf_full.name
            if pdf_full.exists():
                zf.write(pdf_full, arcname=f"{inner_folder}/{pdf_name}")
            writer.writerow([
                student.student_number,
                student.full_name,
                doc.document_number,
                pdf_name,
                doc.issued_at.strftime("%Y-%m-%d %H:%M"),
                doc.status,
            ])
        zf.writestr(f"{inner_folder}/index.csv", ("\ufeff" + idx_buf.getvalue()).encode("utf-8"))

        if errors:
            err_buf = io.StringIO()
            ewriter = csv.writer(err_buf)
            ewriter.writerow(["الرقم الجامعي", "الاسم الكامل", "السبب"])
            for err in errors:
                ewriter.writerow([err["student_number"], err["full_name"], err["reason"]])
            zf.writestr(f"{inner_folder}/errors.csv", ("\ufeff" + err_buf.getvalue()).encode("utf-8"))

    batch.zip_path = str(Path("batches") / zip_filename)
    batch.finished_at = datetime.now(timezone.utc)
    batch.error_report = json.dumps(errors, ensure_ascii=False) if errors else None
    if batch.success_count == 0 and batch.failed_count > 0:
        batch.status = "failed"
    elif batch.failed_count > 0:
        batch.status = "completed_with_errors"
    else:
        batch.status = "completed"
    db.commit()
    db.refresh(batch)

    log_action(
        db,
        user_id=user.id,
        action="batch.create",
        entity_type="batch",
        entity_id=batch.id,
        details={
            "total": batch.total_count,
            "success": batch.success_count,
            "failed": batch.failed_count,
            "status": batch.status,
        },
        ip_address=ip_address,
    )
    return batch
