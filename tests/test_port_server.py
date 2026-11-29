"""termapy --serve's core: its entries, a bridge over RFC 2217, one client at a time, a lost port reopened, every thread joined.

The bridge is driven through pyserial's own ``rfc2217://`` client, the one
termapy opens a network port with, against ports on 127.0.0.1 the system
picks (TCP port 0).  The served ports are ``loop://`` and the DEMO
simulator, so nothing here needs hardware; ``tests/test_hw_loopback.py``
serves the jumpered adapter.
"""

from __future__ import annotations

import errno
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import serial
from serial import SerialException

from termapy import port_server
from termapy.config import open_serial
from termapy.demo import FakeSerial
from termapy.port_allow import PortAllowlist, PortPolicy
from termapy.port_server import (
    KEEPALIVE_GIVE_UP_S,
    KEEPALIVE_IDLE_S,
    KEEPALIVE_INTERVAL_S,
    KEEPALIVE_PROBES,
    Bridge,
    PortServer,
    ServeEntry,
    ServeError,
    _detach_flags,
    listen_choices,
    parse_entries,
    port_cfg,
)

pytestmark = pytest.mark.sw_loopback

LOCAL = "127.0.0.1"


def _until(condition: Callable[[], bool], seconds: float = 5.0) -> bool:
    """Wait for ``condition`` rather than for a guessed time; whether it came true."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


def _client(server: PortServer, **settings) -> serial.SerialBase:
    """termapy's network client on ``server``: pyserial's ``rfc2217://``, as a config's port opens it."""
    return serial.serial_for_url(server.url, timeout=1, **settings)


def _read(port: serial.SerialBase, count: int, seconds: float = 3.0) -> bytes:
    """Read until ``count`` bytes have come or ``seconds`` are up."""
    received = b""
    deadline = time.monotonic() + seconds
    while len(received) < count and time.monotonic() < deadline:
        received += port.read(count - len(received))
    return received


def _refused(server: PortServer) -> bool:
    """Whether a client that tries ``server`` is turned away: its connection fails, or what it sends never comes back.

    A refused client is accepted and closed at once, which pyserial reports
    as a failed open or a failed write, depending on when it notices.
    """
    try:
        port = _client(server)
    except OSError:
        return True
    try:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            port.write(b"x")
            if port.read(1) == b"x":
                return False
        return True
    except OSError:
        return True
    finally:
        try:
            port.close()
        except OSError:
            pass


def _serve_threads() -> list[str]:
    """The names of the bridge threads alive in this process."""
    return [
        thread.name for thread in threading.enumerate() if thread.name.startswith("termapy-serve")
    ]


@pytest.fixture
def served() -> Iterator[Callable[..., tuple[Bridge, list[str]]]]:
    """Open and start a bridge, on 127.0.0.1 unless ``host`` says, unstarted when ``start`` is False; every one made is stopped after the test."""
    bridges: list[Bridge] = []

    def serve(
        *ports: str, opener=None, policy=None, host=LOCAL, start: bool = True
    ) -> tuple[Bridge, list[str]]:
        events: list[str] = []
        bridge = Bridge.open(
            [ServeEntry(port, 0) for port in ports],
            host,
            report=events.append,
            opener=opener,
            policy=policy,
        )
        bridges.append(bridge)
        if start:
            bridge.start()
        return bridge, events

    yield serve
    for bridge in bridges:
        bridge.stop()


class _Flaky(FakeSerial):
    """The DEMO simulator as a port that can be unplugged: its reads and status fail while ``gone`` is set."""

    gone = False
    # How often the port's status was asked: an idle server's check counts here.
    checks = 0

    def read(self, size: int = 1) -> bytes:
        """Fail as a vanished USB device does, else read the simulator."""
        if self.gone:
            raise SerialException("device reports readiness to read but returned no data")
        return super().read(size)

    @property
    def in_waiting(self) -> int:
        """Fail as a vanished device's status call does (Windows' ClearCommError), else the simulator's."""
        self.checks += 1
        if self.gone:
            raise SerialException(
                "ClearCommError failed (PermissionError(13, 'Access is denied.'))"
            )
        return super().in_waiting


class _VanishedPeer:
    """A client connection whose far end went away without closing: keepalive gave up, so every receive fails with ETIMEDOUT."""

    def __init__(self) -> None:
        self.closed = False

    def settimeout(self, seconds: float) -> None:
        """Accepted, as a real socket does."""

    def setsockopt(self, level: int, option: int, value: int) -> None:
        """Accepted, as a real socket does."""

    def send(self, data: bytes) -> int:
        """The negotiation goes out, all of it, before anything is known to be wrong."""
        return len(data)

    def recv(self, size: int) -> bytes:
        """What the OS reports once its keepalive probes go unanswered."""
        raise TimeoutError(errno.ETIMEDOUT, "the peer did not answer keepalive probes")

    def shutdown(self, how: int) -> None:
        """Accepted, as a real socket does."""

    def close(self) -> None:
        """Record that the server let the connection go."""
        self.closed = True


class _Opener:
    """A stand-in for ``config.open_serial``: hands out ``_Flaky`` ports, and refuses while ``refusing``."""

    def __init__(self) -> None:
        self.opened: list[_Flaky] = []
        self.refusing = False

    def __call__(self, cfg: dict, *, policy=None) -> _Flaky:
        """Open the next port, or fail as an absent device does."""
        if self.refusing:
            raise SerialException(f"could not open port {cfg['serial']['port']}")
        port = _Flaky(port="COM9")
        self.opened.append(port)
        return port


@pytest.mark.rule("serve-detaches")
@pytest.mark.skipif(sys.platform != "win32", reason="Windows process-creation flags")
def test_a_detached_server_starts_with_no_window():
    """A server put in the background opens no window: no console shown, a group of its own, never DETACHED_PROCESS.

    Windows ignores CREATE_NO_WINDOW beside DETACHED_PROCESS, and a detached venv
    launcher left its interpreter to open a console window of its own.
    """
    # Arrange -- the skipif keeps this to Windows; the assert says so to the type checker,
    # which reads no marker and knows no Windows-only subprocess flags elsewhere
    assert sys.platform == "win32", "Windows only"

    # Act
    actual = _detach_flags()

    # Assert
    assert actual & subprocess.CREATE_NO_WINDOW, "a console never shown"
    assert actual & subprocess.CREATE_NEW_PROCESS_GROUP, (
        "a Ctrl+C where it was typed never reaches it"
    )
    assert not actual & subprocess.DETACHED_PROCESS, "which would cancel the no-window flag"


class TestEntries:
    def test_unnumbered_ports_take_2217_and_up(self):
        """Each unnumbered entry takes the next TCP port from 2217, in the order given."""
        actual = parse_entries(["COM3", "COM4"])
        assert actual == [ServeEntry("COM3", 2217), ServeEntry("COM4", 2218)]

    def test_a_numbered_port_keeps_its_number_and_the_rest_skip_it(self):
        """=TCPPORT names the number; the unnumbered entries take the free ones around it."""
        actual = parse_entries(["COM3=2218", "COM4", "COM5"])
        expected = [ServeEntry("COM3", 2218), ServeEntry("COM4", 2217), ServeEntry("COM5", 2219)]
        assert actual == expected

    def test_only_digits_after_the_last_equals_are_a_number(self):
        """A port name that holds = stays whole unless digits follow the last one."""
        actual = parse_entries(["rfc2217://bench:2217?logging=debug", "loop://?x=1=2300"])
        expected = [
            ServeEntry("rfc2217://bench:2217?logging=debug", 2217),
            ServeEntry("loop://?x=1", 2300),
        ]
        assert actual == expected

    @pytest.mark.parametrize(
        ("words", "message"),
        [
            (["COM3=2300", "COM4=2300"], "TCP port named twice: 2300"),
            (["COM3", "com3"], "Port named twice: com3"),
            (["COM3=70000"], "Invalid TCP port: 70000"),
            (["COM3=0"], "Invalid TCP port: 0"),
            (["spy://COM3?file=a.txt"], "Invalid port: spy://COM3?file=a.txt"),
            ([""], "Invalid port: an empty entry"),
        ],
    )
    def test_a_bad_entry_is_refused(self, words, message):
        """A doubled TCP port or serial port, a number outside 1-65535, spy:// or nothing is refused before anything opens."""
        with pytest.raises(ValueError) as refused:
            parse_entries(words)
        assert str(refused.value).startswith(message), "the message names what was wrong"


@pytest.mark.rule("serve-listen-named")
def test_the_listen_choices_start_with_localhost_and_leave_out_the_unreachable():
    """localhost first, then the default route's address when there is one; never loopback or link-local."""
    # Act
    actual = listen_choices()

    # Assert
    assert actual[0] == ("localhost", "this machine only"), "this machine only, first"
    rest = [address for address, _ in actual[1:]]
    assert not [a for a in rest if a.startswith(("127.", "169.254."))], (
        "nothing else can reach those"
    )
    marked = [address for address, note in actual if note.startswith("the default route")]
    assert marked == rest[:1] or not marked, "the default route's address, if any, comes next"


class TestBridge:
    @pytest.mark.rule("serve-listen-named")
    def test_localhost_listens_on_every_address_it_names(self, served):
        """Each address localhost names takes a connection, so a client never waits out one nothing listens on."""
        # Arrange -- on Windows a refused ::1 cost every rfc2217://localhost open two seconds
        bridge, _ = served("loop://", host="localhost")
        port = bridge.servers[0].tcp_port
        addresses = sorted(
            {
                str(info[4][0])
                for info in socket.getaddrinfo("localhost", port, type=socket.SOCK_STREAM)
            }
        )

        # Act
        actual = {}
        for address in addresses:
            try:
                socket.create_connection((address, port), timeout=1).close()
                actual[address] = True
            except OSError:
                actual[address] = False

        # Assert
        assert actual == dict.fromkeys(addresses, True), "every address of localhost listens"

    def test_bytes_and_settings_cross_the_network(self, served):
        """What a client writes reaches the port and comes back, and a baud change it makes reaches the served port."""
        # Arrange
        bridge, _ = served("loop://")
        server = bridge.servers[0]
        client = _client(server, baudrate=9600)

        # Act
        client.write(b"over rfc2217")
        echoed = _read(client, 12)
        client.baudrate = 57600

        # Assert
        assert echoed == b"over rfc2217", "loop:// echoes, through both pumps"
        assert _until(lambda: server._port.baudrate == 57600), "the client's setting is the port's"
        client.close()

    @pytest.mark.rule("serve-opens-like-a-session")
    def test_termapys_own_opener_reaches_a_served_simulator(self, served):
        """A config whose port is the server's URL opens through config.open_serial, and the DEMO simulator answers AT."""
        # Arrange
        bridge, _ = served("DEMO")

        # Act
        port = open_serial(port_cfg(bridge.servers[0].url))
        try:
            port.write(b"AT\r")
            reply = _read(port, 4)
        finally:
            port.close()

        # Assert
        assert reply == b"OK\r\n", "the simulator's answer, carried back over the network"

    def test_two_ports_are_served_apart(self, served):
        """Each served port has its own TCP port, and what goes to one never reaches the other."""
        # Arrange
        bridge, _ = served("loop://", "DEMO")
        loop, demo = (_client(server) for server in bridge.servers)

        # Act
        loop.write(b"one")
        demo.write(b"AT\r")
        actual = (_read(loop, 3), _read(demo, 4), loop.read(1))

        # Assert
        assert actual == (b"one", b"OK\r\n", b""), "each port answers its own client alone"
        assert bridge.servers[0].tcp_port != bridge.servers[1].tcp_port, "a TCP port each"
        loop.close()
        demo.close()

    def test_a_second_client_is_refused_and_the_first_works_on(self, served):
        """Twice: while one client holds the port another is refused at once; after it leaves, a new one works."""
        # Arrange
        bridge, events = served("loop://")
        server = bridge.servers[0]

        for _ in range(2):
            holder = _client(server)

            # Act
            refused = _refused(server)
            holder.write(b"still mine")
            actual = _read(holder, 10)
            holder.close()

            # Assert
            assert refused, "a second client is turned away"
            assert actual == b"still mine", "the refusal left the holder's session alone"
            assert _until(lambda: server._client is not None and not server._client.alive)
        refusals = [event for event in events if "refused" in event]
        assert len(refusals) == 2, "one refusal per round, each said"
        assert "in use by 127.0.0.1" in refusals[0], "the refusal says who holds the port"

    @pytest.mark.rule("serve-opens-like-a-session")
    def test_the_client_is_named_while_connected_and_each_change_is_told(self):
        """client_address is the client's address while it is connected and empty after; on_change hears both."""
        # Arrange
        changes: list[str] = []
        holder: list[Bridge] = []
        bridge = Bridge.open(
            [ServeEntry("loop://", 0)],
            LOCAL,
            report=lambda line: None,
            on_change=lambda: changes.append(holder[0].servers[0].client_address),
        )
        holder.append(bridge)
        bridge.start()
        server = bridge.servers[0]

        try:
            for _ in range(2):
                # Act
                client = _client(server)
                connected = _until(lambda: server.client_address == LOCAL)
                client.close()
                left = _until(lambda: server.client_address == "")

                # Assert
                assert connected, "the client's address while it is connected"
                assert left, "and none once it has left"
        finally:
            bridge.stop()
        assert changes[:4] == [LOCAL, "", LOCAL, ""], (
            "the breadcrumb is told at each connect and leave"
        )

    @pytest.mark.rule("serve-pumps-joined")
    def test_a_client_connection_keeps_alive_at_the_set_timings(self, served):
        """Each accepted connection has TCP keepalive on, probing after KEEPALIVE_IDLE_S of silence, and on Linux a give-up bound to match, as far as the OS reports it."""
        # Arrange
        bridge, _ = served("loop://")
        server = bridge.servers[0]
        client = _client(server)
        assert _until(lambda: server.client_address == LOCAL), "connected"
        assert server._client is not None
        conn = server._client.conn

        # Act
        actual = {"keepalive": bool(conn.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE))}
        for name, option in (
            (
                "idle",
                getattr(socket, "TCP_KEEPIDLE", None) or getattr(socket, "TCP_KEEPALIVE", None),
            ),
            ("interval", getattr(socket, "TCP_KEEPINTVL", None)),
            ("probes", getattr(socket, "TCP_KEEPCNT", None)),
            ("give_up_ms", getattr(socket, "TCP_USER_TIMEOUT", None)),
        ):
            if option:
                actual[name] = conn.getsockopt(socket.IPPROTO_TCP, option)
        client.close()

        # Assert
        expected = {
            "keepalive": True,
            "idle": KEEPALIVE_IDLE_S,
            "interval": KEEPALIVE_INTERVAL_S,
            "probes": KEEPALIVE_PROBES,
            "give_up_ms": KEEPALIVE_GIVE_UP_S * 1000,
        }
        assert actual == {key: expected[key] for key in actual}, "the timings this OS reports"

    @pytest.mark.rule("serve-pumps-joined")
    def test_a_vanished_client_is_dropped_and_frees_the_port(self, served):
        """Twice: when keepalive gives up on a peer, the client ends at once, not spinning, and the next client gets the port."""
        # Arrange
        bridge, events = served("loop://")
        server = bridge.servers[0]

        for _ in range(2):
            vanished = _VanishedPeer()

            # Act
            server._admit(vanished, "192.168.1.20")
            dropped = _until(lambda: vanished.closed)
            after = _client(server)
            after.write(b"mine now")
            reply = _read(after, 8)
            after.close()

            # Assert
            assert dropped, "the dead connection is closed"
            assert reply == b"mine now", "the port is free for the next client"
        assert events.count("loop://: 192.168.1.20 disconnected") == 2, "each drop is said"

    @pytest.mark.rule("serve-pumps-joined")
    def test_stop_twice_leaves_no_thread_and_closes_the_port(self, served):
        """With a client connected, stop joins the accept thread and both pumps, closes the port and the TCP port, and a second stop is harmless."""
        # Arrange
        bridge, _ = served("loop://")
        server = bridge.servers[0]
        client = _client(server)
        port = server._port
        assert _until(lambda: len(_serve_threads()) == 3), "an accept thread and two pumps"

        # Act
        bridge.stop()
        bridge.stop()

        # Assert
        assert _serve_threads() == [], "every thread joined"
        assert port.is_open is False, "the served port is closed"
        with pytest.raises(OSError):
            socket.create_connection((LOCAL, server.tcp_port), timeout=0.5)
        client.close()

    @pytest.mark.rule("serve-pumps-joined")
    def test_a_port_lost_with_no_client_is_noticed_and_reopened(self, served):
        """A port that vanishes while no client is connected is dropped from what the server holds, then reopened."""
        # Arrange
        opener = _Opener()
        bridge, events = served("BG03U7VTA", opener=opener)
        server = bridge.servers[0]
        opener.refusing = True

        # Act: unplug with nobody connected
        opener.opened[0].gone = True
        lost = _until(lambda: not server.connected)
        held_while_gone = bridge.devices
        # Act: plug back in
        opener.refusing = False
        reopened = _until(lambda: server.connected)

        # Assert
        assert lost, "the idle check notices the port is gone"
        assert held_while_gone == [], "the breadcrumb stops claiming the port"
        assert opener.opened[0].is_open is False, "the dead handle is closed"
        assert reopened, "the port comes back through the same opener"
        said = [event.split(": ", 1)[1].split(":")[0] for event in events]
        assert "port lost" in said and "reopened (COM9)" in said, events

    @pytest.mark.rule("serve-pumps-joined")
    def test_a_healthy_idle_port_is_checked_and_kept(self, served):
        """An idle port that answers its status is kept across checks: nothing is reported, nothing reopened."""
        # Arrange
        opener = _Opener()
        bridge, events = served("BG03U7VTA", opener=opener)
        port = opener.opened[0]

        # Act -- three checks, a second apart
        checked = _until(lambda: port.checks >= 3)

        # Assert
        assert checked, "an idle server asks its port's status about once a second"
        assert (bridge.servers[0].connected, events) == (True, []), "a healthy port stays put"
        assert len(opener.opened) == 1, "and is never reopened"

    @pytest.mark.rule("serve-pumps-joined")
    def test_a_lost_port_drops_its_client_refuses_while_gone_and_is_reopened(self, served):
        """An unplugged port drops its client and keeps its URL; a client is refused while it is gone, and works once it is reopened."""
        # Arrange
        opener = _Opener()
        bridge, events = served("BG03U7VTA", opener=opener)
        server = bridge.servers[0]
        client = _client(server)
        opener.refusing = True

        # Act: unplug
        opener.opened[0].gone = True
        lost = _until(lambda: not server.connected)
        refused_while_gone = _refused(server)
        # Act: plug back in
        opener.refusing = False
        reopened = _until(lambda: server.connected)
        after = _client(server)
        after.write(b"AT\r")
        reply = _read(after, 4)

        # Assert
        assert lost, "the read failure is noticed and the port closed"
        assert refused_while_gone, "a client is turned away while the port is gone"
        assert opener.opened[0].is_open is False, "the lost port is closed"
        assert reopened, "the port comes back through the same opener"
        assert reply == b"OK\r\n", "a new client works on the reopened port, at the same URL"
        said = [event.split(": ", 1)[1].split(":")[0] for event in events]
        assert "port lost" in said and "reopened (COM9)" in said, events
        assert any("the port is not connected" in event for event in events), "the refusal says why"
        client.close()
        after.close()


@pytest.mark.rule("serve-opens-like-a-session")
class TestOpening:
    def test_a_refused_port_serves_nothing(self):
        """A port TERMAPY_ALLOWED_PORTS refuses stops the bridge before any TCP port listens."""
        # Arrange
        policy = PortPolicy(allowlist=PortAllowlist.parse("COM7"))

        # Act
        with pytest.raises(ServeError) as refused:
            Bridge.open([ServeEntry("COM99", 0)], LOCAL, report=lambda line: None, policy=policy)

        # Assert
        assert str(refused.value).startswith("Cannot open COM99: "), "the port is named"
        assert "TERMAPY_ALLOWED_PORTS" in str(refused.value), "and the variable that refused it"
        assert _serve_threads() == [], "nothing started"

    def test_a_port_that_will_not_open_closes_the_ones_before(self):
        """Every port opens before anything listens; when a later one fails, the earlier ones are closed again."""
        # Arrange
        opened: list[FakeSerial] = []

        def opener(cfg: dict, *, policy=None) -> FakeSerial:
            if cfg["serial"]["port"] == "COM8":
                raise SerialException("could not open port COM8")
            port = FakeSerial()
            opened.append(port)
            return port

        # Act
        with pytest.raises(ServeError, match="Cannot open COM8"):
            Bridge.open(
                [ServeEntry("COM7", 0), ServeEntry("COM8", 0)],
                LOCAL,
                report=lambda line: None,
                opener=opener,
            )

        # Assert
        assert [port.is_open for port in opened] == [False], "COM7 opened, then closed again"

    def test_a_tcp_port_in_use_serves_nothing(self):
        """A TCP port something else listens on is a ServeError naming it, and the opened port is closed."""
        # Arrange
        holder = socket.create_server((LOCAL, 0))
        taken = holder.getsockname()[1]
        opened: list[FakeSerial] = []

        def opener(cfg: dict, *, policy=None) -> FakeSerial:
            opened.append(FakeSerial())
            return opened[-1]

        # Act
        try:
            with pytest.raises(ServeError, match=f"Cannot listen on {LOCAL}:{taken} for COM7"):
                Bridge.open(
                    [ServeEntry("COM7", taken)], LOCAL, report=lambda line: None, opener=opener
                )
        finally:
            holder.close()

        # Assert
        assert opened[0].is_open is False, "the port opened for it is closed again"


class _StalledPort:
    """A served port whose device takes nothing: every write waits out its write timeout, as one under held flow control does."""

    def __init__(self) -> None:
        self.inner = serial.serial_for_url("loop://", timeout=0.05)
        self.write_timeout: float | None = None
        self.baudrate = 115200

    def write(self, data: bytes) -> int:
        """Wait out the timeout, then raise as pyserial does when nothing went out."""
        time.sleep(self.write_timeout or 0)
        raise serial.SerialTimeoutException("Write timeout")

    def __getattr__(self, name: str):
        return getattr(self.inner, name)


class TestPumpFailures:
    """What the network pump does when the device or the client misbehaves: one line said, the port kept."""

    @pytest.mark.rule("serve-pumps-joined")
    def test_a_port_that_takes_nothing_drops_the_client_and_keeps_serving(
        self, served, monkeypatch
    ):
        """A write the device never takes ends that client within the write timeout, and the next client is admitted."""
        # Arrange -- a short timeout, so the test waits a fraction of a second
        monkeypatch.setattr(port_server, "WRITE_TIMEOUT_S", 0.3)
        stalled = _StalledPort()
        bridge, events = served("stalled", opener=lambda cfg, policy=None: stalled)
        server = bridge.servers[0]

        # Act
        first = _client(server)
        first.write(b"AT\r")
        dropped = _until(lambda: any("took nothing" in event for event in events))
        first.close()
        second_admitted = _until(lambda: not server.client_address)

        # Assert
        assert stalled.write_timeout == 0.3, "the served port opened with a write timeout"
        assert dropped, f"the blocked client was dropped and said so: {events}"
        assert second_admitted and server.connected, "the slot is free and the port still served"

    def test_a_malformed_option_drops_the_client_in_one_line(self, served):
        """A short SET_BAUDRATE from a client ends that client with one report line; the port serves the next."""
        # Arrange
        bridge, events = served("loop://")
        server = bridge.servers[0]
        host, port = server.url.removeprefix("rfc2217://").rsplit(":", 1)
        malformed = b"\xff\xfa\x2c\x01\x00\x01\xff\xf0"  # SET_BAUDRATE with two of its four bytes

        # Act
        raw = socket.create_connection((host.strip("[]"), int(port)), timeout=2)
        raw.sendall(malformed)
        said = _until(lambda: any("malformed option" in event for event in events))
        raw.close()
        after = _client(server)
        after.write(b"still")
        reply = _read(after, 5)
        after.close()

        # Assert
        assert said, f"the drop is one report line: {events}"
        assert reply == b"still", "the next client is served"


class _Streaming:
    """A served port whose device sends ``total`` bytes of ``x`` as fast as they are taken, then nothing."""

    def __init__(self, total: int) -> None:
        self.inner = serial.serial_for_url("loop://", timeout=0.05)
        self.left = total
        self.write_timeout: float | None = None

    @property
    def in_waiting(self) -> int:
        """What the device has ready: a 64 KB read at a time while the stream lasts."""
        return min(self.left, 65536)

    def read(self, size: int = 1) -> bytes:
        """The next piece of the stream, or the loop's quiet read once it is spent."""
        if not self.left:
            return self.inner.read(size)
        chunk = min(size, self.left)
        self.left -= chunk
        return b"x" * chunk

    def __getattr__(self, name: str):
        return getattr(self.inner, name)


def _raw_client(server: PortServer) -> socket.socket:
    """A plain TCP client with a small receive window, which reads only when the test says.

    pyserial's ``rfc2217://`` client drains its socket from a thread of its
    own, so it can never be the client that stops reading.
    """
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    raw.connect((LOCAL, server.tcp_port))
    return raw


def _blocked(streaming: _Streaming, seconds: float) -> bool:
    """Wait until the stream has stood still for ``seconds``: the client's window is full and the send waits."""
    deadline = time.monotonic() + 15.0
    last, still_since = streaming.left, time.monotonic()
    while time.monotonic() < deadline:
        time.sleep(0.05)
        if streaming.left != last:
            last, still_since = streaming.left, time.monotonic()
        elif time.monotonic() - still_since >= seconds:
            return True
    return False


@pytest.mark.timing
class TestAClientThatStopsReading:
    """A send waits for the client's room by its own deadline, not the receive poll's 0.2 s."""

    @pytest.mark.rule("serve-send-deadline")
    def test_a_pause_longer_than_the_poll_keeps_the_client_and_every_byte(self, served):
        """A client that stops reading for a second is still served after, and gets every byte the device sent."""
        # Arrange
        total = 4 * 1024 * 1024
        streaming = _Streaming(total)
        bridge, events = served("streaming", opener=lambda cfg, policy=None: streaming)
        raw = _raw_client(bridge.servers[0])

        # Act
        stood_still = _blocked(streaming, seconds=1.0)
        unsent = streaming.left
        raw.settimeout(2.0)
        received = 0
        while received < total:
            try:
                chunk = raw.recv(65536)
            except TimeoutError:
                break
            if not chunk:
                break
            received += chunk.count(b"x")
        raw.close()

        # Assert
        assert stood_still, "precondition: the client's window filled and the send waited"
        assert unsent > 0, "precondition: the stream outlasted the buffers, so the send waited"
        assert received == total, "every byte came through after the pause"
        assert not any("dropped" in event for event in events), f"no drop was said: {events}"

    @pytest.mark.rule("serve-send-deadline")
    @pytest.mark.rule("serve-pumps-joined")
    def test_a_client_that_never_reads_is_dropped_said_and_frees_the_port(
        self, served, monkeypatch
    ):
        """Twice: a client that takes nothing for the send deadline is dropped in one line, and the next client is admitted."""
        # Arrange -- a short deadline, so the test waits a fraction of a second
        monkeypatch.setattr(port_server, "SEND_TIMEOUT_S", 0.5)
        streaming = _Streaming(1 << 40)
        bridge, events = served("streaming", opener=lambda cfg, policy=None: streaming)
        server = bridge.servers[0]

        for attempt in (1, 2):
            # Act
            raw = _raw_client(server)
            said = _until(
                lambda: (
                    events.count(
                        "streaming: 127.0.0.1 dropped: it took nothing for 0.5 s (not reading?)"
                    )
                    == attempt
                ),
                seconds=10.0,
            )
            freed = _until(lambda: not server.client_address)
            raw.close()

            # Assert
            assert said, f"drop {attempt} is one line naming the deadline: {events}"
            assert freed and server.connected, "the slot is free and the port still served"

    @pytest.mark.rule("serve-pumps-joined")
    def test_a_stop_while_a_client_is_not_reading_leaves_no_thread(self, served):
        """A send waiting for room does not hold the stop: every serve thread is gone after it."""
        # Arrange
        streaming = _Streaming(1 << 40)
        bridge, _ = served("streaming", opener=lambda cfg, policy=None: streaming)
        raw = _raw_client(bridge.servers[0])
        assert _blocked(streaming, seconds=0.5), "precondition: the send is waiting for room"

        # Act
        bridge.stop()
        raw.close()

        # Assert
        assert _serve_threads() == [], "the stop joined both pumps and the accept thread"


class _FailingListener:
    """A listening socket whose next ``failures`` accepts lose their connection with ``error``, as a reset before accept does.

    A failed accept cannot be caused on demand (160 resets before accept on
    Windows loopback raised none), so the real socket takes the connection
    and drops it, and the accept loop sees the error; ``select`` still waits
    on the real socket through ``fileno``.
    """

    def __init__(self, inner: socket.socket, error: OSError) -> None:
        self.inner = inner
        self.error = error
        self.failures = 0

    def fileno(self) -> int:
        """The real socket's, so the accept loop's ``select`` waits on it."""
        return self.inner.fileno()

    def accept(self) -> tuple[socket.socket, tuple]:
        """Lose the waiting connection with ``error`` while failures remain, else hand it over."""
        conn, address = self.inner.accept()
        if self.failures:
            self.failures -= 1
            conn.close()
            raise self.error
        return conn, address

    def __getattr__(self, name: str):
        return getattr(self.inner, name)


class TestAFailedAccept:
    """A failed accept loses that connection, never the server."""

    @pytest.mark.rule("serve-accept-survives")
    @pytest.mark.parametrize(
        "error",
        [
            ConnectionAbortedError(errno.ECONNABORTED, "Software caused connection abort"),
            OSError(errno.EMFILE, "Too many open files"),
        ],
        ids=["reset-before-accept", "out-of-handles"],
    )
    def test_the_next_client_is_served_and_the_cause_said_once(self, served, error):
        """Twice: three accepts that fail in a row are one line, and the client after them is served."""
        # Arrange
        bridge, events = served("loop://", start=False)
        server = bridge.servers[0]
        [real] = server._listeners
        failing = _FailingListener(real, error)
        server._listeners = [
            failing
        ]  # before the accept loop starts, so it never waits on the real one
        bridge.start()

        for attempt in (1, 2):
            # Act
            failing.failures = 3
            lost = [socket.create_connection((LOCAL, server.tcp_port)) for _ in range(3)]
            consumed = _until(lambda: failing.failures == 0)
            for raw in lost:
                raw.close()
            after = _client(server)
            after.write(b"served")
            reply = _read(after, 6)
            after.close()
            freed = _until(lambda: not server.client_address)

            # Assert
            said = [event for event in events if "failed before it was accepted" in event]
            assert consumed, "precondition: the three accepts failed"
            assert reply == b"served", f"the client after the failures is served (round {attempt})"
            assert freed, "and its slot is free again"
            assert len(said) == attempt, f"three failures in a row are one line: {said}"


def _tcp_pair() -> tuple[socket.socket, socket.socket]:
    """Two ends of one local TCP connection: the server's and the client's."""
    with socket.create_server((LOCAL, 0)) as listener:
        far = socket.create_connection(listener.getsockname())
        near, _ = listener.accept()
    return near, far


class _Ends:
    """What a client tells its server: the name it asks for, the lines it reports, each end it hears."""

    def __init__(self) -> None:
        self.entry = ServeEntry("COM9", 0)
        self.name = "COM9"
        self.lines: list[str] = []
        self.ended: list[object] = []

    def report(self, line: str) -> None:
        """Keep the line."""
        self.lines.append(line)

    def client_ended(self, client: object) -> None:
        """Count the end."""
        self.ended.append(client)


class _MeetAtTheCheck(threading.Event):
    """An event whose first two ``is_set`` calls wait for each other, half a second at most.

    Two threads that test it with no lock between them both find it clear,
    which is how two pumps leaving at once both ended a client.  With the
    lock the second never reaches the meeting, the first goes on alone after
    the wait, and the second then finds it set.
    """

    def __init__(self) -> None:
        super().__init__()
        self._meeting = threading.Barrier(2, timeout=0.5)
        self._count_lock = threading.Lock()
        self._calls = 0

    def is_set(self) -> bool:
        """Read the flag, then wait at the meeting on the first two calls, then answer what was read."""
        answer = super().is_set()
        with self._count_lock:
            self._calls += 1
            meets = self._calls <= 2
        if meets:
            try:
                self._meeting.wait()
            except threading.BrokenBarrierError:
                pass
        return answer


class _StallingOpener(_Opener):
    """An opener whose reopens wait for ``release``: a stalled opener, as a slow serial-number lookup is."""

    def __init__(self) -> None:
        super().__init__()
        self.stalled = threading.Event()
        self.release = threading.Event()

    def __call__(self, cfg: dict, *, policy=None) -> _Flaky:
        """The first open, the bridge's, at once; each later one after ``release``."""
        if self.opened:
            self.stalled.set()
            self.release.wait(10.0)
        return super().__call__(cfg, policy=policy)


class TestServeLifecycle:
    """A client ends once, a stop says what it left running and keeps no late port, and a Ctrl+C after the open still stops."""

    @pytest.mark.rule("serve-pumps-joined")
    def test_two_pumps_ending_at_once_end_the_client_once(self):
        """Both pumps leaving together tell the server once: one disconnected line, one breadcrumb rewrite."""
        # Arrange -- the pumps never start; two threads play them, meeting at the check
        from termapy.port_server import _Client

        near, far = _tcp_pair()
        server = _Ends()
        client = _Client(server, FakeSerial(), near, "10.0.0.5")  # ty: ignore[invalid-argument-type] -- a stand-in server
        client._done = _MeetAtTheCheck()
        pumps = [threading.Thread(target=client.end) for _ in range(2)]

        # Act
        for pump in pumps:
            pump.start()
        for pump in pumps:
            pump.join(5.0)
        far.close()

        # Assert
        assert len(server.ended) == 1, "ended once, not once per pump"

    @pytest.mark.rule("serve-pumps-joined")
    def test_a_stop_says_what_it_left_and_closes_a_late_reopen(self, served, monkeypatch):
        """A reopen stalled past the stop's wait is named, and the port it opens afterwards is closed, not kept."""
        # Arrange -- the port is lost, and its reopen stalls
        monkeypatch.setattr(port_server, "_JOIN_S", 0.2)
        opener = _StallingOpener()
        bridge, events = served("COM9", opener=opener)
        opener.opened[0].gone = True
        assert opener.stalled.wait(10.0), "precondition: the reopen is under way"

        # Act
        bridge.stop()
        opener.release.set()
        left = _until(lambda: not _serve_threads())

        # Assert
        assert any("still running 0.2 s after the stop" in line for line in events), events
        assert left, "the accept thread ended once the opener returned"
        assert len(opener.opened) == 2, "precondition: the reopen did open a port"
        assert not opener.opened[1].is_open, (
            "the late port is closed, not kept with no one to close it"
        )
        assert not any("reopened" in line for line in events), "and never announced"

    @pytest.mark.rule("serve-pumps-joined")
    def test_everything_after_the_bridge_opens_is_inside_the_try(self):
        """In run_serve nothing that can take a Ctrl+C runs between Bridge.open and the try whose finally stops the bridge."""
        # Arrange
        import ast

        from termapy import cli_flags

        tree = ast.parse(Path(cli_flags.__file__).read_text(encoding="utf-8"))
        run_serve = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "run_serve"
        )
        body = run_serve.body
        opened = next(
            index for index, stmt in enumerate(body) if "Bridge.open" in ast.unparse(stmt)
        )
        guarded = next(
            index
            for index, stmt in enumerate(body)
            if isinstance(stmt, ast.Try)
            and "bridge.stop()" in "\n".join(map(ast.unparse, stmt.finalbody))
        )

        # Act
        calls = [
            ast.unparse(node)
            for stmt in body[opened + 1 : guarded]
            if not isinstance(stmt, ast.FunctionDef)
            for node in ast.walk(stmt)
            if isinstance(node, ast.Call)
        ]

        # Assert
        assert calls == ["threading.Event()"], "only the stop event is made outside the guarded try"


@pytest.mark.rule("serve-listen-named")
def test_a_host_that_resolves_to_every_address_will_not_listen():
    """What a name resolves to is checked as well as how it is spelled: the wildcard never listens, so a client always has an address to name."""
    # Act
    with pytest.raises(ServeError) as refused:
        Bridge.open([ServeEntry("DEMO", 0)], "0000::", report=lambda line: None)

    # Assert
    assert "every address, which gives a client none to name" in str(refused.value)
