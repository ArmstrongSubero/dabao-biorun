# biorun

The cool tool for BIO! You don't need to mess with assembly or rust tooling. Write awesome programs for the BIO using Python or C!

biorun is a C path and a Python path to the BIO, the four small RISC V cores that sit beside the main CPU of the Baochip 1x on the Dabao board. 

Armstrong Subero, Apache License 2.0

If you want to see the difference biorun makes, look at this comparison. Here we use a BIO to do create a UART transmitter. In Assembly we would have to write our assembly program, conver it to machine code, load those words into an array then run it from our program. With biorun we just write our protocol in C or Python and off we go!  

Take a look at the difference:

![A serial port on a BIO core in assembly, in C with bioc and in Python with biorun](writeup/fig/compare.png)

## What it is

The BIO was made so you could write your own protocols. The way its designed, a BIO core reads its upper sixteen registers as FIFOs, pins, events and a clock, which leaves assembly as the only comfortable way in. This repository gives you two other ways.

* From C, with bioc. Write an ordinary program for the Dabao SDK and hand any of its functions to a core with bio_run. bioc compiles those functions for the cores and rewrites every instruction a core would misread. That way you can use the BIO with ease and you get to experience the power of having access to multiple cores from C quite easily. 
* From Python, with biorun in CircuitPython. Write the functions for the cores in code.py and start them with biorun.run. The firmware compiles them on the board the first time they run, so code.py is the only file on the drive. Works are on the way to have this added to MicroPython as well! So once you use Python on Dabao you'll be using biorun!

Both paths use the same words inside a core function (drive, sample, wait_fall, mark, until, tick, get, put and the rest), so a protocol written in one reads almost line for line in the other.

## C

```c
#include "bao.h"
#include "biorun.h"

void blink(uint32_t pin);

int main(void)
{
    bao_init();

    bio_run(blink, 0, 2);

    while (1) {
    }
}

void blink(uint32_t pin)
{
    while (1) {
        toggle(pin);
        pause(500);
    }
}
```

```
python c/bioc/bioc.py main.c
bao_flash build my_example
```

bioc writes bio_cores.h, biorun.h and biocore.h beside main.c, and the SDK builds the rest. docs/c.md has every word and the FIFO and shared variable rules.

## Python

```python
import time
import biorun


def blink(pin):
    while True:
        toggle(pin)
        pause(500)


biorun.run(blink, 0, 2)

while True:
    time.sleep(1)
```

Save it as code.py on the CIRCUITPY drive of a Dabao running a CircuitPython firmware with the baobio module. The cores stop when code.py ends, so keep the main program running for as long as they should. docs/python.md has the part of Python a core function can use, every word, shared memory, and how to build the module into a port.



You can see the keywords in docs/sheets in this repo. 



## For Python folks

If you have used Viper in MicroPython, the Python path will feel familiar. Viper takes a function written in a restricted, integer only Python and compiles it to machine code. 

However that code still runs on the main CPU inside the interpreter, and you lean on type hints to tell it what each value is. Here the restricted Python is compiled for a BIO core instead, so the function leaves the interpreter altogether and runs on its own core beside the CPU, a bit like Viper with four more processors attached.

The rules are simpler than Viper's. There are no type hints, since every value on a core is a 32 bit unsigned number that wraps around.

Also, there isn't any Python objects on the core side at all. A core function is numbers so the usual operators, if, while, for over range, fixed size lists and tables, and calls to the core words such as tick, drive, sample, wait_fall, mark and until, along with other functions from the same code.py.

In CircuitPython you write these functions in code.py beside the rest of your program and start one with biorun.run or biorun.run_every. The first time a function starts, the firmware reads code.py, compiles that function for its core right there on the board and loads it, so you never need a PC tool, an assembler or a second file on the drive! 

The main program stays ordinary CircuitPython and talks to the cores through biorun.put, biorun.get and biorun.has, or through memory made with biorun. Shared, which both sides read and write as name[i]. If a function uses something a core cannot run, such as text, floats or print, the error points at the line before anything reaches the core.

## Where it can go

biorun is meant to be a foundation rather than an end in itself, so that the BIO can be used in places it has not been used before. The C path gives plain C arrays and a small header on top of the Dabao SDK's BIO driver, so it can be carried into FreeRTOS, Zephyr and NuttX on the Baochip, which already run on the same SDK, and an RTOS task can hand a protocol to a core the same way a bare metal program does. 

The Python compiler is itself plain Python, and people in the MicroPython community have asked about it, so a MicroPython port with its own small module in place of baobio is a natural next step.



## Layout

```
c/bioc/            bioc.py, biocore.h, biorun.h
c/examples/        oserial, SPI, I2C, servo, two blinks, three cores
python/firmware/   baobio module source and the frozen biocomp.py and biorun.py
python/examples/   serial, SPI, I2C, 1-Wire, WS2812, NEC, encoder, servo, I2S, CAN, PS/2, VGA
docs/              the reference for each path
writeup/           the hackathon write up
```

## Setting up

The C path needs Python 3, the Dabao SDK and the xPack RISC V GCC 15.2.0 compiler the SDK already uses. Put the compiler's bin folder on the PATH, or set CROSS to its prefix:

```
set CROSS=C:\Dabao-SDK\xpack-riscv-none-elf-gcc-15.2.0-1\bin\riscv-none-elf-
```

Copy an example folder into the SDK's examples folder, run bioc on its main.c and build it with bao_flash as usual.

The Python path needs a CircuitPython firmware for the Dabao with the baobio module and the two frozen files, as described in docs/python.md. From v11 of the port moving forward baorun will be frozen in.

## Limits

* Compiled C and Python are not timed to the clock. An edge that must land on an exact clock belongs on a beat of run_every.
* The compiler in the firmware is a small one, so a Python core function comes out larger and slightly slower than the same function through bioc.
* A core has 4096 bytes for code, data and stack together.
* All four cores share one output enable for each pin, so two cores cannot both pull one line low and let it go.

## Credits

The BIO and the Baochip 1x are bunnie Huang's designs. The CircuitPython side builds on Adafruit's CircuitPython.

## License

Apache License 2.0, see LICENSE.
