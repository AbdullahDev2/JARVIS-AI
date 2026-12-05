"""
JARVIS Automation Scheduler Engine (Task 012).

Handles natural language scheduling, timezone-aware execution, and cron expression
generation for recurring and one-time automations.
"""

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, date
from typing import Dict, List, Optional, Any, Tuple, Union
from enum import Enum

logger = logging.getLogger(__name__)


class ScheduleType(Enum):
    """Types of schedules for automations."""
    ONCE = "once"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    HOURLY = "hourly"


class CronExpression:
    """Generates and validates cron expressions for automation scheduling."""

    # Standard cron: minute hour day-of-month month day-of-week
    # We use simplified cron for automation scheduling

    @staticmethod
    def from_natural_language(text: str) -> Optional[str]:
        """Convert natural language scheduling text to a cron expression.

        Examples:
            "every morning at 7 AM"         → "0 7 * * *"
            "every Sunday at 3 PM"          → "0 15 * * 0"
            "remind me tomorrow at 9 AM"    → depends on current time
            "every day at 9 AM"             → "0 9 * * *"
        """
        text_lower = text.lower().strip()

        # "every morning at 7 AM"
        if re.search(r"every morning", text_lower):
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', text_lower)
            hour = CronExpression._parse_hour(time_match, 7, ampm_prefix=text_lower)
            return f"0 {hour} * * *"

        # "every evening"
        if re.search(r"every evening", text_lower):
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', text_lower)
            hour = CronExpression._parse_hour(time_match, 18, ampm_prefix=text_lower)
            return f"0 {hour} * * *"

        # "every Sunday at 3 PM"
        day_match = re.search(r"every (monday|tuesday|wednesday|thursday|friday|saturday|sunday)", text_lower)
        if day_match:
            day_cron = {"monday": 1, "tuesday": 2, "wednesday": 3, "thursday": 4,
                        "friday": 5, "saturday": 6, "sunday": 0}[day_match.group(1)]
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', text_lower)
            hour = CronExpression._parse_hour(time_match, 15, ampm_prefix=text_lower)
            return f"0 {hour} * * {day_cron}"

        # "every Sunday, give me a weekly development summary"
        if re.search(r"every sunday", text_lower) and ", " in text_lower:
            day_cron = 0  # sunday
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', text_lower)
            hour = CronExpression._parse_hour(time_match, 9, ampm_prefix=text_lower)
            return f"0 {hour} * * 0"

        # "every day at 9 AM"
        if re.search(r"every day at", text_lower) or re.search(r"daily at", text_lower):
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', text_lower)
            hour = CronExpression._parse_hour(time_match, 9, ampm_prefix=text_lower)
            return f"0 {hour} * * *"

        # "every [interval] at [time]"
        # "every 2 hours at 9 AM"
        interval_match = re.search(r'every\s+(\d+)\s+(hour|hours|day|days|week|weeks|month|months)', text_lower)
        if interval_match:
            quantity = int(interval_match.group(1))
            interval_type = interval_match.group(2)

            # Extract time
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', text_lower)
            if time_match:
                hour = CronExpression._parse_hour(time_match, 9, ampm_prefix=text_lower)
                minute = 0
            else:
                hour = 9
                minute = 0

            if interval_type in ("hour", "hours"):
                # Every N hours - simplified: we generate minute-hour pattern
                # For automation purposes, we handle this in the engine, not cron
                return None  # Will be handled by schedule engine
            elif interval_type in ("day", "days"):
                return f"0 {hour} * * *"  # Daily at specified time
            elif interval_type in ("week", "weeks"):
                # Need day of week too
                day_match2 = re.search(r'(monday|tuesday|wednesday|thursday|friday|saturday|sunday)', text_lower)
                if day_match2:
                    day_cron = {"monday": 1, "tuesday": 2, "wednesday": 3,
                                "thursday": 4, "friday": 5, "saturday": 6,
                                "sunday": 0}[day_match2.group(1)]
                    return f"0 {hour} * * {day_cron}"
                return f"0 {hour} * * *"  # Default: every day
            elif interval_type in ("month", "months"):
                return f"0 {hour} 1 * *"  # Monthly on 1st

        # "remind me tomorrow at 9 AM"
        if "tomorrow" in text_lower and "at" in text_lower:
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', text_lower)
            hour = CronExpression._parse_hour(time_match, 9, ampm_prefix=text_lower)
            # For "tomorrow", we don't generate a fixed cron - the engine handles it
            # by setting execute_at to tomorrow at the specified time
            return None

        # "at 3 PM on Friday"
        day_match = re.search(r'on\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)', text_lower)
        time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', text_lower)
        if time_match:
            hour = CronExpression._parse_hour(time_match, 15, ampm_prefix=text_lower)
            if day_match:
                day_cron = {"monday": 1, "tuesday": 2, "wednesday": 3,
                            "thursday": 4, "friday": 5, "saturday": 6,
                            "sunday": 0}[day_match.group(1)]
                return f"0 {hour} * * {day_cron}"
            # If no specific day, assume daily
            return f"0 {hour} * * *"

        # Default fallback
        return "0 9 * * *"

    @staticmethod
    def _parse_hour(time_match, default_hour: int, ampm_prefix: str = "") -> int:
        """Parse hour from time match, handling AM/PM."""
        if time_match:
            hour_str = time_match.group(1)
            hour = int(hour_str)
            ampm = time_match.group(2)

            if ampd and ampm.lower() == "pm" and hour != 12:
                hour += 12
            elif ampm and ampm.lower() == "am" and hour == 12:
                hour = 0
            return hour
        return default_hour

    @staticmethod
    def next_execution_cron(schedule_type: ScheduleType, schedule_params: Dict[str, Any],
                           current_time: datetime) -> Optional[datetime]:
        """Calculate next execution time from cron-like schedule params.

        Returns a datetime object for when the automation should next execute.
        """
        now = current_time

        if schedule_type == ScheduleType.ONCE:
            execute_at = schedule_params.get("execute_at")
            if execute_at and execute_at > now:
                return execute_at
            return None

        elif schedule_type == ScheduleType.DAILY:
            schedule_time = schedule_params.get("time", "09:00")
            hour, minute = map(int, schedule_time.split(":"))
            next_time = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            next_time = next_time.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if next_time <= now:
                next_time += timedelta(days=1)
            return next_time

        elif schedule_type == ScheduleType.WEEKLY:
            day_map = {0: "monday", 1: "tuesday", 2: "wednesday", 3: "thursday",
                       4: "friday", 5: "saturday", 6: "sunday"}
            target_dow = schedule_params.get("day_of_week", now.weekday())
            if isinstance(target_dow, str):
                target_dow = day_map.get(target_dow.lower(), now.weekday())

            days_ahead = (target_dow - now.weekday()) % 7
            if days_ahead == 0 and now.time().hour >= schedule_params.get("hour", 9):
                days_ahead = 7

            next_time = now + timedelta(days=days_ahead)
            hour = schedule_params.get("hour", 9)
            minute = schedule_params.get("minute", 0)
            next_time = next_time.replace(hour=hour, minute=minute, second=0, microsecond=0)
            return next_time

        elif schedule_type == ScheduleType.MONTHLY:
            day = schedule_params.get("day", 1)
            hour = schedule_params.get("hour", 9)
            minute = schedule_params.get("minute", 0)
            try:
                # Try this month first
                next_time = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) + timedelta(days=32)
                next_time = next_time.replace(day=1)
                next_time = next_time.replace(day=day, hour=hour, minute=minute, second=0, microsecond=0)
                if next_time <= now:
                    # Try next month
                    if next_time.month == 12:
                        next_time = next_time.replace(year=next_time.year + 1, month=1)
                    else:
                        next_time = next_time.replace(month=next_time.month + 1)
                    next_time = next_time.replace(day=day, hour=hour, minute=minute, second=0, microsecond=0)
                return next_time
            except ValueError:
                # Day doesn't exist in this month (e.g., Feb 31)
                # Move to next month
                if next_time.month == 12:
                    next_time = next_time.replace(year=next_time.year + 1, month=1, day=1)
                else:
                    next_time = next_time.replace(month=next_time.month + 1, day=1)
                next_time = next_time.replace(day=day, hour=hour, minute=minute, second=0, microsecond=0)
                return next_time

        return None


class NaturalLanguageParser:
    """Parses natural language scheduling requests into structured schedule data."""

    @staticmethod
    def parse(request: str) -> Optional[Dict[str, Any]]:
        """Parse a natural language scheduling request.

        Returns a dict with:
            - schedule_type: ScheduleType enum value
            - schedule_params: dict with time/day params
            - execute_at: optional datetime for one-time schedules
        """
        request_lower = request.lower().strip()

        # Pattern: "Every morning at 7 AM, prepare a summary"
        if re.search(r"every morning", request_lower):
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', request_lower)
            hour = NaturalLanguageParser._parse_hour_from_match(time_match, 7, request_lower)
            return {
                "schedule_type": ScheduleType.DAILY,
                "schedule_params": {"time": f"{hour:02d}:00"},
                "execute_at": None
            }

        # Pattern: "Every Sunday, give me a weekly development summary"
        day_match = re.search(r"every (monday|tuesday|wednesday|thursday|friday|saturday|sunday)", request_lower)
        if day_match and ", " in request_lower:
            day_name = day_match.group(1)
            day_num = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
                       "friday": 4, "saturday": 5, "sunday": 6}[day_name]
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', request_lower)
            hour = NaturalLanguageParser._parse_hour_from_match(time_match, 9, request_lower)
            return {
                "schedule_type": ScheduleType.WEEKLY,
                "schedule_params": {
                    "day_of_week": day_num,
                    "time": f"{hour:02d}:00"
                },
                "execute_at": None
            }

        # Pattern: "Remind me tomorrow at 9 AM to work on Roblox"
        if "tomorrow" in request_lower and "at" in request_lower:
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', request_lower)
            hour = NaturalLanguageParser._parse_hour_from_match(time_match, 9, request_lower)
            from datetime import datetime, timedelta
            execute_at = (datetime.now() + timedelta(days=1)).replace(
                hour=hour, minute=0, second=0, microsecond=0
            )
            return {
                "schedule_type": ScheduleType.ONCE,
                "schedule_params": {},
                "execute_at": execute_at
            }

        # Pattern: "Check my project folder every evening for new files"
        if re.search(r"every evening", request_lower) or re.search(r"each evening", request_lower):
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', request_lower)
            hour = NaturalLanguageParser._parse_hour_from_match(time_match, 18, request_lower)
            return {
                "schedule_type": ScheduleType.DAILY,
                "schedule_params": {"time": f"{hour:02d}:00"},
                "execute_at": None
            }

        # Pattern: "Every day at 7 AM, prepare a summary"
        if re.search(r"every day at", request_lower) or re.search(r"daily at", request_lower):
            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', request_lower)
            hour = NaturalLanguageParser._parse_hour_from_match(time_match, 7, request_lower)
            return {
                "schedule_type": ScheduleType.DAILY,
                "schedule_params": {"time": f"{hour:02d}:00"},
                "execute_at": None
            }

        # Pattern: "Every [interval] at [time]"
        interval_match = re.search(r'every\s+(\d+)\s+(hour|hours|day|days|week|weeks|month|months)', request_lower)
        if interval_match:
            quantity = int(interval_match.group(1))
            interval_type = interval_match.group(2).lower()

            time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', request_lower)
            if time_match:
                hour = NaturalLanguageParser._parse_hour_from_match(time_match, 9, request_lower)
                minute = 0
            else:
                hour = 9
                minute = 0

            if interval_type in ("hour", "hours"):
                # Hourly interval - handled by schedule engine, not cron
                return {
                    "schedule_type": ScheduleType.HOURLY,
                    "schedule_params": {"interval": quantity, "time": f"{hour:02d}:00"},
                    "execute_at": None
                }
            elif interval_type in ("day", "days"):
                return {
                    "schedule_type": ScheduleType.DAILY,
                    "schedule_params": {"time": f"{hour:02d}:00"},
                    "execute_at": None
                }
            elif interval_type in ("week", "weeks"):
                day_match2 = re.search(r'(monday|tuesday|wednesday|thursday|friday|saturday|sunday)', request_lower)
                day_num = {"monday": 0, "tuesday": 1, "wednesday": 2,
                           "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}[day_match2.group(1)] \
                    if day_match2 else now.weekday()
                return {
                    "schedule_type": ScheduleType.WEEKLY,
                    "schedule_params": {
                        "day_of_week": day_num,
                        "time": f"{hour:02d}:00"
                    },
                    "execute_at": None
                }
            elif interval_type in ("month", "months"):
                return {
                    "schedule_type": ScheduleType.MONTHLY,
                    "schedule_params": {"day": 1, "time": f"{hour:02d}:00"},
                    "execute_at": None
                }

        # Pattern: "at 3 PM on Friday"
        day_match = re.search(r'on\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)', request_lower)
        time_match = re.search(r'at\s+(\d+)(?:\s*(am|pm))?', request_lower)
        if time_match:
            hour = NaturalLanguageParser._parse_hour_from_match(time_match, 15, request_lower)
            from datetime import datetime, timedelta
            today = datetime.now()
            day_num = {"monday": 0, "tuesday": 1, "wednesday": 2,
                       "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}[day_match.group(1)] \
                if day_match else today.weekday()
            days_ahead = (day_num - today.weekday()) % 7
            if days_ahead == 0 and now.time().hour >= hour:
                days_ahead = 7
            execute_at = today + timedelta(days=days_ahead)
            execute_at = execute_at.replace(hour=hour, minute=0, second=0, microsecond=0)
            return {
                "schedule_type": ScheduleType.ONCE,
                "schedule_params": {},
                "execute_at": execute_at
            }

        # Default: assume "every morning at 9 AM"
        return {
            "schedule_type": ScheduleType.DAILY,
            "schedule_params": {"time": "09:00"},
            "execute_at": None
        }

    @staticmethod
    def _parse_hour_from_match(time_match, default_hour: int, request_lower: str) -> int:
        """Parse hour from a regex match, handling AM/PM."""
        if time_match:
            hour_str = time_match.group(1)
            hour = int(hour_str)
            ampm = time_match.group(2)

            if ampm and ampm.lower() == "pm" and hour != 12:
                hour += 12
            elif ampm and ampm.lower() == "am" and hour == 12:
                hour = 0
            return hour
        return default_hour


# ── Schedule Orchestrator ────────────────────────────────────────────────

class ScheduleOrchestrator:
    """Manages automation scheduling and execution orchestration."""

    def __init__(self, automation_engine):
        self.engine = automation_engine
        self.pending_executions: Dict[str, datetime] = {}

    async def check_and_execute(self, current_time: datetime = None) -> List[Dict[str, Any]]:
        """Check which automations should execute and execute them.

        Returns list of execution results.
        """
        if current_time is None:
            current_time = datetime.now()

        results = []

        # Get automations that should execute
        for auto_id, automation in list(self.engine.active_automations.items()):
            if not automation.enabled:
                continue

            if automation.should_execute(current_time):
                # Check for duplicate execution
                exec_key = f"{auto_id}:{current_time.isoformat()}"
                if exec_key in self.pending_executions:
                    continue  # Already executing

                self.pending_executions[exec_key] = current_time

                try:
                    result = await self.engine._execute_automation(automation, current_time)
                    results.append({
                        "automation_id": auto_id,
                        "name": automation.name,
                        "status": "success" if result["success"] else "failed",
                        "output": result.get("output"),
                        "error": result.get("error"),
                        "executed_at": current_time.isoformat(),
                    })

                    # Mark as executed
                    success = result["success"]
                    automation.mark_executed(success=success)

                    # Send notification
                    await self._send_execution_notification(automation, result)

                except Exception as e:
                    logger.error(f"Error executing automation {auto_id}: {e}")
                    results.append({
                        "automation_id": auto_id,
                        "name": automation.name,
                        "status": "failed",
                        "error": str(e),
                        "executed_at": current_time.isoformat(),
                    })
                    automation.mark_executed(success=False)

                finally:
                    self.pending_executions.pop(exec_key, None)

        return results

    async def _send_execution_notification(self, automation: Automation, result: Dict[str, Any]):
        """Send notification about automation execution."""
        notification_center = self.engine._notification_center if hasattr(self.engine, '_notification_center') else None
        if notification_center:
            success = result.get("success", False)
            if success:
                await notification_center.send_automation_completed(automation, success=True)
            else:
                error = result.get("error", "Unknown error")
                await notification_center.send_automation_completed(automation, success=False, error=error)

    async def get_next_executions(self, hours_ahead: int = 24) -> List[Dict[str, Any]]:
        """Get list of automations that will execute within the next N hours."""
        results = []
        current_time = datetime.now()

        for auto_id, automation in self.engine.active_automations.items():
            if not automation.enabled:
                continue

            next_exec = automation.next_execution
            if next_exec and next_exec > current_time:
                delta = next_exec - current_time
                hours_until = delta.total_seconds() / 3600
                if hours_until <= hours_ahead:
                    results.append({
                        "automation_id": auto_id,
                        "name": automation.name,
                        "next_execution": next_exec.isoformat(),
                        "hours_until": round(hours_until, 2),
                        "schedule_type": automation.schedule_type.value,
                    })

        # Sort by nearest execution first
        results.sort(key=lambda x: x["hours_until"])
        return results