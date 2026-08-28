import pytest

from xbookmark.enrich.links import (
    UnsafeURL,
    assert_public_http_url,
    resolve_public_http_target,
)


def public_resolver(hostname: str) -> list[str]:
    assert hostname == "example.com"
    return ["93.184.216.34"]


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/a",
        "http://localhost/a",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.2/a",
        "http://[::1]/a",
        "file:///etc/passwd",
        "ftp://example.com/a",
    ],
)
def test_private_targets_are_rejected(url: str) -> None:
    with pytest.raises(UnsafeURL):
        assert_public_http_url(url)


def test_public_http_target_is_allowed() -> None:
    assert_public_http_url("https://example.com/article", resolver=public_resolver)


def test_public_target_pins_the_validated_address() -> None:
    target = resolve_public_http_target(
        "https://example.com:8443/article?q=1",
        resolver=lambda _hostname: ["93.184.216.34"],
    )

    assert target.url == "https://93.184.216.34:8443/article?q=1"
    assert target.host_header == "example.com:8443"
    assert target.sni_hostname == "example.com"
