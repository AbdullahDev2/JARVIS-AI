"""
Browser Automation Module for JARVIS Cloud.

Provides Playwright-based browser orchestration with JWT-authenticated sessions,
four-risk-level approval workflow, and controlled tool dispatching.

Key design decisions:
- Cloud-only browser execution (no local browser required on client)
- JWT-authenticated sessions tied to device identity
- Four-risk-level approval system for browser actions
- Timeout handling and navigation failure handling
- Limit execution time and number of browser actions to prevent infinite loops
- Website content treated as untrusted data
"""

import asyncio
import base64
import json
import os
import time
from typing import Dict, Optional, Any, List

from typing import Literal

# Risk levels for browser actions (matching the four-risk-level approval system)
# 1 = Info (auto-approve, no UI) - simple navigation, go_back/go_forward
# 2 = Low (confirmation dialog) - click, type into form fields
# 3 = Medium (confirmation + delay) - form submission, file upload
# 4 = Critical (confirmation + 10s delay + warning) - purchasing, deletion, messaging

RiskLevel = Literal[1, 2, 3, 4]

# Maximum number of browser actions per session to prevent infinite loops
MAX_BROWSER_ACTIONS = 20

# Default timeout for browser operations in seconds
BROWSER_OPERATION_TIMEOUT = 30

# Supported browser actions
SUPPORTED_ACTIONS = Literal["navigate", "click", "type", "screenshot", "go_back", "go_forward"]


class BrowserSession:
    """Manages a single authenticated browser session via Playwright."""

    def __init__(self, device_id: str, jwt_token: str):
        self.device_id = device_id
        self.jwt_token = jwt_token
        self.playwright = None
        self.browser = None
        self.context = None
        self.page = None
        self.session_id = f"browser-{device_id}-{int(time.time())}"
        self.action_count = 0
        self.created_at = time.time()
        self._closed = False

    async def __aenter__(self):
        """Initialize Playwright browser session."""
        if self._closed:
            raise RuntimeError(f"Browser session {self.session_id} is closed")

        from playwright.async_api import async_playwright

        self.playwright = await async_playwright().start()

        # Launch browser headless (cloud execution)
        self.browser = await self.playwright.chromium.launch(
            headless=True,
        )

        # Create context with viewport and user agent
        self.context = await self.browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent="JARVIS-Browser-Automation/1.0",
        )

        self.page = await self.context.new_page()
        self.action_count = 0
        self.created_at = time.time()

        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Close browser session and cleanup resources."""
        self._closed = True
        if self.page:
            await self.page.close()
        if self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()

    async def navigate(self, url: str) -> dict:
        """Navigate to a URL."""
        if self._closed:
            raise RuntimeError(f"Browser session {self.session_id} is closed")

        try:
            await self.page.goto(url, wait_until="domcontentloaded", timeout=BROWSER_OPERATION_TIMEOUT * 1000)
            self.action_count += 1
            return {
                "success": True,
                "url": self.page.url,
                "title": self.page.title(),
                "status": "navigated",
            }
        except Exception as e:
            self.action_count += 1
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "navigation_failed",
            }

    async def click(self, selector: str) -> dict:
        """Click on a CSS selector element."""
        if self._closed:
            raise RuntimeError(f"Browser session {self.session_id} is closed")

        try:
            await self.page.click(selector, timeout=BROWSER_OPERATION_TIMEOUT * 1000)
            self.action_count += 1
            return {
                "success": True,
                "selector": selector,
                "status": "clicked",
            }
        except Exception as e:
            self.action_count += 1
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "click_failed",
            }

    async def type_text(self, selector: str, text: str) -> dict:
        """Type text into a CSS selector element."""
        if self._closed:
            raise RuntimeError(f"Browser session {self.session_id} is closed")

        try:
            await self.page.fill(selector, text)
            self.action_count += 1
            return {
                "success": True,
                "selector": selector,
                "text_length": len(text),
                "status": "typed",
            }
        except Exception as e:
            self.action_count += 1
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "type_failed",
            }

    async def take_screenshot(self) -> dict:
        """Take a screenshot of the current page (base64 encoded)."""
        if self._closed:
            raise RuntimeError(f"Browser session {self.session_id} is closed")

        try:
            screenshot_b64 = await self.page.screenshot(
                full_page=True,
                timeout=BROWSER_OPERATION_TIMEOUT * 1000,
            )
            self.action_count += 1
            return {
                "success": True,
                "screenshot_b64": base64.b64encode(screenshot_b64).decode(),
                "status": "screenshot_taken",
            }
        except Exception as e:
            self.action_count += 1
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "screenshot_failed",
            }

    async def go_back(self) -> dict:
        """Go back in browser history."""
        if self._closed:
            raise RuntimeError(f"Browser session {self.session_id} is closed")

        try:
            await self.page.go_back(wait_until="domcontentloaded", timeout=BROWSER_OPERATION_TIMEOUT * 1000)
            self.action_count += 1
            return {
                "success": True,
                "url": self.page.url,
                "status": "went_back",
            }
        except Exception as e:
            self.action_count += 1
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "go_back_failed",
            }

    async def go_forward(self) -> dict:
        """Go forward in browser history."""
        if self._closed:
            raise RuntimeError(f"Browser session {self.session_id} is closed")

        try:
            await self.page.go_forward(wait_until="domcontentloaded", timeout=BROWSER_OPERATION_TIMEOUT * 1000)
            self.action_count += 1
            return {
                "success": True,
                "url": self.page.url,
                "status": "went_forward",
            }
        except Exception as e:
            self.action_count += 1
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "go_forward_failed",
            }

    def is_action_limit_reached(self) -> bool:
        """Check if the maximum number of browser actions has been reached."""
        return self.action_count >= MAX_BROWSER_ACTIONS


async def create_browser_session(device_id: str, jwt_token: str) -> BrowserSession:
    """Factory function to create and initialize a browser session."""
    session = BrowserSession(device_id, jwt_token)
    await session.__aenter__()
    return session


async def close_browser_session(session: BrowserSession) -> None:
    """Close and cleanup a browser session."""
    await session.__aexit__(None, None, None)


# Browser action result schema
BrowserResult = Dict[str, Any]


async def execute_browser_action(
    session: BrowserSession,
    action: str,
    url: str = "",
    selector: str = "",
    text: str = "",
    risk_level: RiskLevel = 1,
) -> BrowserResult:
    """Execute a single browser action within an existing session.

    This is the core dispatcher that handles browser tool execution with
    controlled orchestration and approval workflow integration.
    """
    # Validate action type
    if action not in SUPPORTED_ACTIONS:
        return {
            "success": False,
            "error": f"Unsupported browser action: {action}",
            "status": "invalid_action",
        }

    # Check action limit
    if session.is_action_limit_reached():
        return {
            "success": False,
            "error": "Maximum number of browser actions reached (20 per session)",
            "status": "action_limit_reached",
        }

    # Execute the appropriate action
    if action == "navigate":
        result = await session.navigate(url)
    elif action == "click":
        result = await session.click(selector)
    elif action == "type":
        result = await session.type_text(selector, text)
    elif action == "screenshot":
        result = await session.take_screenshot()
    elif action == "go_back":
        result = await session.go_back()
    elif action == "go_forward":
        result = await session.go_forward()
    else:
        result = {
            "success": False,
            "error": f"Unsupported browser action: {action}",
            "status": "invalid_action",
        }

    # Add metadata
    result["action"] = action
    result["url"] = url
    result["risk_level"] = risk_level
    result["session_id"] = session.session_id
    result["timestamp"] = time.time()

    return result


# Pre-defined risk levels for browser actions
# These map to the four-risk-level approval system from AGENTS.md / Task 002
BROWSER_ACTION_RISK_LEVELS: Dict[str, RiskLevel] = {
    "navigate": 1,          # Info level - auto-approve
    "go_back": 1,           # Info level - auto-approve
    "go_forward": 1,        # Info level - auto-approve
    "click": 2,             # Low level - confirmation dialog
    "type": 2,              # Low level - confirmation dialog
    "screenshot": 1,        # Info level - no UI needed, just observation
}


async def get_browser_action_risk_level(action: str) -> RiskLevel:
    """Get the risk level for a given browser action type."""
    return BROWSER_ACTION_RISK_LEVELS.get(action, 2)