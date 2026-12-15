# The C path

Armstrong Subero, Apache License 2.0

bioc turns C functions into programs for the BIO cores. A core is a small RISC V processor whose upper sixteen registers are its FIFOs, its pins, its events and its clock. A C compiler has no idea those registers exist, and the core looks at two bit fields of every instruction as if they named registers, even when the instruction keeps part of a number there. An instruction that adds 20, shifts by 20 or loads the constant 0x80000 will stop the core until its next quantum or pull a word out of a FIFO, although nothing in the source asked for that.

bioc deals with both. biocore.h gives C the registers as plain calls, and bioc.py reads the compiler's output, finds every instruction the core would misread and rewrites it into ones that do the same work.

## A function on a core

Write an ordinary program for the main CPU and hand any function in it to a core with bio_run. The function then runs on that core by itself, with the main CPU free for other work. This is a serial port, the sender on core 0 and the receiver on core 1.

```c
#include "bao.h"
#include "biorun.h"

#define UART_PIN  2
#define BAUD      115200u

void uart_tx(uint32_t pin);
void uart_rx(uint32_t pin, uint32_t bit);

static void got(uint32_t value)
{
    mini_printf("%c", (char)value);
}

int main(void)
{
    bao_init();

    bio_on_result(1, got);
    bio_run_every(uart_tx, 0, BAUD, UART_PIN);
    bio_run(uart_rx, 1, UART_PIN, FCLK_HZ / BAUD);

    bio_put(0, 'A');

    while (1) {
    }
}

void uart_tx(uint32_t pin)
{
    drive(pin, 1);

    while (1) {
        uint32_t frame = ((get() & 0xFFu) << 1) | 0x200u;
        uint32_t i;

        for (i = 0; i < 10u; i++) {
            tick();
            drive(pin, frame & 1u);
            frame >>= 1;
        }
    }
}

void uart_rx(uint32_t pin, uint32_t bit)
{
    while (1) {
        uint32_t value = 0;
        uint32_t start;
        uint32_t i;

        wait_fall(pin);
        start = mark();

        for (i = 0; i < 8u; i++) {
            until(start, bit + bit / 2u + i * bit);
            value |= sample(pin) << i;
        }

        until(start, 9u * bit + bit / 2u);

        if (sample(pin)) {
            put(value);
        }
    }
}
```

```
python bioc.py main.c
bao_flash run COM5 serial
```

bioc finds every function named in a bio_run or bio_run_every call, builds it for that core together with whatever it calls in the same file, and writes them all to bio_cores.h beside main.c. It also puts biorun.h and biocore.h there. Run it again whenever one of those functions changes.

## The words a protocol is written in

These are the calls inside a core function. Pins are 0 to 15 for PB0 to PB15 and 16 to 31 for PC0 to PC15. Times are counted in clocks of the core's own 700 MHz clock, and BIO_US(n) and BIO_MS(n) turn microseconds and milliseconds into clocks.

* tick() waits for the next beat of the rate the core was started with.
* drive(pin, level) makes the pin an output at that level.
* release(pin) lets the pin go, so a pull up or the other side sets it.
* sample(pin) gives the level of the pin, 0 or 1.
* wait_high(pin) and wait_low(pin) wait for a level.
* wait_rise(pin) and wait_fall(pin) wait for an edge.
* mark() gives the clock count now.
* since(start) gives the clocks gone by since a mark.
* until(start, clocks) waits until that many clocks after a mark.
* wait_clocks(clocks) waits that many clocks from now.
* pulse(pin, clocks) drives the pin high for that long, then low.
* width(pin, level) waits for the pin to reach the level and gives how long it stayed there.
* get() gives the next word the main CPU sent to this core, waiting for one.
* put(value) sends a word back to the main CPU.

The Propeller words high, low, toggle, input, pause and pause_us are there as well, along with send and receive for a FIFO named by number, and notify and wait_for for the event bits.

## Starting a core

* bio_run(function, core, arguments) starts the function on that core at full speed.
* bio_run_every(function, core, hz, arguments) does the same, with tick() beating at hz.
* bio_stop(core) stops one core.
* bio_pins(mask) hands pins to the BIO that bioc could not see in the source.

Up to seven arguments follow the core number, each one a 32 bit word, and they arrive as the parameters of the function. The core number has to be written as 0, 1, 2 or 3, since bioc builds the function for that core.

The slowest rate bio_run_every can give is about 10700 Hz, because the divider behind it has 16 bits. Anything slower is timed with mark and until, as the servo example does for its 20 ms frame.

A pin a function uses is handed to the BIO for you when it is a number in the source or an argument that ends up in drive, sample or one of the other pin calls. A pin worked out some other way needs bio_pins in main.

Starting another core starts the running ones again from the top, so that all of them begin in step. That is how the chip starts cores, and it means the bio_run calls belong together at the start of main.

## Words to and from a core

* bio_put(core, value) gives a word to the core's get(), waiting for room.
* bio_get(core) takes the next word from the core's put(), waiting for one.
* bio_has(core) says whether a word is waiting.
* bio_on_result(core, handler) calls handler(value) from an interrupt for every word the core puts.

A core takes its arguments and the words for get() on the FIFO with its own number, and there are four FIFOs for all the cores together. A function that calls put answers on the FIFO two further on, so core 0 answers on FIFO 2 and core 1 on FIFO 3, as long as no running core listens there. When one does, as with cores 0 and 2 or cores 1 and 3 started together, bioc gives the function a free FIFO in its place and bio_get, bio_has and bio_on_result follow it, so nothing changes in the program. With three cores listening there is one FIFO left to answer on, and with four there is none. bioc stops the build and says so, and the answers then belong in a shared variable. Each FIFO holds eight words, and a core that puts a ninth word before the main CPU has taken one waits there until there is room.

bio_on_result takes over interrupt array 10 of the Baochip, which the GPIO, USB and SD card interrupts also use. A program that needs those interrupts should poll with bio_has in place of it.

## Shared variables

A variable declared with BIO_SHARED at the top of main.c is one variable for the main CPU and for every core function, with nothing to send.

```c
BIO_SHARED(uint32_t, servo_us);

int main(void)
{
    bao_init();

    servo_us = 1500;
    bio_run(servo, 0, 2);

    delay_ms(1000);
    servo_us = 1000;

    while (1) {
    }
}

void servo(uint32_t pin)
{
    uint32_t frame = mark();

    while (1) {
        pulse(pin, BIO_US(servo_us));

        until(frame, BIO_MS(20));
        frame += BIO_MS(20);
    }
}
```

The shared variables live together in one page of main CPU memory, and that page is the only memory outside themselves the cores are let into. Nothing locks them, so keep a shared variable to one word that one side writes.

## Examples

* serial: the serial port above, bytes arriving through bio_on_result.
* spi: an SPI master, mode 0, eight bits at a time, with MISO read back from MOSI.
* i2c: an I2C master at 100 kHz, open drain with drive and release, and a small device on a second core to talk to. It needs PB2 wired to PB4 and PB3 to PB5. With a part on PB2 and PB3 in its place, leave out the second bio_run.
* servo: a servo pulse every 20 ms whose width is a shared variable, measured by a second core.
* blink2: two functions blinking PB2 and PB3 on two cores.
* cores: three functions on three cores, the third counting the edges the other two make.

Each example is a single main.c. Copy the folder into the SDK's examples folder, run bioc on main.c and build it with bao_flash.

## Things to know

* A core function runs on the core and nowhere else. Calling it from main does nothing.
* A core has no C library. Initialise a local array one element at a time, since the compiler turns a braced list into a call to memcpy.
* All four cores share one output enable for each pin. Two cores cannot both act as open drain on the same pin, because one core's release lets go of what the other is holding low. The I2C example gives its test device pins of its own for that reason.
* Compiled C is not timed to the clock. Edges that must be exact belong on a beat of bio_run_every.
* The core's compressed instructions are not used, so a program is larger than it could be.
* The core functions live in main.c, and 64 bit arithmetic is not provided.
* The I2C master does not wait for a device that holds the clock low, and the SPI master is mode 0 only.
* bioc keeps the words of a core function clear of the SDK's forbidden address check, and refuses one whose source names an address in the boot chain or the key region.
