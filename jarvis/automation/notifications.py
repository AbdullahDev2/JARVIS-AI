"""
JARVIS Automation Notifications (Task 012).

Desktop notifications and history tracking using existing PySide6 GUI infrastructure.
Integrates with the automation engine for success/failure differentiation.
"""

import asyncio
import logging
from datetime import datetime
from typing import Dict, List, Optional, Any

logger = logging.getLogger(__name__)


class Notification:
    """Represents a single notification entry."""

    def __init__(self, title: str, body: str, notification_type: str = "info",
                 automation_id: str = None, timestamp: datetime = None):
        self.id = f"notif-{int(datetime.now().timestamp() * 1000)}"
        self.title = title
        self.body = body
        self.type = notification_type  # "info", "success", "warning", "error"
        self.automation_id = automation_id
        self.timestamp = timestamp or datetime.now()

    def to_dict(self) -> Dict[str, Any]:
        """Serialize notification to dictionary."""
        return {
            "id": self.id,
            "title": self.title,
            "body": self.body,
            "type": self.type,
            "automation_id": self.automation_id,
            "timestamp": self.timestamp.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Notification":
        """Deserialize notification from dictionary."""
        ts = data.get("timestamp")
        notification = cls(
            title=data["title"],
            body=data["body"],
            notification_type=data.get("type", "info"),
            automation_id=data.get("automation_id"),
        )
        if ts:
            notification.timestamp = datetime.fromisoformat(ts)
        return notification


class NotificationCenter:
    """Central notification hub for automation events."""

    def __init__(self):
        self.notification_history: List[Notification] = []
        self.max_history = 200
        self._subscribers: List[callable] = []

    def subscribe(self, callback: callable):
        """Subscribe to notification events."""
        self._subscribers.append(callback)

    async def send(self, title: str, body: str, notification_type: str = "info",
                   automation_id: str = None, timeout: int = 5) -> Notification:
        """Send a notification.

        In a full implementation with PySide6, this would show a desktop notification.
        For now, we store it in history and log it.
        """
        notification = Notification(title=title, body=body, notification_type=notification_type,
                                    automation_id=automation_id)

        # Store in history
        self.notification_history.append(notification)
        if len(self.notification_history) > self.max_history:
            self.notification_history = self.notification_history[-self.max_history:]

        # Notify subscribers
        for callback in self._subscribers:
            try:
                callback(notification)
            except Exception as e:
                logger.debug(f"Notification subscriber error: {e}")

        # In a full PySide6 implementation, show desktop notification here
        # e.g., plyer.notification.notify or native Windows toast
        logger.info(f"[{notification_type.upper()}] {title}: {body}")

        return notification

    async def send_automation_started(self, automation: Any) -> Notification:
        """Send notification when automation starts."""
        return await self.send(
            title="Automation Starting",
            message=f"Starting: {automation.name}",
            notification_type="info",
            automation_id=automation.automation_id if hasattr(automation, 'automation_id') else None,
        )

    async def send_automation_completed(self, automation: Any, success: bool,
                                        output: Dict[str, Any] = None,
                                        error: str = None) -> Notification:
        """Send notification when automation completes.

        Differentiates success (green check) from failure (red warning).
        """
        if success:
            title = "Automation Completed"
            body_parts = [f"Completed: {automation.name if hasattr(automation, 'name') else ''}"]

            if output:
                # Summarize output - show key results
                output_str = str(output)[:300]
                body_parts.append(f"Result: {output_str}")

            body = "\n".join(body_parts)
            notification_type = "success"
        else:
            title = "Automation Failed"
            body_parts = [f"Failed: {automation.name if hasattr(automation, 'name') else ''}"]

            if error:
                body_parts.append(f"Error: {str(error)[:300]}")

            body = "\n".join(body_parts)
            notification_type = "error"

        return await self.send(
            title=title,
            message=body,
            notification_type=notification_type,
            automation_id=automation.automation_id if hasattr(automation, 'automation_id') else None,
        )

    async def send_upcoming_reminder(self, automation: Any) -> Notification:
        """Send reminder about upcoming automation execution."""
        next_time = None
        if hasattr(automation, 'next_execution') and automation.next_execution:
            next_time = automation.next_execution
        elif hasattr(automation, 'schedule_params') and automation.schedule_params:
            # Estimate from schedule
            next_time = datetime.now()

        title = "Upcoming Automation"
        if next_time:
            body = f"Starting soon: {automation.name if hasattr(automation, 'name') else ''}\nat {next_time.strftime('%Y-%m-%d %H:%M')}"
        else:
            body = f"Starting soon: {automation.name if hasattr(automation, 'name') else ''}"

        return await self.send(
            title=title,
            message=body,
            notification_type="low",
            automation_id=automation.automation_id if hasattr(automation, 'automation_id') else None,
        )

    async def send_global_pause_toggle(self, paused: bool) -> Notification:
        """Send notification about global pause switch status."""
        title = "Global Pause" if paused else "Global Resume"
        message = f"{'All automations paused' if paused else 'All automations resumed'}"

        return await self.send(
            title=title,
            message=message,
            notification_type="warning" if paused else "info",
        )

    def get_history(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Get notification history as dictionaries."""
        return [n.to_dict() for n in self.notification_history[-limit:]]


# Singleton
_notification_center_instance = None


def get_notification_center() -> NotificationCenter:
    """Get the global notification center instance."""
    global _notification_center_instance
    if _notification_center_instance is None:
        _notification_center_instance = NotificationCenter()
    return _notification_center_instance