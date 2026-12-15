// This file is part of the CircuitPython project: https://circuitpython.org
//
// SPDX-FileCopyrightText: Copyright (c) 2026 Armstrong Subero
//
// SPDX-License-Identifier: Apache-2.0

#include <string.h>

#include "py/obj.h"
#include "py/objproperty.h"
#include "py/runtime.h"
#include "shared/runtime/context_manager_helpers.h"
#include "shared/runtime/interrupt_char.h"

#include "shared-bindings/microcontroller/Pin.h"
#include "shared-bindings/util.h"
#include "common-hal/baobio/Core.h"
#include "common-hal/baobio/Memory.h"

#define PROGRAM_MAX_BYTES   4096
#define PIN_MAX             32

//| """Baochip-1x BIO coprocessor
//|
//| The BIO is four small RISC-V cores beside the main CPU, made for pin
//| work with exact timing. Each core runs its own program from 4096 bytes
//| of program memory and waits on a clock tick called the quantum. The
//| cores and the main CPU pass 32 bit words through four shared FIFOs.
//|
//| A program is machine code, 32 bit words, assembled on a PC."""
//|

//| class Core:
//|     """One BIO core with a program loaded"""
//|
//|     def __init__(
//|         self,
//|         core: int,
//|         program: ReadableBuffer,
//|         *,
//|         frequency: int = 0,
//|         pins: Sequence[microcontroller.Pin] = (),
//|     ) -> None:
//|         """Load ``program`` into core ``core`` (0 to 3). The core stays
//|         stopped until `start`.
//|
//|         :param int core: the core number, 0 to 3
//|         :param ReadableBuffer program: the machine code, as bytes or an
//|           ``array.array("I")`` of words, or a list of ints
//|         :param int frequency: quantum ticks per second. 0 gives one tick
//|           every BIO clock cycle. The lowest rate is 10682 Hz.
//|         :param pins: the pins the program uses. PB0 to PB15 are BIO pins
//|           0 to 15 and PC0 to PC15 are BIO pins 16 to 31. They stay with
//|           the BIO until `deinit`."""
//|         ...
//|
static mp_obj_t baobio_core_make_new(const mp_obj_type_t *type, size_t n_args, size_t n_kw, const mp_obj_t *all_args) {
    enum { ARG_core, ARG_program, ARG_frequency, ARG_pins };
    static const mp_arg_t allowed_args[] = {
        { MP_QSTR_core, MP_ARG_REQUIRED | MP_ARG_INT },
        { MP_QSTR_program, MP_ARG_REQUIRED | MP_ARG_OBJ },
        { MP_QSTR_frequency, MP_ARG_KW_ONLY | MP_ARG_INT, {.u_int = 0} },
        { MP_QSTR_pins, MP_ARG_KW_ONLY | MP_ARG_OBJ, {.u_obj = mp_const_empty_tuple} },
    };
    mp_arg_val_t args[MP_ARRAY_SIZE(allowed_args)];
    mp_arg_parse_all_kw_array(n_args, n_kw, all_args, MP_ARRAY_SIZE(allowed_args), allowed_args, args);

    mp_int_t core = mp_arg_validate_int_range(args[ARG_core].u_int, 0, 3, MP_QSTR_core);
    mp_int_t frequency = mp_arg_validate_int_min(args[ARG_frequency].u_int, 0, MP_QSTR_frequency);

    const uint8_t *program;
    size_t program_len;
    uint32_t *words = NULL;
    mp_buffer_info_t bufinfo;
    if (mp_get_buffer(args[ARG_program].u_obj, &bufinfo, MP_BUFFER_READ)) {
        program = bufinfo.buf;
        program_len = bufinfo.len;
    } else {
        size_t count;
        mp_obj_t *items;
        mp_obj_get_array(args[ARG_program].u_obj, &count, &items);
        mp_arg_validate_length_range(count, 1, PROGRAM_MAX_BYTES / 4, MP_QSTR_program);
        words = m_new(uint32_t, count);
        for (size_t i = 0; i < count; i++) {
            words[i] = mp_obj_get_int_truncated(items[i]);
        }
        program = (const uint8_t *)words;
        program_len = count * 4;
    }
    if (program_len == 0 || program_len > PROGRAM_MAX_BYTES || (program_len % 4) != 0) {
        mp_raise_ValueError(MP_ERROR_TEXT("Program must be 1 to 1024 words"));
    }

    size_t pin_count;
    mp_obj_t *pin_objs;
    mp_obj_get_array(args[ARG_pins].u_obj, &pin_count, &pin_objs);
    mp_arg_validate_length_max(pin_count, PIN_MAX, MP_QSTR_pins);
    const mcu_pin_obj_t *pins[PIN_MAX];
    for (size_t i = 0; i < pin_count; i++) {
        pins[i] = validate_obj_is_free_pin(pin_objs[i], MP_QSTR_pins);
        for (size_t j = 0; j < i; j++) {
            if (pins[j] == pins[i]) {
                raise_ValueError_invalid_pins();
            }
        }
    }

    baobio_core_obj_t *self = mp_obj_malloc_with_finaliser(baobio_core_obj_t, &baobio_core_type);
    self->core = BAOBIO_NO_CORE;
    common_hal_baobio_core_construct(self, core, program, program_len, frequency, pins, pin_count);
    if (words != NULL) {
        m_del(uint32_t, words, program_len / 4);
    }
    return MP_OBJ_FROM_PTR(self);
}

static void check_for_deinit(baobio_core_obj_t *self) {
    if (common_hal_baobio_core_deinited(self)) {
        raise_deinited_error();
    }
}

static mp_int_t fifo_arg(mp_obj_t fifo_in) {
    return mp_arg_validate_int_range(mp_obj_get_int(fifo_in), 0, BAOBIO_FIFO_COUNT - 1, MP_QSTR_fifo);
}

//|     def deinit(self) -> None:
//|         """Stop the core and give its pins back."""
//|         ...
//|
static mp_obj_t baobio_core_deinit(mp_obj_t self_in) {
    common_hal_baobio_core_deinit(MP_OBJ_TO_PTR(self_in));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(baobio_core_deinit_obj, baobio_core_deinit);

//|     def __enter__(self) -> Core:
//|         """No-op used by Context Managers."""
//|         ...
//|
//|     def __exit__(self) -> None:
//|         """Automatically deinitializes when exiting a context."""
//|         ...
//|

//|     def start(self) -> None:
//|         """Start this core from the top of its program. FIFO ``core`` is
//|         emptied. Every other running core is stopped; use `baobio.start`
//|         to run several cores together."""
//|         ...
//|
static mp_obj_t baobio_core_start(mp_obj_t self_in) {
    baobio_core_obj_t *self = MP_OBJ_TO_PTR(self_in);
    check_for_deinit(self);
    common_hal_baobio_start(1u << self->core);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(baobio_core_start_obj, baobio_core_start);

//|     def stop(self) -> None:
//|         """Stop this core. Its program stays loaded."""
//|         ...
//|
static mp_obj_t baobio_core_stop(mp_obj_t self_in) {
    baobio_core_obj_t *self = MP_OBJ_TO_PTR(self_in);
    check_for_deinit(self);
    common_hal_baobio_core_stop(self);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(baobio_core_stop_obj, baobio_core_stop);

//|     def write(self, fifo: int, value: int) -> None:
//|         """Push one 32 bit word into FIFO ``fifo`` (0 to 3). Waits while
//|         the FIFO is full. Ctrl C breaks the wait."""
//|         ...
//|
static mp_obj_t baobio_core_write(mp_obj_t self_in, mp_obj_t fifo_in, mp_obj_t value_in) {
    check_for_deinit(MP_OBJ_TO_PTR(self_in));
    common_hal_baobio_fifo_write(fifo_arg(fifo_in), mp_obj_get_int_truncated(value_in));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_3(baobio_core_write_obj, baobio_core_write);

//|     def read(self, fifo: int) -> int:
//|         """Take one 32 bit word from FIFO ``fifo`` (0 to 3). Waits until
//|         a word is there. Ctrl C breaks the wait."""
//|         ...
//|
static mp_obj_t baobio_core_read(mp_obj_t self_in, mp_obj_t fifo_in) {
    check_for_deinit(MP_OBJ_TO_PTR(self_in));
    uint32_t value = 0;
    if (!common_hal_baobio_fifo_read(fifo_arg(fifo_in), &value)) {
        return mp_const_none;
    }
    return mp_obj_new_int_from_uint(value);
}
static MP_DEFINE_CONST_FUN_OBJ_2(baobio_core_read_obj, baobio_core_read);

//|     def in_waiting(self, fifo: int) -> int:
//|         """The number of words in FIFO ``fifo`` now."""
//|         ...
//|
static mp_obj_t baobio_core_in_waiting(mp_obj_t self_in, mp_obj_t fifo_in) {
    check_for_deinit(MP_OBJ_TO_PTR(self_in));
    return MP_OBJ_NEW_SMALL_INT(common_hal_baobio_fifo_level(fifo_arg(fifo_in)));
}
static MP_DEFINE_CONST_FUN_OBJ_2(baobio_core_in_waiting_obj, baobio_core_in_waiting);

//|     def clear(self, fifo: int) -> None:
//|         """Empty FIFO ``fifo``."""
//|         ...
//|
static mp_obj_t baobio_core_clear(mp_obj_t self_in, mp_obj_t fifo_in) {
    check_for_deinit(MP_OBJ_TO_PTR(self_in));
    common_hal_baobio_fifo_clear(fifo_arg(fifo_in));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_2(baobio_core_clear_obj, baobio_core_clear);

//|     core: int
//|     """The core number."""
//|
static mp_obj_t baobio_core_get_core(mp_obj_t self_in) {
    baobio_core_obj_t *self = MP_OBJ_TO_PTR(self_in);
    check_for_deinit(self);
    return MP_OBJ_NEW_SMALL_INT(self->core);
}
MP_DEFINE_CONST_FUN_OBJ_1(baobio_core_get_core_obj, baobio_core_get_core);
MP_PROPERTY_GETTER(baobio_core_core_obj, (mp_obj_t)&baobio_core_get_core_obj);

//|     frequency: int
//|     """The quantum rate the core got, in Hz. It can differ a little from
//|     the rate asked for."""
//|
static mp_obj_t baobio_core_get_frequency(mp_obj_t self_in) {
    baobio_core_obj_t *self = MP_OBJ_TO_PTR(self_in);
    check_for_deinit(self);
    return mp_obj_new_int_from_uint(self->frequency);
}
MP_DEFINE_CONST_FUN_OBJ_1(baobio_core_get_frequency_obj, baobio_core_get_frequency);
MP_PROPERTY_GETTER(baobio_core_frequency_obj, (mp_obj_t)&baobio_core_get_frequency_obj);

//|     running: bool
//|     """True while the core is started."""
//|
static mp_obj_t baobio_core_get_running(mp_obj_t self_in) {
    baobio_core_obj_t *self = MP_OBJ_TO_PTR(self_in);
    check_for_deinit(self);
    return mp_obj_new_bool(common_hal_baobio_core_get_running(self));
}
MP_DEFINE_CONST_FUN_OBJ_1(baobio_core_get_running_obj, baobio_core_get_running);
MP_PROPERTY_GETTER(baobio_core_running_obj, (mp_obj_t)&baobio_core_get_running_obj);

//|     trapped: bool
//|     """True when the core has hit an instruction it cannot run. A
//|     stopped core always reads True."""
//|
static mp_obj_t baobio_core_get_trapped(mp_obj_t self_in) {
    baobio_core_obj_t *self = MP_OBJ_TO_PTR(self_in);
    check_for_deinit(self);
    return mp_obj_new_bool(common_hal_baobio_core_get_trapped(self));
}
MP_DEFINE_CONST_FUN_OBJ_1(baobio_core_get_trapped_obj, baobio_core_get_trapped);
MP_PROPERTY_GETTER(baobio_core_trapped_obj, (mp_obj_t)&baobio_core_get_trapped_obj);

//|     pc: int
//|     """The core's program counter, as a byte offset into its program."""
//|
static mp_obj_t baobio_core_get_pc(mp_obj_t self_in) {
    baobio_core_obj_t *self = MP_OBJ_TO_PTR(self_in);
    check_for_deinit(self);
    return mp_obj_new_int_from_uint(common_hal_baobio_core_get_pc(self));
}
MP_DEFINE_CONST_FUN_OBJ_1(baobio_core_get_pc_obj, baobio_core_get_pc);
MP_PROPERTY_GETTER(baobio_core_pc_obj, (mp_obj_t)&baobio_core_get_pc_obj);

static const mp_rom_map_elem_t baobio_core_locals_dict_table[] = {
    { MP_ROM_QSTR(MP_QSTR_deinit), MP_ROM_PTR(&baobio_core_deinit_obj) },
    { MP_ROM_QSTR(MP_QSTR___del__), MP_ROM_PTR(&baobio_core_deinit_obj) },
    { MP_ROM_QSTR(MP_QSTR___enter__), MP_ROM_PTR(&default___enter___obj) },
    { MP_ROM_QSTR(MP_QSTR___exit__), MP_ROM_PTR(&default___exit___obj) },
    { MP_ROM_QSTR(MP_QSTR_start), MP_ROM_PTR(&baobio_core_start_obj) },
    { MP_ROM_QSTR(MP_QSTR_stop), MP_ROM_PTR(&baobio_core_stop_obj) },
    { MP_ROM_QSTR(MP_QSTR_write), MP_ROM_PTR(&baobio_core_write_obj) },
    { MP_ROM_QSTR(MP_QSTR_read), MP_ROM_PTR(&baobio_core_read_obj) },
    { MP_ROM_QSTR(MP_QSTR_in_waiting), MP_ROM_PTR(&baobio_core_in_waiting_obj) },
    { MP_ROM_QSTR(MP_QSTR_clear), MP_ROM_PTR(&baobio_core_clear_obj) },
    { MP_ROM_QSTR(MP_QSTR_core), MP_ROM_PTR(&baobio_core_core_obj) },
    { MP_ROM_QSTR(MP_QSTR_frequency), MP_ROM_PTR(&baobio_core_frequency_obj) },
    { MP_ROM_QSTR(MP_QSTR_running), MP_ROM_PTR(&baobio_core_running_obj) },
    { MP_ROM_QSTR(MP_QSTR_trapped), MP_ROM_PTR(&baobio_core_trapped_obj) },
    { MP_ROM_QSTR(MP_QSTR_pc), MP_ROM_PTR(&baobio_core_pc_obj) },
};
static MP_DEFINE_CONST_DICT(baobio_core_locals_dict, baobio_core_locals_dict_table);

MP_DEFINE_CONST_OBJ_TYPE(
    baobio_core_type,
    MP_QSTR_Core,
    MP_TYPE_FLAG_HAS_SPECIAL_ACCESSORS,
    make_new, baobio_core_make_new,
    locals_dict, &baobio_core_locals_dict
    );

//| class Memory:
//|     """A block of memory the BIO cores can read and write"""
//|
//|     def __init__(self, size: int) -> None:
//|         """Set aside ``size`` bytes, rounded up to whole 4096 byte pages
//|         and filled with zeros, and let the BIO cores reach them. A core
//|         program reaches this block and nothing else of the main CPU's
//|         memory. Up to four blocks at once.
//|
//|         ``memory[i]`` reads and writes 32 bit word ``i``. The block is
//|         also a buffer of bytes, for ``memoryview`` and slices. After
//|         writing through a buffer call `flush` so the cores see it."""
//|         ...
//|
static mp_obj_t baobio_memory_make_new(const mp_obj_type_t *type, size_t n_args, size_t n_kw, const mp_obj_t *all_args) {
    mp_arg_check_num(n_args, n_kw, 1, 1, false);
    mp_int_t size = mp_arg_validate_int_range(mp_obj_get_int(all_args[0]), 1, 1024 * 1024, MP_QSTR_size);
    baobio_memory_obj_t *self = mp_obj_malloc_with_finaliser(baobio_memory_obj_t, &baobio_memory_type);
    self->window = BAOBIO_NO_WINDOW;
    common_hal_baobio_memory_construct(self, (uint32_t)size);
    return MP_OBJ_FROM_PTR(self);
}

static void memory_check_for_deinit(baobio_memory_obj_t *self) {
    if (common_hal_baobio_memory_deinited(self)) {
        raise_deinited_error();
    }
}

//|     def deinit(self) -> None:
//|         """Close the block to the cores and give the memory back."""
//|         ...
//|
static mp_obj_t baobio_memory_deinit(mp_obj_t self_in) {
    common_hal_baobio_memory_deinit(MP_OBJ_TO_PTR(self_in));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(baobio_memory_deinit_obj, baobio_memory_deinit);

//|     def flush(self) -> None:
//|         """Make what the main CPU wrote visible to the cores, and what
//|         the cores wrote visible to the main CPU."""
//|         ...
//|
static mp_obj_t baobio_memory_flush(mp_obj_t self_in) {
    baobio_memory_obj_t *self = MP_OBJ_TO_PTR(self_in);
    memory_check_for_deinit(self);
    common_hal_baobio_memory_flush(self);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(baobio_memory_flush_obj, baobio_memory_flush);

//|     address: int
//|     """Where the block starts, the number a core program is given."""
//|
static mp_obj_t baobio_memory_get_address(mp_obj_t self_in) {
    baobio_memory_obj_t *self = MP_OBJ_TO_PTR(self_in);
    memory_check_for_deinit(self);
    return mp_obj_new_int_from_uint((uint32_t)(uintptr_t)self->data);
}
static MP_DEFINE_CONST_FUN_OBJ_1(baobio_memory_get_address_obj, baobio_memory_get_address);
MP_PROPERTY_GETTER(baobio_memory_address_obj, (mp_obj_t)&baobio_memory_get_address_obj);

static mp_obj_t baobio_memory_unary_op(mp_unary_op_t op, mp_obj_t self_in) {
    baobio_memory_obj_t *self = MP_OBJ_TO_PTR(self_in);
    memory_check_for_deinit(self);
    switch (op) {
        case MP_UNARY_OP_BOOL:
            return mp_const_true;
        case MP_UNARY_OP_LEN:
            return MP_OBJ_NEW_SMALL_INT(self->size);
        default:
            return MP_OBJ_NULL;
    }
}

static mp_obj_t baobio_memory_subscr(mp_obj_t self_in, mp_obj_t index_in, mp_obj_t value) {
    baobio_memory_obj_t *self = MP_OBJ_TO_PTR(self_in);
    memory_check_for_deinit(self);
    if (value == MP_OBJ_NULL) {
        mp_raise_TypeError(MP_ERROR_TEXT("Cannot delete values"));
    }
    mp_int_t index = mp_arg_validate_index_range(mp_obj_get_int(index_in), 0, self->size / 4 - 1, MP_QSTR_index);
    if (value == MP_OBJ_SENTINEL) {
        return mp_obj_new_int_from_uint(common_hal_baobio_memory_get_word(self, (uint32_t)index));
    }
    common_hal_baobio_memory_set_word(self, (uint32_t)index, mp_obj_get_int_truncated(value));
    return mp_const_none;
}

static mp_int_t baobio_memory_get_buffer(mp_obj_t self_in, mp_buffer_info_t *bufinfo, mp_uint_t flags) {
    baobio_memory_obj_t *self = MP_OBJ_TO_PTR(self_in);
    if (common_hal_baobio_memory_deinited(self)) {
        return 1;
    }
    (void)flags;
    bufinfo->buf = self->data;
    bufinfo->len = self->size;
    bufinfo->typecode = 'B';
    return 0;
}

static const mp_rom_map_elem_t baobio_memory_locals_dict_table[] = {
    { MP_ROM_QSTR(MP_QSTR_deinit), MP_ROM_PTR(&baobio_memory_deinit_obj) },
    { MP_ROM_QSTR(MP_QSTR___del__), MP_ROM_PTR(&baobio_memory_deinit_obj) },
    { MP_ROM_QSTR(MP_QSTR_flush), MP_ROM_PTR(&baobio_memory_flush_obj) },
    { MP_ROM_QSTR(MP_QSTR_address), MP_ROM_PTR(&baobio_memory_address_obj) },
};
static MP_DEFINE_CONST_DICT(baobio_memory_locals_dict, baobio_memory_locals_dict_table);

MP_DEFINE_CONST_OBJ_TYPE(
    baobio_memory_type,
    MP_QSTR_Memory,
    MP_TYPE_FLAG_HAS_SPECIAL_ACCESSORS,
    make_new, baobio_memory_make_new,
    locals_dict, &baobio_memory_locals_dict,
    unary_op, baobio_memory_unary_op,
    subscr, baobio_memory_subscr,
    buffer, baobio_memory_get_buffer
    );

//| def snap_output(core: Optional[int]) -> None:
//|     """Make every pin change of every core land on a quantum of
//|     ``core``, which lines the pins of several cores up to one clock.
//|     ``None`` lets each core change its pins as it goes."""
//|     ...
//|
static mp_obj_t baobio_snap_output(mp_obj_t core_in) {
    int core = -1;
    if (core_in != mp_const_none) {
        core = (int)mp_arg_validate_int_range(mp_obj_get_int(core_in), 0, 3, MP_QSTR_core);
    }
    common_hal_baobio_snap_output(core);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(baobio_snap_output_obj, baobio_snap_output);

//| def strong_drive(pin: microcontroller.Pin, on: bool = True) -> None:
//|     """Give a PC pin 12 mA of drive in place of 2 mA, for loads such
//|     as a resistor ladder into a VGA monitor. A reload sets it back."""
//|     ...
//|
static mp_obj_t baobio_strong_drive(size_t n_args, const mp_obj_t *args) {
    const mcu_pin_obj_t *pin = validate_obj_is_pin(args[0], MP_QSTR_pin);
    bool on = n_args < 2 || mp_obj_is_true(args[1]);
    common_hal_baobio_set_strong_drive(pin, on);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(baobio_strong_drive_obj, 1, 2, baobio_strong_drive);

//| def start(*cores: Core) -> None:
//|     """Start the given cores together, in step with each other, each from
//|     the top of its program. Every core not listed is stopped."""
//|     ...
//|
static mp_obj_t baobio_start(size_t n_args, const mp_obj_t *args) {
    uint8_t mask = 0;
    for (size_t i = 0; i < n_args; i++) {
        baobio_core_obj_t *core = MP_OBJ_TO_PTR(mp_arg_validate_type(args[i], &baobio_core_type, MP_QSTR_cores));
        check_for_deinit(core);
        mask |= 1u << core->core;
    }
    common_hal_baobio_start(mask);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR(baobio_start_obj, 1, baobio_start);

static const mp_rom_map_elem_t baobio_module_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_baobio) },
    { MP_ROM_QSTR(MP_QSTR_Core), MP_ROM_PTR(&baobio_core_type) },
    { MP_ROM_QSTR(MP_QSTR_start), MP_ROM_PTR(&baobio_start_obj) },
    { MP_ROM_QSTR(MP_QSTR_Memory), MP_ROM_PTR(&baobio_memory_type) },
    { MP_ROM_QSTR(MP_QSTR_snap_output), MP_ROM_PTR(&baobio_snap_output_obj) },
    { MP_ROM_QSTR(MP_QSTR_strong_drive), MP_ROM_PTR(&baobio_strong_drive_obj) },
};
static MP_DEFINE_CONST_DICT(baobio_module_globals, baobio_module_globals_table);

const mp_obj_module_t baobio_module = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&baobio_module_globals,
};

MP_REGISTER_MODULE(MP_QSTR_baobio, baobio_module);
