import os
from dotenv import load_dotenv

load_dotenv()

# ── Paths ──────────────────────────────────────────────────────────────────────
INPUT_FOLDER = os.path.join("data", "input")
OUTPUT_FOLDER = os.path.join("data", "output")
ALLOWED_EXTENSIONS = [".xlsx", ".xls"]

# ── OpenAI ─────────────────────────────────────────────────────────────────────
OPENAI_API_KEY = os.getenv(
    "OPENAI_API_KEY",
    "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",
)

# ── Legacy ─────────────────────────────────────────────────────────────────────
LLAMA3_API_KEY = os.getenv("LLAMA3_API_KEY", "")

# ── Ollama ─────────────────────────────────────────────────────────────────────
OLLAMA_USE_CLOUD: bool = os.getenv("OLLAMA_USE_CLOUD", "false").lower() == "true"
OLLAMA_URL: str = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_API_KEY: str = os.getenv("OLLAMA_API_KEY", "ollama")
OLLAMA_MODEL: str = os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct")
OLLAMA_CLOUD_MODEL: str = os.getenv("OLLAMA_CLOUD_MODEL", "gpt-oss:120b-cloud")

# Resolved model name — harness uses this directly
OLLAMA_ACTIVE_MODEL: str = OLLAMA_CLOUD_MODEL if OLLAMA_USE_CLOUD else OLLAMA_MODEL

# ── Google / Gemini ────────────────────────────────────────────────────────────
GOOGLE_API_KEY: str = os.getenv("GOOGLE_API_KEY", "")

# ── Mistral ────────────────────────────────────────────────────────────────────
MISTRAL_API_KEY: str = os.getenv("MISTRAL_API_KEY", "")

# ── HuggingFace ────────────────────────────────────────────────────────────────
HUGGINGFACE_API_KEY: str = os.getenv("HUGGINGFACE_API_KEY", "")
