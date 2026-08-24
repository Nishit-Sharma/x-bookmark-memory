from __future__ import annotations

from typing import Any

from xbookmark.index.embeddings import OptionalFeatureUnavailable
from xbookmark.mcp.tools import BookmarkTools


def _server_class() -> type[Any]:
    try:
        from mcp.server import MCPServer

        return MCPServer
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP

            return FastMCP
        except ImportError as exc:
            raise OptionalFeatureUnavailable("MCP server", extra="mcp") from exc


def create_mcp_server(tools: BookmarkTools) -> Any:
    server_type = _server_class()
    mcp = server_type("X Bookmark Memory")

    @mcp.tool()
    def search_bookmarks(
        query: str, limit: int = 20, include_children: bool = True
    ) -> list[dict[str, Any]]:
        """Search the private X bookmark archive with keyword and semantic retrieval."""
        return tools.search_bookmarks(query, limit=limit, include_children=include_children)

    @mcp.tool()
    def get_bookmark(tweet_id: str) -> dict[str, Any]:
        """Return a complete normalized bookmark with provenance and child content."""
        return tools.get_bookmark(tweet_id)

    @mcp.tool()
    def get_thread(tweet_id: str) -> list[dict[str, Any]]:
        """Return known posts from the bookmark's conversation in chronological order."""
        return tools.get_thread(tweet_id)

    @mcp.tool()
    def search_authors(query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Search bookmarked authors by username, display name, or bio."""
        return tools.search_authors(query, limit=limit)

    @mcp.tool()
    def search_linked_content(query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Search text extracted from pages linked by bookmarks."""
        return tools.search_linked_content(query, limit=limit)

    @mcp.tool()
    def get_media_text(media_id: str) -> dict[str, Any]:
        """Return OCR, vision description, and transcript for a bookmarked media item."""
        return tools.get_media_text(media_id)

    @mcp.tool()
    def find_related(tweet_id: str, limit: int = 20) -> list[dict[str, Any]]:
        """Return semantically related bookmarks without modifying the archive."""
        return tools.find_related(tweet_id, limit=limit)

    return mcp
