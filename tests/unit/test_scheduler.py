from xbookmark.jobs.scheduler import cron_entry, launchd_plist, systemd_timer


def test_schedule_templates_run_sync_every_three_hours() -> None:
    command = "/opt/xbookmark/bin/xbookmark sync --enrich-budget 100"

    assert cron_entry(command).startswith("0 */3 * * * ")
    assert command in cron_entry(command)
    assert "OnUnitActiveSec=3h" in systemd_timer()
    plist = launchd_plist(command)
    assert "<integer>10800</integer>" in plist
    assert "--enrich-budget" in plist
