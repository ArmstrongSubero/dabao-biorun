# biorun.py: run Python functions on the BIO cores
#
# Copyright (c) 2026 Armstrong Subero
# SPDX-License-Identifier: Apache-2.0
#
# A program writes the functions for the cores in its own code.py and
# starts them with run. The function is turned into a program for the
# core here on the board, the first time it is run.
#
#     import biorun
#
#     def blink(pin):
#         while True:
#             toggle(pin)
#             pause(500)
#
#     biorun.run(blink, 0, 2)

import array
import board
import baobio

FCLK_HZ = 700_000_000
MAX_ARGS = 6

_slots = {}
_cores = {}
_shared = []
_programs = {}
_extra = 0


class Shared:
    """Words of memory the main program and the core functions both reach."""

    def __init__(self, words):
        self._memory = baobio.Memory(words * 4)
        self.address = self._memory.address
        _shared.append(self)

    def __len__(self):
        return len(self._memory) // 4

    def __getitem__(self, index):
        return self._memory[index]

    def __setitem__(self, index, value):
        self._memory[index] = value & 0xFFFFFFFF

    @property
    def memory(self):
        return self._memory

    def flush(self):
        self._memory.flush()


def us(n):
    return n * 700


def ms(n):
    return n * 700_000


def _out_fifo(core):
    return (core + 2) & 3


def _pin(number):
    if number < 16:
        name = "PB%d" % number
    else:
        name = "PC%d" % (number - 16)

    if not hasattr(board, name):
        raise ValueError(name + " is not on the header")

    return getattr(board, name)


def _release():
    for core in _cores.values():
        core.deinit()

    _cores.clear()


def _restart():
    _release()

    taken = 0
    extra = _extra

    for number in sorted(_slots):
        words, pins, arg_pins, hz, args = _slots[number]
        mask = pins | extra
        extra = 0

        for i, value in enumerate(args):
            if arg_pins & (1 << i):
                mask |= 1 << (value & 31)

        mask &= ~taken
        taken |= mask

        objects = tuple(_pin(n) for n in range(32) if mask & (1 << n))

        _cores[number] = baobio.Core(number, words, frequency=hz,
                                     pins=objects)

    if not _cores:
        return

    first = _cores[min(_cores)]

    for fifo in range(4):
        first.clear(fifo)

    baobio.start(*_cores.values())

    for number in sorted(_slots):
        for value in _slots[number][4]:
            _cores[number].write(number, value & 0xFFFFFFFF)


def _built(function, core):
    """The program for a function on a core, and its hidden arguments."""
    if isinstance(function, tuple):
        # Built on a PC by bioc, from C or assembly.
        name, built = function

        if core not in built:
            raise ValueError("%s was not built for core %d, run bioc again"
                             % (name, core))

        entry = built[core]
        hidden = []

        for index in (entry[3] if len(entry) > 3 else ()):
            if index >= len(_shared):
                raise RuntimeError("Make the Shared memory before run")

            hidden.append(_shared[index].address)

        return entry[0], entry[1], entry[2] << len(hidden), tuple(hidden)

    name = function.__name__
    key = (name, core)

    if key not in _programs:
        import biocomp

        names = function.__globals__
        path = names.get("__file__", "code.py")

        with open(path) as f:
            text = f.read()

        words, pins, arg_pins = biocomp.build(text, names, name, core, path)
        _programs[key] = (array.array("I", words), pins, arg_pins)

    words, pins, arg_pins = _programs[key]

    return words, pins, arg_pins, ()


def run_every(function, core, hz, *args):
    if core not in (0, 1, 2, 3):
        raise ValueError("The core is 0, 1, 2 or 3")

    words, pins, arg_pins, hidden = _built(function, core)

    if len(args) > MAX_ARGS:
        raise ValueError("At most %d arguments" % MAX_ARGS)

    before = _slots.get(core)
    _slots[core] = (words, pins, arg_pins, hz, hidden + args)

    try:
        _restart()
    except Exception:
        if before is None:
            del _slots[core]
        else:
            _slots[core] = before

        _restart()
        raise


def run(function, core, *args):
    run_every(function, core, 0, *args)


def stop(core):
    if core not in _slots:
        return

    del _slots[core]
    _cores[core].stop()

    if not _slots:
        _release()


def stop_all():
    _slots.clear()
    _release()


def snap(core):
    baobio.snap_output(core)


def pins(mask):
    global _extra

    if _cores:
        raise RuntimeError("Call pins before run")

    _extra |= mask


def _running(core):
    if core not in _slots:
        raise RuntimeError("Core %d is not running" % core)

    return _cores[core]


def put(core, value):
    _running(core).write(core, value & 0xFFFFFFFF)


def get(core):
    return _running(core).read(_out_fifo(core))


def has(core):
    return _running(core).in_waiting(_out_fifo(core)) > 0
