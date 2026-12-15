// This file is part of the CircuitPython project: https://circuitpython.org
//
// SPDX-FileCopyrightText: Copyright (c) 2026 Armstrong Subero
//
// SPDX-License-Identifier: Apache-2.0

#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "py/obj.h"
#include "common-hal/microcontroller/Pin.h"

#define BAOBIO_WINDOWS      4
#define BAOBIO_NO_WINDOW    0xFF

typedef struct {
    mp_obj_base_t base;
    uint8_t window;
    uint8_t *data;
    uint32_t size;
} baobio_memory_obj_t;

extern const mp_obj_type_t baobio_memory_type;

void common_hal_baobio_memory_construct(baobio_memory_obj_t *self, uint32_t size);
void common_hal_baobio_memory_deinit(baobio_memory_obj_t *self);
bool common_hal_baobio_memory_deinited(baobio_memory_obj_t *self);
void common_hal_baobio_memory_flush(baobio_memory_obj_t *self);
uint32_t common_hal_baobio_memory_get_word(baobio_memory_obj_t *self, uint32_t index);
void common_hal_baobio_memory_set_word(baobio_memory_obj_t *self, uint32_t index, uint32_t value);

void common_hal_baobio_snap_output(int core);
void common_hal_baobio_set_strong_drive(const mcu_pin_obj_t *pin, bool on);

bool baochip_bio_memory_in_use(void);
void baochip_bio_memory_reset(void);
