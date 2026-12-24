"""Tests for FakeSerial demo device - ASCII, GPS/NMEA, Modbus RTU, and config setup."""

import struct
import time

import pytest

from termapy.demo import FakeSerial, _modbus_add_crc, _modbus_crc
from termapy.folders import FOLDER_PATTERNS, PLUGIN, PROFILE_SUFFIX, PROTO, RUN


@pytest.fixture
def dev() -> FakeSerial:
    """Create a FakeSerial instance for testing."""
    return FakeSerial(baudrate=9600)


def _send_cmd(dev: FakeSerial, cmd: str) -> str:
    """Send an ASCII command and return the response as a string.

    Drains the FakeSerial buffer in chunks so a payload larger than
    4096 bytes (the AT+HELP.JSON v2 profile dump) doesn't get silently
    truncated.
    """
    dev.write(cmd.encode() + b"\r")
    # Skip simulated delay
    time.sleep(0.01)
    chunks: list[bytes] = []
    while True:
        chunk = dev.read(4096)
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks).decode()


# -- FakeSerial basics -----------------------------------------------------


class TestFakeSerialBasics:
    def test_initial_state(self, dev: FakeSerial) -> None:
        """A fresh device is open on port DEMO at the constructor baud with nothing waiting."""
        assert dev.is_open is True, "starts open"
        assert dev.port == "DEMO", "default port name"
        assert dev.baudrate == 9600, "matches constructor arg"
        assert dev.in_waiting == 0, "no data yet"

    def test_close(self, dev: FakeSerial) -> None:
        """close() flips is_open so the engine sees the demo port as disconnected."""
        dev.close()
        assert dev.is_open is False, "closed after close()"

    def test_dtr_rts(self, dev: FakeSerial) -> None:
        """DTR and RTS default high and hold whatever value is assigned, like pyserial."""
        assert dev.dtr is True, "default DTR"
        assert dev.rts is True, "default RTS"
        dev.dtr = False
        dev.rts = False
        assert dev.dtr is False, "DTR toggled off"
        assert dev.rts is False, "RTS toggled off"

    def test_send_break(self, dev: FakeSerial) -> None:
        """send_break() is an accepted no-op, so /port.break works against the demo."""
        dev.send_break()  # no-op, should not raise

    def test_port_setter(self, dev: FakeSerial) -> None:
        """The port name is writable, matching the pyserial attribute the engine sets."""
        dev.port = "COM99"
        assert dev.port == "COM99", "port name updated"

    def test_baudrate_setter(self, dev: FakeSerial) -> None:
        """Baud rate is writable at runtime, so a /cfg baudrate change applies to the demo."""
        dev.baudrate = 115200
        assert dev.baudrate == 115200, "baudrate updated"


# -- ASCII commands --------------------------------------------------------


class TestAsciiCommands:
    def test_at_ok(self, dev: FakeSerial) -> None:
        """The bare AT liveness probe answers OK."""
        actual = _send_cmd(dev, "AT")
        assert "OK" in actual, "AT returns OK"

    def test_at_info(self, dev: FakeSerial) -> None:
        """AT+INFO reports the demo device identity and its uptime."""
        actual = _send_cmd(dev, "AT+INFO")
        assert "Bassomatic v77" in actual, "contains device name"
        assert "Uptime" in actual, "contains uptime"

    def test_at_temp(self, dev: FakeSerial) -> None:
        """AT+TEMP answers with a +TEMP: reading carrying a Celsius unit."""
        actual = _send_cmd(dev, "AT+TEMP")
        assert "+TEMP:" in actual, "contains temp marker"
        assert "C" in actual, "contains unit"

    def test_at_led_on(self, dev: FakeSerial) -> None:
        """AT+LED on is accepted with OK."""
        actual = _send_cmd(dev, "AT+LED on")
        assert "OK" in actual, "LED on accepted"

    def test_at_led_off(self, dev: FakeSerial) -> None:
        """AT+LED off is accepted after the LED was switched on."""
        _send_cmd(dev, "AT+LED on")
        actual = _send_cmd(dev, "AT+LED off")
        assert "OK" in actual, "LED off accepted"

    def test_at_led_toggle_affects_status(self, dev: FakeSerial) -> None:
        """LED state is real device state: switching it on shows up in AT+STATUS."""
        # Assign
        _send_cmd(dev, "AT+LED on")
        # Act
        actual = _send_cmd(dev, "AT+STATUS")
        # Assert
        assert "LED: ON" in actual, "status shows LED on"

    def test_at_led_no_arg(self, dev: FakeSerial) -> None:
        """AT+LED with no on/off argument is an ERROR, not a silent toggle."""
        actual = _send_cmd(dev, "AT+LED")
        assert "ERROR" in actual, "missing arg is an error"

    def test_at_status(self, dev: FakeSerial) -> None:
        """AT+STATUS reports both the LED state and the uptime."""
        actual = _send_cmd(dev, "AT+STATUS")
        assert "LED:" in actual, "contains LED state"
        assert "Uptime:" in actual, "contains uptime"

    def test_at_reset(self, dev: FakeSerial) -> None:
        """AT+RESET replays the boot banner through to the Ready line."""
        actual = _send_cmd(dev, "AT+RESET")
        assert "Boot" in actual, "contains boot marker"
        assert "Ready" in actual, "contains ready marker"

    def test_mem_dump(self, dev: FakeSerial) -> None:
        """A mem dump labels its first row with the start address as eight hex digits."""
        actual = _send_cmd(dev, "mem 0x1000 32")
        assert "00001000:" in actual, "contains address"

    def test_mem_deterministic(self, dev: FakeSerial) -> None:
        """Memory content is a function of address, so repeated dumps match byte for byte."""
        # Assign
        actual_first = _send_cmd(dev, "mem 0x100 16")
        # Act
        actual_second = _send_cmd(dev, "mem 0x100 16")
        # Assert
        assert actual_first == actual_second, "same addr produces same output"

    def test_mem_no_addr(self, dev: FakeSerial) -> None:
        """A bare mem is refused with the monitor's own error, not a default-address dump."""
        actual = _send_cmd(dev, "mem")
        assert actual.startswith("err: expected hex address"), "a real monitor refuses a bare mem"

    def test_help_json(self, dev: FakeSerial) -> None:
        """AT+HELP.JSON returns valid JSON with device commands."""
        import json as _json

        actual = _send_cmd(dev, "AT+HELP.JSON")
        data = _json.loads(actual)
        assert "commands" in data, "has commands wrapper"
        cmds = data["commands"]
        assert "AT" in cmds, "lists AT command"
        assert "mem" in cmds, "lists mem command"

    def test_help_text(self, dev: FakeSerial) -> None:
        """AT+HELP returns a human-readable command list (not JSON)."""
        text = _send_cmd(dev, "AT+HELP")
        assert not text.lstrip().startswith("{"), "AT+HELP is text, not JSON"
        assert "AT command help" in text, "has a readable header"
        assert "AT+LED" in text and "Control LED" in text, "lists a command with its help"

    def test_help_text_covers_catalog(self, dev: FakeSerial) -> None:
        """AT+HELP is derived from the same descriptor as AT+HELP.JSON, so
        every cataloged command name appears in the text list (no drift)."""
        import json as _json

        catalog = _json.loads(_send_cmd(dev, "AT+HELP.JSON"))["commands"]
        text = _send_cmd(dev, "AT+HELP")
        missing = [name for name in catalog if name not in text]
        assert missing == [], f"every catalog command appears in AT+HELP; missing: {missing}"

    def test_unknown_cmd(self, dev: FakeSerial) -> None:
        """An unrecognized command is an ERROR that echoes the offending text back."""
        actual = _send_cmd(dev, "BOGUS")
        assert "ERROR" in actual, "unknown command is an error"
        assert "BOGUS" in actual, "includes the bad command"

    def test_partial_write(self, dev: FakeSerial) -> None:
        """Writing bytes in chunks still produces a response."""
        dev.write(b"AT")
        time.sleep(0.005)
        assert dev.in_waiting == 0, "no response yet (incomplete)"
        dev.write(b"\r")
        time.sleep(0.01)
        actual = dev.read(4096).decode()
        assert "OK" in actual, "got response after line ending"

    def test_empty_line(self, dev: FakeSerial) -> None:
        """A blank line gets only a line ending back, no OK and no ERROR."""
        dev.write(b"\r")
        time.sleep(0.01)
        actual = dev.read(4096).decode()
        assert actual == "\r\n", "empty line returns just CRLF"


# -- AT+EOL (device response line ending) ----------------------------------


@pytest.mark.timing
class TestResetCircuit:
    """DTR and RTS reach the DEMO as on an ESP32 dev board's auto-reset circuit.

    timing: the chip resets only when RTS stays on for its reset time.
    """

    # Past the DEMO's reset time, which a hold must reach to reset the chip.
    _HOLD_S = 0.06

    _CHIP_RESET = (
        "[ROM] Chip reset (RTS)\r\n[Boot] Bassomatic v77 v1.0\r\n"
        "[Boot] Hardware OK\r\n[Boot] Ready\r\n"
    )

    @staticmethod
    def _drain(dev: FakeSerial) -> str:
        """What the device has sent since the last read."""
        return dev.read(4096).decode()

    def test_rts_on_with_dtr_off_holds_the_chip_and_rts_off_boots_it(self, dev: FakeSerial) -> None:
        """Held past its reset time the DEMO reads nothing; released, it boots; twice over, as the reset script runs."""
        for _ in range(2):
            # Arrange: the script's lines; the port opens with both on
            dev.dtr = False
            dev.rts = True
            time.sleep(self._HOLD_S)

            # Act
            held_reply = _send_cmd(dev, "AT+STATUS")
            dev.rts = False
            boot = self._drain(dev)

            # Assert
            assert held_reply == "", "a chip held in reset reads nothing"
            assert boot == self._CHIP_RESET
            assert "LED:" in _send_cmd(dev, "AT+STATUS"), "running again"

    def test_a_line_toggle_with_dtr_on_resets_nothing(self, dev: FakeSerial) -> None:
        """RTS toggled with DTR on, and a line written at its own level, leave the program running."""
        # Arrange
        _send_cmd(dev, "AT+LED on")

        # Act
        dev.rts = False
        dev.rts = True
        dev.dtr = True
        silence = self._drain(dev)

        # Assert
        assert silence == "", "no reset"
        assert "LED: ON" in _send_cmd(dev, "AT+STATUS"), "state kept"

    def test_a_chip_reset_starts_the_program_again(self, dev: FakeSerial) -> None:
        """A chip reset clears what AT+RESET clears: the LED goes off."""
        # Arrange
        _send_cmd(dev, "AT+LED on")

        # Act
        dev.dtr = False
        time.sleep(self._HOLD_S)
        dev.rts = False
        self._drain(dev)

        # Assert
        assert "LED: OFF" in _send_cmd(dev, "AT+STATUS")

    def test_a_hold_just_past_the_reset_time_resets_every_time(self) -> None:
        """A hold 5 ms past the DEMO's reset time resets the chip each time, on every Python.

        Windows' time.monotonic ticks every 15.6 ms before Python 3.13, so a
        hold measured with it could read under the reset time and miss.
        """
        # Arrange
        hold_s = FakeSerial.RESET_HOLD_S + 0.005
        missed = 0

        # Act
        for _ in range(40):
            dev = FakeSerial()
            dev.dtr = False
            dev.rts = True
            time.sleep(hold_s)
            dev.rts = False
            missed += "Chip reset" not in self._drain(dev)
            dev.close()

        # Assert
        assert missed == 0, f"{missed} of 40 holds of {hold_s * 1000:.0f} ms reset nothing"

    def test_a_pulse_shorter_than_the_reset_time_resets_nothing(self, dev: FakeSerial) -> None:
        """RTS on for 10 ms with DTR off is too short to reset the chip: the program keeps running."""
        # Arrange: RTS off before DTR, so lowering DTR holds nothing
        _send_cmd(dev, "AT+LED on")
        dev.rts = False
        dev.dtr = False
        self._drain(dev)

        # Act
        dev.rts = True
        time.sleep(0.01)
        dev.rts = False
        silence = self._drain(dev)

        # Assert
        assert silence == "", "no reset"
        assert "LED: ON" in _send_cmd(dev, "AT+STATUS"), "state kept"


class TestEolCommand:
    """AT+EOL switches the device's response line ending (rx_newline test aid)."""

    def test_query_default_crlf(self, dev: FakeSerial) -> None:
        """AT+EOL? reports crlf until something changes it."""
        # Act
        dev.write(b"AT+EOL?\r")
        time.sleep(0.01)
        actual = dev.read(4096)

        # Assert
        assert actual == b"+EOL:crlf\r\n", "reports crlf by default"

    def test_set_cr_switches_all_responses(self, dev: FakeSerial) -> None:
        """After AT+EOL=cr every response line, including the ack, ends in bare CR."""
        # Act -- switch to bare CR, then read a multi-line response
        dev.write(b"AT+EOL=cr\r")
        time.sleep(0.01)
        ack = dev.read(4096)
        dev.write(b"AT+INFO\r")
        time.sleep(0.01)
        info = dev.read(4096)

        # Assert
        assert ack == b"OK\r", "ack itself uses the new CR ending"
        assert b"\r\n" not in info, "no CRLF remains in cr mode"
        assert info.count(b"\r") >= 3, "multi-line response terminated by bare CR"

    def test_set_lf(self, dev: FakeSerial) -> None:
        """AT+EOL=lf makes later responses end in bare LF."""
        # Act
        dev.write(b"AT+EOL=lf\r")
        time.sleep(0.01)
        dev.read(4096)
        dev.write(b"AT\r")
        time.sleep(0.01)
        actual = dev.read(4096)

        # Assert
        assert actual == b"OK\n", "AT ack uses bare LF"

    def test_crlf_restores_default(self, dev: FakeSerial) -> None:
        """AT+EOL=crlf undoes a prior switch, for its own ack and for later responses."""
        # Arrange -- switch away, then back
        dev.write(b"AT+EOL=cr\r")
        time.sleep(0.01)
        dev.read(4096)

        # Act
        dev.write(b"AT+EOL=crlf\r")
        time.sleep(0.01)
        ack = dev.read(4096)
        dev.write(b"AT\r")
        time.sleep(0.01)
        at = dev.read(4096)

        # Assert
        assert ack == b"OK\r\n", "crlf ack uses CRLF"
        assert at == b"OK\r\n", "responses back to CRLF"

    def test_invalid_token_rejected(self, dev: FakeSerial) -> None:
        """An unknown line-ending token is an ERROR, leaving the current ending alone."""
        # Act
        dev.write(b"AT+EOL=xyz\r")
        time.sleep(0.01)
        actual = dev.read(4096)

        # Assert
        assert actual.startswith(b"ERROR"), "invalid token rejected"


# -- GPS / NMEA commands ---------------------------------------------------


class TestGpsNmea:
    def test_gpgga_sentence(self, dev: FakeSerial) -> None:
        """$GPGGA returns a GGA fix at the fixed demo coordinates with a checksum."""
        actual = _send_cmd(dev, "$GPGGA")
        assert actual.startswith("$GPGGA,"), "GGA sentence"
        assert ",4735.7120,N," in actual, "Lumen Field latitude"
        assert ",12219.8960,W," in actual, "Lumen Field longitude"
        assert actual.strip().endswith("*" + actual.strip()[-2:]), "has checksum"

    def test_gprmc_sentence(self, dev: FakeSerial) -> None:
        """$GPRMC returns an RMC sentence at the demo position with a valid (A) fix."""
        actual = _send_cmd(dev, "$GPRMC")
        assert actual.startswith("$GPRMC,"), "RMC sentence"
        assert ",4735.7120,N," in actual, "latitude"
        assert ",12219.8960,W," in actual, "longitude"
        assert ",A," in actual, "fix valid"

    def test_gpgsa_sentence(self, dev: FakeSerial) -> None:
        """$GPGSA reports automatic mode with a 3D fix."""
        actual = _send_cmd(dev, "$GPGSA")
        assert actual.startswith("$GPGSA,"), "GSA sentence"
        assert ",A,3," in actual, "auto mode, 3D fix"

    def test_gpgsv_multiple_messages(self, dev: FakeSerial) -> None:
        """Satellites-in-view spans several GSV sentences, since each holds only four."""
        actual = _send_cmd(dev, "$GPGSV")
        lines = [line for line in actual.strip().split("\r\n") if line.startswith("$GPGSV")]
        assert len(lines) >= 2, "9 sats = at least 2 messages (4 per msg)"
        assert lines[0].startswith("$GPGSV,"), "valid GSV sentence"

    def test_gpgga_checksum_valid(self, dev: FakeSerial) -> None:
        """The NMEA checksum is the XOR of every byte between $ and *, in uppercase hex."""
        actual = _send_cmd(dev, "$GPGGA").strip()
        # Extract body between $ and *
        body = actual[1 : actual.rfind("*")]
        expected_cs = 0
        for ch in body:
            expected_cs ^= ord(ch)
        actual_cs = actual[actual.rfind("*") + 1 :]
        assert actual_cs == f"{expected_cs:02X}", "checksum matches"

    def test_pmtk_acknowledged(self, dev: FakeSerial) -> None:
        """A PMTK rate command is acked with PMTK001 naming the command and success flag 3."""
        actual = _send_cmd(dev, "$PMTK220,1000")
        assert "$PMTK001,220,3*" in actual, "acknowledged with success"

    def test_pmtk_config_sentence(self, dev: FakeSerial) -> None:
        """A PMTK314 output-config sentence with many fields is acked as a success."""
        actual = _send_cmd(dev, "$PMTK314,0,1,0,1,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0")
        assert "$PMTK001,314,3*" in actual, "acknowledged"

    def test_pmtk_invalid(self, dev: FakeSerial) -> None:
        """A PMTK sentence with no command number is an ERROR."""
        actual = _send_cmd(dev, "$PMTK")
        assert "ERROR" in actual, "too short"

    def test_unknown_gp_command(self, dev: FakeSerial) -> None:
        """An unknown $GP query is an ERROR naming the bad sentence."""
        actual = _send_cmd(dev, "$GPXYZ")
        assert "ERROR" in actual, "unknown NMEA query"
        assert "GPXYZ" in actual, "includes the bad command"

    def test_help_json_lists_gps(self, dev: FakeSerial) -> None:
        """AT+HELP.JSON includes GPS commands."""
        import json as _json

        cmds = _json.loads(_send_cmd(dev, "AT+HELP.JSON"))["commands"]
        assert "$GPGGA" in cmds, "GPS position fix in JSON"
        assert "$GPRMC" in cmds, "GPS nav data in JSON"


# -- Binary Modbus --------------------------------------------------------


class TestModbus:
    def _build_read_request(self, slave_id: int, start_reg: int, num_regs: int) -> bytes:
        """Build a Modbus read holding registers request (func 0x03)."""
        payload = struct.pack(">BBH H", slave_id, 0x03, start_reg, num_regs)
        return _modbus_add_crc(payload)

    def _build_write_request(self, slave_id: int, reg_addr: int, value: int) -> bytes:
        """Build a Modbus write single register request (func 0x06)."""
        payload = struct.pack(">BBH H", slave_id, 0x06, reg_addr, value)
        return _modbus_add_crc(payload)

    def test_modbus_read_registers(self, dev: FakeSerial) -> None:
        """Function 0x03 answers with slave id, byte count, register data and a valid CRC."""
        # Assign
        request = self._build_read_request(slave_id=1, start_reg=0, num_regs=2)
        # Act
        dev.write(request)
        time.sleep(0.01)
        response = dev.read(4096)
        # Assert
        assert len(response) >= 9, "header(3) + data(4) + crc(2)"
        assert response[0] == 1, "slave id echoed"
        assert response[1] == 0x03, "function code"
        assert response[2] == 4, "byte count (2 regs * 2 bytes)"
        # Verify CRC
        payload = response[:-2]
        expected_crc = _modbus_crc(payload)
        actual_crc = struct.unpack("<H", response[-2:])[0]
        assert actual_crc == expected_crc, "valid CRC"

    def test_modbus_write_register(self, dev: FakeSerial) -> None:
        """Function 0x06 echoes the request, so register and value come back unchanged."""
        # Assign
        request = self._build_write_request(slave_id=1, reg_addr=10, value=0x1234)
        # Act
        dev.write(request)
        time.sleep(0.01)
        response = dev.read(4096)
        # Assert - write single register echoes the request
        assert len(response) == len(request), "same length as request"
        # Verify the payload matches (excluding CRC)
        assert response[0] == 1, "slave id"
        assert response[1] == 0x06, "function code"
        reg = struct.unpack(">H", response[2:4])[0]
        val = struct.unpack(">H", response[4:6])[0]
        assert reg == 10, "register address echoed"
        assert val == 0x1234, "value echoed"

    def test_modbus_bad_crc(self, dev: FakeSerial) -> None:
        """A frame with a bad CRC gets a 5-byte exception reply with the error bit set."""
        # Assign - valid frame but corrupt the CRC
        request = self._build_read_request(slave_id=1, start_reg=0, num_regs=1)
        bad_request = request[:-2] + b"\xff\xff"
        # Act
        dev.write(bad_request)
        time.sleep(0.01)
        response = dev.read(4096)
        # Assert - exception response
        assert len(response) == 5, "slave + func|0x80 + exception + crc(2)"
        assert response[1] == (0x03 | 0x80), "error flag set on func code"

    def test_modbus_unknown_function(self, dev: FakeSerial) -> None:
        """An unsupported function code gets exception 0x01, illegal function."""
        # Assign - function code 0x10 not supported
        payload = struct.pack(">BB", 1, 0x10) + b"\x00\x00"
        request = _modbus_add_crc(payload)
        # Act
        dev.write(request)
        time.sleep(0.01)
        response = dev.read(4096)
        # Assert - exception response with illegal function code
        assert response[1] == (0x10 | 0x80), "error flag on original func"
        assert response[2] == 0x01, "illegal function exception"


# -- Modbus CRC helper -----------------------------------------------------


class TestModbusCrc:
    def test_known_value(self) -> None:
        """Verify CRC against a known Modbus example."""
        # Standard example: slave=1, func=3, start=0, count=1
        data = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x01])
        actual = _modbus_crc(data)
        assert actual == 0x0A84, "known CRC for this payload"

    def test_add_crc_roundtrip(self) -> None:
        """_modbus_add_crc appends the CRC little-endian, so recomputing it matches."""
        data = b"\x01\x03\x00\x00\x00\x01"
        framed = _modbus_add_crc(data)
        # Verify the CRC of the full frame (excluding last 2 bytes) matches
        actual = _modbus_crc(framed[:-2])
        expected = struct.unpack("<H", framed[-2:])[0]
        assert actual == expected, "roundtrip CRC matches"


# -- Demo config setup -----------------------------------------------------


class TestTerminalKeys:
    """A lone Ctrl-C, Ctrl-D or Esc is a keystroke: the device drops it rather than read a Modbus frame."""

    @pytest.mark.parametrize("key", [b"\x1b", b"\x03", b"\x04", b"\x01", b"\x1a", b"\x7f"])
    def test_repeated_lone_keys_draw_no_reply(self, dev: FakeSerial, key: bytes) -> None:
        """Eight presses of one control key, each written alone, get no binary error reply (four once read as a frame)."""
        # Act
        for _ in range(8):
            dev.write(key)
        time.sleep(0.01)

        # Assert
        assert dev.read(4096) == b"", "no reply to keystrokes"

    def test_a_command_after_keys_still_answers(self, dev: FakeSerial) -> None:
        """Keys leave no residue: the next command is read cleanly."""
        # Arrange
        for key in (b"\x1b", b"\x03", b"\x04", b"\x1b"):
            dev.write(key)

        # Act
        actual = _send_cmd(dev, "AT")

        # Assert
        assert actual == "OK\r\n"

    def test_a_bare_enter_still_reaches_the_device(self, dev: FakeSerial) -> None:
        """A lone CR is a line ending, not a key to drop: the empty line is answered."""
        # Act
        dev.write(b"\r")
        time.sleep(0.01)

        # Assert
        assert dev.read(4096) == b"\r\n", "an empty line gets its empty answer"

    def test_a_whole_modbus_frame_for_slave_three_still_answers(self, dev: FakeSerial) -> None:
        """A frame whose first byte is 03 arrives whole, so it is still a frame, not a keystroke."""
        # Arrange
        request = _modbus_add_crc(struct.pack(">BBH H", 3, 0x03, 0, 1))

        # Act
        dev.write(request)
        time.sleep(0.01)
        response = dev.read(4096)

        # Assert
        assert response[:2] == b"\x03\x03", "slave 3 answers its read"


class TestDemoConfigSetup:
    def test_setup_creates_files(self, tmp_path) -> None:
        """--demo setup writes the config, run/ and proto/ folders, and the probe plugin."""
        from termapy.config import setup_demo_config

        # Act
        config_path = setup_demo_config(tmp_path)
        # Assert
        assert config_path.exists(), "config file created"
        assert (tmp_path / "demo" / "run").is_dir(), "run dir created"
        assert (tmp_path / "demo" / "proto").is_dir(), "proto dir created"
        assert (tmp_path / "demo" / "plugin" / "probe.py").exists(), "demo plugin copied"
        assert (tmp_path / "demo" / "dev" / "console.device.json").exists(), "device file copied"

    @pytest.mark.rule("demo-ships-every-file")
    @pytest.mark.parametrize("folder", [RUN, PROTO, PLUGIN])
    def test_setup_ships_every_file_in_the_folder(self, tmp_path, folder) -> None:
        """Every file the demo package ships in run/, proto/ and plugin/ lands in the demo folder: a typed copy list left traffic.py out for months and zmodem_demo.run for a week."""
        import importlib.resources

        from termapy.config import setup_demo_config
        from termapy.matching import matches

        # Arrange
        package = importlib.resources.files("termapy.builtins.demo") / folder
        expected = sorted(
            entry.name
            for entry in package.iterdir()
            if entry.is_file()
            and not entry.name.startswith("_")
            and matches(entry.name, FOLDER_PATTERNS[folder])
        )

        # Act
        config_path = setup_demo_config(tmp_path)

        # Assert
        actual = sorted(
            path.name for path in (config_path.parent / folder).iterdir() if path.is_file()
        )
        assert expected, f"the demo package ships files in {folder}/"
        assert actual == expected, f"a shipped {folder}/ file is missing from the demo folder"

    @pytest.mark.rule("demo-ships-every-file")
    def test_setup_adds_a_newly_shipped_file_and_keeps_an_edited_one(self, tmp_path) -> None:
        """A second --demo brings a script the folder lacks and leaves an edited one alone, so an upgrade adds what is new without overwriting work."""
        from termapy.config import setup_demo_config

        # Arrange -- a demo folder from before a script shipped, with one edited script
        run_dir = setup_demo_config(tmp_path).parent / RUN
        (run_dir / "zmodem_demo.run").unlink()
        edited = run_dir / "welcome.run"
        edited.write_text("# Mine\n", encoding="utf-8")

        # Act
        setup_demo_config(tmp_path)

        # Assert
        assert (run_dir / "zmodem_demo.run").is_file(), "the newly shipped script arrives"
        assert edited.read_text(encoding="utf-8") == "# Mine\n", "an edited script is kept"

    @pytest.mark.rule("demo-loads-its-profile")
    def test_the_config_names_a_profile_the_setup_ships(self, tmp_path) -> None:
        """The demo's profile_path names a profile that setup writes beside the config, and it validates."""
        import json

        from termapy.config import cfg_relative_path, setup_demo_config
        from termapy.profile import load_profile, validate_profile

        # Arrange
        config_path = setup_demo_config(tmp_path)
        cfg = json.loads(config_path.read_text(encoding="utf-8"))

        # Act
        profile = cfg_relative_path(str(config_path), cfg["profile_path"], PROFILE_SUFFIX)

        # Assert
        assert profile.is_file(), "the profile the config names is in the demo folder"
        result = validate_profile(load_profile(profile))
        assert result.ok, f"the shipped profile is valid: {result.errors}"

    @pytest.mark.slow
    @pytest.mark.rule("demo-loads-its-profile")
    def test_the_welcome_lists_the_device_commands(self, tmp_path) -> None:
        """A fresh demo in the CLI loads its profile at connect, so the welcome lists the device's commands (missing 2026-05-14 to 2026-12-03)."""
        import os
        import subprocess
        import sys

        # Arrange
        cfg_root = tmp_path / "termapy_cfg"
        cfg_root.mkdir()

        # Act -- the interactive CLI runs the connect commands; one line ends it
        session = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; "
                f"sys.argv = ['termapy', '--cli', '--demo', '--no-color', "
                f"'--term-width', '120', '--cfg-dir', {str(cfg_root)!r}]; "
                "from termapy.entry import main; main()",
            ],
            input="/exit\n",
            capture_output=True,
            env=dict(os.environ),
            text=True,
            timeout=120,
        )

        # Assert
        assert session.returncode == 0, session.stderr
        assert "-- Target Device --" in session.stdout, "the welcome lists the device's commands"
        assert "No device commands available" not in session.stdout, "and never says there are none"

    def test_setup_creates_only_the_folders_it_populates(self, tmp_path) -> None:
        """``--demo`` ships run/ proto/ plugin/ sym/ dev/; the rest appear on first use."""
        from termapy.config import setup_demo_config

        # Act
        config_path = setup_demo_config(tmp_path)

        # Assert
        actual = sorted(path.name for path in config_path.parent.iterdir() if path.is_dir())
        expected = ["dev", "plugin", "proto", "run", "sym"]
        assert actual == expected, "no empty ss/ cap/ prof/ viz/ shipped with the demo"

    @pytest.mark.rule("cfg-written-in-order")
    def test_setup_writes_the_standard_order(self, tmp_path) -> None:
        """--demo copies demo.cfg as it is, so the template keeps DEFAULT_CFG's order."""
        import json

        from termapy.config import ordered_cfg, setup_demo_config

        # Act
        written = json.loads(setup_demo_config(tmp_path).read_text(encoding="utf-8"))

        # Assert
        assert json.dumps(written) == json.dumps(ordered_cfg(written)), (
            "reorder builtins/demo/demo.cfg's entries into DEFAULT_CFG's order"
        )

    def test_setup_idempotent(self, tmp_path) -> None:
        """Running demo setup again leaves an existing config untouched, keeping user edits."""
        from termapy.config import setup_demo_config

        # Assign
        config_path = setup_demo_config(tmp_path)
        first_mtime = config_path.stat().st_mtime
        # Act
        time.sleep(0.05)
        setup_demo_config(tmp_path)
        # Assert
        second_mtime = config_path.stat().st_mtime
        assert second_mtime == first_mtime, "file not overwritten"
