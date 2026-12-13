"""The ``--web`` server: textual-serve's, whose page loads everything from the server itself.

textual-serve is the web extra, so only ``--web`` imports this module.
"""

from __future__ import annotations

# web is aiohttp's server side, taken from the module that serves with it.
from textual_serve.server import Server, web

from termapy.local_fonts import use_own_font


class WebServer(Server):
    """Serve the TUI in a browser without a request to another site (registry ``browser-fetches-nothing``)."""

    async def handle_index(self, request: web.Request) -> web.StreamResponse:
        """Serve the page, its font this server's own."""
        response = await super().handle_index(request)
        if isinstance(response, web.Response) and response.text:
            response.text = use_own_font(response.text, self.public_url)
        return response
