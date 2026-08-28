from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import Any


def install_helium_support() -> None:
    """Teach tweetxvault/browser-cookie3 how Helium stores Chromium cookies."""
    chromium: Any = import_module("tweetxvault.auth.chromium")
    browser_cookie3: Any = import_module("browser_cookie3")

    def helium(
        cookie_file: str | None = None,
        domain_name: str = "",
        key_file: str | None = None,
    ) -> Any:
        return browser_cookie3.ChromiumBased(
            browser="Helium",
            cookie_file=cookie_file,
            domain_name=domain_name,
            key_file=key_file,
            linux_cookies=["~/.config/net.imput.helium/Default/Cookies"],
            windows_cookies=[],
            windows_keys=[],
            osx_cookies=[
                "~/Library/Application Support/net.imput.helium/Default/Cookies",
                "~/Library/Application Support/net.imput.helium/Profile */Cookies",
            ],
            os_crypt_name="helium",
            osx_key_service="Helium Storage Key",
            osx_key_user="Helium",
        ).load()

    browser_cookie3.helium = helium
    chromium.CHROMIUM_BROWSERS["helium"] = chromium.ChromiumBrowser(
        browser_id="helium",
        display_name="Helium",
        loader_name="helium",
        linux_roots=("~/.config/net.imput.helium",),
        mac_roots=("~/Library/Application Support/net.imput.helium",),
        windows_roots=(),
    )
    chromium.CHROMIUM_BROWSER_ORDER = tuple(chromium.CHROMIUM_BROWSERS)


def install_tweetxvault_lancedb_null_vector_compatibility() -> None:
    """Default TweetXVault's full-schema LanceDB merges to nullable vectors."""
    merge: Any = import_module("lancedb.merge")
    original_execute = merge.LanceMergeInsertBuilder.execute
    if not getattr(original_execute, "_xbookmark_null_vectors", False):

        def execute(
            builder: Any,
            new_data: Any,
            on_bad_vectors: str = "null",
            fill_value: float = 0.0,
            timeout: Any = None,
        ) -> Any:
            return original_execute(builder, new_data, on_bad_vectors, fill_value, timeout)

        execute.__dict__["_xbookmark_null_vectors"] = True
        merge.LanceMergeInsertBuilder.execute = execute


def main() -> None:
    install_helium_support()
    install_tweetxvault_lancedb_null_vector_compatibility()
    app = import_module("tweetxvault.cli").app
    app()


def default_profile() -> Path:
    return Path("~/Library/Application Support/net.imput.helium/Default").expanduser()


if __name__ == "__main__":
    main()
