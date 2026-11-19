import os
import requests
from pathlib import Path

# ------------------------------------------------------------------
# Load .env manually
# ------------------------------------------------------------------

def _load_env() -> None:
    env_path = Path(__file__).resolve().parent / ".env"

    if not env_path.exists():
        return

    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()

            if not line or line.startswith("#") or "=" not in line:
                continue

            key, _, value = line.partition("=")

            key = key.strip()
            value = value.strip().strip("\"'")

            if key and key not in os.environ:
                os.environ[key] = value


_load_env()

# ------------------------------------------------------------------
# Configuration
# ------------------------------------------------------------------

USE_CLOUD = os.getenv("OLLAMA_USE_CLOUD", "true").lower() == "true"

OLLAMA_API_KEY = os.getenv("OLLAMA_API_KEY", "")

CLOUD_MODEL = os.getenv(
    "OLLAMA_CLOUD_MODEL",
    "gpt-oss:120b",
)

LOCAL_MODEL = os.getenv(
    "OLLAMA_LOCAL_MODEL",
    "llama3.1:8b",
)

CLOUD_ENDPOINT = "https://ollama.com/v1/chat/completions"

LOCAL_ENDPOINT = "http://127.0.0.1:11434/api/generate"

REQUEST_TIMEOUT = int(
    os.getenv("OLLAMA_TIMEOUT", "300")
)

# ------------------------------------------------------------------
# Public API
# ------------------------------------------------------------------

def ollama_chat(
    prompt: str,
    model: str | None = None,
    temperature: float = 0.3,
    max_tokens: int = 1024,
) -> str:
    """
    Send a prompt to either Ollama Cloud or Local Ollama.
    """

    if USE_CLOUD:
        return _cloud_chat(
            prompt=prompt,
            model=model or CLOUD_MODEL,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    return _local_chat(
        prompt=prompt,
        model=model or LOCAL_MODEL,
        temperature=temperature,
        max_tokens=max_tokens,
    )


# ------------------------------------------------------------------
# Cloud Mode
# ------------------------------------------------------------------

def _cloud_chat(
    prompt: str,
    model: str,
    temperature: float,
    max_tokens: int,
) -> str:

    if not OLLAMA_API_KEY:
        raise RuntimeError(
            "OLLAMA_API_KEY is missing in .env"
        )

    headers = {
        "Authorization": f"Bearer {OLLAMA_API_KEY}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": prompt,
            }
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }

    try:
        response = requests.post(
            CLOUD_ENDPOINT,
            headers=headers,
            json=payload,
            timeout=REQUEST_TIMEOUT,
        )

        if response.status_code != 200:
            raise RuntimeError(
                f"HTTP {response.status_code}\n"
                f"{response.text}"
            )

        data = response.json()

        return (
            data["choices"][0]["message"]["content"]
        )

    except Exception as exc:
        raise RuntimeError(
            f"Ollama Cloud Error: {exc}"
        ) from exc


# ------------------------------------------------------------------
# Local Mode
# ------------------------------------------------------------------

def _local_chat(
    prompt: str,
    model: str,
    temperature: float,
    max_tokens: int,
) -> str:

    payload = {
        "model": model,
        "prompt": prompt,
        "temperature": temperature,
        "num_predict": max_tokens,
        "stream": False,
    }

    try:
        response = requests.post(
            LOCAL_ENDPOINT,
            json=payload,
            timeout=REQUEST_TIMEOUT,
        )

        response.raise_for_status()

        return response.json().get(
            "response",
            "",
        )

    except Exception as exc:
        raise RuntimeError(
            f"Ollama Local Error: {exc}"
        ) from exc


# ------------------------------------------------------------------
# Test
# ------------------------------------------------------------------

if __name__ == "__main__":

    print(
        f"Mode     : {'CLOUD' if USE_CLOUD else 'LOCAL'}"
    )
    print(
        f"Model    : {CLOUD_MODEL if USE_CLOUD else LOCAL_MODEL}"
    )
    print(
        f"API Key  : {'SET ✓' if OLLAMA_API_KEY else 'MISSING ✗'}"
    )
    print(
        f"Endpoint : {CLOUD_ENDPOINT if USE_CLOUD else LOCAL_ENDPOINT}"
    )

    print()

    try:
        result = ollama_chat(
            'Reply with exactly this JSON: {"action":"noop","input":{},"thought":"test ok"}'
        )

        print("\nResponse:\n")
        print(result)

    except Exception as e:
        print("\nERROR:\n")
        print(str(e))