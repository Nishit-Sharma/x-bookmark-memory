from xbookmark.media import is_static_image


def test_static_image_classification_uses_mime_and_excludes_gifs() -> None:
    assert is_static_image("unknown", "image/png")
    assert not is_static_image("unknown", "image/gif")
    assert not is_static_image("animated_gif", "image/png")
