"""
Seed demo users (admin, issuer, viewer) and generate a 100-student Excel file
for testing and graduation defense demonstration.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import openpyxl
from app.db import SessionLocal
from app.main import init_db_and_defaults
from app.models import User
from app.security import hash_password


def create_demo_users():
    init_db_and_defaults()
    db = SessionLocal()
    try:
        admin_pw = os.environ.get("INIT_ADMIN_PASSWORD", "Admin@2026!")
        issuer_pw = os.environ.get("INIT_ISSUER_PASSWORD", "Issuer@2026!")
        viewer_pw = os.environ.get("INIT_VIEWER_PASSWORD", "Viewer@2026!")

        demo_users = [
            ("admin", "مدير النظام", "admin", admin_pw),
            ("issuer1", "موظف الإصدار", "issuer", issuer_pw),
            ("viewer1", "مشاهد التقارير", "viewer", viewer_pw),
        ]
        for uname, fname, role, pw in demo_users:
            if not db.query(User).filter(User.username == uname).first():
                db.add(User(username=uname, full_name=fname, role=role, password_hash=hash_password(pw)))
        db.commit()
        print("Demo users created/verified: admin, issuer1, viewer1")
    finally:
        db.close()


def generate_100_students_xlsx(out_path: Path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "الطلاب"
    ws.sheet_view.rightToLeft = True
    ws.append(["الرقم الجامعي", "الاسم الكامل", "القسم", "المرحلة", "نوع الدراسة", "السنة الدراسية", "الهاتف", "البريد", "ملاحظات"])

    first_names = ["علي", "محمد", "حسين", "أحمد", "إبراهيم", "فاطمة", "زينب", "مريم", "نور", "سارة"]
    mid_names = ["حسن", "كريم", "جاسم", "عبدالله", "فاضل", "صادق", "عباس", "كاظم", "رحيم", "طارق"]
    last_names = ["الموسوي", "التميمي", "الزبيدي", "العامري", "الربيعي", "الساعدي", "الخفاجي", "المالكي", "الجبوري", "الشمري"]
    stages = ["الأولى", "الثانية", "الثالثة", "الرابعة"]
    study_types = ["صباحي", "مسائي"]

    for i in range(1, 101):
        snum = f"02026{i:05d}"  # Leading zero test
        fname = f"{first_names[(i - 1) % 10]} {mid_names[((i - 1) // 10) % 10]} {last_names[(i * 3) % 10]}"
        if i == 1:
            fname = "عبدالرحمن إبراهيم إسماعيل آل مصطفى الحسيني"  # Long name with hamzas
        ws.append([
            snum,
            fname,
            "هندسة تقنيات الحاسوب",
            stages[(i - 1) % 4],
            study_types[i % 2],
            "2026/2027",
            f"0770{1000000 + i}",
            f"student{i}@example.com",
            "",
        ])

    for row in ws.iter_rows(min_row=2, max_row=101, min_col=1, max_col=1):
        for cell in row:
            cell.number_format = "@"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    print(f"Generated 100-student Excel at: {out_path}")


if __name__ == "__main__":
    create_demo_users()
    generate_100_students_xlsx(Path(__file__).resolve().parent.parent / "data" / "demo_100_students.xlsx")
