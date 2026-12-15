# code.py: CAN frames sent and received by Python functions on BIO cores
#
# Copyright (c) 2026 Armstrong Subero
# SPDX-License-Identifier: Apache-2.0
#
# Join PB11, PB12 and PB13 with a 4.7 k resistor to 3.3 V,
# or use a CAN transceiver with PB11 and PB13 to TXD and PB12 to RXD.

import biorun

TX_PIN = 11
RX_PIN = 12
ACK_PIN = 13

BITRATE = 125000
BIT = biorun.FCLK_HZ // BITRATE
SAMPLE = BIT * 3 // 4
EDGE_BY = BIT - SAMPLE + BIT // 8
QUIET = BIT * 10

POLY = 0x4599
HEAD_BITS = 19
CRC_BITS = 15
TAIL_BITS = 9

SENT = 1
NO_ACK = 0
BUS_FAULT = 2
GOOD = 0x80000000


def can_tx(tx, rx):
    release(tx)

    while True:
        count = get()
        ack_at = count - TAIL_BITS
        word = 0
        idle = 0
        status = NO_ACK

        while idle < 22:
            tick()
            idle = idle + 1 if sample(rx) else 0

        for i in range(count):
            if (i & 31) == 0:
                word = get()

            bit = (word >> 31) & 1
            word <<= 1

            tick()

            if bit:
                release(tx)
            else:
                drive(tx, 0)

            tick()
            seen = sample(rx)

            if i == ack_at:
                if not seen:
                    status = SENT
            elif seen != bit:
                status = BUS_FAULT
                break

        release(tx)

        while i < count - 1:
            if (i & 31) == 31:
                get()

            i += 1

        put(status)


def can_sync(rx, at, level):
    if level:
        while since(at) < EDGE_BY:
            if sample(rx) == 0:
                return since(at) + SAMPLE

    return BIT


def can_rx(rx, ack):
    release(ack)

    while True:
        at = mark()

        while since(at) < QUIET:
            if sample(rx) == 0:
                at = mark()

        wait_fall(rx)
        at = mark()
        until(at, SAMPLE)
        at += SAMPLE
        due = BIT

        last = 0
        run = 1
        crc = 0
        got = 0
        count = 1
        total = HEAD_BITS + CRC_BITS
        ident = 0
        size = 0
        first = 0
        second = 0
        fault = 0

        while count < total:
            until(at, due)
            at += due
            bit = sample(rx)
            due = can_sync(rx, at, bit)

            if run == 5:
                if bit == last:
                    fault = 1
                    break

                last = bit
                run = 1
                continue

            if bit == last:
                run += 1
            else:
                run = 1
                last = bit

            if count >= total - CRC_BITS:
                got = (got << 1) | bit
            else:
                carry = bit ^ ((crc >> 14) & 1)
                crc = (crc << 1) & 0x7FFF

                if carry:
                    crc ^= POLY

                if count < 12:
                    ident = (ident << 1) | bit
                elif count < 15:
                    pass
                elif count < HEAD_BITS:
                    size = (size << 1) | bit

                    if count == HEAD_BITS - 1:
                        if size > 8:
                            size = 8

                        total += size * 8
                elif count < HEAD_BITS + 32:
                    first = (first << 1) | bit
                else:
                    second = (second << 1) | bit

            count += 1

        if fault:
            put(0)
            put(0)
            put(0)
            continue

        if run == 5:
            until(at, due)
            at += due
            due = can_sync(rx, at, sample(rx))

        until(at, due)
        at += due
        good = sample(rx) and crc == got

        if good:
            until(at, BIT - SAMPLE)
            drive(ack, 0)

            until(at, BIT + BIT - SAMPLE)
            release(ack)

            put(GOOD | (size << 16) | ident)
        else:
            put((size << 16) | ident)

        put(first)
        put(second)


def can_bits(ident, data):
    bits = [0]

    for i in range(10, -1, -1):
        bits.append((ident >> i) & 1)

    bits += [0, 0, 0]

    for i in range(3, -1, -1):
        bits.append((len(data) >> i) & 1)

    for byte in data:
        for i in range(7, -1, -1):
            bits.append((byte >> i) & 1)

    crc = 0

    for bit in bits:
        carry = bit ^ ((crc >> 14) & 1)
        crc = (crc << 1) & 0x7FFF

        if carry:
            crc ^= POLY

    for i in range(14, -1, -1):
        bits.append((crc >> i) & 1)

    stuffed = []
    run = 0
    last = 2

    for bit in bits:
        if bit == last:
            run += 1
        else:
            run = 1
            last = bit

        stuffed.append(bit)

        if run == 5:
            last = 1 - bit
            run = 1
            stuffed.append(last)

    return stuffed + [1] * 10


def can_send(ident, data):
    bits = can_bits(ident, data)

    biorun.put(0, len(bits))

    for start in range(0, len(bits), 32):
        word = 0

        for bit in (bits[start:start + 32] + [0] * 32)[:32]:
            word = (word << 1) | bit

        biorun.put(0, word)

    return biorun.get(0)


def can_receive():
    head = biorun.get(1)
    first = biorun.get(1)
    second = biorun.get(1)

    size = (head >> 16) & 0xF
    bits = first

    if size > 4:
        bits = (first << ((size - 4) * 8)) | second

    data = bits.to_bytes(size, "big") if size else b""

    return bool(head & GOOD), head & 0x7FF, data


FRAMES = (
    (0x123, b"\x11\x22\x33"),
    (0x7FF, b"\xff\xff\xff\xff\x00\x00\x00\x00"),
    (0x000, b""),
    (0x555, b"Dabao"),
)

biorun.run_every(can_tx, 0, 2 * BITRATE, TX_PIN, RX_PIN)
biorun.run(can_rx, 1, RX_PIN, ACK_PIN)

good = 0

for ident, data in FRAMES:
    status = can_send(ident, data)
    answer = can_receive()

    if status == SENT and answer == (True, ident, data):
        good += 1
    else:
        print("frame %03X: status %d, heard %r" % (ident, status, answer))

print("can: %d of %d" % (good, len(FRAMES)))

biorun.stop_all()
