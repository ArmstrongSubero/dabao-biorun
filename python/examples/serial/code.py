# code.py: a serial port in Python on two BIO cores
#
# Copyright (c) 2026 Armstrong Subero
# SPDX-License-Identifier: Apache-2.0

import time
import biorun

UART_PIN = 2
BAUD = 115200
TEXT = "Hello from Python on the BIO"


def uart_tx(pin):
    drive(pin, 1)

    while True:
        frame = ((get() & 0xFF) << 1) | 0x200

        for i in range(10):
            tick()
            drive(pin, frame & 1)
            frame >>= 1


def uart_rx(pin, bit):
    while True:
        value = 0

        wait_fall(pin)
        start = mark()

        for i in range(8):
            until(start, bit + bit // 2 + i * bit)
            value |= sample(pin) << i

        until(start, 9 * bit + bit // 2)

        if sample(pin):
            put(value)


biorun.run_every(uart_tx, 0, BAUD, UART_PIN)
biorun.run(uart_rx, 1, UART_PIN, biorun.FCLK_HZ // BAUD)
time.sleep(0.01)

back = ""

for ch in TEXT:
    biorun.put(0, ord(ch))
    back += chr(biorun.get(1))

good = 0

for sent, got in zip(TEXT, back):
    if sent == got:
        good += 1

print("back:", back)
print("serial: %d of %d" % (good, len(TEXT)))

biorun.stop_all()
