"""Provider seam: resolves chat-import providers for a given export path.

The real provider registry (zara.chat_import.providers) is imported lazily
so the entrypoint constructs cleanly in environments where Zara's chat
import surface does not exist yet; tests inject fakes instead.
"""

from __future__ import annotations

from typing import Any, List, Optional, Tuple


class ProviderRegistry:
    """Duck-typed provider registry with a lazy real-Zara default."""

    def __init__(self, providers: Optional[List[Any]] = None) -> None:
        self._providers = providers

    def providers(self) -> List[Any]:
        if self._providers is None:
            self._providers = _load_real_providers()
        return list(self._providers)

    def by_id(self, provider_id: str) -> Any:
        for provider in self.providers():
            if provider.provider_id == provider_id:
                return provider
        raise LookupError(f"no chat-import provider named {provider_id!r}")

    def detect(self, path: str, provider: str = "auto") -> Tuple[Any, float]:
        if provider != "auto":
            chosen = self.by_id(provider)
            confidence = float(chosen.detect(path))
            if confidence <= 0.0:
                raise LookupError(
                    f"provider {provider!r} does not recognize {path!r}"
                )
            return chosen, confidence
        best: Optional[Any] = None
        best_confidence = 0.0
        for candidate in self.providers():
            confidence = float(candidate.detect(path))
            if confidence > best_confidence:
                best, best_confidence = candidate, confidence
        if best is None or best_confidence <= 0.0:
            raise LookupError(
                f"no chat-import provider recognizes {path!r}; pass provider "
                f"explicitly to force one"
            )
        return best, best_confidence


def _load_real_providers() -> List[Any]:
    from zara.chat_import.providers import (
        ChatGPTProvider,
        ClaudeProvider,
        DiscordProvider,
        OpenCodeProvider,
    )

    return [
        ChatGPTProvider(),
        ClaudeProvider(),
        DiscordProvider(),
        OpenCodeProvider(),
    ]
