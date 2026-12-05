import asyncio
import os
import sys
from jarvis.cloud.browser import create_browser_session, execute_browser_action, close_browser_session

async def test_browser():
    print("Initializing browser session...")
    device_id = "test-device"
    jwt_token = "dummy-token"

    try:
        session = await create_browser_session(device_id, jwt_token)
        print(f"Browser session created: {session.session_id}")

        # Test navigation to Roblox developer documentation
        print("Navigating to Roblox developer documentation about DataStores...")
        result = await execute_browser_action(
            session=session,
            action="navigate",
            url="https://create.roblox.com/docs/cloud-services/datastores",
            risk_level=1
        )
        print(f"Navigation result: {result}")
        assert result["success"] is True

        # Test taking screenshot
        print("Taking screenshot...")
        screenshot_result = await execute_browser_action(
            session=session,
            action="screenshot",
            risk_level=1
        )
        print(f"Screenshot result success: {screenshot_result.get('success')}, length: {len(screenshot_result.get('screenshot_b64', ''))}")
        assert screenshot_result["success"] is True

        await close_browser_session(session)
        print("✅ ALL BROWSER AUTOMATION TESTS PASSED SUCCESSFULLY!")
    except Exception as e:
        print(f"Browser test error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

if __name__ == "__main__":
    asyncio.run(test_browser())
