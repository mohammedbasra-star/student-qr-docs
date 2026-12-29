from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import BASE_DIR, settings
from app.db import Base, SessionLocal, engine
from app.deps import render_template
from app.models import DocumentType
from app.routes import admin, auth, documents, students, verify


def init_db_and_defaults() -> None:
    Path(settings.GENERATED_DIR).mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if db.query(DocumentType).count() == 0:
            db.add_all([
                DocumentType(
                    code="ENROLLMENT",
                    title_ar="وثيقة تأييد طالب",
                    body_template=(
                        "تؤيد عمادة {department} بأن الطالب/ة ({full_name}) ذو الرقم الجامعي ({student_number}) "
                        "هو أحد طلبة المرحلة ({stage}) - الدراسة ({study_type}) للعام الدراسي ({academic_year})، "
                        "وقد أُعطيت له هذه الوثيقة بناءً على طلبه لتقديمها إلى من يهمه الأمر."
                    ),
                    is_active=True,
                ),
                DocumentType(
                    code="MONTHLY_RESULT",
                    title_ar="نتيجة امتحان شهري",
                    body_template=(
                        "تشهد عمادة {department} بنتيجة الطالب/ة ({full_name}) ذو الرقم الجامعي ({student_number}) "
                        "في المرحلة ({stage}) للعام الدراسي ({academic_year}) وفق البيانات المبينة أدناه."
                    ),
                    extra_fields='[{"name": "subject", "label": "المادة"}, {"name": "grade", "label": "الدرجة"}]',
                    is_active=True,
                ),
            ])
            db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db_and_defaults()
    yield


app = FastAPI(title="نظام إصدار وثائق الطلاب برمز QR", lifespan=lifespan)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "app" / "static")), name="static")

app.include_router(auth.router)
app.include_router(verify.router)
app.include_router(students.router)
app.include_router(documents.router)
app.include_router(admin.router)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if exc.status_code == 303 and exc.headers and "Location" in exc.headers:
        return RedirectResponse(url=exc.headers["Location"], status_code=303)
    return render_template(
        request,
        "error.html",
        {"status_code": exc.status_code, "detail": exc.detail, "user": None},
        status_code=exc.status_code,
    )
