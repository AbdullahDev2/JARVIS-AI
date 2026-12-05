import os
import asyncio
from typing import Optional
import aiohttp

# Configure using existing Groq API key
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_WHISPER_URL = "https://api.groq.com/openai/v1/audio/transcriptions"

# For TTS, use a compatible provider like OpenRouter or ElevenLabs
# Placeholder - implement actual TTS provider integration
TTS_PROVIDER = "openrouter"
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")

async def transcribe_audio(audio_bytes: bytes) -> str:
    """Transcribe audio bytes using Groq Whisper API."""
    if not GROQ_API_KEY:
        raise ValueError("GROQ_API_KEY environment variable not set")

    async with aiohttp.ClientSession() as session:
        headers = {
            "Authorization": f"Bearer {GROQ_API_KEY}",
        }
        files = {
            "file": ("audio.webm", audio_bytes),
            "model": "whisper-large-v3",
            "response_format": "json",
        }
        async with session.post(
            GROQ_WHISPER_URL,
            headers=headers,
            data=files
        ) as response:
            if response.status != 200:
                text = await response.text()
                raise RuntimeError(f"Groq Whisper error {response.status}: {text[:200]}")
            data = await response.json()
            return data.get("text", "")

async def text_to_speech(text: str) -> bytes:
    """Convert text to speech using cloud TTS provider."""
    if TTS_PROVIDER == "openrouter":
        return await _openrouter_tts(text)
    else:
        raise NotImplementedError(f"TTS provider {TTS_PROVIDER} not implemented")

async def _openrouter_tts(text: str) -> bytes:
    """Use OpenRouter's TTS API."""
    if not OPENROUTER_API_KEY:
        raise ValueError("OPENROUTER_API_KEY environment variable not set")
    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": "openrouter/google-cloud-text-to-speech",
        "input": text,
        "voice": "en-US-Standard-C",
        "audio_format": "mp3"
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(
            "https://openrouter.ai/api/v1/audio/speech",
            headers=headers,
            json=payload
        ) as response:
            if response.status != 200:
                text = await response.text()
                raise RuntimeError(f"OpenRouter TTS error {response.status}: {text[:200]}")
            return await response.read()
