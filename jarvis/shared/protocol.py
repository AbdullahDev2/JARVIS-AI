import jwt
import os
import time
import uuid
from dataclasses import dataclass, asdict
from typing import Optional

# JWT Configuration
# JWT_SECRET must be set via environment variable — no hardcoded defaults
JWT_SECRET = os.getenv("JWT_SECRET")
if not JWT_SECRET or len(JWT_SECRET) < 32:
    raise ValueError("JWT_SECRET must be set via environment variable and be at least 32 characters long")

JWT_ALGORITHM = "HS256"
JWT_EXPIRY_MINUTES = 15


@dataclass
class JwtPayload:
    """Structured JWT payload for device authentication."""
    device_id: str
    iat: int  # issued at (unix timestamp)
    exp: int  # expiration (unix timestamp)
    jti: str  # JWT ID for replay prevention


def create_jwt(device_id: str) -> str:
    """Create a device-bound JWT token.

    Token expires in 15 minutes by default.
    The jti (JWT ID) ensures each token is unique and can be revoked.
    """
    payload = JwtPayload(
        device_id=device_id,
        iat=int(time.time()),
        exp=int(time.time()) + (JWT_EXPIRY_MINUTES * 60),
        jti=str(uuid.uuid4())
    )
    return jwt.encode(asdict(payload), JWT_SECRET, algorithm=JWT_ALGORITHM)


def verify_jwt(jwt_token: str) -> Optional[dict]:
    """Verify JWT and return payload dict if valid, None if invalid/expired.

    Checks:
    - Signature validity
    - Expiration (auto-rejects expired tokens)
    - General token validity
    """
    try:
        payload = jwt.decode(
            jwt_token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
            options={"verify_exp": True}  # Auto-reject expired
        )
        # Attach device_id for downstream use
        return {"device_id": payload["device_id"], "jti": payload["jti"]}
    except jwt.ExpiredSignatureError:
        return None  # Token expired — reject
    except jwt.InvalidTokenError:
        return None  # Malformed/invalid token — reject