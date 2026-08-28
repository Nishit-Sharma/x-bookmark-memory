from xbookmark.search.filters import parse_query


def test_parse_query_extracts_filters_and_free_text() -> None:
    parsed = parse_query("agent memory from:karpathy domain:github.com has:media after:2025-01-01")

    assert parsed.text == "agent memory"
    assert parsed.from_username == "karpathy"
    assert parsed.domain == "github.com"
    assert parsed.has_media is True
    assert parsed.after is not None
    assert parsed.after.isoformat() == "2025-01-01"


def test_unknown_key_value_stays_in_free_text() -> None:
    parsed = parse_query("agent weird:value memory")

    assert parsed.text == "agent weird:value memory"


def test_unmatched_quote_is_treated_as_plain_text() -> None:
    assert parse_query("designer's components").text == "designer's components"
