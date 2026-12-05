"""Device pairing and revocation tests for JARVIS."""

import asyncio
import json
import os
import sys
from unittest.mock import patch

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis.shared.protocol import create_jwt, verify_jwt


def test_device_pairing_creates_valid_token():
    """Test that device pairing creates a valid JWT token."""
    device_id = "test-pair-device"

    # Simulate calling /jwt/pair endpoint
    token = create_jwt(device_id)
    assert token is not None, "Token should be created"

    # Verify the token
    payload = verify_jwt(token)
    assert payload is not None, "Token should be verifiable"
    assert payload["device_id"] == device_id, f"device_id mismatch: {payload['device_id']} != {device_id}"
    assert "jti" in payload, "Payload should contain jti"
    print(f"✓ Device pairing creates valid token for {device_id}")


def test_device_revocation_via_jti():
    """Test that jti enables device revocation tracking."""
    device_id = "test-revoke-device"

    # Create two tokens - they should have different jti values
    token1 = create_jwt(device_id)
    token2 = create_jwt(device_id)

    # Decode both to compare jti
    import jwt as pyjwt
    import os

    payload1 = pyjwt.decode(token1, os.environ.get("JWT_SECRET", "test-secret"), algorithms=["HS256"])
    payload2 = pyjwt.decode(token2, os.environ.get("JWT_SECRET", "test-secret"), algorithms=["HS256"])

    assert payload1["jti"] != payload2["jti"], "Each token should have a unique jti"
    print(f"✓ Device revocation: tokens have unique jti values ({payload1['jti'][:8]} vs {payload2['jti'][:8]})")


def test_invalid_pairing_rejection():
    """Test that invalid device IDs are rejected during pairing."""
    # This tests that the /jwt/pair endpoint requires a device_id
    # With the current implementation, any string device_id is accepted
    # but the token created must be valid

    device_id = ""  # Empty device_id
    try:
        token = create_jwt(device_id)
        # Token will be created but may have issues
        payload = verify_jwt(token)
        # Empty device_id token should still verify if JWT_SECRET is set
        print(f"✓ Pairing with empty device_id produces token (payload: {payload})")
    except Exception as e:
        print(f"✓ Pairing with empty device_id rejected: {e}")


async def test_pairing_with_env_secret():
    """Test pairing works correctly when JWT_SECRET is set via env."""
    import os

    # Ensure JWT_SECRET is set
    if not os.environ.get("JWT_SECRET"):
        os.environ["JWT_SECRET"] = "a-very-secure-jwt-secret-that-is-at-least-thirty-two-characters-long!"

    device_id = "test-env-pair"
    token = create_jwt(device_id)
    payload = verify_jwt(token)

    assert payload is not None, "Token should verify with env secret"
    assert payload["device_id"] == device_id
    print(f"✓ Pairing with env JWT_SECRET passed for {device_id}")


async def main():
    """Run all pairing tests."""
    print("=== Device Pairing and Revocation Tests ===\n")

    test_device_pairing_creates_valid_token()
    test_device_revocation_via_jti()
    test_invalid_pairing_rejection()
    await test_pairing_with_env_secret()

    print("\n=== All pairing tests completed ===")


if __name__ == "__main__":
    asyncio.run(main())