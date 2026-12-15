# The Python path

Armstrong Subero, Apache License 2.0

A CircuitPython program does not need assembly, a PC tool or a second file to use the BIO. It writes the functions for the cores in its own code.py, as Python, and starts them with biorun.run. The firmware turns each function into a program for its core, on the board, the first time it is run, and code.py is the only file on the drive.

```python
import time
import biorun

UART_PIN = 2
BAUD = 115200


def uart_tx(pin):
    drive(pin, 1)

    while True:
        frame = ((get() & 0xFF) << 1) | 0x200

        for i in range(10):
            tick()
            drive(pin, frame & 1)
            frame >>= 1


biorun.run_every(uart_tx, 0, BAUD, UART_PIN)
biorun.put(0, ord("A"))

while True:
    time.sleep(1)
```

The cores stop when code.py ends or the board reloads, so the main program keeps running for as long as they should.

## Calls in the main program

* biorun.run(function, core, arguments) starts the function on that core at full speed.
* biorun.run_every(function, core, hz, arguments) does the same, with tick() beating at hz, from 10682 Hz up.
* biorun.stop(core) stops one core, and biorun.stop_all() stops all of them and gives the pins back.
* biorun.put(core, value) gives a word to the core's get(), waiting for room.
* biorun.get(core) takes the next word from the core's put(), waiting for one.
* biorun.has(core) says whether a word is waiting.
* biorun.Shared(words) makes memory the main program and the core functions both reach, as name[i].
* biorun.pins(mask) hands pins to the BIO that a function reaches without naming them, called before run.
* biorun.snap(core) lines the pin changes of every core up to the ticks of one core.
* biorun.us(n) and biorun.ms(n) give microseconds and milliseconds as clocks.

The core number is written as 0, 1, 2 or 3, or as a name set to one of those at the top of code.py.

## What a core function can be written with

A core runs at 700 MHz and works in whole 32 bit numbers that wrap around, with nothing below zero, so a core function is the part of Python that fits that.

* Numbers, and names set to numbers at the top of code.py.
* The operators + - * // % & | ^ << >> ~, the comparisons, and, or, not, and x if c else y.
* if, elif, else, while, break, continue, pass and return.
* for i in range(...), with a step that is a number above zero.
* A list of a fixed length, as in regs = [1, 2, 3] or buf = [0] * 8, with no check that an index is inside.
* A tuple of numbers at the top of code.py, read as TABLE[i], which becomes a table in the core.
* biorun.Shared memory made at the top of code.py, read and written as name[i].
* Calls to the words below and to other functions of code.py, up to six arguments.

Text, floats, the / operator, print, import, classes, lists that grow and a function that calls itself are refused, and the error names the line.

## Words in a core function

Pins are 0 to 15 for PB0 to PB15 and 16 to 31 for PC0 to PC15. Times are in clocks of 1/700 us.

* get() and put(value) take a word from the main program and give one to it.
* send(fifo, value) and receive(fifo) pass a word to or from another core through FIFO 0 to 3.
* drive(pin, level), high(pin), low(pin), toggle(pin) and release(pin) set a pin or let it go.
* sample(pin) and input(pin) read a pin.
* wait_high(pin), wait_low(pin), wait_rise(pin) and wait_fall(pin) wait for a level or an edge.
* pulse(pin, clocks) sends a pulse, and width(pin, level) times one.
* tick() waits for the next beat of run_every.
* mark(), since(start), until(start, clocks) and wait_clocks(clocks) work in clocks.
* us(n), ms(n), pause(ms) and pause_us(us) work in microseconds and milliseconds.
* notify(signal) wakes another core, and wait_for(signal) waits to be woken.
* pins_read(), pins_write(levels), pins_high(pins), pins_low(pins), pins_output(pins), pins_input(pins) and pins_mask(mask) work all the pins at once.
* event_mask(mask), event_set(bits), event_clear(bits) and event_read() work the events the cores share.
* clock_count(), wait_clock(target), core_id(), peek(address) and poke(address, value) give the clock, the core's number and a word of shared memory by address.

A pin a function names is handed to the BIO when the function starts and given back on stop_all or a reload.

## Shared memory

```python
shared = biorun.Shared(4)


def servo(pin):
    frame = mark()

    while True:
        pulse(pin, us(shared[0]))

        until(frame, ms(20))
        frame += ms(20)


shared[0] = 1500
biorun.run(servo, 0, 2)
```

biorun.Shared(words) is made at the top of code.py, before the first run. Both sides read and write it as name[i], a 32 bit word each. Each one is a block of whole 4096 byte pages of its own, up to four of them, and a core reaches those blocks and nothing else of the main program's memory. shared.memory is the same block as bytes, for memoryview and slices, and shared.flush() after writing through it makes the cores see it. Nothing locks a shared word, so keep each one to a single side that writes.

## The baobio module underneath

biorun is built on baobio, the firmware module that loads a program into a core, starts and stops the cores, passes words through the four FIFOs and sets aside the memory blocks behind biorun.Shared. The BIO clock is set to 700 MHz the first time a core is used, through the SDK's bio_init, so a program that never uses biorun never touches it.

## Examples

python/examples has one code.py each for a serial port, SPI in four modes, I2C with a device, 1-Wire with a device, WS2812 LEDs, NEC infrared, a quadrature counter, a servo, three cores counting each other's edges, I2S sound, CAN frames, a PS/2 keyboard and a VGA picture. The I2C example needs PB2 wired to PB4 and PB3 to PB5, and 1-Wire PB2 to PB4, each pair with a 4.7 k resistor to 3.3 V, since all four cores share one output enable for each pin and the device side needs pins of its own.

## Building it into a firmware

python/firmware holds the module as it sits in the Dabao port of CircuitPython (ports/baochip):

* bindings/baobio/__init__.c and common-hal/baobio (Core and Memory) are the baobio module.
* modules/biocomp.py is the compiler that runs on the board, and modules/biorun.py is the biorun module. Both are frozen into the firmware.

In ports/baochip the module is switched on with BAOCHIP_BIO ?= 1 in mpconfigport.mk, its three C files are added to SRC_C in the Makefile together with the SDK's hardware_bio/bio.c, and the board's mpconfigboard.mk freezes the two Python files with FROZEN_MPY_DIRS. supervisor/port.c calls baochip_bio_reset() on every reload. Core.c also stops the port's baousb keyboard and, when VGA is built, checks baovga, since those two use the same cores, so the module is built inside that port.

## Things to know

* Starting a function starts every running core again from the top.
* The two cores of a pair share FIFOs: core n takes get() from FIFO n and put() goes to FIFO n + 2, so core 2 answers on the FIFO core 0 listens on.
* The compiler on the board is a small one. A core function comes out larger and slower than the same function through bioc, which matters where an edge has to land within a few clocks. baovga keeps its hand timed cores for that reason.
* baovga takes all the cores, so it and biorun cannot be used at the same time.

## Checked

On a Dabao board, the baobio check gave 10 of 10 with one jumper (PB1 to PB4), a square wave from a core measured 200 kHz on a scope, and the serial example gave 28 of 28 with nothing but code.py on the drive, on CircuitPython 11.0.0.
