// This file is part of the CircuitPython project: https://circuitpython.org
//
// SPDX-FileCopyrightText: Copyright (c) 2026 Armstrong Subero
//
// SPDX-License-Identifier: Apache-2.0

#include <stdint.h>
#include <string.h>

#include "py/runtime.h"
#include "supervisor/port_heap.h"

#include "common-hal/baobio/Core.h"
#include "common-hal/baobio/Memory.h"
#if BAOCHIP_VGA
#include "common-hal/baovga/Framebuffer.h"
#endif

#include "bao.h"
#include "hardware/bio.h"
#include "hardware/gpio.h"

// Memory the BIO cores may reach. Each block is whole 4 KB pages of its
// own, opened through one of the four BIO memory windows, so a core
// program sees this block and nothing else of the main CPU's memory.

#define PAGE            4096u
#define IOX_DRVSELC     (*(volatile uint32_t *)(IOX_BASE + 0x268u))
#define DRV_12MA        3u

typedef struct {
    baobio_memory_obj_t *owner;
    void *alloc;
} window_t;

static window_t windows[BAOBIO_WINDOWS];
static uint32_t strong_pins;

static void dcache_flush(void) {
    __asm__ volatile (
        "fence\n"
        ".word 0x500F\n"
        "nop\n"
        "nop\n"
        "nop\n"
        "nop\n"
        ::: "memory"
        );
}

static void close_window(uint32_t window) {
    volatile uint32_t *base = (volatile uint32_t *)(BIO_BDMA_BASE + 0xE0u + window * 8u);
    volatile uint32_t *bounds = (volatile uint32_t *)(BIO_BDMA_BASE + 0xE4u + window * 8u);
    *bounds = 0;
    *base = 0;
    memory_fence();
    if (windows[window].alloc != NULL) {
        port_free(windows[window].alloc);
    }
    windows[window].alloc = NULL;
    windows[window].owner = NULL;
}

void common_hal_baobio_memory_construct(baobio_memory_obj_t *self, uint32_t size) {
    #if BAOCHIP_VGA
    if (baochip_vga_active()) {
        mp_raise_RuntimeError(MP_ERROR_TEXT("VGA has the BIO cores"));
    }
    #endif
    uint32_t window = 0;
    while (window < BAOBIO_WINDOWS && windows[window].owner != NULL) {
        window++;
    }
    if (window == BAOBIO_WINDOWS) {
        mp_raise_RuntimeError(MP_ERROR_TEXT("All four BIO memory blocks in use"));
    }
    size = (size + PAGE - 1u) & ~(PAGE - 1u);
    void *alloc = port_malloc(size + PAGE, false);
    if (alloc == NULL) {
        mp_raise_msg(&mp_type_MemoryError, MP_ERROR_TEXT("No room for the memory block"));
    }
    uintptr_t base = ((uintptr_t)alloc + PAGE - 1u) & ~(uintptr_t)(PAGE - 1u);
    memset((void *)base, 0, size);
    dcache_flush();

    if (!baochip_bio_start() || bio_allow_range(window, (uint32_t)base, size) != 0) {
        port_free(alloc);
        mp_raise_RuntimeError(MP_ERROR_TEXT("BIO did not start"));
    }
    windows[window].owner = self;
    windows[window].alloc = alloc;
    self->window = (uint8_t)window;
    self->data = (uint8_t *)base;
    self->size = size;
}

bool common_hal_baobio_memory_deinited(baobio_memory_obj_t *self) {
    return self->window >= BAOBIO_WINDOWS || windows[self->window].owner != self;
}

void common_hal_baobio_memory_deinit(baobio_memory_obj_t *self) {
    if (common_hal_baobio_memory_deinited(self)) {
        return;
    }
    close_window(self->window);
    self->window = BAOBIO_NO_WINDOW;
    self->data = NULL;
    self->size = 0;
}

void common_hal_baobio_memory_flush(baobio_memory_obj_t *self) {
    (void)self;
    dcache_flush();
}

uint32_t common_hal_baobio_memory_get_word(baobio_memory_obj_t *self, uint32_t index) {
    dcache_flush();
    return ((volatile uint32_t *)self->data)[index];
}

void common_hal_baobio_memory_set_word(baobio_memory_obj_t *self, uint32_t index, uint32_t value) {
    ((volatile uint32_t *)self->data)[index] = value;
    dcache_flush();
}

// Every pad change of every core lands on a quantum of one core, or
// with -1 each core changes its pads as it goes.
void common_hal_baobio_snap_output(int core) {
    if (!baochip_bio_start()) {
        mp_raise_RuntimeError(MP_ERROR_TEXT("BIO did not start"));
    }
    uint32_t cfg = BIO_SFR_CONFIG & ~0x7u;
    if (core >= 0) {
        cfg |= BIO_CONFIG_SNAP_OUT_EN | BIO_CONFIG_SNAP_OUT_WHICH((uint32_t)core);
    }
    BIO_SFR_CONFIG = cfg;
    memory_fence();
}

// 12 mA drive in place of the 2 mA a pad resets to, port C only.
void common_hal_baobio_set_strong_drive(const mcu_pin_obj_t *pin, bool on) {
    if (pin->port != GPIO_PORT_C) {
        mp_raise_ValueError(MP_ERROR_TEXT("PC pins only"));
    }
    uint32_t shift = 2u * pin->number;
    uint32_t value = IOX_DRVSELC & ~(3u << shift);
    if (on) {
        value |= DRV_12MA << shift;
        strong_pins |= 1u << pin->number;
    } else {
        strong_pins &= ~(1u << pin->number);
    }
    IOX_DRVSELC = value;
}

bool baochip_bio_memory_in_use(void) {
    for (uint32_t window = 0; window < BAOBIO_WINDOWS; window++) {
        if (windows[window].owner != NULL) {
            return true;
        }
    }
    return false;
}

void baochip_bio_memory_reset(void) {
    for (uint32_t window = 0; window < BAOBIO_WINDOWS; window++) {
        if (windows[window].owner != NULL) {
            close_window(window);
        }
    }
    BIO_SFR_CONFIG = BIO_SFR_CONFIG & ~0x7u;
    for (uint32_t n = 0; n < 16; n++) {
        if (strong_pins & (1u << n)) {
            IOX_DRVSELC = IOX_DRVSELC & ~(3u << (2u * n));
        }
    }
    strong_pins = 0;
}
