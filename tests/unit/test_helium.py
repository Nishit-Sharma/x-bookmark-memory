from types import SimpleNamespace

import xbookmark.helium as helium


def test_tweetxvault_lancedb_compatibility_defaults_null_vectors_and_delegates(
    monkeypatch,
) -> None:
    calls: list[tuple[object, str, float, object]] = []

    class FakeBuilder:
        def execute(
            self,
            new_data,
            on_bad_vectors="error",
            fill_value=-1.0,
            timeout=None,
        ):
            calls.append((new_data, on_bad_vectors, fill_value, timeout))
            return "merged"

    merge = SimpleNamespace(LanceMergeInsertBuilder=FakeBuilder)
    monkeypatch.setattr(helium, "import_module", lambda _name: merge)

    helium.install_tweetxvault_lancedb_null_vector_compatibility()
    patched = FakeBuilder.execute
    assert FakeBuilder().execute("rows") == "merged"
    assert calls == [("rows", "null", 0.0, None)]

    helium.install_tweetxvault_lancedb_null_vector_compatibility()
    assert FakeBuilder.execute is patched
    FakeBuilder().execute("other", "drop", 2.0, "deadline")
    assert calls[-1] == ("other", "drop", 2.0, "deadline")
