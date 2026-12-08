"""
LLM provider for all agents.

Today: Groq (hosted). AWS Bedrock is added as a second provider in Phase 4,
selected with LLM_PROVIDER, so no agent code has to change.

.env:
    LLM_PROVIDER=groq
    GROQ_API_KEY=...
    GROQ_MODEL=openai/gpt-oss-20b     # see: python scripts/list_groq_models.py
"""
import os

from dotenv import load_dotenv

load_dotenv()

DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"
SUPPORTED_PROVIDERS = ("groq",)          # "bedrock" comes in Phase 4


def get_model_info() -> dict:
    """Which provider/model the agents use. Also used for trace metadata."""
    provider = os.getenv("LLM_PROVIDER", "groq").lower()
    if provider not in SUPPORTED_PROVIDERS:
        raise ValueError(f"LLM_PROVIDER={provider!r} is not supported "
                         f"(use one of: {', '.join(SUPPORTED_PROVIDERS)})")
    return {"provider": "groq", "model": os.getenv("GROQ_MODEL", DEFAULT_GROQ_MODEL)}


def get_llm():
    info = get_model_info()
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set in .env")
    from langchain_groq import ChatGroq
    print(f"Using Groq API ({info['model']})")
    # max_retries: Groq's free tier sometimes answers 429 (rate limit);
    # the client then waits and tries again instead of failing at once.
    return ChatGroq(model=info["model"], temperature=0, api_key=api_key, max_retries=3)