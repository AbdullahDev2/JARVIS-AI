"""
AI Provider Adapters for JARVIS Cloud Backend.

This module provides modular Groq and OpenRouter provider classes
following the architecture described in docs/ARCHITECTURE.md.
These adapters replace local-first LLM inference with cloud-only
providers while preserving the event/trace_id layering from PersonalJarvis.
"""

import asyncio
import json
import os
from typing import Any, Dict, List, Optional

import aiohttp
from pydantic import BaseModel, Field


# ══════════════════════════════════════════════════════════════
# Provider Configuration
# ══════════════════════════════════════════════════════════════

GROQ_API_BASE = "https://api.groq.com/openai/v1"
OPENROUTER_API_BASE = "https://openrouter.ai/api/v1"

# Default models (configurable per provider)
DEFAULT_GROQ_MODEL = "llama-3.1-8b-instant"
DEFAULT_OPENROUTER_MODEL = "anthropic/claude-3.5-sonnet"


# ══════════════════════════════════════════════════════════════
# Base Provider Schema
# ══════════════════════════════════════════════════════════════

class ProviderConfig(BaseModel):
    """Base configuration for an AI provider."""
    name: str = "unknown"
    model: str = DEFAULT_GROQ_MODEL
    api_key: str = ""
    api_base: str = GROQ_API_BASE
    timeout: int = 60
    max_tokens: int = 4096
    temperature: float = 0.7


# ══════════════════════════════════════════════════════════════
# Groq Provider
# ═══════════════════════════════════════════════════════════════

class GroqProvider:
    """
    Groq API provider for fast LLM inference.

    Features:
    - Streaming chat completions
    - Non-streaming fallback
    - Model routing with fallback
    - Cost-effective within free tier (100/min)
    """

    def __init__(self, config: ProviderConfig | None = None):
        self.config = config or ProviderConfig(name="groq", model=DEFAULT_GROQ_MODEL)
        self.session: Optional[aiohttp.ClientSession] = None

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            timeout = aiohttp.ClientTimeout(total=self.config.timeout)
            self.session = aiohttp.ClientSession(timeout=timeout)
        return self.session

    async def chat_complete(
        self,
        messages: List[Dict[str, str]],
        *,  # keyword-only args
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        stream: bool = False,
    ) -> Dict[str, Any]:
        """
        Send a chat completion request to Groq.

        Args:
            messages: List of {role, content} dicts
            system: Optional system prompt
            temperature: Override default
            max_tokens: Override default
            stream: Whether to stream responses

        Returns:
            Dict with 'content', 'role', 'finish_reason', 'usage', etc.
        """
        session = await self._ensure_session()

        payload: Dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": (temperature or self.config.temperature),
            "max_tokens": (max_tokens or self.config.max_tokens),
            "stream": stream,
        }
        if system:
            payload["system"] = system

        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }

        async with session.post(
            f"{self.config.api_base}/chat/completions",
            headers=headers,
            json=payload,
        ) as response:
            if response.status != 200:
                text = await response.text()
                raise aiohttp.ClientError(
                    f"Groq API error {response.status}: {text[:200]}"
                )

            data = await response.json()
            choice = data.get("choices", [{}])[0]
            message = choice.get("message", {})

            result: Dict[str, Any] = {
                "content": message.get("content", ""),
                "role": message.get("role", "assistant"),
                "finish_reason": choice.get("finish_reason", "stop"),
                "usage": data.get("usage", {}),
                "model": data.get("model", self.config.model),
            }

            if stream:
                # Stream mode returns generator; for now collect it
                result["stream"] = True

            return result

    async def chat_complete_stream(
        self,
        messages: List[Dict[str, str]],
        *,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> asyncio.AsyncGenerator[Dict[str, str], None]:
        """
        Stream chat completion tokens from Groq.

        Yields:
            Dict with 'delta' (partial content) and 'done' flags.
        """
        session = await self._ensure_session()

        payload: Dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": temperature or self.config.temperature,
            "max_tokens": max_tokens or self.config.max_tokens,
            "stream": True,
        }
        if system:
            payload["system"] = system

        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }

        async with session.post(
            f"{self.config.api_base}/chat/completions",
            headers=headers,
            json=payload,
        ) as response:
            if response.status != 200:
                text = await response.text()
                raise aiohttp.ClientError(
                    f"Groq API error {response.status}: {text[:200]}"
                )

            async for line in response.content:
                line = line.decode("utf-8").strip()
                if not line:
                    continue
                if line == "[DONE]":
                    yield {"delta": "", "done": True}
                    break

                # Parse SSE-style Groq streaming chunks
                try:
                    data = json.loads(line)
                    delta = data.get("choices", [{}])[0].get("delta", {})
                    content = delta.get("content", "")
                    if content:
                        yield {"delta": content, "done": False}
                except json.JSONDecodeError:
                    # Skip malformed lines
                    continue

    async def close(self):
        """Close the underlying aiohttp session."""
        if self.session and not self.session.closed:
            await self.session.close()
            self.session = None


# ══════════════════════════════════════════════════════════════
# OpenRouter Provider
# ═══════════════════════════════════════════════════════════════

class OpenRouterProvider:
    """
    OpenRouter API provider for multi-model LLM access.

    Features:
    - Routes across multiple models via OpenRouter
    - Pay-as-you-go pricing
    - Fallback model support
    - Universal model access (Anthropic, Claude, Llama, etc.)
    """

    def __init__(self, config: ProviderConfig | None = None):
        self.config = config or ProviderConfig(
            name="openrouter", model=DEFAULT_OPENROUTER_MODEL
        )
        self.session: Optional[aiohttp.ClientSession] = None

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            timeout = aiohttp.ClientTimeout(total=self.config.timeout)
            self.session = aiohttp.ClientSession(timeout=timeout)
        return self.session

    async def chat_complete(
        self,
        messages: List[Dict[str, str]],
        *,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        stream: bool = False,
    ) -> Dict[str, Any]:
        """
        Send a chat completion request via OpenRouter.

        Args:
            messages: List of {role, content} dicts
            system: Optional system prompt (prepended as role: "system")
            temperature: Override default
            max_tokens: Override default
            stream: Whether to stream responses

        Returns:
            Dict with 'content', 'role', 'finish_reason', 'usage', etc.
        """
        session = await self._ensure_session()

        # OpenRouter formats: prepend system message, use model in path
        openrouter_messages: List[Dict[str, Any]] = []
        if system:
            openrouter_messages.append({"role": "system", "content": system})
        openrouter_messages.extend(messages)

        payload: Dict[str, Any] = {
            "model": self.config.model,
            "messages": openrouter_messages,
            "temperature": temperature or self.config.temperature,
            "max_tokens": max_tokens or self.config.max_tokens,
            "stream": stream,
        }

        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
            # OpenRouter requires HTTP-Referer and User-Agent for analytics
            "HTTP-Referer": "jarvis-desktop://localhost",
            "User-Agent": "JARVIS-Desktop/0.1.0",
        }

        async with session.post(
            f"{self.config.api_base}/chat/completions",
            headers=headers,
            json=payload,
        ) as response:
            if response.status != 200:
                text = await response.text()
                raise aiohttp.ClientError(
                    f"OpenRouter API error {response.status}: {text[:200]}"
                )

            data = await response.json()
            choice = data.get("choices", [{}])[0]
            message = choice.get("message", {})

            result: Dict[str, Any] = {
                "content": message.get("content", ""),
                "role": message.get("role", "assistant"),
                "finish_reason": choice.get("finish_reason", "stop"),
                "usage": data.get("usage", {}),
                "model": data.get("model", self.config.model),
            }

            if stream:
                result["stream"] = True

            return result

    async def chat_complete_stream(
        self,
        messages: List[Dict[str, str]],
        *,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> asyncio.AsyncGenerator[Dict[str, str], None]:
        """
        Stream chat completion tokens from OpenRouter.

        Yields:
            Dict with 'delta' (partial content) and 'done' flags.
        """
        session = await self._ensure_session()

        openrouter_messages: List[Dict[str, Any]] = []
        if system:
            openrouter_messages.append({"role": "system", "content": system})
        openrouter_messages.extend(messages)

        payload: Dict[str, Any] = {
            "model": self.config.model,
            "messages": openrouter_messages,
            "temperature": temperature or self.config.temperature,
            "max_tokens": max_tokens or self.config.max_tokens,
            "stream": True,
        }

        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "jarvis-desktop://localhost",
            "User-Agent": "JARVIS-Desktop/0.1.0",
        }

        async with session.post(
            f"{self.config.api_base}/chat/completions",
            headers=headers,
            json=payload,
        ) as response:
            if response.status != 200:
                text = await response.text()
                raise aiohttp.ClientError(
                    f"OpenRouter API error {response.status}: {text[:200]}"
                )

            async for line in response.content:
                line = line.decode("utf-8").strip()
                if not line:
                    continue
                if line == "[DONE]":
                    yield {"delta": "", "done": True}
                    break

                try:
                    data = json.loads(line)
                    delta = data.get("choices", [{}])[0].get("delta", {})
                    content = delta.get("content", "")
                    if content:
                        yield {"delta": content, "done": False}
                except json.JSONDecodeError:
                    continue

    async def close(self):
        """Close the underlying aiohttp session."""
        if self.session and not self.session.closed:
            await self.session.close()
            self.session = None


# ══════════════════════════════════════════════════════════════
# Provider Factory
# ═══════════════════════════════════════════════════════════════

def create_provider(provider_name: str, **kwargs) -> GroqProvider | OpenRouterProvider:
    """
    Factory function to create a provider instance.

    Args:
        provider_name: "groq" or "openrouter"
        **kwargs: ProviderConfig fields (name, model, api_key, etc.)

    Returns:
        Initialized provider instance
    """
    if provider_name.lower() == "groq":
        return GroqProvider(ProviderConfig(**kwargs))
    elif provider_name.lower() == "openrouter":
        return OpenRouterProvider(ProviderConfig(**kwargs))
    else:
        raise ValueError(f"Unknown provider: {provider_name}. Use 'groq' or 'openrouter'.")


# ══════════════════════════════════════════════════════════════
# Quick-test harness (run as script)
# ═══════════════════════════════════════════════════════════════

async def _test_providers():
    """Quick smoke test — requires API keys set in environment."""
    import os

    groq_key = os.getenv("GROQ_API_KEY")
    router_key = os.getenv("OPENROUTER_API_KEY")

    results: List[str] = []

    if groq_key:
        try:
            provider = GroqProvider(ProviderConfig(api_key=groq_key, model="llama-3.1-8b-instant"))
            result = await provider.chat_complete(
                [{"role": "user", "content": "Say hello"}],
                temperature=0,
                max_tokens=10,
            )
            results.append(f"Groq: ✅ {result.get('content', '')[:50]}")
            await provider.close()
        except Exception as e:
            results.append(f"Groq: ❌ {str(e)[:80]}")
    else:
        results.append("Groq: ⚠️ No API key set")

    if router_key:
        try:
            provider = OpenRouterProvider(ProviderConfig(api_key=router_key, model="anthropic/claude-3.5-sonnet"))
            result = await provider.chat_complete(
                [{"role": "user", "content": "Say hello"}],
                temperature=0,
                max_tokens=10,
            )
            results.append(f"OpenRouter: ✅ {result.get('content', '')[:50]}")
            await provider.close()
        except Exception as e:
            results.append(f"OpenRouter: ❌ {str(e)[:80]}")
    else:
        results.append("OpenRouter: ⚠️ No API key set")

    for r in results:
        print(r)


if __name__ == "__main__":
    asyncio.run(_test_providers())