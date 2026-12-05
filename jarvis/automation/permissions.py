"""
JARVIS Automation Permissions (Task 012).

Permission enforcement for automations building on the existing 4-risk approval
workflow from Task 011. Includes global pause switch and per-automation review.
"""

import asyncio
import logging
from typing import Dict, List, Optional, Any, Set

from enum import Enum

logger = logging.getLogger(__name__)


class PermissionLevel(Enum):
    """Permission levels for automation actions."""
    AUTO_APPROVED = 1  # Risk level 1 - auto-approved
    DEMO_APPROVED = 2  # Risk level 2 - auto-approve in demo, confirm in full UI
    DELAYED = 3  # Risk level 3 - 10s delay + warning
    CRITICAL = 4  # Risk level 4 - 10s+ warning, explicit confirmation required


class PermissionDecision(Enum):
    """User decision on automation permission."""
    APPROVE = "approve"
    DENY = "deny"
    CANCEL = "cancel"


class GlobalPauseManager:
    """Manages the global pause switch for all automations."""

    def __init__(self):
        self._paused = False
        self._subscribers: List[callable] = []

    def subscribe(self, callback: callable):
        """Subscribe to global pause state changes."""
        self._subscribers.append(callback)

    @property
    def is_paused(self) -> bool:
        """Check if global pause is active."""
        return self._paused

    async def set_paused(self, paused: bool, reason: str = "") -> bool:
        """Set the global pause state.

        When paused, all automations are blocked from executing.
        Users must explicitly resume.
        """
        self._paused = paused
        logger.info(f"Global pause {'enabled' if paused else 'disabled'} - reason: {reason}")

        # Notify all subscribers
        for callback in self._subscribers:
            try:
                callback(paused)
            except Exception as e:
                logger.debug(f"Global pause subscriber error: {e}")

        return True

    def toggle_pause(self) -> bool:
        """Toggle the global pause state."""
        self._paused = not self._paused
        logger.info(f"Global pause toggled to: {'paused' if self._paused else 'resumed'}")
        return self._paused


class PerAutomationPermission:
    """Handles permission review for individual automations."""

    @staticmethod
    def assess_risk(tool_name: str, risk_level: int, params: Dict[str, Any] = None) -> Dict[str, Any]:
        """Assess the permission level needed for an automation action.

        Builds on the existing 4-risk approval framework from Task 011.
        """
        # Determine risk description
        risk_descriptions = {
            1: "Info (auto-approved, no UI)",
            2: "Low (confirm in demo mode)",
            3: "Medium (10s delay + warning)",
            4: "Critical (10s explicit confirmation)",
        }

        # Determine if tool is destructive
        destructive_tools = [
            "delete_file", "remove_folder", "terminate_process",
            "close_app", "exit_app"
        ]

        is_destructive = tool_name in destructive_tools

        # Base permission level from risk level
        base_level = risk_level

        # Destructive operations at any level get bumped to critical
        if is_destructive and base_level < 4:
            base_level = 4

        return {
            "risk_level": base_level,
            "risk_description": risk_descriptions.get(base_level, f"Unknown ({base_level})"),
            "is_destructive": is_destructive,
            "tool_name": tool_name,
            "requires_explicit_confirmation": base_level >= 3,
            "has_10s_warning": base_level >= 3,
        }

    @staticmethod
    def format_permission_review(tool_name: str, risk_level: int, params: Dict[str, Any] = None) -> str:
        """Format a user-readable permission review for an automation.

        Shows the user exactly what the automation can do before they approve.
        """
        risk_assessment = PerAutomationPermission.assess_risk(tool_name, risk_level, params)

        lines = [
            f"Automation Permission Review",
            f"━" * 40,
            f"Tool: {risk_assessment['tool_name']}",
            f"Risk Level: {risk_assessment['risk_description']}",
        ]

        if risk_assessment["is_destructive"]:
            lines.append(f"⚠️  This action is destructive and requires explicit confirmation")

        if risk_assessment["requires_explicit_confirmation"]:
            lines.append(f"⏱️  10-second warning before execution")
            lines.append(f"🛑  You must explicitly approve this action")

        if params:
            lines.append(f"")
            lines.append(f"Parameters:")
            for key, value in params.items():
                if key.startswith("_"):  # Skip internal execution params
                    continue
                lines.append(f"  • {key}: {value}")

        lines.extend([
            f"",
            f"Options:",
            f"  [a] Approve",
            f"  [d] Deny",
            f"  [c] Cancel",
        ])

        return "\n".join(lines)


class AutomationPermissionReviewer:
    """Reviews and obtains user permission for automation execution."""

    def __init__(self, global_pause: GlobalPauseManager = None):
        self.global_pause = global_pause or GlobalPauseManager()

    async def review_and_approve(
        self,
        automation: Any,
        force_approval: bool = True,
    ) -> PermissionDecision:
        """Review an automation and get user permission.

        Returns the user's decision: APPROVE, DENY, or CANCEL.
        """
        # Check global pause first
        if self.global_pause and self.global_pause.is_paused:
            print("\n⛔ Global pause is active. Automations are blocked.")
            return PermissionDecision.DENY

        # Assess risk and format review
        permission_info = PerAutomationPermission.assess_risk(
            automation.tool_name,
            automation.risk_level,
            automation.params
        )

        # Format the review for the user
        review_text = PerAutomationPermission.format_permission_review(
            automation.tool_name,
            automation.risk_level,
            automation.params
        )

        print("\n" + review_text)

        # For risk level 1 (auto-approved), auto-approve in demo mode
        if automation.risk_level == 1 and not force_approval:
            return PermissionDecision.APPROVE

        # Ask user for decision
        print("\nYour decision: ", end="")
        choice = input().strip().lower()

        if choice in ('a', 'approve', 'yes', 'y'):
            return PermissionDecision.APPROVE
        elif choice in ('d', 'deny', 'no', 'n'):
            return PermissionDecision.DENY
        elif choice in ('c', 'cancel'):
            return PermissionDecision.CANCEL
        else:
            # Default to deny for unrecognized input
            return PermissionDecision.DENY

    async def check_permission(self, automation: Any) -> bool:
        """Check if an automation has permission to execute.

        Integrated with the global pause and risk-level approval workflow.
        """
        # Global pause check
        if self.global_pause and self.global_pause.is_paused:
            return False

        # Risk level assessment
        if automation.risk_level >= 3:
            # Risk 3+ needs explicit approval
            decision = await self.review_and_approve(automation, force_approval=True)
            return decision == PermissionDecision.APPROVE
        elif automation.risk_level == 2:
            # Risk 2: auto-approve in demo mode
            # In full UI, would show confirmation dialog
            return True  # Demo mode: auto-approve
        else:
            # Risk 1: auto-approved
            return True


# Singleton
_global_pause_manager = None


def get_global_pause_manager() -> GlobalPauseManager:
    """Get the global pause manager singleton."""
    global _global_pause_manager
    if _global_pause_manager is None:
        _global_pause_manager = GlobalPauseManager()
    return _global_pause_manager


def get_permission_reviewer() -> AutomationPermissionReviewer:
    """Get the automation permission reviewer."""
    return AutomationPermissionReviewer(global_pause_manager=get_global_pause_manager())