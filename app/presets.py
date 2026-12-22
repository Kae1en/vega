"""Channel templates shown in the "Add channel" form.

Most presets speak the OpenAI-compatible wire format (/chat/completions, /embeddings,
/models). Anthropic and Gemini also have native protocol presets that call their
Messages / generateContent APIs directly. Base URLs are the providers' documented
endpoints; use "Fetch models" / "Test" on a real key to confirm.
"""

from __future__ import annotations

PROVIDER_PRESETS: list[dict[str, str]] = [
    {"id": "openai", "name": "OpenAI", "protocol": "openai", "base_url": "https://api.openai.com/v1"},
    {"id": "anthropic", "name": "Anthropic (native)", "protocol": "anthropic", "base_url": "https://api.anthropic.com/v1"},
    {"id": "gemini-native", "name": "Google Gemini (native)", "protocol": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta"},
    {"id": "openrouter", "name": "OpenRouter", "protocol": "openai", "base_url": "https://openrouter.ai/api/v1"},
    {"id": "deepseek", "name": "DeepSeek", "protocol": "openai", "base_url": "https://api.deepseek.com/v1"},
    {"id": "groq", "name": "Groq", "protocol": "openai", "base_url": "https://api.groq.com/openai/v1"},
    {"id": "together", "name": "Together AI", "protocol": "openai", "base_url": "https://api.together.xyz/v1"},
    {"id": "mistral", "name": "Mistral", "protocol": "openai", "base_url": "https://api.mistral.ai/v1"},
    {"id": "xai", "name": "xAI", "protocol": "openai", "base_url": "https://api.x.ai/v1"},
    {"id": "fireworks", "name": "Fireworks AI", "protocol": "openai", "base_url": "https://api.fireworks.ai/inference/v1"},
    {
        "id": "gemini",
        "name": "Google Gemini (OpenAI-compatible)",
        "protocol": "openai",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
    },
    {"id": "moonshot", "name": "Moonshot", "protocol": "openai", "base_url": "https://api.moonshot.cn/v1"},
    {"id": "siliconflow", "name": "SiliconFlow", "protocol": "openai", "base_url": "https://api.siliconflow.cn/v1"},
    {"id": "ollama", "name": "Ollama (local)", "protocol": "openai", "base_url": "http://localhost:11434/v1"},
    {"id": "lmstudio", "name": "LM Studio (local)", "protocol": "openai", "base_url": "http://localhost:1234/v1"},
    {"id": "vllm", "name": "vLLM (local)", "protocol": "openai", "base_url": "http://localhost:8000/v1"},
    {"id": "custom", "name": "Custom endpoint", "protocol": "openai", "base_url": ""},
]
