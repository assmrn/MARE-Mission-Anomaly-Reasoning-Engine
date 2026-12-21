"""Add CRC-checked receive support for dialects missing ESC_STATUS."""

import struct


def register(mav):
    # Some pymavlink releases predate common.xml #291. Register only the
    # receive layout so the normal MAVLink 2 parser still checks the frame CRC.
    if 291 not in mav.mavlink_map:
        mav.MAVLINK_MSG_ID_ESC_STATUS = 291

        class EscStatus(mav.MAVLink_message):
            id = 291
            msgname = "ESC_STATUS"
            unpacker = struct.Struct("<Q4i4f4fB")
            orders = (4, 0, 1, 2, 3)
            lengths = (1, 4, 4, 4, 1)
            crc_extra = 10

            def __init__(self, index, time_usec, rpm, voltage, current):
                super().__init__(291, "ESC_STATUS")
                self.index = index
                self.rpm = rpm

        mav.mavlink_map[291] = EscStatus
