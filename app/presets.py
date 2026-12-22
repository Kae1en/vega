"""Channel templates shown in the "Add channel" form.

Every preset speaks the OpenAI wire format (/chat/completions, /embeddings, /models).
Base URLs are the providers' documented OpenAI-compatible endpoints; they were not
probed from the build sandbox, so use "Fetch models" / "Test" on a real key to confirm.
"""

from __future__ import annotations

PROVIDER_PRESETS: list[dict[str, str]] = [
    {"id": "openai", "name": "OpenAI", "base_url": "https://api.openai.com/v1"},
    {"id": "openrouter", "name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1"},
    {"id": "deepseek", "name": "DeepSeek", "base_url": "https://api.deepseek.com/v1"},
    {"id": "groq", "name": "Groq", "base_url": "https://api.groq.com/openai/v1"},
    {"id": "together", "name": "Together AI", "base_url": "https://api.together.xyz/v1"},
    {"id": "mistral", "name": "Mistral", "base_url": "https://api.mistral.ai/v1"},
    {"id": "xai", "name": "xAI", "base_url": "https://api.x.ai/v1"},
    {"id": "fireworks", "name": "Fireworks AI", "base_url": "https://api.fireworks.ai/inference/v1"},
    {
        "id": "gemini",
        "name": "Google Gemini (OpenAI-compatible)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
    },
    {"id": "moonshot", "name": "Moonshot", "base_url": "https://api.moonshot.cn/v1"},
    {"id": "siliconflow", "name": "SiliconFlow", "base_url": "https://api.siliconflow.cn/v1"},
    {"id": "ollama", "name": "Ollama (local)", "base_url": "http://localhost:11434/v1"},
    {"id": "lmstudio", "name": "LM Studio (local)", "base_url": "http://localhost:1234/v1"},
    {"id": "vllm", "name": "vLLM (local)", "base_url": "http://localhost:8000/v1"},
    {"id": "custom", "name": "Custom OpenAI-compatible", "base_url": ""},
]
