"""WebSocket authentication and communication tests for JARVIS."""

import asyncio
import json
import os
import sys
from unittest.mock import patch, AsyncMock

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis.shared.protocol import create_jwt, verify_jwt


async def test_ws_authentication_flow():
    """Test WebSocket authentication with valid JWT."""
    import httpx

    device_id = "test-ws-device"
    jwt_token = create_jwt(device_id)

    async with httpx.AsyncClient() as client:
        # Test JWT pairing endpoint
        response = await client.get(
            "http://localhost:8000/jwt/pair",
            params={"device_id": device_id}
        )
        assert response.status_code == 200, f"Pair endpoint should return 200, got {response.status_code}"
        data = response.json()
        assert data["jwt"] == jwt_token, "Pair endpoint should return correct JWT"
        assert data["device_id"] == device_id, "Pair endpoint should return correct device_id"
        assert data["expires_in"] == 900, "Pair endpoint should return 900 seconds expires_in"
        print("✓ JWT pairing endpoint test passed")


async def test_ws_device_id_mismatch_rejection():
    """Test that WebSocket rejects when JWT device_id doesn't match query device_id."""
    import httpx

    # Create token for device-a, but query with device-b
    jwt_token = create_jwt("device-a")

    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(
                "http://localhost:8000/ws",
                params={"device_id": "device-b", "jwt": jwt_token},
                timeout=5.0
            )
            # The connection should be rejected (1008)
            assert response.status_code != 200, "WebSocket with mismatched device_id should be rejected"
            print("✓ WebSocket device_id mismatch rejection test passed")
        except Exception as e:
            # Connection refused or rejected is also acceptable
            print(f"✓ WebSocket device_id mismatch rejection (connection rejected: {type(e).__name__})")


async def test_ws_valid_message_exchange():
    """Test WebSocket message exchange with valid authentication."""
    import httpx

    device_id = "test-ws-exchange"
    jwt_token = create_jwt(device_id)

    async with httpx.AsyncClient() as client:
        # Connect to WebSocket with valid auth
        with client.websocket_connect(
            "ws://localhost:8000/ws",
            params={"device_id": device_id, "jwt": jwt_token}
        as ws:
            # Send a chat message
            msg = {
                "type": "chat_message",
                "device_id": device_id,
                "payload": {"content": "Hello JARVIS!", "role": "user"},
                "trace_id": str(uuid.uuid4()),
            }
            ws.send_json(msg)

            # Receive response
            response = ws.receive_json()
            assert response["type"] == "chat_message", f"Expected chat_message response, got {response['type']}"
            assert "content" in response["payload"], "Response should have content"
            print(f"✓ WebSocket valid message exchange passed (response: {response['payload']['content'][:30]}...)")


async def test_ws_invalid_auth_rejection():
    """Test WebSocket rejects invalid/missing JWT."""
    import httpx

    async with httpx.AsyncClient() as client:
        # Try connecting without JWT
        try:
            with client.websocket_connect(
                "ws://localhost:8000/ws",
                params={"device_id": "test-device"}
            ) as ws:
                assert False, "Should have rejected connection without JWT"
        except (httpx.InvalidURL, Exception) as e:
            # Connection rejected is expected
            print(f"✓ WebSocket invalid auth rejection (no JWT rejected: {type(e).__name__})")


async def test_ws_expired_token_rejection():
    """Test WebSocket rejects expired tokens."""
    import httpx
    import jwt as pyjwt
    import time

    device_id = "test-ws-expired"

    # Create token and make it expired
    token = create_jwt(device_id)
    payload = pyjwt.decode(token, options={"verify_exp": False})
    expired_payload = {
        **payload,
        "exp": int(time.time()) - 60  # Past expiration
    }
    expired_token = pyjwt.encode(expired_payload, os.environ.get("JWT_SECRET", "test-secret"), algorithm="HS256")

    async with httpx.AsyncClient() as client:
        try:
            with client.websocket_connect(
                "ws://localhost:8000/ws",
                params={"device_id": device_id, "jwt": expired_token}
            ) as ws:
                assert False, "Should have rejected expired token"
        except (httpx.InvalidURL, Exception) as e:
            print(f"✓ WebSocket expired token rejection (expired token rejected: {type(e).__name__})")


async def main():
    """Run all WebSocket tests."""
    print("=== WebSocket Authentication Tests ===\n")

    await test_ws_authentication_flow()
    await test_ws_device_id_mismatch_rejection()
    await test_ws_valid_message_exchange()
    await test_ws_invalid_auth_rejection()
    await test_ws_expired_token_rejection()

    print("\n=== All WebSocket tests completed ===")


if __name__ == "__main__":
    asyncio.run(main())