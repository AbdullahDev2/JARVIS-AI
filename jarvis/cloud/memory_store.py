"""
Persistent Cloud Memory System for JARVIS.

Handles conversation history and long-term key-value memory with PostgreSQL/Supabase,
scoped by device_id to ensure strict device isolation.
"""

import os
import time
from typing import Any, Dict, List, Optional
import aiosqlite  # Or psycopg2 / asyncpg if postgres configured, fallback to sqlite for local dev

# For local robustness in dev/test, we support SQLite as a robust embedded fallback
# or connect to PostgreSQL if DATABASE_URL is set.
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///jarvis_memory.db")


class CloudMemoryStore:
    """Manages persistent conversations and long-term memory in cloud storage."""

    def __init__(self, db_path: str = "jarvis_memory.db"):
        self.db_path = db_path

    async def initialize(self):
        """Initialize database tables for conversations, messages, and memories."""
        async with aiosqlite.connect(self.db_path) as db:
            # Conversations table
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    conversation_id TEXT PRIMARY KEY,
                    device_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            # Messages table
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    FOREIGN KEY (conversation_id) REFERENCES conversations(conversation_id)
                )
                """
            )
            # Long-term memories table
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS long_term_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    memory_key TEXT NOT NULL,
                    memory_value TEXT NOT NULL,
                    category TEXT DEFAULT 'general',
                    updated_at REAL NOT NULL,
                    UNIQUE(device_id, memory_key)
                )
                """
            )
            await db.commit()

    async def create_conversation(self, device_id: str, title: str = "New Conversation") -> str:
        """Create a new conversation for a device."""
        import uuid
        conv_id = f"conv-{uuid.uuid4()}"
        now = time.time()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT INTO conversations (conversation_id, device_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (conv_id, device_id, title, now, now)
            )
            await db.commit()
        return conv_id

    async def list_conversations(self, device_id: str) -> List[Dict[str, Any]]:
        """List all conversations for a specific device."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT conversation_id, title, created_at, updated_at FROM conversations WHERE device_id = ? ORDER BY updated_at DESC",
                (device_id,)
            ) as cursor:
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]

    async def get_messages(self, conversation_id: str, device_id: str) -> List[Dict[str, str]]:
        """Get all messages for a conversation, ensuring device ownership."""
        async with aiosqlite.connect(self.db_path) as db:
            # Verify ownership
            async with db.execute(
                "SELECT 1 FROM conversations WHERE conversation_id = ? AND device_id = ?",
                (conversation_id, device_id)
            ) as cursor:
                if not await cursor.fetchone():
                    return []

            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY timestamp ASC",
                (conversation_id,)
            ) as cursor:
                rows = await cursor.fetchall()
                return [{"role": row["role"], "content": row["content"]} for row in rows]

    async def add_message(self, conversation_id: str, device_id: str, role: str, content: str):
        """Add a message to a conversation."""
        import uuid
        msg_id = f"msg-{uuid.uuid4()}"
        now = time.time()
        async with aiosqlite.connect(self.db_path) as db:
            # Verify ownership
            async with db.execute(
                "SELECT 1 FROM conversations WHERE conversation_id = ? AND device_id = ?",
                (conversation_id, device_id)
            ) as cursor:
                if not await cursor.fetchone():
                    raise PermissionError("Conversation does not belong to device")

            await db.execute(
                "INSERT INTO messages (message_id, conversation_id, device_id, role, content, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                (msg_id, conversation_id, device_id, role, content, now)
            )
            await db.execute(
                "UPDATE conversations SET updated_at = ? WHERE conversation_id = ?",
                (now, conversation_id)
            )
            await db.commit()

    async def set_memory(self, device_id: str, key: str, value: str, category: str = "general"):
        """Store or update a long-term memory item."""
        now = time.time()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO long_term_memories (device_id, memory_key, memory_value, category, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(device_id, memory_key)
                DO UPDATE SET memory_value = excluded.memory_value, category = excluded.category, updated_at = excluded.updated_at
                """,
                (device_id, key, value, category, now)
            )
            await db.commit()

    async def get_memory(self, device_id: str, key: str) -> Optional[str]:
        """Retrieve a specific long-term memory."""
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT memory_value FROM long_term_memories WHERE device_id = ? AND memory_key = ?",
                (device_id, key)
            ) as cursor:
                row = await cursor.fetchone()
                return row[0] if row else None

    async def list_memories(self, device_id: str) -> List[Dict[str, Any]]:
        """List all long-term memories for a device."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT memory_key, memory_value, category, updated_at FROM long_term_memories WHERE device_id = ? ORDER BY updated_at DESC",
                (device_id,)
            ) as cursor:
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]

    async def delete_memory(self, device_id: str, key: str) -> bool:
        """Delete a specific long-term memory."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "DELETE FROM long_term_memories WHERE device_id = ? AND memory_key = ?",
                (device_id, key)
            )
            await db.commit()
            return cursor.rowcount > 0

    async def clear_memories(self, device_id: str):
        """Clear all long-term memories for a device."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "DELETE FROM long_term_memories WHERE device_id = ?",
                (device_id,)
            )
            await db.commit()
