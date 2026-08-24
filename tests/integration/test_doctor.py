from pathlib import Path

from xbookmark.config import Settings
from xbookmark.doctor import Doctor


def test_doctor_keeps_optional_dependency_failures_as_warnings(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path,
        source_adapter="tweetxvault",
        tweetxvault_executable="missing-tweetxvault",
    )
    doctor = Doctor(
        settings,
        which=lambda _name: None,
        module_available=lambda _name: False,
    )

    results = doctor.run()

    by_name = {result.name: result for result in results}
    assert by_name["sqlite"].status == "ok"
    assert by_name["data_path"].status == "ok"
    assert by_name["tweetxvault"].status == "warning"
    assert by_name["lancedb"].status == "warning"
    assert by_name["mcp"].status == "warning"
    assert not [result for result in results if result.status == "error"]
