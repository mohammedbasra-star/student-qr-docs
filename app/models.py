from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import relationship

from app.db import Base


def utcnow():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(150), nullable=False)
    role = Column(String(20), nullable=False, default="viewer")  # admin, issuer, viewer
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_login_at = Column(DateTime(timezone=True), nullable=True)


class Student(Base):
    __tablename__ = "students"

    id = Column(Integer, primary_key=True, index=True)
    student_number = Column(String(30), unique=True, nullable=False, index=True)
    full_name = Column(String(200), nullable=False, index=True)
    department = Column(String(150), nullable=False, index=True)
    stage = Column(String(50), nullable=False)
    study_type = Column(String(50), nullable=True)
    academic_year = Column(String(30), nullable=True)
    national_id = Column(String(50), nullable=True)
    phone = Column(String(30), nullable=True)
    email = Column(String(150), nullable=True)
    notes = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    documents = relationship("Document", back_populates="student")

    __table_args__ = (
        Index("ix_students_name_dept", "full_name", "department"),
    )


class DocumentType(Base):
    __tablename__ = "document_types"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(50), unique=True, nullable=False, index=True)
    title_ar = Column(String(200), nullable=False)
    body_template = Column(Text, nullable=False)
    extra_fields = Column(Text, nullable=True)  # JSON list of field definitions
    is_active = Column(Boolean, nullable=False, default=True)


class Batch(Base):
    __tablename__ = "batches"

    id = Column(Integer, primary_key=True, index=True)
    document_type_id = Column(Integer, ForeignKey("document_types.id"), nullable=False)
    total_count = Column(Integer, nullable=False, default=0)
    success_count = Column(Integer, nullable=False, default=0)
    failed_count = Column(Integer, nullable=False, default=0)
    status = Column(String(30), nullable=False, default="running")  # running, completed, completed_with_errors, failed
    zip_path = Column(String(500), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    error_report = Column(Text, nullable=True)  # JSON list of errors

    document_type = relationship("DocumentType")
    creator = relationship("User")


class Document(Base):
    __tablename__ = "documents"

    id = Column(Integer, primary_key=True, index=True)
    public_id = Column(String(36), unique=True, nullable=False, index=True)
    document_number = Column(String(50), unique=True, nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id"), nullable=False, index=True)
    document_type_id = Column(Integer, ForeignKey("document_types.id"), nullable=False)
    batch_id = Column(Integer, ForeignKey("batches.id"), nullable=True)
    status = Column(String(20), nullable=False, default="valid")  # valid, revoked, superseded
    extra_data = Column(Text, nullable=True)  # JSON
    snapshot = Column(Text, nullable=False)  # JSON snapshot of student data at issue time
    pdf_path = Column(String(500), nullable=False)
    pdf_sha256 = Column(String(64), nullable=False)
    issued_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    issued_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    revoked_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    revoke_reason = Column(Text, nullable=True)
    replaces_document_id = Column(Integer, ForeignKey("documents.id"), nullable=True)

    student = relationship("Student", back_populates="documents")
    document_type = relationship("DocumentType")
    batch = relationship("Batch")
    issuer = relationship("User", foreign_keys=[issued_by])
    revoker = relationship("User", foreign_keys=[revoked_by])
    replaces = relationship("Document", remote_side=[id])


class AuditLog(Base):
    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    action = Column(String(100), nullable=False, index=True)
    entity_type = Column(String(50), nullable=True)
    entity_id = Column(Integer, nullable=True)
    details = Column(Text, nullable=True)  # JSON
    ip_address = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)

    user = relationship("User")


class VerificationHit(Base):
    __tablename__ = "verification_hits"

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id"), nullable=False, index=True)
    ip_address = Column(String(64), nullable=True)
    user_agent = Column(String(300), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key = Column(String(100), primary_key=True)
    value = Column(Text, nullable=False)
