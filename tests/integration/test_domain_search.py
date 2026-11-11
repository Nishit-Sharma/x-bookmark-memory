from pathlib import Path

import pytest

from xbookmark.db import ArchiveDB
from xbookmark.models import IndexHit, SourceAuthor, SourceBookmark, SourceLink
from xbookmark.search.service import SearchService


@pytest.mark.parametrize("text", ["", "fixture"])
@pytest.mark.parametrize("fts_available", [True, False])
def test_domain_filter_matches_hosts_and_subdomains_without_prefix_impostors(
    tmp_path: Path, text: str, fts_available: bool
) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    author = SourceAuthor(author_id="1", username="writer", display_name="Writer")
    for tweet_id, url in [
        ("exact", "https://GITHUB.COM/owner/project"),
        ("subdomain", "https://docs.github.com/en"),
        ("port", "https://github.com:443/owner/project"),
        ("prefix", "https://github.com.example.org/project"),
        ("userinfo", "https://github.com@example.org/project"),
        ("query", "https://example.org/?url=https://github.com/owner/project"),
        ("malformed", "https://[invalid"),
    ]:
        db.upsert_source_bookmark(
            SourceBookmark(
                tweet_id=tweet_id,
                canonical_url=f"https://x.com/writer/status/{tweet_id}",
                text="fixture",
                author=author,
                raw_payload={},
                links=(SourceLink(url=url),),
            )
        )
    if not fts_available:
        db.connection.execute("DROP TABLE documents_fts")

    results = SearchService(db).search(f"{text} domain:github.com", limit=20)

    assert {result.tweet_id for result in results} == {"exact", "subdomain", "port"}
    db.close()


@pytest.mark.parametrize("semantic", [False, True])
def test_domain_filter_includes_archived_resolved_link_and_preserves_original(
    tmp_path: Path, semantic: bool
) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    db.upsert_source_bookmark(
        SourceBookmark(
            tweet_id="shortened",
            canonical_url="https://x.com/writer/status/shortened",
            text="fixture",
            author=SourceAuthor(author_id="1", username="writer", display_name="Writer"),
            raw_payload={},
            links=(SourceLink(url="https://t.co/fixture"),),
        )
    )
    db.connection.execute(
        "UPDATE links SET resolved_url=? WHERE tweet_id=?",
        ("https://github.com/owner/project", "shortened"),
    )
    db.connection.commit()

    class SemanticIndex:
        def search(self, query, limit):
            return [IndexHit(document_id="tweet:shortened", parent_tweet_id="shortened")]

    service = SearchService(db, hybrid_index=SemanticIndex() if semantic else None)
    results = service.search("fixture domain:github.com", limit=20)

    assert [result.tweet_id for result in results] == ["shortened"]
    assert results[0].linked_domains == ("t.co", "github.com")
    assert [result.tweet_id for result in service.search("fixture domain:t.co")] == ["shortened"]
    db.close()
