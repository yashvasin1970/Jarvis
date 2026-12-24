"""Local change (2026-11-26): keep Jarvis's web server listening on Windows.

Python's asyncio server on Windows (the "proactor" event loop, CPython 3.12) closes its
listening socket for good when accepting a connection fails with *any* OSError. One such
error is harmless and common: WinError 64, "The specified network name is no longer
available", which Windows reports when a browser opens a connection and drops it again before
the server has picked it up (closing a tab or window mid-load, a cancelled download, a page
reload). On 2026-11-26 this happened once and Jarvis kept running but answered nothing more -
the chat window, the voice pop-up and the Holo desk all lost the server until a restart.

This swaps in the same accept loop with one change: for those "the visitor already hung up"
errors it simply waits for the next connection instead of closing the listener. Every other
error is handled exactly as before. Only used on Windows.
"""

from __future__ import annotations

import logging
import sys

log = logging.getLogger("openjarvis.server")

# Windows error codes that only mean "this one client went away before we accepted it".
_CLIENT_GONE = {
    64,     # ERROR_NETNAME_DELETED
    121,    # ERROR_SEM_TIMEOUT
    1236,   # ERROR_CONNECTION_ABORTED
    10053,  # WSAECONNABORTED
    10054,  # WSAECONNRESET
}


def _client_gone(exc: OSError) -> bool:
    return getattr(exc, "winerror", None) in _CLIENT_GONE


def install() -> bool:
    """Patch asyncio's Windows accept loop. Returns True when the patch is active."""
    if sys.platform != "win32":
        return False
    from asyncio import exceptions, proactor_events, trsock

    base = proactor_events.BaseProactorEventLoop
    if getattr(base._start_serving, "_jarvis_keeps_listening", False):
        return True

    def _start_serving(self, protocol_factory, sock,
                       sslcontext=None, server=None, backlog=100,
                       ssl_handshake_timeout=None,
                       ssl_shutdown_timeout=None):

        def loop(f=None):
            try:
                if f is not None:
                    conn, addr = f.result()
                    if self._debug:
                        proactor_events.logger.debug(
                            "%r got a new connection from %r: %r", server, addr, conn)
                    protocol = protocol_factory()
                    if sslcontext is not None:
                        self._make_ssl_transport(
                            conn, protocol, sslcontext, server_side=True,
                            extra={'peername': addr}, server=server,
                            ssl_handshake_timeout=ssl_handshake_timeout,
                            ssl_shutdown_timeout=ssl_shutdown_timeout)
                    else:
                        self._make_socket_transport(
                            conn, protocol,
                            extra={'peername': addr}, server=server)
                if self.is_closed():
                    return
                f = self._proactor.accept(sock)
            except OSError as exc:
                if sock.fileno() != -1 and not self.is_closed() and _client_gone(exc):
                    # The visitor hung up before we picked up: keep listening for the next one.
                    log.debug("A connection closed before it was accepted (%s); still listening", exc)
                    self.call_later(0.02, loop)
                elif sock.fileno() != -1:
                    self.call_exception_handler({
                        'message': 'Accept failed on a socket',
                        'exception': exc,
                        'socket': trsock.TransportSocket(sock),
                    })
                    sock.close()
                elif self._debug:
                    proactor_events.logger.debug(
                        "Accept failed on socket %r", sock, exc_info=True)
            except exceptions.CancelledError:
                sock.close()
            else:
                self._accept_futures[sock.fileno()] = f
                f.add_done_callback(loop)

        self.call_soon(loop)

    _start_serving._jarvis_keeps_listening = True
    base._start_serving = _start_serving
    _install_quiet_accept()
    return True


def _install_quiet_accept() -> None:
    """Same Windows accept as CPython 3.12, but when the visitor already hung up it closes the
    spare socket and stays quiet (the original left the socket open and printed a full
    "Task exception was never retrieved" traceback into the server log each time)."""
    import socket as _socket
    import struct

    import _overlapped
    from asyncio import exceptions, tasks, windows_events

    proactor = windows_events.IocpProactor

    def accept(self, listener):
        self._register_with_iocp(listener)
        conn = self._get_accept_socket(listener.family)
        ov = _overlapped.Overlapped(windows_events.NULL)
        ov.AcceptEx(listener.fileno(), conn.fileno())

        def finish_accept(trans, key, ov):
            ov.getresult()
            # Use SO_UPDATE_ACCEPT_CONTEXT so getsockname() etc work.
            buf = struct.pack('@P', listener.fileno())
            conn.setsockopt(_socket.SOL_SOCKET,
                            _overlapped.SO_UPDATE_ACCEPT_CONTEXT, buf)
            conn.settimeout(listener.gettimeout())
            return conn, conn.getpeername()

        async def accept_coro(future, conn):
            # Coroutine closing the accept socket if the future is cancelled or failed
            try:
                await future
            except exceptions.CancelledError:
                conn.close()
                raise
            except OSError as exc:
                conn.close()
                if not _client_gone(exc):
                    raise

        future = self._register(ov, listener, finish_accept)
        coro = accept_coro(future, conn)
        tasks.ensure_future(coro, loop=self._loop)
        return future

    proactor.accept = accept
