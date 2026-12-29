import io
import time
import zipfile
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db import Base, SessionLocal, engine
from app.main import app, init_db_and_defaults
from app.models import Document, DocumentType, Student, User
from app.security import create_session_token, generate_csrf_token, hash_password, sign_public_id, verify_signature
from app.services.batch import issue_batch
from app.services.documents import issue_document, reissue_document, revoke_document
from app.services.import_excel import commit_import, preview_import


@pytest.fixture(autouse=True)
def setup_clean_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "GENERATED_DIR", str(tmp_path / "generated"))
    Base.metadata.drop_all(bind=engine)
    init_db_and_defaults()
    db = SessionLocal()
    try:
        db.add_all([
            User(username="admin", full_name="Admin", role="admin", password_hash=hash_password("Admin@2026!")),
            User(username="issuer", full_name="Issuer", role="issuer", password_hash=hash_password("Issuer@2026!")),
            User(username="viewer", full_name="Viewer", role="viewer", password_hash=hash_password("Viewer@2026!")),
        ])
        db.commit()
    finally:
        db.close()
    yield


def _make_xlsx(rows: list[list[str]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_qr_signature_verification():
    pid1 = "11111111-1111-4111-8111-111111111111"
    pid2 = "22222222-2222-4222-8222-222222222222"
    sig1 = sign_public_id(pid1)
    assert len(sig1) >= 32
    assert verify_signature(pid1, sig1) is True
    # Tamper 1 char
    tampered = ("0" if sig1[0] != "0" else "1") + sig1[1:]
    assert verify_signature(pid1, tampered) is False
    # Wrong doc signature
    assert verify_signature(pid2, sig1) is False


def test_excel_import_100_and_errors():
    db = SessionLocal()
    try:
        issuer = db.query(User).filter(User.username == "issuer").first()
        # 1. Valid 100 rows
        rows = [["الرقم الجامعي", "الاسم الكامل", "القسم", "المرحلة"]]
        for i in range(1, 101):
            rows.append([f"02026{i:05d}", f"طالب تجريبي {i}", "هندسة تقنيات الحاسوب", "الرابعة"])
        p1 = preview_import(db, "valid100.xlsx", _make_xlsx(rows))
        assert p1.fatal_error is None
        assert p1.valid_count == 100
        rep1 = commit_import(db, p1, "skip", issuer)
        assert rep1.added == 100

        # 2. File with 3 errors + 1 valid
        err_rows = [
            ["student_number", "full_name", "department", "stage", "email"],
            ["202699901", "سارة علي", "الحاسوب", "الثالثة", "sara@example.com"],
            ["", "بدون رقم", "الحاسوب", "الثالثة", ""],  # error 1
            ["202699902", "أ", "الحاسوب", "الثالثة", ""],  # error 2 (short name)
            ["202699903", "زينب كريم", "الحاسوب", "الثالثة", "bad-email"],  # error 3
        ]
        p2 = preview_import(db, "errs.xlsx", _make_xlsx(err_rows))
        assert p2.valid_count == 1
        assert p2.error_count == 3
        assert len(p2.errors) == 3

        # 3. Missing required column
        missing_rows = [["student_number", "full_name", "department"], ["2026888", "علي", "الحاسوب"]]
        p3 = preview_import(db, "missing.xlsx", _make_xlsx(missing_rows))
        assert p3.fatal_error is not None
    finally:
        db.close()


def test_single_issue_verify_revoke_reissue():
    db = SessionLocal()
    client = TestClient(app)
    try:
        issuer = db.query(User).filter(User.username == "issuer").first()
        student = Student(student_number="0202301145", full_name="عبدالرحمن إبراهيم", department="هندسة تقنيات الحاسوب", stage="الرابعة")
        db.add(student)
        db.commit()
        db.refresh(student)
        doc_type = db.query(DocumentType).first()

        doc = issue_document(db, student=student, doc_type=doc_type, extra_data={}, user=issuer)
        assert Path(settings.GENERATED_DIR, doc.pdf_path).exists()
        assert len(doc.pdf_sha256) == 64

        sig = sign_public_id(doc.public_id)
        r = client.get(f"/verify/{doc.public_id}?sig={sig}")
        assert r.status_code == 200
        assert "وثيقة صحيحة وسارية" in r.text

        # Revoke
        revoke_document(db, doc=doc, reason="خطأ في البيانات", user=issuer)
        r_rev = client.get(f"/verify/{doc.public_id}?sig={sig}")
        assert r_rev.status_code == 200
        assert "وثيقة ملغاة" in r_rev.text

        # Reissue
        new_doc = reissue_document(db, old_doc=doc, user=issuer)
        assert new_doc.replaces_document_id == doc.id
        assert doc.status == "superseded"
        r_sup = client.get(f"/verify/{doc.public_id}?sig={sig}")
        assert "صدرت نسخة أحدث" in r_sup.text
    finally:
        db.close()


def test_rbac_enforcement():
    db = SessionLocal()
    client = TestClient(app)
    try:
        viewer = db.query(User).filter(User.username == "viewer").first()
        issuer = db.query(User).filter(User.username == "issuer").first()
        csrf = generate_csrf_token()

        # Viewer cannot issue
        client.cookies.set(settings.SESSION_COOKIE_NAME, create_session_token(viewer.id))
        r1 = client.post("/documents/issue", data={"student_id": 1, "document_type_id": 1, "csrf_token": csrf})
        assert r1.status_code == 403

        # Issuer cannot access admin/users
        client.cookies.set(settings.SESSION_COOKIE_NAME, create_session_token(issuer.id))
        r2 = client.get("/admin/users")
        assert r2.status_code == 403
    finally:
        db.close()


def test_batch_20_acceptance():
    db = SessionLocal()
    try:
        issuer = db.query(User).filter(User.username == "issuer").first()
        doc_type = db.query(DocumentType).first()
        sids = []
        for i in range(1, 21):
            s = Student(student_number=f"02026B{i:03d}", full_name=f"طالب دفعة {i}", department="هندسة تقنيات الحاسوب", stage="الرابعة")
            db.add(s)
            db.flush()
            sids.append(s.id)
        db.commit()

        t0 = time.time()
        batch = issue_batch(db, student_ids=sids, doc_type=doc_type, skip_existing=True, user=issuer)
        elapsed = time.time() - t0

        assert batch.success_count == 20
        assert batch.failed_count == 0
        assert batch.status == "completed"
        assert elapsed < 30.0

        zip_full = Path(settings.GENERATED_DIR) / batch.zip_path
        assert zip_full.exists()
        with zipfile.ZipFile(zip_full, "r") as zf:
            names = zf.namelist()
            pdfs = [n for n in names if n.endswith(".pdf")]
            assert len(pdfs) == 20
            assert any(n.endswith("index.csv") for n in names)
    finally:
        db.close()
