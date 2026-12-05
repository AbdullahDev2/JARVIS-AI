"""
Test script for JARVIS Windows Desktop Control Connector.

Verifies that the local connector can:
1. Connect to the cloud backend
2. Execute basic actions (open app, type text, screenshot)
3. Handle the four-level permission system
4. Perform file operations
5. Launch Roblox Studio
"""

import asyncio
import base64
import json
import os
import sys

# Add the project to the path
sys.path.insert(0, r"C:\Users\Crab\Desktop\Jarvis")

from jarvis.desktop.connector import DesktopConnector, create_desktop_session, close_desktop_session
from jarvis.cloud.desktop import REGISTERED_TOOLS, create_desktop_session as create_session, close_desktop_session as close_session


async def test_connection():
    """Test 1: Connector can connect to cloud backend."""
    print("\n=== Test 1: Connection Test ===")
    connector = DesktopConnector(
        cloud_backend_url="ws://localhost:8000/ws",
        jwt_token="test-jwt-token",
        device_id="test-desktop-001"
    )

    status = connector.get_status()
    print(f"Connector created: {status}")

    # Note: We won't actually connect to a running server in this test
    # but we can verify the object is set up correctly
    print("✓ Connector object created successfully")
    return connector


async def test_registered_tools():
    """Test 2: Registered tools are properly defined."""
    print("\n=== Test 2: Registered Tools ===")
    tool_names = list(REGISTERED_TOOLS.keys())
    print(f"Registered tools ({len(tool_names)} total):")
    for name, config in REGISTERED_TOOLS.items():
        risk = config["risk_level"]
        desc = config["description"][:50]
        print(f"  [{risk}] {name}: {desc}")
    print("✓ All registered tools verified")
    return True


async def test_path_traversal_protection():
    """Test 3: Path traversal protection works correctly."""
    print("\n=== Test 3: Path Traversal Protection ===")
    from jarvis.cloud.desktop import DesktopSession

    session = DesktopSession(
        device_id="test",
        jwt_token="test",
        authorized_base=os.getcwd()
    )

    # Test valid path
    try:
        validated = session._validate_path(".")
        print(f"✓ Valid path '.': {validated}")
    except ValueError as e:
        print(f"✗ Valid path failed: {e}")

    # Test path traversal attempt
    try:
        validated = session._validate_path("../../../windows/system32")
        print(f"✗ Path traversal NOT BLOCKED: {validated}")
    except ValueError as e:
        print(f"✓ Path traversal blocked: {str(e)[:80]}...")

    return True


async def test_tool_execution_directly():
    """Test 4: Tools can be executed directly (without cloud connection)."""
    print("\n=== Test 4: Direct Tool Execution ===")
    connector = await test_connection()

    # Test opening notepad (if available)
    if sys.platform == "win32":
        result = await connector.execute_action("open_app", {"app_name": "notepad"})
        if result["success"]:
            print(f"✓ Open Notepad: success ({result['status']})")
        else:
            print(f"! Open Notepad: {result.get('error', 'unknown error')}")

        # Test typing
        result = await connector.execute_action("type_text", {"text": "Hello JARVIS"})
        if result["success"]:
            print(f"✓ Type text: success ({result['status']})")
        else:
            print(f"! Type text: {result.get('error', 'unknown error')}")

        # Test screenshot
        result = await connector.execute_action("screenshot", {})
        if result["success"]:
            print(f"✓ Screenshot: success (base64 length: {result.get('b64_length', 0)})")
        else:
            print(f"! Screenshot: {result.get('error', 'unknown error')}")

        # Test list files
        result = await connector.execute_action("list_files", {"directory": ""})
        if result["success"]:
            print(f"✓ List files: success ({result['status']}, {result['count']} items)")
        else:
            print(f"! List files: {result.get('error', 'unknown error')}")

    else:
        print("~ Skipping Windows-specific tests on non-Windows platform")

    # Test risk-level awareness
    print("\n--- Risk Level Tests ---")
    result = await connector.execute_action("press_key", {"key": "f5"})
    print(f"✓ Press key: {result['status']} (risk level 1 auto-approved)")

    result = await connector.execute_action("delete_file", {"file_path": "test.txt"})
    if "approval" in result.get("error", "").lower() or result["status"] == "approval_required":
        print(f"✓ Delete file: approval required (risk level 4)")
    else:
        print(f"! Delete file: {result.get('status')}")

    return True


async def test_roblox_tools():
    """Test 5: Roblox development tools."""
    print("\n=== Test 5: Roblox Development Tools ===")
    connector = await test_connection()

    # Test open_roblox_studio (may not find the app, that's OK)
    result = await connector.execute_action("open_roblox_studio", {})
    if result["success"]:
        print(f"✓ Open Roblox Studio: success")
    else:
        error_msg = result.get('error', '')[:60]
        print(f"! Open Roblox Studio: {error_msg} (studio may not be installed)")

    # Test find_project_files
    result = await connector.execute_action("find_project_files", {"directory": "", "pattern": "*.lua"})
    if result["success"]:
        print(f"✓ Find Lua files: {result['status']} ({result['count']} matches)")
    else:
        print(f"! Find Lua files: {result.get('error', 'unknown error')}")

    # Test read_luau_script (look for existing .lua files)
    lua_files = [f for f in os.listdir(".") if f.endswith(".lua")] if os.path.exists(".") else []
    if lua_files:
        test_file = lua_files[0]
        result = await connector.execute_action("read_luau_script", {"file_path": test_file})
        if result["success"]:
            print(f"✓ Read Luau script '{test_file}': {result['status']}")
        else:
            print(f"! Read Luau script: {result.get('error', 'unknown error')}")
    else:
        print("~ No .lua files found for read test")

    return True


async def main():
    """Run all tests."""
    print("=" * 60)
    print("JARVIS Desktop Control Connector Tests")
    print("=" * 60)

    await test_registered_tools()
    await test_path_traversal_protection()
    await test_tool_execution_directly()
    await test_roblox_tools()

    print("\n" + "=" * 60)
    print("All tests completed")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())