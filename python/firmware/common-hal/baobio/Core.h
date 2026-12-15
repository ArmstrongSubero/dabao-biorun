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

#define BAOBIO_NO_CORE      0xFF
#define BAOBIO_FIFO_COUNT   4

typedef struct {
    mp_obj_base_t base;
    uint8_t core;
    uint32_t pin_mask;
    uint32_t frequency;
} baobio_core_obj_t;

extern const mp_obj_type_t baobio_core_type;

void common_hal_baobio_core_construct(baobio_core_obj_t *self, uint8_t core,
    const uint8_t *program, size_t program_len, uint32_t frequency,
    const mcu_pin_obj_t **pins, size_t pin_count);
void common_hal_baobio_core_deinit(baobio_core_obj_t *self);
bool common_hal_baobio_core_deinited(baobio_core_obj_t *self);

void common_hal_baobio_start(uint8_t core_mask);
void common_hal_baobio_core_stop(baobio_core_obj_t *self);
bool common_hal_baobio_core_get_running(baobio_core_obj_t *self);
bool common_hal_baobio_core_get_trapped(baobio_core_obj_t *self);
uint32_t common_hal_baobio_core_get_pc(baobio_core_obj_t *self);

bool common_hal_baobio_fifo_write(uint8_t fifo, uint32_t value);
bool common_hal_baobio_fifo_read(uint8_t fifo, uint32_t *value);
uint32_t common_hal_baobio_fifo_level(uint8_t fifo);
void common_hal_baobio_fifo_clear(uint8_t fifo);

bool baochip_bio_start(void);
uint8_t baochip_bio_cores_in_use(void);
void baochip_bio_reset(void);
