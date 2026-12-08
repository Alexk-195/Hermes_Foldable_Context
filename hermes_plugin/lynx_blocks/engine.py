# @file_purpose Minimal LynxBlocksEngine: a ContextEngine that delegates everything to the base defaults (skeleton of ticket 1011)
# @keywords LynxBlocksEngine ContextEngine lynx_blocks skeleton clone_for_agent engine name
"""Minimal context engine; real behaviour follows in tickets 1015-1017."""
from typing import Any, Dict, List, Optional

from agent.context_engine import ContextEngine


class LynxBlocksEngine(ContextEngine):
    """Skeleton engine: tracks usage, never compresses, exposes no tools."""

    @property
    def name(self) -> str:
        return "lynx_blocks"

    def update_from_response(self, usage: Dict[str, Any]) -> None:
        self.last_prompt_tokens = usage.get("prompt_tokens", 0)
        self.last_completion_tokens = usage.get("completion_tokens", 0)
        self.last_total_tokens = usage.get("total_tokens", 0)

    def should_compress(self, prompt_tokens: Optional[int] = None) -> bool:
        return False

    def compress(self, messages: List[Dict[str, Any]], current_tokens: Optional[int] = None,
                 focus_topic: Optional[str] = None, force: bool = False,
                 memory_context: str = "") -> List[Dict[str, Any]]:
        return messages

    def update_model(self, model, context_length, base_url="", api_key="", provider="", api_mode=""):
        self.context_length = context_length
        self.threshold_tokens = int(context_length * 0.90)
