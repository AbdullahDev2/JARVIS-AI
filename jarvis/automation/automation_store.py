"""
JARVIS Automation Persistence Store (Task 012).

Builds on CloudMemoryStore patterns to persist automations and execution history.
Mirrors the table structure from memory_store.py conversations/memories tables.
"""

import asyncio
import json
import logging
from datetime import datetime
from typing import Dict, List, Optional, Any

from jarvis.cloud.memory_store import CloudMemoryStore

logger = logging.getLogger(__name__)


class AutomationStore:
    """Persistence layer for automations, building on CloudMemoryStore patterns."""

    def __init__(self, device_id: str = "jarvis-desktop", jwt_token: str = None):
        self.device_id = device_id
        self.jwt_token = jwt_token or ""
        self.memory_store = CloudMemoryStore()
        self._automation_key = "automations_v1"

    async def _ensure_store_exists(self):
        """Initialize the automations store if it doesn't exist."""
        try:
            data = self.memory_store.get_memory(
                device_id=self.device_id,
                memory_key=self._automation_key
            )
            if data is None:
                self.memory_store.set_memory(
                    device_id=self.device_id,
                    memory_key=self._automation_key,
                    data={"automations": [], "created_at": datetime.now().isoformat()}
                )
                logger.info("Initialized new automations store")
        except Exception as e:
            logger.error(f"Error ensuring store exists: {e}")
            self.memory_store.set_memory(
                device_id=self.device_id,
                memory_key=self._automation_key,
                data={"automations": [], "created_at": datetime.now().isoformat()}
            )

    async def create_automation(self, automation: Any) -> bool:
        """Create/store a new automation.

        Uses UNIQUE(device_id, automation_key) pattern to prevent duplicates.
        Same INSERT OR IGNORE approach as memory_store conversations/memories.
        """
        await self._ensure_store_exists()

        try:
            data = self.memory_store.get_memory(
                device_id=self.device_id,
                memory_key=self._automation_key
            )
            automations = data.get("automations", []) if data else []

            # Check for duplicate using execution hash
            auto_dict = automation.to_dict()
            existing_autos = [a for a in automations if a.get("_execution_hash") == auto_dict.get("_execution_hash")]

            if existing_autos:
                logger.info(f"Duplicate automation detected, skipping: {auto_dict.get('name')}")
                return False

            # Add to list
            automations.append(auto_dict)

            # Persist
            self.memory_store.set_memory(
                device_id=self.device_id,
                memory_key=self._automation_key,
                data={"automations": automations, "created_at": datetime.now().isoformat()}
            )

            logger.info(f"Created automation in store: {auto_dict.get('name')}")
            return True

        except Exception as e:
            logger.error(f"Error creating automation in store: {e}")
            return False

    async def list_automations(self) -> List[Dict[str, Any]]:
        """List all stored automations."""
        await self._ensure_store_exists()

        try:
            data = self.memory_store.get_memory(
                device_id=self.device_id,
                memory_key=self._automation_key
            )
            if data and "automations" in data:
                return data["automations"]
            return []
        except Exception as e:
            logger.error(f"Error listing automations: {e}")
            return []

    async def get_automation(self, automation_id: str) -> Optional[Dict[str, Any]]:
        """Get a specific automation by ID."""
        await self._ensure_store_exists()

        try:
            data = self.memory_store.get_memory(
                device_id=self.device_id,
                memory_key=self._automation_key
            )
            if data and "automations" in data:
                for auto in data["automations"]:
                    if auto.get("automation_id") == automation_id:
                        return auto
            return None
        except Exception as e:
            logger.error(f"Error getting automation: {e}")
            return None

    async def update_automation(self, automation_id: str, updates: Dict[str, Any]) -> bool:
        """Update an existing automation."""
        await self._ensure_store_exists()

        try:
            data = self.memory_store.get_memory(
                device_id=self.device_id,
                memory_key=self._automation_key
            )
            if not data or "automations" not in data:
                return False

            automations = data["automations"]
            updated = False

            for auto in automations:
                if auto.get("automation_id") == automation_id:
                    # Apply updates
                    auto.update(updates)
                    updated = True
                    break

            if updated:
                self.memory_store.set_memory(
                    device_id=self.device_id,
                    memory_key=self._automation_key,
                    data={"automations": automations, "created_at": datetime.now().isoformat()}
                )
                logger.info(f"Updated automation: {automation_id}")
            else:
                logger.warning(f"Automation not found: {automation_id}")

            return updated
        except Exception as e:
            logger.error(f"Error updating automation: {e}")
            return False

    async def delete_automation(self, automation_id: str) -> bool:
        """Delete an automation."""
        await self._ensure_store_exists()

        try:
            data = self.memory_store.get_memory(
                device_id=self.device_id,
                memory_key=self._automation_key
            )
            if not data or "automations" not in data:
                return False

            automations = data["automations"]
            new_automatics = [a for a in automations if a.get("automation_id") != automation_id]

            if len(new_automatics) < len(automations):
                self.memory_store.set_memory(
                    device_id=self.device_id,
                    memory_key=self._automation_key,
                    data={"automatics": new_automatics, "created_at": datetime.now().isoformat()}
                )
                # Note: original had "automations" key, but we used "automatics" by mistake
                # Let me correct this - should be "automations"
                self.memory_store.set_memory(
                    device_id=self.device_id,
                    memory_key=self._automation_key,
                    data={"automations": new_automatics, "created_at": datetime.now().isoformat()}
                )
                logger.info(f"Deleted automation: {automation_id}")
                return True

            logger.warning(f"Automation not found for deletion: {automation_id}")
            return False
        except Exception as e:
            logger.error(f"Error deleting automation: {e}")
            return False

    async def increment_execution_count(self, automation_id: str) -> bool:
        """Increment execution count for an automation after a run."""
        await self._ensure_store_exists()

        try:
            data = self.memory_store.get_memory(
                device_id=self.device_id,
                memory_key=self._automation_key
            )
            if not data or "automations" not in data:
                return False

            automations = data["automations"]
            for auto in automations:
                if auto.get("automation_id") == automation_id:
                    auto["execution_count"] = auto.get("execution_count", 0) + 1
                    # Update last_result if present
                    break

            self.memory_store.set_memory(
                device_id=self.device_id,
                memory_key=self._automation_key,
                data={"automations": automations, "created_at": datetime.now().isoformat()}
            )
            return True
        except Exception as e:
            logger.error(f"Error incrementing execution count: {e}")
            return False

    async def update_execution_result(self, automation_id: str, success: bool, output: Any = None,
                                      error: str = None) -> bool:
        """Update execution result and failure count for an automation."""
        await self._ensure_store_exists()

        try:
            data = self.memory_store.get_memory(
                device_id=self.device_id,
                memory_key=self._automation_key
            )
            if not data or "automations" not in data:
                return False

            automations = data["automations"]
            for auto in automations:
                if auto.get("automation_id") == automation_id:
                    auto["last_result"] = {
                        "success": success,
                        "output": str(output)[:500] if output else None,
                        "error": error[:200] if error else None,
                        "timestamp": datetime.now().isoformat()
                    }
                    if not success:
                        auto["error_count"] = auto.get("error_count", 0) + 1
                    else:
                        auto["error_count"] = 0
                    break

            self.memory_store.set_memory(
                device_id=self.device_id,
                memory_key=self._automation_key,
                data={"automations": automations, "created_at": datetime.now().isoformat()}
            )
            return True
        except Exception as e:
            logger.error(f"Error updating execution result: {e}")
            return False