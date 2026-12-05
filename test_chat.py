#!/usr/bin/env python3
"""Test script to verify chat functionality."""

import asyncio
import json
import os
from jarvis.cloud.main import app, _get_ai_response

async def test_streaming():
    """Test the streaming AI response function."""

    # Create test messages
    messages = [{"role": "user", "content": "Hello, how are you?"}]

    # Test with stop event
    stop_event = asyncio.Event()

    # Test streaming with cancellation
    print("Testing streaming with cancellation...")
    try:
        async for delta in _get_ai_response_stream(messages, "test-device", stop_event):
            print(f"Delta: {delta}")
            if delta == "[DONE]":
                print("Stream completed")
                break
    except Exception as e:
        print(f"Streaming failed: {e}")

    # Test with stop event set
    print("Testing streaming with stop event...")
    stop_event.set()
    try:
        async for delta in _get_ai_response_stream(messages, "test-device", stop_event):
            print(f"Delta: {delta}")
    except Exception as e:
        print(f"Streaming with stop failed: {e}")

if __name__ == "__main__":
    asyncio.run(test_streaming())