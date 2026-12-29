import csv
import io
import re
from dataclasses import dataclass, field
from typing import Any, Optional

import openpyxl
from sqlalchemy.orm import Session

from app.models import Student, User
from app.services.audit import log_action

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
MAX_ROWS = 5000

COLUMN_MAP = {
    "الرقم الجامعي": "student_number",
    "student_number": "student_number",
    "الاسم الكامل": "full_name",
    "full_name": "full_name",
    "القسم": "department",
    "department": "department",
    "المرحلة": "stage",
    "stage": "stage",
    "نوع الدراسة": "study_type",
    "study_type": "study_type",
    "السنة الدراسية": "academic_year",
    "academic_year": "academic_year",
    "الهاتف": "phone",
    "phone": "phone",
    "البريد": "email",
    "email": "email",
    "ملاحظات": "notes",
    "notes": "notes",
}

REQUIRED_FIELDS = {
    "student_number": "الرقم الجامعي (student_number)",
    "full_name": "الاسم الكامل (full_name)",
    "department": "القسم (department)",
    "stage": "المرحلة (stage)",
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9]{7,15}$")


@dataclass
class RowError:
    row_number: int
    student_number: str
    reason: str


@dataclass
class ImportPreview:
    total_rows: int = 0
    valid_count: int = 0
    error_count: int = 0
    duplicate_in_db_count: int = 0
    preview_rows: list[dict[str, Any]] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fatal_error: Optional[str] = None
    valid_records: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ImportReport:
    added: int = 0
    updated: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[RowError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fatal_error: Optional[str] = None


def _cell_to_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def _normalize_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def _parse_rows(filename: str, content: bytes) -> tuple[list[str], list[tuple[int, list[str]]]]:
    lower = filename.lower()
    if lower.endswith(".xlsx"):
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        try:
            header_raw = next(rows_iter)
        except StopIteration:
            return [], []
        headers = [_cell_to_str(c) for c in header_raw]
        data_rows = []
        for idx, row in enumerate(rows_iter, start=2):
            vals = [_cell_to_str(c) for c in row]
            if any(vals):
                data_rows.append((idx, vals))
        wb.close()
        return headers, data_rows
    elif lower.endswith(".csv"):
        text = content.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text))
        try:
            header_raw = next(reader)
        except StopIteration:
            return [], []
        headers = [c.strip() for c in header_raw]
        data_rows = []
        for idx, row in enumerate(reader, start=2):
            vals = [c.strip() for c in row]
            if any(vals):
                data_rows.append((idx, vals))
        return headers, data_rows
    else:
        raise ValueError("صيغة الملف غير مدعومة. يرجى رفع ملف .xlsx أو .csv فقط.")


def preview_import(db: Session, filename: str, content: bytes) -> ImportPreview:
    preview = ImportPreview()
    if len(content) > MAX_FILE_SIZE:
        preview.fatal_error = "حجم الملف يتجاوز الحد الأقصى المسموح (10 ميجابايت)."
        return preview

    try:
        headers, data_rows = _parse_rows(filename, content)
    except ValueError as e:
        preview.fatal_error = str(e)
        return preview
    except Exception:
        preview.fatal_error = "تعذر قراءة الملف. تأكد من سلامة الملف وترميزه (UTF-8)."
        return preview

    if not headers:
        preview.fatal_error = "الملف فارغ ولا يحتوي على صف عناوين."
        return preview

    if len(data_rows) > MAX_ROWS:
        preview.fatal_error = f"عدد الصفوف ({len(data_rows)}) يتجاوز الحد الأقصى المسموح ({MAX_ROWS} صف)."
        return preview

    col_indices: dict[str, int] = {}
    unknown_cols: list[str] = []
    for idx, h in enumerate(headers):
        if not h:
            continue
        mapped = COLUMN_MAP.get(h) or COLUMN_MAP.get(h.lower())
        if mapped:
            col_indices[mapped] = idx
        else:
            unknown_cols.append(h)

    missing = [label for field_key, label in REQUIRED_FIELDS.items() if field_key not in col_indices]
    if missing:
        preview.fatal_error = "أعمدة إلزامية مفقودة: " + "، ".join(missing)
        return preview

    if unknown_cols:
        preview.warnings.append("تم تجاهل أعمدة غير معروفة: " + "، ".join(unknown_cols))

    existing_numbers = {
        s[0] for s in db.query(Student.student_number).all()
    }
    seen_in_file: set[str] = set()

    preview.total_rows = len(data_rows)
    for row_num, vals in data_rows:
        def get_val(key: str) -> str:
            i = col_indices.get(key)
            if i is None or i >= len(vals):
                return ""
            return vals[i]

        snum = get_val("student_number")
        fname = _normalize_spaces(get_val("full_name"))
        dept = _normalize_spaces(get_val("department"))
        stage = _normalize_spaces(get_val("stage"))
        study_type = _normalize_spaces(get_val("study_type"))
        academic_year = _normalize_spaces(get_val("academic_year"))
        phone = get_val("phone").replace(" ", "")
        email = get_val("email").strip()
        notes = get_val("notes").strip()

        row_errors = []
        if not snum or " " in snum or not (3 <= len(snum) <= 30):
            row_errors.append("الرقم الجامعي غير صالح (3–30 حرفاً بدون مسافات)")
        elif snum in seen_in_file:
            row_errors.append("تكرار الرقم الجامعي داخل الملف")
        seen_in_file.add(snum)

        if len(fname) < 2:
            row_errors.append("الاسم الكامل يجب أن يكون حرفين على الأقل")
        if not dept:
            row_errors.append("القسم مطلوب")
        if not stage:
            row_errors.append("المرحلة مطلوبة")
        if email and not EMAIL_RE.match(email):
            row_errors.append("صيغة البريد الإلكتروني غير صحيحة")
        if phone and not PHONE_RE.match(phone):
            row_errors.append("رقم الهاتف يجب أن يكون 7–15 رقماً")

        record = {
            "row_number": row_num,
            "student_number": snum,
            "full_name": fname,
            "department": dept,
            "stage": stage,
            "study_type": study_type or None,
            "academic_year": academic_year or None,
            "phone": phone or None,
            "email": email or None,
            "notes": notes or None,
            "exists_in_db": snum in existing_numbers,
        }

        if len(preview.preview_rows) < 20:
            preview.preview_rows.append({**record, "error": "؛ ".join(row_errors) if row_errors else None})

        if row_errors:
            preview.error_count += 1
            preview.errors.append(RowError(row_number=row_num, student_number=snum, reason="؛ ".join(row_errors)))
        else:
            preview.valid_count += 1
            if snum in existing_numbers:
                preview.duplicate_in_db_count += 1
            preview.valid_records.append(record)

    return preview


def commit_import(
    db: Session,
    preview: ImportPreview,
    mode: str,  # skip, update, stop
    user: User,
    ip_address: Optional[str] = None,
) -> ImportReport:
    report = ImportReport(
        failed=preview.error_count,
        errors=list(preview.errors),
        warnings=list(preview.warnings),
    )
    if preview.fatal_error:
        report.fatal_error = preview.fatal_error
        return report

    if mode == "stop" and preview.duplicate_in_db_count > 0:
        report.fatal_error = "تم إيقاف الاستيراد لوجود أرقام جامعية مسجلة مسبقاً في قاعدة البيانات."
        return report

    try:
        for rec in preview.valid_records:
            existing = db.query(Student).filter(Student.student_number == rec["student_number"]).first()
            if existing:
                if mode == "skip":
                    report.skipped += 1
                elif mode == "update":
                    existing.full_name = rec["full_name"]
                    existing.department = rec["department"]
                    existing.stage = rec["stage"]
                    existing.study_type = rec["study_type"]
                    existing.academic_year = rec["academic_year"]
                    existing.phone = rec["phone"]
                    existing.email = rec["email"]
                    existing.notes = rec["notes"]
                    existing.is_active = True
                    report.updated += 1
            else:
                student = Student(
                    student_number=rec["student_number"],
                    full_name=rec["full_name"],
                    department=rec["department"],
                    stage=rec["stage"],
                    study_type=rec["study_type"],
                    academic_year=rec["academic_year"],
                    phone=rec["phone"],
                    email=rec["email"],
                    notes=rec["notes"],
                    created_by=user.id,
                )
                db.add(student)
                report.added += 1
        db.commit()
    except Exception:
        db.rollback()
        report.fatal_error = "حدث خطأ أثناء حفظ البيانات في قاعدة البيانات. لم يتم حفظ أي صف."
        return report

    log_action(
        db,
        user_id=user.id,
        action="student.import",
        entity_type="student",
        details={
            "added": report.added,
            "updated": report.updated,
            "skipped": report.skipped,
            "failed": report.failed,
            "mode": mode,
        },
        ip_address=ip_address,
    )
    return report


def generate_template_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "الطلاب"
    ws.sheet_view.rightToLeft = True

    headers = [
        "الرقم الجامعي",
        "الاسم الكامل",
        "القسم",
        "المرحلة",
        "نوع الدراسة",
        "السنة الدراسية",
        "الهاتف",
        "البريد",
        "ملاحظات",
    ]
    ws.append(headers)
    ws.append([
        "0202301145",
        "علي حسن محمد",
        "هندسة تقنيات الحاسوب",
        "الرابعة",
        "صباحي",
        "2026/2027",
        "07701234567",
        "ali.hassan@example.com",
        "",
    ])
    ws.append([
        "202400210",
        "فاطمة زهراء كريم",
        "هندسة تقنيات الحاسوب",
        "الثالثة",
        "مسائي",
        "2026/2027",
        "07809876543",
        "fatima.karim@example.com",
        "طالبة متفوقة",
    ])
    # Format student_number column as text
    for row in ws.iter_rows(min_row=2, max_row=3, min_col=1, max_col=1):
        for cell in row:
            cell.number_format = "@"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
