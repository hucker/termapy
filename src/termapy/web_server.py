"""The ``--web`` server: textual-serve's, whose page loads everything from the server itself.

textual-serve is the web extra, so only ``--web`` imports this module.
"""

from __future__ import annotations

from typing import Any

# web is aiohttp's server side, taken from the module that serves with it.
from textual_serve.server import Server, web

from termapy.breadcrumbs import listen_url
from termapy.local_fonts import use_own_font


class WebServer(Server):
    """Serve the TUI in a browser without a request to another site (registry ``browser-fetches-nothing``)."""

    def __init__(self, command: str, host: str, port: int, **options: Any) -> None:
        """Serve ``command`` at ``host`` and ``port``; ``options`` are textual-serve's.

        The page's links are built from the address given here.  Left to
        itself textual-serve writes an IPv6 one without its brackets, and
        port 443's as ``https``, which it does not serve.
        """
        super().__init__(
            command, host=host, port=port, public_url=listen_url("http", host, port), **options
        )

    async def handle_index(self, request: web.Request) -> web.StreamResponse:
        """Serve the page, its font this server's own."""
        response = await super().handle_index(request)
        if isinstance(response, web.Response) and response.text:
            response.text = use_own_font(response.text, self.public_url)
        return response
