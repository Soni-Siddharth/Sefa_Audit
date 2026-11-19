import os
from dotenv import load_dotenv

load_dotenv()


class ModelFactory:
    @staticmethod
    def get_model(model_name: str, api_key: str = None):
        """
        Return an instantiated model by name.

        Supported values for model_name:
          "ollama"      — Ollama local/cloud (reads OLLAMA_* from .env)
          "llama3"      — Legacy LangChain Ollama wrapper (kept for backwards compat)
          "openai"      — OpenAI via LangChain ChatOpenAI
          "huggingface" — HuggingFace (Mistral) model
        """
        name = model_name.lower()

        if name == "ollama":
            from models.ollama_model import OllamaModel
            return OllamaModel()

        if name == "llama3":
            from models.llama3_model import LLaMA3Model
            return LLaMA3Model(model_name="llama3")

        if name == "openai":
            if not api_key:
                api_key = os.getenv("OPENAI_API_KEY")
            if not api_key:
                raise ValueError("OpenAI API key is required for the OpenAI model.")
            from models.openai_model import OpenAIModel
            return OpenAIModel(api_key=api_key)

        if name == "huggingface":
            if not api_key:
                api_key = os.getenv("HUGGINGFACE_API_KEY")
            if not api_key:
                raise ValueError("HuggingFace API key is required for the HuggingFace model.")
            from models.huggingface_model import HuggingfaceAIModel
            return HuggingfaceAIModel(api_key=api_key)

        raise ValueError(
            f"Model '{model_name}' is not recognised. "
            "Supported: 'ollama', 'llama3', 'openai', 'huggingface'."
        )
