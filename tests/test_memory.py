"""
Tests for JARVIS Persistent Cloud Memory (Task 006).
"""

import asyncio
import os
import pytest
from jarvis.cloud.memory_store import CloudMemoryStore

@pytest.mark.asyncio
async def test_memory_store_lifecycle():
    db_path = "test_jarvis_memory.db"
    if os.path.exists(db_path):
        os.remove(db_path)

    store = CloudMemoryStore(db_path=db_path)
    await store.initialize()

    device_a = "device-alpha"
    device_b = "device-beta"

    # 1. Test Conversations
    conv_id = await store.create_conversation(device_a, title="Project Architecture")
    assert conv_id is not None

    convs = await store.list_conversations(device_a)
    assert len(convs) == 1
    assert convs[0]["title"] == "Project Architecture"

    # Add messages
    await store.add_message(conv_id, device_a, "user", "Hello JARVIS")
    await store.add_message(conv_id, device_a, "assistant", "Hello! How can I help you?")

    messages = await store.get_messages(conv_id, device_a)
    assert len(messages) == 2
    assert messages[0]["role"] == "user"
    assert messages[1]["content"] == "Hello! How can I help you?"

    # Device isolation: Device B cannot read Device A's conversation
    messages_b = await store.get_messages(conv_id, device_b)
    assert len(messages_b) == 0

    # 2. Test Long-Term Memory
    await store.set_memory(device_a, "favorite_color", "blue", category="preferences")
    await store.set_memory(device_a, "project_goal", "Build autonomous agent", category="projects")

    val = await store.get_memory(device_a, "favorite_color")
    assert val == "blue"

    # Device isolation: Device B cannot read Device A's memory
    val_b = await store.get_memory(device_b, "favorite_color")
    assert val_b is None

    memories = await store.list_memories(device_a)
    assert len(memories) == 2

    # Edit / Update memory
    await store.set_memory(device_a, "favorite_color", "navy blue", category="preferences")
    val_updated = await store.get_memory(device_a, "favorite_color")
    assert val_updated == "navy blue"

    # Delete memory
    deleted = await store.delete_memory(device_a, "favorite_color")
    assert deleted is True
    assert await store.get_memory(device_a, "favorite_color") is None

    # Clear all memories
    await store.clear_memories(device_a)
    assert len(await store.list_memories(device_a)) == 0

    # Cleanup
    if os.path.exists(db_path):
        os.remove(db_path)

if __name__ == "__main__":
    asyncio.run(test_memory_store_lifecycle())
    print("✅ All memory persistence tests passed successfully!")
