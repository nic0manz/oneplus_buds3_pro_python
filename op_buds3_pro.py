"""
OnePlus Buds Pro 3 - Windows controller (Bluetooth Classic / RFCOMM)

The Buds Pro 3 use a Bluetooth Classic serial channel (SPP/RFCOMM),
not BLE GATT. The app protocol uses 0xAA packets.

Requires: nothing external; it uses the native Windows AF_BLUETOOTH socket.

Usage:
    # ANC
    python op_buds3_pro.py <MAC> anc        # ANC on
    python op_buds3_pro.py <MAC> off        # ANC off
    python op_buds3_pro.py <MAC> trans      # Transparency
    python op_buds3_pro.py <MAC> high       # ANC level High
    python op_buds3_pro.py <MAC> mid        # ANC level Moderate
    python op_buds3_pro.py <MAC> low        # ANC level Low
    python op_buds3_pro.py <MAC> auto       # ANC level Auto

    # EQ Sound Master presets
    python op_buds3_pro.py <MAC> balanced
    python op_buds3_pro.py <MAC> bold
    python op_buds3_pro.py <MAC> serenade
    python op_buds3_pro.py <MAC> bass
    python op_buds3_pro.py <MAC> dynaudio

    # BassWave
    python op_buds3_pro.py <MAC> basswave 3
    python op_buds3_pro.py <MAC> basswave off

    # Battery
    python op_buds3_pro.py <MAC> battery

    # Persistent connection
    python op_buds3_pro.py <MAC> session

Example:
    python op_buds3_pro.py XX:XX:XX:XX:XX:XX anc
"""

import socket
import sys
import time


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_MAC = "XX:XX:XX:XX:XX:XX"
DEFAULT_CHANNEL = 15

BASSWAVE_FEATURE_ID = 0x1D
BASSWAVE_MIN_LEVEL = -5
BASSWAVE_MAX_LEVEL = 5

EQ_BANDS = [62, 250, 1000, 4000, 8000, 16000]


# ---------------------------------------------------------------------------
# Static command packets
# ---------------------------------------------------------------------------

CMD_HELLO = bytes([
    0xAA, 0x07, 0x00, 0x00, 0x00, 0x01, 0x23, 0x00, 0x00, 0x12,
])

CMD_REGISTER = bytes([
    0xAA, 0x0C, 0x00, 0x00, 0x00, 0x85, 0x41, 0x05,
    0x00, 0x00, 0xB5, 0x50, 0xA0, 0x69,
])

# Real Buds Pro 3 mode map, found empirically: OFF=01, ANC=02, TRANS=04.
CMD_ANC_ON = bytes([
    0xAA, 0x0A, 0x00, 0x00, 0x04, 0x04, 0x42, 0x03,
    0x00, 0x01, 0x01, 0x02,
])

CMD_ANC_OFF = bytes([
    0xAA, 0x0A, 0x00, 0x00, 0x04, 0x04, 0x42, 0x03,
    0x00, 0x01, 0x01, 0x01,
])

CMD_TRANSPARENCY = bytes([
    0xAA, 0x0A, 0x00, 0x00, 0x04, 0x04, 0x42, 0x03,
    0x00, 0x01, 0x01, 0x04,
])

CMD_BATTERY = bytes([
    0xAA, 0x07, 0x00, 0x00, 0x06, 0x01, 0x25, 0x00, 0x00,
])

# ANC level commands: payload 04 00 = 01 01 <bitmask16>.
CMD_ANC_HIGH = bytes([
    0xAA, 0x0B, 0x00, 0x00, 0x04, 0x04, 0x42, 0x04,
    0x00, 0x01, 0x01, 0x10, 0x00,
])

CMD_ANC_MODERATE = bytes([
    0xAA, 0x0B, 0x00, 0x00, 0x04, 0x04, 0x42, 0x04,
    0x00, 0x01, 0x01, 0x20, 0x00,
])

CMD_ANC_LOW = bytes([
    0xAA, 0x0B, 0x00, 0x00, 0x04, 0x04, 0x42, 0x04,
    0x00, 0x01, 0x01, 0x40, 0x00,
])

CMD_ANC_AUTO = bytes([
    0xAA, 0x0B, 0x00, 0x00, 0x04, 0x04, 0x42, 0x04,
    0x00, 0x01, 0x01, 0x80, 0x00,
])


# ---------------------------------------------------------------------------
# Packet builders
# ---------------------------------------------------------------------------

def eq_preset_packet(preset: int) -> bytes:
    """Build a Sound Master EQ preset packet."""
    return bytes([
        0xAA, 0x08, 0x00, 0x00, 0x06, 0x04, 0x00, 0x01, 0x00,
        preset & 0xFF,
    ])


def basswave_toggle(on: bool) -> bytes:
    """Build the BassWave on/off packet."""
    return bytes([
        0xAA, 0x09, 0x00, 0x00, 0x03, 0x04, 0x00, 0x02, 0x00,
        BASSWAVE_FEATURE_ID,
        0x01 if on else 0x00,
    ])


def basswave_level(value: int) -> bytes:
    """Build the BassWave level packet. The accepted range is -5..+5."""
    value = max(BASSWAVE_MIN_LEVEL, min(BASSWAVE_MAX_LEVEL, int(value)))

    return bytes([
        0xAA, 0x0A, 0x00, 0x00, 0x1B, 0x04, 0x00, 0x03, 0x00,
        BASSWAVE_MIN_LEVEL & 0xFF,
        BASSWAVE_MAX_LEVEL & 0xFF,
        value & 0xFF,
    ])


def custom_eq_packet(name: str, db_values: list[int], op: int = 1, eq_id: int = 0) -> bytes:
    """Build a named 6-band custom EQ profile packet."""
    db = [max(-6, min(6, int(value))) for value in db_values]
    if len(db) != len(EQ_BANDS):
        raise ValueError(f"expected {len(EQ_BANDS)} dB values")

    name_bytes = name.encode("utf-8")
    payload = bytes([
        op & 0xFF,
        (-6) & 0xFF,
        6,
        eq_id & 0xFF,
        len(name_bytes),
    ])
    payload += name_bytes
    payload += bytes([len(EQ_BANDS)])

    for frequency, gain in zip(EQ_BANDS, db):
        payload += bytes([
            frequency & 0xFF,
            (frequency >> 8) & 0xFF,
            gain & 0xFF,
        ])

    payload_len = len(payload)
    body = bytes([
        0x00, 0x00, 0x18, 0x04, 0x00,
        payload_len & 0xFF,
        (payload_len >> 8) & 0xFF,
    ])

    return bytes([0xAA, len(body) + payload_len]) + body + payload


# ---------------------------------------------------------------------------
# Command registry
# ---------------------------------------------------------------------------

COMMANDS = {
    "anc": (CMD_ANC_ON, "ANC On"),
    "off": (CMD_ANC_OFF, "ANC Off"),
    "trans": (CMD_TRANSPARENCY, "Transparency"),
    "high": (CMD_ANC_HIGH, "ANC High"),
    "mid": (CMD_ANC_MODERATE, "ANC Moderate"),
    "low": (CMD_ANC_LOW, "ANC Low"),
    "auto": (CMD_ANC_AUTO, "ANC Auto"),
    "battery": (CMD_BATTERY, "Battery Query"),
    "balanced": (eq_preset_packet(0x00), "EQ Balanced"),
    "bold": (eq_preset_packet(0x01), "EQ Bold"),
    "serenade": (eq_preset_packet(0x02), "EQ Serenade"),
    "bass": (eq_preset_packet(0x03), "EQ Bass"),
    "dynaudio": (eq_preset_packet(0x07), "EQ DynAudio"),
}


# ---------------------------------------------------------------------------
# Response decoders
# ---------------------------------------------------------------------------

STATUS_MAP = {
    bytes([0x08, 0x00]): "OFF",
    bytes([0x00, 0x01]): "TRANSPARENCY",
    bytes([0x10, 0x00]): "ANC High",
    bytes([0x20, 0x00]): "ANC Moderate",
    bytes([0x40, 0x00]): "ANC Low",
    bytes([0x80, 0x00]): "ANC (Auto transition)",
}

BATTERY_NAMES = {
    0x01: "Left earbud",
    0x02: "Right earbud",
    0x03: "Case",
}


def decode_status(data: bytes) -> str | None:
    """Decode the most meaningful ANC status notification in a packet."""
    marker = bytes([0x05, 0x00, 0x03])
    level = None
    onoff = None
    index = 0

    while True:
        index = data.find(marker, index)
        if index < 0 or index + 7 > len(data):
            break

        key = data[index + 3]
        tail = data[index + 5:index + 7]

        if key == 0x04:
            level = "AUTO -> " + STATUS_MAP.get(tail, tail.hex(" ").upper())
        elif key == 0x01:
            level = STATUS_MAP.get(tail, f"unknown ({tail.hex(' ').upper()})")
        elif key == 0x02:
            onoff = "ANC on" if tail == bytes([0x02, 0x00]) else "ANC off"

        index += 1

    return level or onoff


def decode_battery(data: bytes) -> str | None:
    """Decode battery levels from a battery response packet."""
    marker = bytes([0x81, 0x25])
    index = data.find(marker)

    if index < 0 or index + 4 > len(data):
        return None

    payload_len = data[index + 2] | (data[index + 3] << 8)
    payload = data[index + 4:index + 4 + payload_len]
    if len(payload) < 2:
        return None

    count = payload[1]
    items = payload[2:]
    levels = []

    for item_index in range(count):
        offset = 2 * item_index
        if offset + 1 >= len(items):
            break

        battery_id = items[offset]
        battery_value = items[offset + 1]
        name = BATTERY_NAMES.get(battery_id, f"id{battery_id}")
        levels.append(f"{name}: {battery_value}%")

    return "  |  ".join(levels) if levels else None


def print_decoded_response(data: bytes) -> bool:
    """Print known information from a response packet."""
    status = decode_status(data)
    battery = decode_battery(data)
    printed = False

    if status:
        print(f"Done: {status}")
        printed = True
    if battery:
        print(f"Done: {battery}")
        printed = True

    return printed


# ---------------------------------------------------------------------------
# Bluetooth transport
# ---------------------------------------------------------------------------

def connect_rfcomm(mac: str, channel: int, timeout: float = 5.0) -> socket.socket:
    """Open an RFCOMM socket to the requested Bluetooth device."""
    sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    sock.settimeout(timeout)
    sock.connect((mac, channel))
    return sock


def recv_optional(sock: socket.socket, size: int = 1024, timeout: float = 0.5) -> bytes:
    """Try to receive data without failing when the earbuds stay quiet."""
    try:
        sock.settimeout(timeout)
        return sock.recv(size)
    except (socket.timeout, OSError):
        return b""


def recv_available(sock: socket.socket, attempts: int = 5, timeout: float = 0.8) -> list[bytes]:
    """Collect response packets that may arrive after a command."""
    responses = []

    for _ in range(attempts):
        response = recv_optional(sock, timeout=timeout)
        if not response:
            break
        responses.append(response)

    return responses


def send_packet(sock: socket.socket, packet: bytes, wait: float) -> bytes:
    """Send one packet and return an optional response."""
    sock.send(packet)
    time.sleep(wait)
    return recv_optional(sock)


def perform_handshake(sock: socket.socket) -> None:
    """Send the standard HELLO + REGISTER sequence."""
    send_packet(sock, CMD_HELLO, 1.0)
    send_packet(sock, CMD_REGISTER, 1.5)


class BudsConnection:
    """Reusable connection to the earbuds for sending multiple commands."""

    def __init__(self, mac: str, channel: int = DEFAULT_CHANNEL):
        self.mac = mac
        self.channel = channel
        self.sock: socket.socket | None = None

    def open(self) -> None:
        if self.sock is not None:
            return

        print(f"Connecting to {self.mac} channel {self.channel}...")
        self.sock = connect_rfcomm(self.mac, self.channel)
        print("Connected.")
        perform_handshake(self.sock)

    def close(self) -> None:
        if self.sock is None:
            return

        try:
            self.sock.close()
        finally:
            self.sock = None

    def send_packets(self, packets: list[bytes], label: str) -> None:
        self.open()
        assert self.sock is not None
        printed_response = False

        try:
            for index, packet in enumerate(packets):
                wait = 2.0 if index == len(packets) - 1 else 1.0
                response = send_packet(self.sock, packet, wait)
                if response:
                    printed_response = print_decoded_response(response) or printed_response

            extra_responses = recv_available(self.sock, timeout=1.0)
            for response in extra_responses:
                printed_response = print_decoded_response(response) or printed_response
        except OSError:
            self.close()
            raise

        if not printed_response:
            print(f"Done: {label}")


def send_sequence(mac: str, channel: int, packets: list[bytes], label: str) -> None:
    """Send multiple command packets over the same connection."""
    connection = BudsConnection(mac, channel)
    try:
        connection.send_packets(packets, label)
    finally:
        connection.close()


def send_command(mac: str, channel: int, command: bytes, label: str) -> None:
    """Send a single command packet and print decoded confirmations."""
    connection = BudsConnection(mac, channel)
    try:
        connection.send_packets([command], label)
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def split_mac_and_args(args: list[str]) -> tuple[str, list[str]]:
    """Return the provided MAC address, or DEFAULT_MAC when omitted."""
    if args and ":" in args[0] and len(args[0]) >= 11:
        return args[0], args[1:]

    return DEFAULT_MAC, args


def build_basswave_packets(args: list[str]) -> tuple[list[bytes], str]:
    """Build BassWave packets from CLI/session arguments."""
    value = args[0] if args else "0"

    if value in ("on", "off"):
        return [basswave_toggle(value == "on")], f"BassWave {value}"

    level = int(value)
    return [basswave_toggle(True), basswave_level(level)], f"BassWave {level:+d}"


def build_custom_eq_packet(args: list[str]) -> tuple[list[bytes], str]:
    """Build Custom EQ packet from CLI/session arguments."""
    if len(args) < 7:
        raise ValueError("usage: customeq <name> <db x6>   bands: 62 250 1000 4000 8000 16000 Hz")

    name = args[0]
    db_values = [int(value) for value in args[1:7]]
    return [custom_eq_packet(name, db_values)], f"CustomEQ '{name}' {db_values}"


def build_action_packets(action: str, args: list[str]) -> tuple[list[bytes], str]:
    """Build packets for a user-facing action name."""
    if action == "basswave":
        return build_basswave_packets(args)

    if action == "customeq":
        return build_custom_eq_packet(args)

    if action in COMMANDS:
        command, label = COMMANDS[action]
        return [command], label

    raise ValueError(f"Unknown command: {action}")


def handle_basswave(mac: str, args: list[str]) -> None:
    """Handle: basswave <-5..5 | on | off> [channel]."""
    channel = int(args[1]) if len(args) >= 2 else DEFAULT_CHANNEL
    packets, label = build_basswave_packets(args[:1])
    send_sequence(mac, channel, packets, label)


def handle_custom_eq(mac: str, args: list[str]) -> None:
    """Handle: customeq <name> <db1 db2 db3 db4 db5 db6>."""
    try:
        packets, label = build_custom_eq_packet(args)
    except ValueError as error:
        print(error)
        return

    send_sequence(mac, DEFAULT_CHANNEL, packets, label)


def run_session(mac: str, args: list[str]) -> None:
    """Keep the Bluetooth connection open and send commands from a prompt."""
    channel = int(args[0]) if args else DEFAULT_CHANNEL
    connection = BudsConnection(mac, channel)

    print("Session commands: " + ", ".join(COMMANDS) + ", basswave <n|on|off>, customeq <name> <db x6>")
    print("Type quit to close the connection.")

    try:
        connection.open()

        while True:
            line = input("buds> ").strip()
            if not line:
                continue
            if line.lower() in ("quit", "exit", "q"):
                break

            parts = line.split()
            action = parts[0].lower()
            action_args = parts[1:]

            try:
                packets, label = build_action_packets(action, action_args)
                connection.send_packets(packets, label)
            except ValueError as error:
                print(error)
                print_valid_commands()
            except OSError as error:
                print(f"Connection lost: {error}")
                print("Reconnecting on next command...")
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        connection.close()
        print("Connection closed.")


def print_valid_commands() -> None:
    print("Valid: " + ", ".join(COMMANDS) + ", basswave <n>, customeq <name> <db x6>, session")


def main() -> None:
    mac, args = split_mac_and_args(sys.argv[1:])

    if not args:
        print(__doc__)
        return

    action = args[0].lower()
    action_args = args[1:]

    if action == "session":
        run_session(mac, action_args)
        return

    if action == "basswave":
        handle_basswave(mac, action_args)
        return

    if action == "customeq":
        handle_custom_eq(mac, action_args)
        return

    if action not in COMMANDS:
        print(f"Unknown command: {action}")
        print_valid_commands()
        sys.exit(1)

    channel = int(action_args[0]) if action_args else DEFAULT_CHANNEL
    command, label = COMMANDS[action]
    send_command(mac, channel, command, label)


if __name__ == "__main__":
    main()
