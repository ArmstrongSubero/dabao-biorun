// This file is part of the CircuitPython project: https://circuitpython.org
//
// SPDX-FileCopyrightText: Copyright (c) 2026 Armstrong Subero
//
// SPDX-License-Identifier: Apache-2.0

#include <stdint.h>

#include "py/runtime.h"
#include "shared/runtime/interrupt_char.h"
#include "supervisor/shared/tick.h"

#include "common-hal/baobio/Core.h"
#include "common-hal/baousb/Keyboard.h"
#include "common-hal/baobio/Memory.h"
#if BAOCHIP_VGA
#include "common-hal/baovga/Framebuffer.h"
#endif
#include "shared-bindings/microcontroller/Pin.h"

#include "bao.h"
#include "hardware/bio.h"
#include "hardware/gpio.h"

// The BIO block is set up on the first Core, so a board that never uses
// the BIO never runs the clock select in bio_init.
static bool bio_ready;
static uint8_t cores_in_use;
static uint32_t pins_mapped;

// The quantum divider is 16 bits, integer part only.
#define MIN_FREQUENCY   (FCLK_HZ / 65535u + 1u)

static uint32_t bio_pin_number(const mcu_pin_obj_t *pin) {
    return (pin->port - GPIO_PORT_B) * 16u + pin->number;
}

static void release_pins(uint32_t mask) {
    for (uint32_t n = 0; n < 32; n++) {
        if (mask & (1u << n)) {
            bio_unmap_pin(n);
            reset_pin_number((GPIO_PORT_B + n / 16u) * 16u + n % 16u);
        }
    }
    pins_mapped &= ~mask;
}

static uint32_t running_cores(void) {
    return BIO_SFR_CTRL & 0xFu;
}

// bio_init runs once, the first time anything uses the BIO.
bool baochip_bio_start(void) {
    if (!bio_ready) {
        if (bio_init(FCLK_HZ) != 0) {
            return false;
        }
        bio_ready = true;
    }
    return true;
}

uint8_t baochip_bio_cores_in_use(void) {
    return cores_in_use;
}

void common_hal_baobio_core_construct(baobio_core_obj_t *self, uint8_t core,
    const uint8_t *program, size_t program_len, uint32_t frequency,
    const mcu_pin_obj_t **pins, size_t pin_count) {
    #if BAOCHIP_VGA
    if (baochip_vga_active()) {
        mp_raise_RuntimeError(MP_ERROR_TEXT("VGA has the BIO cores"));
    }
    #endif
    if (cores_in_use & (1u << core)) {
        mp_raise_ValueError(MP_ERROR_TEXT("Core in use"));
    }
    if (frequency != 0 && (frequency < MIN_FREQUENCY || frequency > FCLK_HZ)) {
        mp_raise_ValueError_varg(MP_ERROR_TEXT("%q out of range"), MP_QSTR_frequency);
    }
    for (size_t i = 0; i < pin_count; i++) {
        if (pins[i]->port != GPIO_PORT_B && pins[i]->port != GPIO_PORT_C) {
            raise_ValueError_invalid_pin();
        }
    }

    if (!baochip_bio_start()) {
        mp_raise_RuntimeError(MP_ERROR_TEXT("BIO did not start"));
    }

    // The host reaches every program memory through core 0's port, so
    // core 0 is only loaded with every core stopped.
    uint32_t running = running_cores();
    if ((running & (1u << core)) || (core == 0 && running != 0)) {
        mp_raise_RuntimeError(MP_ERROR_TEXT("Stop the running cores first"));
    }

    if (bio_load_code(core, program, program_len) != 0) {
        mp_raise_RuntimeError(MP_ERROR_TEXT("Program did not load"));
    }

    if (frequency == 0) {
        bio_set_divider(core, 0, 0);
        self->frequency = FCLK_HZ;
    } else {
        self->frequency = bio_set_target_freq(core, frequency);
    }

    self->pin_mask = 0;
    for (size_t i = 0; i < pin_count; i++) {
        uint32_t n = bio_pin_number(pins[i]);
        claim_pin(pins[i]);
        bio_map_pin(n);
        self->pin_mask |= 1u << n;
    }
    pins_mapped |= self->pin_mask;

    self->core = core;
    cores_in_use |= 1u << core;
}

bool common_hal_baobio_core_deinited(baobio_core_obj_t *self) {
    return self->core == BAOBIO_NO_CORE;
}

void common_hal_baobio_core_deinit(baobio_core_obj_t *self) {
    if (common_hal_baobio_core_deinited(self)) {
        return;
    }
    // After a reload the block is already reset and the core may belong
    // to a new object, so an old object only marks itself closed.
    if (bio_ready && (cores_in_use & (1u << self->core))) {
        bio_stop_cores(1u << self->core);
        release_pins(self->pin_mask);
        cores_in_use &= ~(1u << self->core);
    }
    self->pin_mask = 0;
    self->core = BAOBIO_NO_CORE;
}

// bio_start_cores starts the cores in the mask in lock step and stops
// every other core, so that is what start does here too.
void common_hal_baobio_start(uint8_t core_mask) {
    bio_start_cores(core_mask);
}

void common_hal_baobio_core_stop(baobio_core_obj_t *self) {
    bio_stop_cores(1u << self->core);
}

bool common_hal_baobio_core_get_running(baobio_core_obj_t *self) {
    return (running_cores() >> self->core) & 1u;
}

bool common_hal_baobio_core_get_trapped(baobio_core_obj_t *self) {
    return bio_core_trapped(self->core);
}

uint32_t common_hal_baobio_core_get_pc(baobio_core_obj_t *self) {
    return bio_core_pc(self->core);
}

static void require_ready(void) {
    if (!bio_ready) {
        mp_raise_RuntimeError(MP_ERROR_TEXT("Make a Core first"));
    }
}

// A push to a full FIFO is dropped by the chip, so wait for room.
bool common_hal_baobio_fifo_write(uint8_t fifo, uint32_t value) {
    require_ready();
    while (bio_fifo_level(fifo) >= BIO_FIFO_DEPTH) {
        RUN_BACKGROUND_TASKS;
        if (mp_hal_is_interrupted()) {
            return false;
        }
    }
    bio_fifo_push(fifo, value);
    return true;
}

// A pop from an empty FIFO repeats the last word, so wait for one.
bool common_hal_baobio_fifo_read(uint8_t fifo, uint32_t *value) {
    require_ready();
    while (bio_fifo_level(fifo) == 0) {
        RUN_BACKGROUND_TASKS;
        if (mp_hal_is_interrupted()) {
            return false;
        }
    }
    *value = bio_fifo_pop(fifo);
    return true;
}

uint32_t common_hal_baobio_fifo_level(uint8_t fifo) {
    require_ready();
    return bio_fifo_level(fifo);
}

void common_hal_baobio_fifo_clear(uint8_t fifo) {
    require_ready();
    BIO_SFR_FIFO_CLR = 1u << fifo;
}

void baochip_bio_reset(void) {
    if (!bio_ready) {
        return;
    }
    // A display that is up keeps the cores. displayio shuts a framebuffer
    // down by itself when a program ends without a display on it.
    #if BAOCHIP_VGA
    if (baochip_vga_active()) {
        return;
    }
    #endif
    bio_stop_all();
    baochip_usbkbd_reset();
    release_pins(pins_mapped);
    BIO_SFR_FIFO_CLR = 0xFu;
    cores_in_use = 0;
    baochip_bio_memory_reset();
}
