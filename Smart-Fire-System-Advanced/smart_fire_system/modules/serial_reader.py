"""Arduino serial reader (used in "Arduino Serial Mode").

The Arduino sends text lines over USB. Two formats are understood and can be mixed::

    S3:1                      legacy verdict      (1 = FIRE, 0 = NORMAL)
    S3:F=1,G=640,T=71.5       raw multi-sensor    (F = flame 0/1, G = MQ-2 ADC 0-1023, T = deg C)

Any of F, G, T may be left out when that sensor is not installed.

:class:`ArduinoSerialReader` exposes the same ``read_sensor_data()`` method as
the simulator, so the rest of the application cannot tell the difference.

pyserial is imported defensively: the app still starts (in Simulation Mode) even
if pyserial is not installed or no Arduino is connected.
"""
from __future__ import annotations

import re
import time

try:  # pragma: no cover - depends on the environment
    import serial
    from serial.tools import list_ports
except ImportError:  # pyserial not installed
    serial = None  # type: ignore[assignment]
    list_ports = None  # type: ignore[assignment]

import config
from modules.fire_detection import Reading, SensorReading

# Matches "S3:1", "s3 : 0" ... anywhere in a line (so "S1:0,S2:1" works too).
_READING_PATTERN = re.compile(r"\b(S\d+)\s*:\s*([01])\b", re.IGNORECASE)
# Matches "S3:F=1,G=640,T=71.5" (whole line).
_RICH_PATTERN = re.compile(r"^\s*(S\d+)\s*:\s*((?:[FGT]\s*=\s*-?\d+(?:\.\d+)?\s*,?\s*)+)$", re.IGNORECASE)
_FIELD_PATTERN = re.compile(r"([FGT])\s*=\s*(-?\d+(?:\.\d+)?)", re.IGNORECASE)
_MAX_BUFFER_CHARS = 4096


class SerialConnectionError(RuntimeError):
    """Raised when the serial port cannot be opened."""


def parse_sensor_text(text: str) -> dict[str, int]:
    """Turn protocol text into readings.

    >>> parse_sensor_text("S1:0\\nS3:1")
    {'S1': 0, 'S3': 1}

    Malformed pieces are silently ignored (serial noise is normal).
    """
    return {sid.upper(): int(value) for sid, value in _READING_PATTERN.findall(text)}


def parse_readings(text: str) -> dict[str, Reading]:
    """Parse legacy (``S3:1``) AND raw multi-sensor (``S3:F=1,G=640,T=71.5``) lines.

    >>> parse_readings("S1:0\\nS3:F=1,G=640,T=71.5")["S3"]
    SensorReading(flame=1, smoke=640.0, temp=71.5)

    Malformed lines are ignored. Legacy values stay plain ints.
    """
    result: dict[str, Reading] = {}
    for line in text.splitlines():
        rich = _RICH_PATTERN.match(line)
        if rich:
            fields = {k.upper(): float(v) for k, v in _FIELD_PATTERN.findall(rich.group(2))}
            flame = int(fields["F"]) if "F" in fields else None
            result[rich.group(1).upper()] = SensorReading(flame=flame, smoke=fields.get("G"),
                                                          temp=fields.get("T"))
        else:
            result.update(parse_sensor_text(line))
    return result


def list_serial_ports() -> list[str]:
    """Names of serial ports currently visible to the computer (e.g. ['COM3'])."""
    if list_ports is None:
        return []
    return [p.device for p in list_ports.comports()]


class ArduinoSerialReader:
    """Non-blocking reader: call :meth:`read_sensor_data` as often as you like."""

    def __init__(
        self,
        port: str,
        baud_rate: int = config.SERIAL_DEFAULT_BAUD,
        timeout: float = config.SERIAL_READ_TIMEOUT_S,
    ) -> None:
        self.port = port
        self.baud_rate = baud_rate
        self.timeout = timeout
        self.last_error: str | None = None
        self._serial = None
        self._buffer = ""
        self._latest: dict[str, Reading] = {}
        self.last_seen: dict[str, float] = {}      # sensor id -> epoch seconds of the last line

    # ------------------------------------------------------------ connection
    @property
    def is_connected(self) -> bool:
        return self._serial is not None and getattr(self._serial, "is_open", False)

    def connect(self) -> None:
        """Open the port. Raises :class:`SerialConnectionError` with a readable message."""
        if serial is None:
            raise SerialConnectionError("pyserial is not installed. Run: pip install pyserial")
        try:
            # serial_for_url accepts normal names ("COM3", "/dev/ttyACM0") and
            # test URLs such as "loop://".
            self._serial = serial.serial_for_url(
                self.port, baudrate=self.baud_rate, timeout=self.timeout
            )
        except (serial.SerialException, OSError, ValueError) as exc:
            self._serial = None
            self.last_error = str(exc)
            raise SerialConnectionError(
                f"Could not open {self.port!r}: {exc}. "
                "Check the port name, close the Arduino Serial Monitor, and try again."
            ) from exc
        self.last_error = None
        # NOTE: opening the port resets an Arduino Uno; it needs ~2 s before data arrives.

    def close(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            except (OSError, Exception):  # noqa: BLE001 - closing must never crash the UI
                pass
        self._serial = None

    # --------------------------------------------------------------- reading
    def read_sensor_data(self) -> dict[str, Reading]:
        """Return the latest known value of every sensor seen so far.

        Only COMPLETE lines are parsed; a half-received line waits in the
        buffer until its newline arrives.
        """
        if not self.is_connected:
            return dict(self._latest)
        try:
            waiting = self._serial.in_waiting
            if waiting:
                self._buffer += self._serial.read(waiting).decode("utf-8", errors="ignore")
        except Exception as exc:  # noqa: BLE001 - cable unplugged, port lost, ...
            self.last_error = f"Serial connection lost: {exc}"
            self.close()
            return dict(self._latest)

        *complete_lines, self._buffer = self._buffer.split("\n")
        self._buffer = self._buffer[-_MAX_BUFFER_CHARS:]
        now = time.time()
        for line in complete_lines:
            parsed = parse_readings(line)
            self._latest.update(parsed)
            self.last_seen.update({sid: now for sid in parsed})
        return dict(self._latest)
