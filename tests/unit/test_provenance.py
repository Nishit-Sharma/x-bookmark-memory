from xbookmark.provenance import canonical_json_bytes, canonical_json_hash


def test_canonical_hash_ignores_mapping_order() -> None:
    left = {"b": 2, "a": {"z": 1, "y": [3, 2, 1]}}
    right = {"a": {"y": [3, 2, 1], "z": 1}, "b": 2}

    assert canonical_json_bytes(left) == canonical_json_bytes(right)
    assert canonical_json_hash(left) == canonical_json_hash(right)
    assert len(canonical_json_hash(left)) == 64
