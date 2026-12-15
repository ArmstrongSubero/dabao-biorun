# code.py: I2S sound from a Python function on a BIO core
#
# Copyright (c) 2026 Armstrong Subero
# SPDX-License-Identifier: Apache-2.0
#
# BCLK on PB11, LRC on PB12 and DIN on PB13.

import math
import time

import biorun

BCLK_PIN = 11
WS_PIN = 12
DATA_PIN = 13
I2S_PINS = (1 << BCLK_PIN) | (1 << WS_PIN) | (1 << DATA_PIN)

RATE = 16000
TICK_HZ = RATE * 64
STEP = 0
LOUD = 8000
FRAMES = 4

WAVE = tuple(
    int(LOUD * math.sin(2 * math.pi * i / 64)) & 0xFFFF
    for i in range(64)
)

tone = biorun.Shared(4)


def i2s_tx(bclk, ws, data):
    phase = 0
    carry = 0

    pins_mask(I2S_PINS)
    pins_write(0)
    pins_output(I2S_PINS)

    while True:
        phase += tone[STEP]
        level = WAVE[(phase >> 10) & 63]

        frame = (level << 16) | level
        word = (carry << 31) | (frame >> 1)
        carry = frame & 1

        for slot in range(32):
            side = slot >> 4

            tick()
            pins_write((((word >> 31) & 1) << data) | (side << ws))
            word <<= 1

            tick()
            pins_high(1 << bclk)


def i2s_rx(bclk, ws, data):
    while True:
        get()

        before = 0
        frame = 0
        sent = 0
        start = 0

        while sent <= FRAMES:
            wait_rise(bclk)
            side = sample(ws)
            frame = (frame << 1) | sample(data)

            if before and not side:
                if sent == 0:
                    start = mark()

                if sent == 1:
                    put(since(start))

                if sent:
                    put(frame)

                sent += 1

            before = side


def listen():
    biorun.put(1, 1)

    clocks = biorun.get(1)
    frames = [biorun.get(1) for i in range(FRAMES)]

    return clocks, frames


def follows(frames, jump):
    for first in range(64):
        want = [WAVE[(first + i * jump) & 63] for i in range(FRAMES)]

        if frames == [(w << 16) | w for w in want]:
            return True

    return False


def note(hz):
    tone[STEP] = int(hz * 65536 / RATE)


tone[STEP] = 0

biorun.pins(I2S_PINS)
biorun.snap(0)
biorun.run_every(i2s_tx, 0, TICK_HZ, BCLK_PIN, WS_PIN, DATA_PIN)
biorun.run(i2s_rx, 1, BCLK_PIN, WS_PIN, DATA_PIN)
time.sleep(0.01)

good = 0
clocks = 1

for jump in (1, 3):
    tone[STEP] = jump << 10
    time.sleep(0.01)

    clocks, frames = listen()

    if follows(frames, jump):
        good += FRAMES

print("i2s: %d of %d" % (good, 2 * FRAMES))
print("rate: %d Hz" % (round(biorun.FCLK_HZ / clocks / 100) * 100))

for hz in (262, 294, 330, 349, 392, 440, 494, 523):
    note(hz)
    time.sleep(0.25)

biorun.stop_all()
