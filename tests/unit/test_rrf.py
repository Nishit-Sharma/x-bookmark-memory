from xbookmark.index.hybrid import reciprocal_rank_fusion
from xbookmark.models import IndexHit


def test_rrf_preserves_component_ranks() -> None:
    fused = reciprocal_rank_fusion(
        keyword=[
            IndexHit(document_id="a", parent_tweet_id="a", keyword_rank=1),
            IndexHit(document_id="b", parent_tweet_id="b", keyword_rank=2),
        ],
        dense=[
            IndexHit(document_id="b", parent_tweet_id="b", dense_rank=1),
            IndexHit(document_id="c", parent_tweet_id="c", dense_rank=2),
        ],
    )

    assert fused[0].document_id == "b"
    assert fused[0].keyword_rank == 2
    assert fused[0].dense_rank == 1
    assert fused[0].fused_score > fused[1].fused_score


def test_rrf_deduplicates_documents() -> None:
    fused = reciprocal_rank_fusion(
        keyword=[IndexHit(document_id="a", keyword_rank=1)],
        dense=[IndexHit(document_id="a", dense_rank=1)],
    )

    assert len(fused) == 1
