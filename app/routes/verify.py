import json
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_client_ip, render_template
from app.models import Document, VerificationHit
from app.security import check_verify_rate_limit, verify_signature

router = APIRouter()


@router.get("/verify/{public_id}")
def verify_document(
    request: Request,
    public_id: str,
    sig: str = Query(""),
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    if not check_verify_rate_limit(ip):
        return render_template(
            request,
            "verify.html",
            {"state": "rate_limited", "doc": None, "snapshot": None},
            status_code=429,
        )

    if not verify_signature(public_id, sig):
        return render_template(
            request,
            "verify.html",
            {"state": "invalid", "doc": None, "snapshot": None},
            status_code=404,
        )

    doc = db.query(Document).filter(Document.public_id == public_id).first()
    if not doc:
        return render_template(
            request,
            "verify.html",
            {"state": "invalid", "doc": None, "snapshot": None},
            status_code=404,
        )

    # Record verification hit
    hit = VerificationHit(
        document_id=doc.id,
        ip_address=ip,
        user_agent=(request.headers.get("User-Agent") or "")[:300],
    )
    db.add(hit)
    db.commit()

    snapshot = json.loads(doc.snapshot)
    return render_template(
        request,
        "verify.html",
        {
            "state": doc.status,  # valid, revoked, superseded
            "doc": doc,
            "snapshot": snapshot,
            "doc_type_title": doc.document_type.title_ar if doc.document_type else "",
        },
    )
