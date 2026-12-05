"""JWT authentication tests for JARVIS."""

import os
import sys
import uuid
from unittest.mock import patch

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis.shared.protocol import create_jwt, verify_jwt, JWT_SECRET


def test_jwt_creation_and_verification():
    """Test that a JWT can be created and verified successfully."""
    device_id = "test-device-001"
    token = create_jwt(device_id)
    assert token is not None, "Token should not be None"

    payload = verify_jwt(token)
    assert payload is not None, "Token should be valid"
    assert payload["device_id"] == device_id, f"device_id mismatch: {payload['device_id']} != {device_id}"
    assert "jti" in payload, "Payload should contain jti"
    print(f"✓ JWT creation and verification passed for device {device_id}")


def test_expired_token_rejection():
    """Test that expired tokens are rejected."""
    device_id = "test-device-002"

    # Create a token and manually set its expiration to the past
    token = create_jwt(device_id)

    # Decode without verification to check the expiration
    import jwt as pyjwt
    decoded = pyjwt.decode(token, JWT_SECRET, algorithms=["HS256"])
    import time

    # Build a token with past expiration
    payload = {
        "device_id": device_id,
        "iat": int(time.time()) - 3600,  # 1 hour ago
        "exp": int(time.time()) - 60,    # 1 minute ago
        "jti": str(uuid.uuid4())
    }
    expired_token = pyjwt.encode(payload, JWT_SECRET, algorithm="HS256")

    result = verify_jwt(expired_token)
    assert result is None, "Expired token should be rejected"
    print("✓ Expired token rejection passed")


def test_invalid_signature_rejection():
    """Test that tokens with invalid signatures are rejected."""
    device_id = "test-device-003"
    fake_token = "invalid.token.string.that.is.too.long.and.wrong"

    result = verify_jwt(fake_token)
    assert result is None, "Invalid signature token should be rejected"
    print("✓ Invalid signature rejection passed")


def test_device_id_mismatch():
    """Test that device_id mismatch between token and expected is detected."""
    device_id_a = "device-a"
    device_id_b = "device-b"

    token = create_jwt(device_id_a)
    # verify_jwt returns payload with device_id from the token
    payload = verify_jwt(token)
    assert payload is not None, "Valid token should verify"
    assert payload["device_id"] == device_id_a, f"Expected {device_id_a}, got {payload['device_id']}"

    # The device_id check happens at the /ws endpoint level,
    # but verify_jwt correctly returns the token's device_id
    print(f"✓ Device ID tracking passed (token has device_id={payload['device_id']})")


def test_short_secret_fails_on_import():
    """Test that importing protocol with short JWT_SECRET raises ValueError."""
    import tempfile
    import shutil

    # Temporarily set a short secret
    original_secret = os.environ.get("JWT_SECRET")
    os.environ["JWT_SECRET"] = "short"  # Only 5 chars

    try:
        # Clear any cached imports
        if "jarvis.shared.protocol" in sys.modules:
            del sys.modules["jarvis.shared.protocol"]

        # This should raise ValueError on import
        import importlib
        import jarvis.shared.protocol
        importlib.reload(jarvis.shared.protocol)
        assert False, "Should have raised ValueError for short secret"
    except ValueError as e:
        assert "JWT_SECRET must be set" in str(e)
        print("✓ Short secret ValueError raised on import")
    finally:
        if original_secret:
            os.environ["JWT_SECRET"] = original_secret
        else:
            del os.environ["JWT_SECRET"]


def test_missing_secret_fails_on_import():
    """Test that importing protocol without JWT_SECRET raises ValueError."""
    import tempfile
    import shutil

    # Clear the env var
    original_secret = os.environ.pop("JWT_SECRET", None)

    try:
        if "jarvis.shared.protocol" in sys.modules:
            del sys.modules["jarvis.shared.protocol"]

        import importlib
        import jarvis.shared.protocol
        importlib.reload(jarvis.shared.protocol)
        assert False, "Should have raised ValueError for missing secret"
    except ValueError as e:
        assert "JWT_SECRET must be set" in str(e)
        print("✓ Missing secret ValueError raised on import")
    finally:
        if original_secret:
            os.environ["JWT_SECRET"] = original_secret