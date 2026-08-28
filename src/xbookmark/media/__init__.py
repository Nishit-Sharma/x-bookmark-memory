_STATIC_IMAGE_TYPES = {"photo", "image", "png", "jpg", "jpeg", "webp"}
_GIF_TYPES = {"gif", "animated_gif", "animated-gif"}


def is_static_image(media_type: str, mime_type: str | None = None) -> bool:
    normalized_type = media_type.strip().lower()
    normalized_mime = (mime_type or "").partition(";")[0].strip().lower()
    if normalized_type in _GIF_TYPES or normalized_mime == "image/gif":
        return False
    return normalized_type in _STATIC_IMAGE_TYPES or normalized_mime.startswith("image/")
