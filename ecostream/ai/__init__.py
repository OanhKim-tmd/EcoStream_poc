"""Optional AI layer: extraction drafts, normalisation, audit explanations and report narrative.

Hard rules (see TAI_LIEU_TICH_HOP_AI_WEB.md):
- AI proposes, the user approves, Python calculates. No module here multiplies by an
  emission factor or invents quantities.
- Every entry point degrades gracefully: when AI is disabled, out of quota or failing,
  callers receive ``AIUnavailable`` and continue with the deterministic workflow.
"""

from ecostream.ai.config import AIConfig, get_config
from ecostream.ai.provider import AIProvider, AIUnavailable, get_provider

__all__ = ["AIConfig", "AIProvider", "AIUnavailable", "get_config", "get_provider"]
