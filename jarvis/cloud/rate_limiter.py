import asyncio
from collections import deque
from typing import Dict, Deque


class PerDeviceRateLimiter:
    """Per-device token bucket rate limiter for WebSocket messages.

    Tracks message timestamps per device and enforces configurable limits.
    """

    def __init__(self, max_messages: int = 50, window_seconds: int = 10):
        """Initialize rate limiter.

        Args:
            max_messages: Maximum messages allowed per window
            window_seconds: Time window in seconds
        """
        self.max_messages = max_messages
        self.window_seconds = window_seconds
        # device_id -> deque of timestamps
        self._device_timestamps: Dict[str, Deque[float]] = {}

    def _clean_timestamps(self, timestamps: Deque[float]) -> None:
        """Remove timestamps outside the current window."""
        now = asyncio.get_event_loop().time()
        while timestamps and timestamps[0] < now - self.window_seconds:
            timestamps.popleft()

    async def check_rate(self, device_id: str) -> bool:
        """Check if a device is within rate limits.

        Returns True if allowed, False if rate exceeded.
        """
        if device_id not in self._device_timestamps:
            self._device_timestamps[device_id] = deque()

        timestamps = self._device_timestamps[device_id]
        self._clean_timestamps(timestamps)

        if len(timestamps) >= self.max_messages:
            return False

        timestamps.append(asyncio.get_event_loop().time())
        return True

    def get_status(self, device_id: str) -> dict:
        """Get rate limit status for a device."""
        if device_id not in self._device_timestamps:
            return {
                "limit": self.max_messages,
                "remaining": self.max_messages,
                "window": self.window_seconds,
            }

        timestamps = self._device_timestamps[device_id]
        self._clean_timestamps(timestamps)

        remaining = max(0, self.max_messages - len(timestamps))
        return {
            "limit": self.max_messages,
            "remaining": remaining,
            "window": self.window_seconds,
        }