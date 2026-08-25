from xbookmark.ingest.xarchive import normalize_xarchive_record


def test_xarchive_video_uses_highest_bitrate_mp4_instead_of_poster() -> None:
    record = {
        "id_str": "video-1",
        "full_text": "video bookmark",
        "user": {"id_str": "u1", "screen_name": "alice", "name": "Alice"},
        "extended_entities": {
            "media": [
                {
                    "id_str": "media-1",
                    "type": "video",
                    "media_url_https": "https://pbs.twimg.com/ext_tw_video_thumb/poster.jpg",
                    "video_info": {
                        "duration_millis": 12500,
                        "variants": [
                            {
                                "content_type": "application/x-mpegURL",
                                "url": "https://video.twimg.com/video.m3u8",
                            },
                            {
                                "content_type": "video/mp4",
                                "bitrate": 256000,
                                "url": "https://video.twimg.com/video-low.mp4",
                            },
                            {
                                "content_type": "video/mp4",
                                "bitrate": 2176000,
                                "url": "https://video.twimg.com/video-high.mp4",
                            },
                        ],
                    },
                }
            ]
        },
    }

    bookmark = normalize_xarchive_record(record)

    assert bookmark.media[0].source_url == "https://video.twimg.com/video-high.mp4"
    assert bookmark.media[0].mime_type == "video/mp4"
    assert bookmark.media[0].duration_seconds == 12.5
