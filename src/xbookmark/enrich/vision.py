from __future__ import annotations

import base64
import mimetypes
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx


class VisionProvider(Protocol):
    name: str
    model: str

    def describe(self, path: Path) -> str: ...


@dataclass(frozen=True)
class VisionResult:
    text: str
    provider: str
    model: str
    input_sha256: str


class VisionProcessor:
    def __init__(self, provider: VisionProvider, *, allowed: bool) -> None:
        self.provider = provider
        self.allowed = allowed

    def process(self, path: Path, *, sha256: str) -> VisionResult:
        if not self.allowed:
            raise PermissionError("external vision must be explicitly enabled in configuration")
        text = self.provider.describe(path).strip()
        return VisionResult(
            text=text,
            provider=self.provider.name,
            model=self.provider.model,
            input_sha256=sha256,
        )


class OpenAIVisionProvider:
    name = "openai"

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("OpenAI API key is required")
        self.api_key = api_key
        self.model = model
        self.client = client or httpx.Client(
            base_url="https://api.openai.com",
            timeout=60.0,
        )

    def describe(self, path: Path) -> str:
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        response = self.client.post(
            "/v1/responses",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.model,
                "store": False,
                "max_output_tokens": 400,
                "input": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "input_text",
                                "text": (
                                    "Describe this bookmarked image factually for later semantic "
                                    "search. Include visible text, diagrams, UI labels, objects, "
                                    "and relationships. Do not speculate beyond the image."
                                ),
                            },
                            {
                                "type": "input_image",
                                "image_url": f"data:{mime};base64,{encoded}",
                            },
                        ],
                    }
                ],
            },
        )
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload.get("output_text"), str):
            return str(payload["output_text"])
        parts: list[str] = []
        for item in payload.get("output", []):
            if not isinstance(item, dict):
                continue
            for content in item.get("content", []):
                if (
                    isinstance(content, dict)
                    and content.get("type") == "output_text"
                    and isinstance(content.get("text"), str)
                ):
                    parts.append(content["text"])
        if not parts:
            raise RuntimeError("vision provider returned no output text")
        return "\n".join(parts)


def build_vision_processor(settings: object) -> VisionProcessor | None:
    if not bool(getattr(settings, "allow_external_vision", False)):
        return None

    provider_name = str(getattr(settings, "vision_provider", "openai") or "openai").lower()
    if provider_name != "openai":
        raise ValueError(f"unsupported vision provider: {provider_name}")

    api_key = os.getenv("XBOOKMARK_VISION_API_KEY") or os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError(
            "OpenAI vision API key is required; set XBOOKMARK_VISION_API_KEY or OPENAI_API_KEY"
        )

    model = str(getattr(settings, "vision_model", "gpt-5.6-luna") or "gpt-5.6-luna")
    return VisionProcessor(OpenAIVisionProvider(api_key, model), allowed=True)
