import base64
import hashlib
import html
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from weasyprint import HTML

from app.config import BASE_DIR, settings
from app.services.qr import build_verify_url, make_qr_png

TEMPLATES_DIR = BASE_DIR / "app" / "templates"
FONTS_DIR = BASE_DIR / "app" / "static" / "fonts"

_jinja_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
)

STANDARD_PLACEHOLDERS = {
    "full_name",
    "student_number",
    "department",
    "stage",
    "study_type",
    "academic_year",
    "document_number",
    "issue_date",
}


def extract_placeholders(template_text: str) -> set[str]:
    return set(re.findall(r"\{([a-zA-Z0-9_]+)\}", template_text or ""))


def validate_template_placeholders(template_text: str, extra_fields: list[dict[str, Any]] | None = None) -> list[str]:
    allowed = set(STANDARD_PLACEHOLDERS)
    if extra_fields:
        for f in extra_fields:
            if isinstance(f, dict) and f.get("name"):
                allowed.add(str(f["name"]))
    used = extract_placeholders(template_text)
    return sorted(used - allowed)


def render_body_text(template_text: str, context: dict[str, Any]) -> str:
    """Safely render body_template with HTML-escaped values."""
    def repl(match: re.Match) -> str:
        key = match.group(1)
        val = context.get(key, "")
        return html.escape(str(val if val is not None else ""))

    escaped_template = html.escape(template_text or "")
    return re.sub(r"\{([a-zA-Z0-9_]+)\}", repl, escaped_template)


def render_pdf_bytes(
    *,
    institution_name: str,
    document_title: str,
    document_number: str,
    public_id: str,
    issue_date_str: str,
    student_snapshot: dict[str, Any],
    body_template: str,
    extra_data: dict[str, Any] | None = None,
    extra_fields_def: list[dict[str, Any]] | None = None,
) -> bytes:
    verify_url = build_verify_url(public_id)
    qr_png = make_qr_png(verify_url, size=600)
    qr_b64 = base64.b64encode(qr_png).decode("ascii")

    ctx = {
        "full_name": student_snapshot.get("full_name", ""),
        "student_number": student_snapshot.get("student_number", ""),
        "department": student_snapshot.get("department", ""),
        "stage": student_snapshot.get("stage", ""),
        "study_type": student_snapshot.get("study_type") or "—",
        "academic_year": student_snapshot.get("academic_year") or "—",
        "document_number": document_number,
        "issue_date": issue_date_str,
    }
    if extra_data:
        for k, v in extra_data.items():
            ctx[k] = v

    rendered_body = render_body_text(body_template, ctx)

    extra_rows = []
    if extra_fields_def and extra_data:
        for f in extra_fields_def:
            fname = f.get("name")
            flabel = f.get("label", fname)
            if fname and fname in extra_data and extra_data[fname] not in (None, ""):
                extra_rows.append({"label": flabel, "value": extra_data[fname]})

    template = _jinja_env.get_template("pdf_document.html")
    html_str = template.render(
        institution_name=institution_name,
        document_title=document_title,
        document_number=document_number,
        issue_date=issue_date_str,
        student=ctx,
        rendered_body=rendered_body,
        extra_rows=extra_rows,
        qr_b64=qr_b64,
        font_regular_uri=(FONTS_DIR / "Amiri-Regular.ttf").as_uri(),
        font_bold_uri=(FONTS_DIR / "Amiri-Bold.ttf").as_uri(),
    )
    return HTML(string=html_str, base_url=str(BASE_DIR)).write_pdf()


def save_document_pdf(
    *,
    student_number: str,
    document_number: str,
    issued_at: datetime,
    pdf_bytes: bytes,
) -> tuple[str, str]:
    """Save PDF bytes to data/generated/{year}/{month}/{student_number}_{document_number}.pdf and return (rel_path, sha256)."""
    safe_snum = re.sub(r"[^A-Za-z0-9_-]", "_", student_number)
    safe_dnum = re.sub(r"[^A-Za-z0-9_-]", "_", document_number)
    rel_dir = Path(str(issued_at.year)) / f"{issued_at.month:02d}"
    out_dir = Path(settings.GENERATED_DIR) / rel_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{safe_snum}_{safe_dnum}.pdf"
    full_path = out_dir / filename
    full_path.write_bytes(pdf_bytes)
    sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    return str(rel_dir / filename), sha256
