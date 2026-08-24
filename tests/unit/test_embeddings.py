import pytest

from xbookmark.index.embeddings import FastEmbedProvider, OptionalFeatureUnavailable


def test_fastembed_provider_reports_missing_optional_dependency() -> None:
    provider = FastEmbedProvider("BAAI/bge-small-en-v1.5")

    with pytest.raises(OptionalFeatureUnavailable, match="semantic search"):
        provider.embed(["hello"])
