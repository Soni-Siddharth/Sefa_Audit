import os
from dotenv import load_dotenv
from openai import OpenAI
from models.base_model import BaseModel
from utils.logger import log_info, log_error

load_dotenv()


class OllamaModel(BaseModel):
    """
    Ollama LLM client using the OpenAI-compatible /v1 API.

    Reads from .env:
      OLLAMA_USE_CLOUD    — "true" → use cloud URL + cloud model
      OLLAMA_URL          — base URL (cloud or local)
      OLLAMA_CLOUD_MODEL  — model name when cloud is enabled
      OLLAMA_MODEL        — model name for local
      OLLAMA_API_KEY      — bearer token (required for cloud; "ollama" for local)
    """

    def __init__(
        self,
        model_name: str = None,
        base_url: str = None,
        api_key: str = None,
    ):
        use_cloud = os.getenv("OLLAMA_USE_CLOUD", "false").lower() == "true"

        if model_name is None:
            model_name = (
                os.getenv("OLLAMA_CLOUD_MODEL")
                if use_cloud
                else os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct")
            )

        if base_url is None:
            base_url = os.getenv("OLLAMA_URL", "http://localhost:11434")

        # Ollama exposes an OpenAI-compatible endpoint at <base>/v1
        if not base_url.rstrip("/").endswith("/v1"):
            base_url = base_url.rstrip("/") + "/v1"

        self.model_name = model_name
        self.api_key = api_key or os.getenv("OLLAMA_API_KEY", "ollama")
        self.client = OpenAI(base_url=base_url, api_key=self.api_key)

        log_info(f"[OllamaModel] Initialized — model={self.model_name}, url={base_url}, cloud={use_cloud}")

    # ── BaseModel interface ────────────────────────────────────────────────────

    def predict(self, prompt: str) -> str:
        log_info(f"[OllamaModel] predict() — model={self.model_name}")
        try:
            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
            )
            result = response.choices[0].message.content
            log_info("[OllamaModel] predict() — response received.")
            return result
        except Exception as exc:
            log_error(f"[OllamaModel] predict() failed: {exc}")
            raise

    # ── Extended helpers ───────────────────────────────────────────────────────

    def predict_json(self, prompt: str) -> str:
        """Request structured JSON output. Falls back to plain predict if unsupported."""
        log_info(f"[OllamaModel] predict_json() — model={self.model_name}")
        try:
            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                response_format={"type": "json_object"},
            )
            result = response.choices[0].message.content
            log_info("[OllamaModel] predict_json() — JSON response received.")
            return result
        except Exception:
            log_error("[OllamaModel] JSON mode not supported, falling back to predict().")
            return self.predict(prompt)

    def chat(self, messages: list[dict], temperature: float = 0) -> str:
        """Multi-turn chat interface for richer agent interactions."""
        log_info(f"[OllamaModel] chat() — {len(messages)} message(s), model={self.model_name}")
        try:
            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=messages,
                temperature=temperature,
            )
            return response.choices[0].message.content
        except Exception as exc:
            log_error(f"[OllamaModel] chat() failed: {exc}")
            raise
