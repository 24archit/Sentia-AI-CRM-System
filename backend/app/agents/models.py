"""Which model does which job, and what happens when a provider fails.

- main: chat, customer replies, documents (accuracy matters most)
- fast: ticket triage and short messages (high volume, low cost)
- vision: pages the local OCR could not read well
- fallback: used when the other two fail before answering, ideally another provider
"""

import logging
import os

from google.adk.models.base_llm import BaseLlm
from google.adk.models.google_llm import Gemini

from ..config import get_settings

log = logging.getLogger("sentia.models")
logging.getLogger("LiteLLM").setLevel(logging.WARNING)


def _openrouter(name: str, tier: str) -> dict:
    """Keep customer data out of training, and cost and quality within bounds."""
    s = get_settings()
    price_in, price_out = s.price(name)
    provider = {
        "data_collection": "deny",  # only hosts that do not keep or train on prompts
        "require_parameters": True,
        "quantizations": ["fp8", "fp16", "bf16", "fp32", "unknown"],  # 4-bit copies answer worse
    }
    if price_in:
        provider["max_price"] = {"prompt": price_in, "completion": price_out}
    reasoning = {"effort": "low"} if tier == "main" else {"enabled": False}
    return {"api_key": s.openrouter_api_key or None,
            "extra_body": {"provider": provider, "reasoning": reasoning}}  # fmt: skip


def _build(name: str, tier: str) -> BaseLlm:
    s = get_settings()
    if name.startswith("gemini"):
        os.environ.setdefault("GOOGLE_API_KEY", s.google_api_key)
        return Gemini(model=name)
    from google.adk.models.lite_llm import LiteLlm

    # LiteLLM reads each provider's usual variable, such as OPENAI_API_KEY.
    extra = {}
    if name.startswith("openrouter/"):
        extra = _openrouter(name, tier)
    elif name.startswith("ollama"):
        extra = {"num_ctx": s.ollama_context}
        if tier != "main":  # with tools, small models that may not think do it out loud instead
            extra["think"] = False
    return LiteLlm(model=name, timeout=s.llm_timeout_seconds, num_retries=2,
                   max_tokens=s.llm_max_output_tokens, **extra)  # fmt: skip


class WithFallback(BaseLlm):
    """Tries the next model only if nothing has been shown to the person yet."""

    chain: list[BaseLlm]

    @property
    def capabilities(self):
        return self.chain[0].capabilities

    async def generate_content_async(self, llm_request, stream=False):
        for n, llm in enumerate(self.chain):
            last, started = n == len(self.chain) - 1, False
            request = llm_request.model_copy(deep=False)
            request.model = llm.model
            try:
                async for response in llm.generate_content_async(request, stream=stream):
                    if response.error_code and not response.content and not started and not last:
                        raise RuntimeError(f"{response.error_code}: {response.error_message}")
                    started = True
                    self.model = llm.model  # so the cost is counted for the model that answered
                    yield response
                return
            except Exception as exc:
                if last or started:
                    raise
                log.warning("%s failed (%s); using %s", llm.model, type(exc).__name__, self.chain[n + 1].model)


def build(tier: str) -> BaseLlm:
    s = get_settings()
    if tier == "vision":
        return _build(s.ocr_model, tier)
    first = (s.llm_fast_model or s.llm_model) if tier == "fast" else s.llm_model
    names = list(dict.fromkeys(n for n in (first, s.llm_model, s.llm_fallback_model) if n))
    chain = [_build(n, tier) for n in names]
    return chain[0] if len(chain) == 1 else WithFallback(model=names[0], chain=chain)
