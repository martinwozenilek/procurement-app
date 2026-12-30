"""API tokens: `pa_<prefix>_<secret>`. Only the SHA-256 hash of the whole token is stored.

The tokens are random (256 bits), so a fast hash is enough; no password hashing needed.
"""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from ..extensions import db
from ..models import ApiToken, User

SCHEME = "pa"
# last_used_at is written at most this often, so reads don't all turn into writes.
LAST_USED_RESOLUTION = timedelta(minutes=5)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(user: User, name: str) -> tuple[ApiToken, str]:
    """Create a token; returns the row and the plain token (shown once, never stored)."""
    prefix = secrets.token_hex(4)
    token = f"{SCHEME}_{prefix}_{secrets.token_urlsafe(32)}"
    row = ApiToken(user=user, name=name.strip(), token_prefix=prefix, token_hash=_hash(token))
    db.session.add(row)
    return row, token


def verify_token(token: str) -> ApiToken | None:
    """The active token row for this token, or None. Updates last_used_at."""
    parts = token.split("_", 2)
    if len(parts) != 3 or parts[0] != SCHEME:
        return None
    row = db.session.scalar(select(ApiToken).where(ApiToken.token_prefix == parts[1]))
    if row is None or row.revoked_at is not None:
        return None
    if not hmac.compare_digest(row.token_hash, _hash(token)):
        return None
    now = datetime.now(UTC)
    last = row.last_used_at.replace(tzinfo=UTC) if row.last_used_at and row.last_used_at.tzinfo is None else row.last_used_at
    if last is None or now - last >= LAST_USED_RESOLUTION:
        row.last_used_at = now
        db.session.commit()
    return row


def revoke_token(row: ApiToken) -> None:
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
