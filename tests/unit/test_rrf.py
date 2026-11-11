from xbookmark.index.hybrid import parent_reciprocal_rank_fusion, reciprocal_rank_fusion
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


def test_parent_rrf_deduplicates_modalities_and_keeps_best_image() -> None:
    fused = parent_reciprocal_rank_fusion(
        text=[IndexHit(document_id="text:a", parent_tweet_id="a", text_rank=1)],
        visual=[
            IndexHit(
                document_id="visual:m1",
                parent_tweet_id="a",
                matched_modalities=("visual",),
                matched_media_id="m1",
                visual_rank=1,
            ),
            IndexHit(
                document_id="visual:m2",
                parent_tweet_id="a",
                matched_modalities=("visual",),
                matched_media_id="m2",
                visual_rank=2,
            ),
        ],
    )

    assert len(fused) == 1
    assert fused[0].matched_modalities == ("text", "visual")
    assert fused[0].matched_media_id == "m1"
    assert fused[0].fused_score == 2 / 61


def test_visual_recall_doubles_only_the_visual_rank_contribution() -> None:
    text = [IndexHit(document_id="text:a", parent_tweet_id="a", text_rank=1)]
    visual = [
        IndexHit(
            document_id="visual:b",
            parent_tweet_id="b",
            matched_modalities=("visual",),
            matched_media_id="m1",
            visual_rank=1,
        )
    ]

    ordinary = parent_reciprocal_rank_fusion(text, visual)
    visual_recall = parent_reciprocal_rank_fusion(text, visual, visual_weight=2.0)

    assert ordinary[0].fused_score == ordinary[1].fused_score
    assert visual_recall[0].parent_tweet_id == "b"
    assert visual_recall[0].fused_score == 2 / 61
