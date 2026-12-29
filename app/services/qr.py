import io
import qrcode
from qrcode.constants import ERROR_CORRECT_Q

from app.config import settings
from app.security import sign_public_id


def build_verify_url(public_id: str, base_url: str | None = None) -> str:
    base = (base_url or settings.BASE_URL).rstrip("/")
    sig = sign_public_id(public_id)
    return f"{base}/verify/{public_id}?sig={sig}"


def make_qr_png(url: str, size: int = 600) -> bytes:
    """Generate a high-contrast black-on-white QR PNG with error correction Q."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_Q,
        box_size=12,
        border=4,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    if img.size[0] < size:
        img = img.resize((size, size))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
