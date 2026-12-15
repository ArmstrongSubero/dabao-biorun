# biocomp.py: turns Python functions into programs for the BIO cores
#
# Copyright (c) 2026 Armstrong Subero
# SPDX-License-Identifier: Apache-2.0
#
# This runs on the board. biorun hands it the text of a code.py and the
# name of a function, and gets back the machine words for one BIO core.
# A core works in whole 32 bit numbers without a sign, so a core
# function is the part of Python that fits that: numbers, the usual
# operators, if, while, for over range, lists of a fixed length, calls
# to the core's words and to other functions of the same file.
#
# A BIO core reads registers from two fields of every instruction,
# whatever the instruction is. A field that names x16 to x20 or x30
# would pull a word from a FIFO or halt the core, so every word made
# here keeps those fields clear unless the read is meant.

BAD = (16, 17, 18, 19, 20, 30)
WORD = 0xFFFFFFFF
CORE_BYTES = 4096
STACK_ROOM = 256

ARG_REGS = (10, 11, 12, 5, 6, 7)
TEMP_REGS = (5, 6, 7, 10, 11, 12)
LOCAL_REGS = (8, 9, 3, 4, 13, 14, 15)
SLOT_STEPS = (0, 4, 8, 12, 24, 28)

KEYWORDS = ("def", "if", "elif", "else", "while", "for", "in", "return",
            "break", "continue", "pass", "and", "or", "not", "True",
            "False")

OPERATORS = ("<<=", ">>=", "//=", "==", "!=", "<=", ">=", "<<", ">>", "//",
             "+=", "-=", "*=", "%=", "&=", "|=", "^=", "+", "-", "*", "%",
             "&", "|", "^", "~", "<", ">", "=", "(", ")", "[", "]", ",",
             ":", ".", "/")

# Words that write a value to a BIO register.
PUT_WORDS = {
    "pins_write": 21, "pins_high": 22, "pins_output": 24, "pins_input": 25,
    "pins_mask": 26, "event_mask": 27, "event_set": 28, "event_clear": 29,
}

# Words whose first argument is a pin.
PIN_WORDS = ("drive", "release", "sample", "high", "low")

PRELUDE = """
def wait_high(pin):
    while sample(pin) == 0:
        pass


def wait_low(pin):
    while sample(pin):
        pass


def wait_rise(pin):
    wait_low(pin)
    wait_high(pin)


def wait_fall(pin):
    wait_high(pin)
    wait_low(pin)


def pulse(pin, clocks):
    start = mark()
    drive(pin, 1)
    until(start, clocks)
    drive(pin, 0)


def width(pin, level):
    while sample(pin) == level:
        pass
    while sample(pin) != level:
        pass
    start = mark()
    while sample(pin) == level:
        pass
    return since(start)


def toggle(pin):
    drive(pin, sample(pin) == 0)


def input(pin):
    release(pin)
    return sample(pin)


def pause(count):
    when = mark()
    while count:
        when += 700000
        wait_clock(when)
        count -= 1


def pause_us(count):
    when = mark()
    while count:
        when += 700
        wait_clock(when)
        count -= 1


def wait_for(signal):
    event_mask(1 << signal)
    event_read()
    event_clear(1 << signal)
    event_mask(0)
"""


class BuildError(ValueError):
    pass


# Instruction words

def clean(word):
    return ((word >> 15) & 31) not in BAD and ((word >> 20) & 31) not in BAD


def r_type(f7, rs2, rs1, f3, rd):
    return (f7 << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) \
        | 0x33


def i_type(imm, rs1, f3, rd, op=0x13):
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def s_type(imm, rs2, rs1):
    return (((imm >> 5) & 0x7F) << 25) | (rs2 << 20) | (rs1 << 15) \
        | (2 << 12) | ((imm & 31) << 7) | 0x23


def b_type(offset, rs2, rs1, f3):
    return (((offset >> 12) & 1) << 31) | (((offset >> 5) & 0x3F) << 25) \
        | (rs2 << 20) | (rs1 << 15) | (f3 << 12) \
        | (((offset >> 1) & 0xF) << 8) | (((offset >> 11) & 1) << 7) | 0x63


def fits(value):
    return -2048 <= value <= 2047


def add_words(rd, rs, value):
    """rd = rs + value in one or two clean instructions."""
    for step in (0, 1, -1, 2, -2, 4, -4, 8, -8):
        first = value - step

        if not fits(first) or not clean(i_type(first, rs, 0, rd)):
            continue

        if step == 0:
            return [i_type(first, rs, 0, rd)]

        if clean(i_type(step, rd, 0, rd)):
            return [i_type(first, rs, 0, rd), i_type(step, rd, 0, rd)]

    return None


def const_words(rd, value):
    """Clean instructions that leave a 32 bit number in rd."""
    value &= WORD
    signed = value - (1 << 32) if value & 0x80000000 else value

    if fits(signed):
        return add_words(rd, 0, signed)

    low = ((value & 0xFFF) ^ 0x800) - 0x800
    high = ((value - low) >> 12) & 0xFFFFF
    lui = (high << 12) | (rd << 7) | 0x37

    if clean(lui):
        out = [lui]

        if low:
            out += add_words(rd, rd, low)

        return out

    out = add_words(rd, 0, (value >> 24) & 0xFF)

    for shift in (16, 8, 0):
        out.append(i_type(8, rd, 1, rd))
        part = (value >> shift) & 0xFF

        if part:
            out += add_words(rd, rd, part)

    return out


# Reading the text

def tokens_of(text, first_line, where):
    out = []
    indents = [0]
    depth = 0
    joined = False
    line_no = first_line - 1
    names = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_"
    digits = "0123456789"

    for line in text.split("\n"):
        line_no += 1
        i = 0
        n = len(line)

        if depth == 0 and not joined:
            while i < n and line[i] in " \t":
                i += 1

            if i == n or line[i] == "#":
                continue

            if i > indents[-1]:
                indents.append(i)
                out.append(("indent", None, line_no))

            while i < indents[-1]:
                indents.pop()
                out.append(("dedent", None, line_no))

        while i < n:
            c = line[i]

            if c in " \t":
                i += 1
            elif c == "#":
                break
            elif c == "\\" and i == n - 1:
                i += 1
                joined = True
                break
            elif c in names:
                j = i

                while j < n and (line[j] in names or line[j] in digits):
                    j += 1

                word = line[i:j]
                out.append(("key" if word in KEYWORDS else "name", word,
                            line_no))
                i = j
            elif c in digits:
                j = i

                while j < n and (line[j] in names or line[j] in digits):
                    j += 1

                try:
                    out.append(("num", int(line[i:j].replace("_", ""), 0),
                                line_no))
                except ValueError:
                    raise BuildError("%s line %d: %s is not a whole number"
                                     % (where, line_no, line[i:j]))

                i = j
            elif c in "\"'":
                j = line.find(c, i + 1)

                if j < 0 or line[i:i + 3] in ('"""', "'''"):
                    raise BuildError("%s line %d: text is not available "
                                     "on a core" % (where, line_no))

                out.append(("str", None, line_no))
                i = j + 1
            else:
                for op in OPERATORS:
                    if line.startswith(op, i):
                        break
                else:
                    raise BuildError("%s line %d: %s is not available on "
                                     "a core" % (where, line_no, c))

                if op in "([":
                    depth += 1
                elif op in ")]":
                    depth -= 1

                out.append(("op", op, line_no))
                i += len(op)

        else:
            joined = False

        if depth == 0 and not joined:
            out.append(("nl", None, line_no))

    while len(indents) > 1:
        indents.pop()
        out.append(("dedent", None, line_no))

    out.append(("end", None, line_no))

    return out


class Parser:
    def __init__(self, tokens, where):
        self.t = tokens
        self.i = 0
        self.where = where

    def fail(self, line, text):
        raise BuildError("%s line %d: %s" % (self.where, line, text))

    def peek(self):
        return self.t[self.i]

    def next(self):
        tok = self.t[self.i]
        self.i += 1

        return tok

    def at(self, kind, value=None):
        tok = self.t[self.i]

        return tok[0] == kind and (value is None or tok[1] == value)

    def take(self, kind, value=None):
        if self.at(kind, value):
            return self.next()

        return None

    def need(self, kind, value=None):
        tok = self.next()

        if tok[0] != kind or (value is not None and tok[1] != value):
            self.fail(tok[2], "%s was expected here" % (value or kind))

        return tok

    # def name(params): block

    def function(self):
        line = self.need("key", "def")[2]
        name = self.need("name")[1]
        params = []

        self.need("op", "(")

        while not self.at("op", ")"):
            params.append(self.need("name")[1])

            if self.at("op", "="):
                self.fail(line, "a core function takes plain arguments only")

            if not self.take("op", ","):
                break

        self.need("op", ")")
        self.need("op", ":")

        return name, params, self.block(), line

    def block(self):
        if not self.take("nl"):
            return [self.simple()]

        self.need("indent")
        body = []

        while not self.take("dedent"):
            if self.at("end"):
                break

            body.append(self.statement())

        return body

    def statement(self):
        tok = self.peek()
        line = tok[2]

        if tok[0] != "key":
            return self.simple()

        word = tok[1]

        if word == "if":
            self.next()
            arms = []
            other = None

            while True:
                test = self.expr()
                self.need("op", ":")
                arms.append((test, self.block()))

                if self.take("key", "elif"):
                    continue

                if self.take("key", "else"):
                    self.need("op", ":")
                    other = self.block()

                break

            return ("if", arms, other, line)

        if word == "while":
            self.next()
            test = self.expr()
            self.need("op", ":")

            return ("while", test, self.block(), line)

        if word == "for":
            self.next()
            var = self.need("name")[1]
            self.need("key", "in")

            if not (self.at("name", "range")):
                self.fail(line, "on a core, for goes over range(...) only")

            self.next()
            self.need("op", "(")
            args = [self.expr()]

            while self.take("op", ","):
                args.append(self.expr())

            self.need("op", ")")
            self.need("op", ":")

            if len(args) > 3:
                self.fail(line, "range takes up to three numbers")

            return ("for", var, args, self.block(), line)

        if word == "def":
            self.fail(line, "a function inside a core function is not "
                      "available")

        return self.simple()

    def simple(self):
        tok = self.peek()
        line = tok[2]
        node = None

        if tok[0] == "key" and tok[1] in ("break", "continue", "pass"):
            self.next()
            node = (tok[1], line)
        elif tok[0] == "key" and tok[1] == "return":
            self.next()
            value = None if self.at("nl") else self.expr()
            node = ("return", value, line)
        elif tok[0] == "str":
            self.next()
            node = ("pass", line)
        else:
            left = self.expr()
            tok = self.peek()

            if tok[0] == "op" and tok[1] == "=":
                self.next()
                node = ("assign", left, self.expr(), line)
            elif tok[0] == "op" and tok[1].endswith("=") \
                    and tok[1] not in ("==", "!=", "<=", ">="):
                self.next()
                node = ("aug", tok[1][:-1], left, self.expr(), line)
            else:
                node = ("expr", left, line)

        if not self.take("nl") and not self.at("end") \
                and not self.at("dedent"):
            self.fail(line, "one statement to a line on a core")

        return node

    # Expressions. One call handles every operator of a line, so a deep
    # sum does not use up the small stack a board has.

    LEVELS = {"or": 1, "and": 2, "==": 4, "!=": 4, "<": 4, "<=": 4,
              ">": 4, ">=": 4, "|": 5, "^": 6, "&": 7, "<<": 8, ">>": 8,
              "+": 9, "-": 9, "*": 10, "//": 10, "%": 10, "/": 10}

    def expr(self, least=0):
        tok = self.peek()

        if tok[0] == "key" and tok[1] == "not":
            self.next()
            left = ("not", self.expr(4))
        elif tok[0] == "op" and tok[1] in ("-", "~", "+"):
            self.next()
            value = self.expr(11)
            left = value if tok[1] == "+" else ("un", tok[1], value)
        else:
            left = self.postfix()

        while True:
            tok = self.peek()
            level = self.LEVELS.get(tok[1]) if tok[0] in ("op", "key") \
                else None

            if level is None or level < least:
                break

            if level == 4:
                ops = []
                values = [left]

                while self.peek()[0] == "op" \
                        and self.LEVELS.get(self.peek()[1]) == 4:
                    ops.append(self.next()[1])
                    values.append(self.expr(5))

                left = ("cmp", ops, values)
                continue

            self.next()

            if tok[1] == "/":
                self.fail(tok[2], "use // to divide on a core")

            right = self.expr(level + 1)

            if level < 3:
                left = (tok[1], [left, right])
            else:
                left = ("bin", tok[1], left, right, tok[2])

        if least == 0 and self.take("key", "if"):
            test = self.expr(1)
            self.need("key", "else")

            return ("pick", test, left, self.expr())

        if self.at("key", "in") and least <= 4:
            self.fail(self.peek()[2], "this comparison is not available "
                      "on a core")

        return left

    def postfix(self):
        tok = self.next()
        line = tok[2]

        if tok[0] == "num":
            node = ("num", tok[1] & WORD)
        elif tok[0] == "name":
            node = ("name", tok[1], line)
        elif tok[0] == "key" and tok[1] in ("True", "False"):
            node = ("num", 1 if tok[1] == "True" else 0)
        elif tok[0] == "op" and tok[1] == "(":
            node = self.expr()
            self.need("op", ")")
        elif tok[0] == "op" and tok[1] == "[":
            items = []

            while not self.at("op", "]"):
                items.append(self.expr())

                if not self.take("op", ","):
                    break

            self.need("op", "]")
            node = ("list", items, line)
        elif tok[0] == "str":
            self.fail(line, "text is not available on a core")
        else:
            self.fail(line, "this is not available on a core, which works "
                      "in whole 32 bit numbers")

        while True:
            if self.take("op", "("):
                args = []

                while not self.at("op", ")"):
                    args.append(self.expr())

                    if self.at("op", "="):
                        self.fail(line, "name=value arguments are not "
                                  "available on a core")

                    if not self.take("op", ","):
                        break

                self.need("op", ")")
                node = ("call", node, args, line)
            elif self.take("op", "["):
                index = self.expr()

                if self.at("op", ":"):
                    self.fail(line, "slices are not available on a core")

                self.need("op", "]")
                node = ("idx", node, index, line)
            elif self.take("op", "."):
                node = ("attr", node, self.need("name")[1], line)
            else:
                return node


# One code.py

class Unit:
    """The text of a program and the names its top level sets."""

    def __init__(self, text, names, where="code.py"):
        self.lines = text.split("\n")
        self.names = names
        self.where = where

    def source(self, name):
        """The text of a function at the top level, and its first line."""
        head = "def " + name
        lines = self.lines

        for i in range(len(lines)):
            line = lines[i]

            if line.startswith(head) and line[len(head):].lstrip()[:1] == "(":
                j = i + 1

                while j < len(lines):
                    rest = lines[j]

                    if rest.strip() and rest[0] not in " \t#":
                        break

                    j += 1

                return "\n".join(lines[i:j]), i + 1

        return None


def fold(op, a, b):
    if op == "+":
        return (a + b) & WORD

    if op == "-":
        return (a - b) & WORD

    if op == "*":
        return (a * b) & WORD

    if op == "&":
        return a & b

    if op == "|":
        return a | b

    if op == "^":
        return a ^ b

    if op == "<<":
        return (a << b) & WORD

    if op == ">>":
        return a >> b

    if op == "//":
        return a // b

    return a % b


class Function:
    """One function being turned into words."""

    def __init__(self, build, name, params, body, line, where):
        self.build = build
        self.name = name
        self.params = params
        self.body = body
        self.line = line
        self.where = where
        self.code = []
        self.labels = 0
        self.free = list(TEMP_REGS)
        self.live = []
        self.homes = {}
        self.arrays = {}
        self.array_words = 0
        self.slots = 0
        self.spills = []
        self.loops = []
        self.used_regs = []
        self.calls = False
        self.gives = False
        self.pin_params = 0
        self.fresh = -1

    def fail(self, line, text):
        raise BuildError("%s line %d: %s" % (self.where, line, text))

    # Words out

    def emit(self, word):
        if not clean(word):
            raise BuildError("%s: no clean way to write an instruction in %s"
                             % (self.where, self.name))

        self.code.append(word)
        self.fresh = -1

    def raw(self, word):
        self.code.append(word)
        self.fresh = -1

    def op(self, word):
        """A word that leaves its answer in rd, which a move may retarget."""
        self.emit(word)
        self.fresh = len(self.code) - 1

    def label(self):
        self.labels += 1

        return self.labels

    def place(self, label):
        self.code.append(("label", label))
        self.fresh = -1

    def branch(self, f3, rs1, rs2, label):
        self.code.append(("b", f3, rs1, rs2, label))
        self.fresh = -1

    def jump(self, label):
        self.branch(0, 0, 0, label)

    def const(self, rd, value):
        for word in const_words(rd, value):
            self.emit(word)

        self.fresh = len(self.code) - 1

    def add(self, rd, rs, value):
        value &= WORD
        signed = value - (1 << 32) if value & 0x80000000 else value
        words = add_words(rd, rs, signed) if fits(signed) else None

        if words is None:
            return False

        for word in words:
            self.emit(word)

        self.fresh = len(self.code) - 1 if len(words) == 1 else -1

        return True

    def move(self, rd, rs, owned=False):
        if rd == rs:
            return

        last = self.fresh

        if owned and last == len(self.code) - 1 and last >= 0 \
                and ((self.code[last] >> 7) & 31) == rs:
            self.code[last] = (self.code[last] & ~(31 << 7)) | (rd << 7)
            self.fresh = -1

            return

        self.emit(i_type(0, rs, 0, rd))

    # Temporaries

    def temp(self, line=0):
        if not self.free:
            self.fail(line or self.line, "this line does too much at once, "
                      "split it in two")

        reg = self.free.pop(0)
        self.live.append(reg)

        return reg

    def drop(self, reg, owned):
        if owned:
            self.live.remove(reg)
            self.free.insert(0, reg)

    def slot_offset(self, index):
        return 32 * (index // 6) + SLOT_STEPS[index % 6]

    def new_slot(self):
        self.slots += 1

        return self.slots - 1

    def load_slot(self, rd, slot):
        self.code.append(("lw", rd, slot))
        self.fresh = -1

    def store_slot(self, rs, slot):
        self.code.append(("sw", rs, slot))
        self.fresh = -1

    def spill(self):
        if self.spills:
            return self.spills.pop()

        return self.new_slot()

    # Names

    def home(self, name):
        """Where a local lives: ('reg', n) or ('slot', n)."""
        if name not in self.homes:
            taken = len([h for h in self.homes.values() if h[0] == "reg"])

            if taken < len(LOCAL_REGS):
                reg = LOCAL_REGS[taken]
                self.homes[name] = ("reg", reg)
                self.used_regs.append(reg)
            else:
                self.homes[name] = ("slot", self.new_slot())

        return self.homes[name]

    def number(self, node):
        """The value of an expression made only of numbers, or None."""
        kind = node[0]

        if kind == "num":
            return node[1]

        if kind == "name":
            if node[1] in self.homes or node[1] in self.arrays:
                return None

            value = self.build.unit.names.get(node[1])

            return value & WORD if isinstance(value, int) else None

        if kind == "attr" and node[1][0] == "name":
            base = self.build.unit.names.get(node[1][1])
            value = getattr(base, node[2], None) if base is not None else None

            return value & WORD if isinstance(value, int) else None

        if kind == "un":
            value = self.number(node[2])

            if value is None:
                return None

            return (-value if node[1] == "-" else ~value) & WORD

        if kind == "not":
            value = self.number(node[1])

            return None if value is None else int(not value)

        if kind == "bin":
            a = self.number(node[2])
            b = self.number(node[3])

            if a is None or b is None:
                return None

            if node[1] in ("//", "%") and b == 0:
                self.fail(node[4], "division by zero")

            if node[1] in ("<<", ">>") and b > 31:
                self.fail(node[4], "a shift on a core is by 0 to 31")

            return fold(node[1], a, b)

        if kind == "call":
            word = self.word_of(node[1])

            if word in ("us", "ms") and len(node[2]) == 1:
                value = self.number(node[2][0])

                if value is not None:
                    return value * (700 if word == "us" else 700000) & WORD

        return None

    def word_of(self, node):
        if node[0] == "name":
            return node[1]

        if node[0] == "attr" and node[2] in ("us", "ms"):
            return node[2]

        return None

    # Values

    def value(self, node):
        """Works a value out. Gives (register, whether it is a temp)."""
        got = self.number(node)

        if got is not None:
            if got == 0:
                return 0, False

            reg = self.temp()
            self.const(reg, got)

            return reg, True

        kind = node[0]

        if kind == "name":
            name = node[1]

            if name in self.arrays:
                self.fail(node[2], "%s needs an index, as in %s[0]"
                          % (name, name))

            if name not in self.homes:
                self.fail(node[2], "%s is not a number a core can see" % name)

            where = self.homes[name]

            if where[0] == "reg":
                return where[1], False

            reg = self.temp(node[2])
            self.load_slot(reg, where[1])

            return reg, True

        if kind == "bin":
            return self.binary(node)

        if kind == "un":
            reg, owned = self.value(node[2])
            out = reg if owned else self.temp()

            if node[1] == "-":
                self.op(r_type(0x20, reg, 0, 0, out))
            else:
                self.op(i_type(-1, reg, 4, out))

            return out, True

        if kind in ("not", "cmp", "and", "or", "pick"):
            return self.logic(node)

        if kind == "idx":
            reg = self.address(node)
            self.op(i_type(0, reg, 2, reg, 0x03))

            return reg, True

        if kind == "call":
            return self.call(node, True)

        self.fail(self.line, "this is not available on a core, which works "
                  "in whole 32 bit numbers")

    def into(self, node, rd):
        reg, owned = self.value(node)
        self.move(rd, reg, owned)
        self.drop(reg, owned)

    def owned(self, node):
        """A value in a temp of its own."""
        reg, owned = self.value(node)

        if owned:
            return reg

        out = self.temp()
        self.emit(i_type(0, reg, 0, out))

        return out

    def shift(self, left, rd, rs, count):
        f3 = 1 if left else 5

        if count == 0:
            self.move(rd, rs)

            return

        if count in BAD:
            self.emit(i_type(15, rs, f3, rd))
            self.op(i_type(count - 15, rd, f3, rd))
        else:
            self.op(i_type(count, rs, f3, rd))

    def binary(self, node):
        op, left, right, line = node[1], node[2], node[3], node[4]

        b = self.number(right)
        a = self.number(left)

        if b is not None and b and b & (b - 1) == 0 and op in ("//", "%",
                                                                "*"):
            # A power of two is a shift or a mask.
            count = 0

            while (1 << count) != b:
                count += 1

            if op == "%":
                return self.binary(("bin", "&", left, ("num", b - 1), line))

            return self.binary(("bin", "<<" if op == "*" else ">>", left,
                                ("num", count), line))

        if op in ("//", "%"):
            return self.runtime("divide", [left, right],
                                11 if op == "%" else 10), True

        if a is not None and op in ("+", "*", "&", "|", "^"):
            left, right, b = right, left, a

        reg, owned = self.value(left)

        if b is not None:
            out = reg if owned else self.temp(line)

            if op in ("<<", ">>"):
                if b > 31:
                    self.fail(line, "a shift on a core is by 0 to 31")

                self.shift(op == "<<", out, reg, b)

                return out, True

            if op == "+" and self.add(out, reg, b):
                return out, True

            if op == "-" and self.add(out, reg, -b):
                return out, True

            f3 = {"&": 7, "|": 6, "^": 4}.get(op)
            signed = b - (1 << 32) if b >= 0xFFFFF800 else b

            if f3 is not None and fits(signed) \
                    and clean(i_type(signed, reg, f3, out)):
                self.op(i_type(signed, reg, f3, out))

                return out, True

            if not owned:
                self.drop(out, True)

        other, other_owned = self.value(right)
        out = reg if owned else (other if other_owned else self.temp(line))
        f7, f3 = {"+": (0, 0), "-": (0x20, 0), "*": (1, 0), "&": (0, 7),
                  "|": (0, 6), "^": (0, 4), "<<": (0, 1),
                  ">>": (0, 5)}[op]

        self.op(r_type(f7, other, reg, f3, out))

        if owned and other_owned:
            self.drop(other, True)

        return out, True

    def address(self, node):
        """The address of name[index] in a temp."""
        base, index, line = node[1], node[2], node[3]

        if base[0] != "name":
            self.fail(line, "only a list, a table or shared memory takes "
                      "an index")

        name = base[1]
        fixed = self.number(index)
        shared = None

        if name not in self.arrays and name not in self.homes:
            thing = self.build.unit.names.get(name)

            if isinstance(thing, (tuple, list)):
                self.build.table(name, thing)
            elif hasattr(thing, "address"):
                shared = thing.address
            else:
                self.fail(line, "%s is not a list, a table or shared memory"
                          % name)
        elif name in self.homes:
            self.fail(line, "%s is not a list, a table or shared memory"
                      % name)

        if shared is not None and fixed is not None:
            reg = self.temp(line)
            self.const(reg, shared + 4 * fixed)

            return reg

        if fixed is not None:
            reg = self.temp(line)
        else:
            reg = self.owned(index)
            self.shift(True, reg, reg, 2)

        if name in self.arrays:
            if fixed is not None:
                self.code.append(("array", reg, 2, self.arrays[name][0]
                                  + 4 * fixed))
            else:
                self.emit(r_type(0, 2, reg, 0, reg))
                self.code.append(("array", reg, reg, self.arrays[name][0]))
        else:
            base_reg = self.temp(line)

            if shared is not None:
                self.const(base_reg, shared)
            else:
                self.code.append(("la", base_reg, name))

            if fixed is not None:
                if not self.add(reg, base_reg, 4 * fixed):
                    self.const(reg, 4 * fixed)
                    self.emit(r_type(0, base_reg, reg, 0, reg))
            else:
                self.emit(r_type(0, base_reg, reg, 0, reg))

            self.drop(base_reg, True)

        self.fresh = -1

        return reg

    # True and false

    def test(self, node, label, when):
        """Jumps to label when the value is true (when=1) or false."""
        got = self.number(node)

        if got is not None:
            if bool(got) == bool(when):
                self.jump(label)

            return

        kind = node[0]

        if kind == "not":
            self.test(node[1], label, not when)
        elif kind == "cmp":
            self.chain(node, label, when)
        elif kind == "and" or kind == "or":
            direct = (kind == "and") != bool(when)

            if direct:
                for part in node[1]:
                    self.test(part, label, when)
            else:
                skip = self.label()

                for part in node[1][:-1]:
                    self.test(part, skip, not when)

                self.test(node[1][-1], label, when)
                self.place(skip)
        else:
            reg, owned = self.value(node)
            self.branch(1 if when else 0, reg, 0, label)
            self.drop(reg, owned)

    def compare(self, op, a, b, label, when):
        # f3: beq 0, bne 1, bltu 6, bgeu 7
        if op in (">", "<="):
            a, b = b, a
            op = "<" if op == ">" else ">="

        f3 = {"==": 0, "!=": 1, "<": 6, ">=": 7}[op]

        if not when:
            f3 ^= 1

        self.branch(f3, a, b, label)

    def chain(self, node, label, when):
        ops, values = node[1], node[2]
        skip = self.label() if len(ops) > 1 and when else None
        left, left_owned = self.value(values[0])

        for i in range(len(ops)):
            right, right_owned = self.value(values[i + 1])
            last = i == len(ops) - 1

            if last and when:
                self.compare(ops[i], left, right, label, 1)
            else:
                self.compare(ops[i], left, right, skip if when else label, 0)

            self.drop(left, left_owned)
            left, left_owned = right, right_owned

        self.drop(left, left_owned)

        if skip is not None:
            self.place(skip)

    def logic(self, node):
        kind = node[0]

        if kind == "pick":
            other = self.label()
            end = self.label()
            out = self.temp()

            self.test(node[1], other, 0)
            self.into(node[2], out)
            self.jump(end)
            self.place(other)
            self.into(node[3], out)
            self.place(end)

            return out, True

        if kind == "and" or kind == "or":
            end = self.label()
            out = self.temp()

            for i, part in enumerate(node[1]):
                self.into(part, out)

                if i < len(node[1]) - 1:
                    self.branch(0 if kind == "and" else 1, out, 0, end)

            self.place(end)

            return out, True

        if kind == "not":
            reg, owned = self.value(node[1])
            out = reg if owned else self.temp()
            self.op(i_type(1, reg, 3, out))

            return out, True

        if len(node[1]) == 1:
            op = node[1][0]
            a, a_owned = self.value(node[2][0])
            b, b_owned = self.value(node[2][1])
            out = a if a_owned else (b if b_owned else self.temp())

            if a_owned and b_owned:
                self.drop(b, True)

            if op in ("==", "!="):
                self.emit(r_type(0, b, a, 4, out))

                if op == "==":
                    self.op(i_type(1, out, 3, out))
                else:
                    self.op(r_type(0, out, 0, 3, out))
            else:
                if op in (">", "<="):
                    a, b = b, a

                self.op(r_type(0, b, a, 3, out))

                if op in ("<=", ">="):
                    self.op(i_type(1, out, 4, out))

            return out, True

        end = self.label()
        out = self.temp()

        self.emit(i_type(0, 0, 0, out))
        self.test(node, end, 0)
        self.emit(i_type(1, 0, 0, out))
        self.place(end)

        return out, True

    # Calls

    def save_live(self):
        saved = []

        for reg in list(self.live):
            slot = self.spill()
            self.store_slot(reg, slot)
            saved.append((reg, slot))
            self.live.remove(reg)

        self.free = [r for r in TEMP_REGS if r not in self.live]

        return saved

    def restore_live(self, saved, keep):
        for reg, slot in saved:
            self.load_slot(reg, slot)
            self.live.append(reg)
            self.spills.append(slot)

        self.free = [r for r in TEMP_REGS if r not in self.live
                     and r != keep]

    def runtime(self, name, args, answer=10):
        """Calls a function with values as arguments. Answer in a temp."""
        saved = self.save_live()
        slots = []

        for i, arg in enumerate(args):
            if i == len(args) - 1:
                self.into(arg, ARG_REGS[i])
            else:
                reg, owned = self.value(arg)
                slot = self.spill()
                self.store_slot(reg, slot)
                self.drop(reg, owned)
                slots.append(slot)

        for i, slot in enumerate(slots):
            self.load_slot(ARG_REGS[i], slot)
            self.spills.append(slot)

        self.code.append(("call", name))
        self.fresh = -1
        self.calls = True

        taken = [reg for reg, slot in saved]
        out = answer

        for reg in TEMP_REGS:
            if reg not in taken:
                out = reg
                break

        self.move(out, answer)
        self.restore_live(saved, out)
        self.live.append(out)

        return out

    def put(self, special, node):
        """Writes a value to a BIO register."""
        reg, owned = self.value(node)
        self.move(special, reg, owned)
        self.drop(reg, owned)

    def get(self, special):
        reg = self.temp()
        self.raw(i_type(0, special, 0, reg))
        self.fresh = len(self.code) - 1

        return reg

    def pin(self, node):
        """Notes that a value is used as a pin."""
        got = self.number(node)

        if got is not None:
            self.build.pins |= 1 << (got & 31)
        elif node[0] == "name" and node[1] in self.params:
            self.pin_params |= 1 << self.params.index(node[1])

    def bit(self, node):
        """1 << pin in a temp."""
        got = self.number(node)
        reg = self.temp()

        if got is not None:
            self.const(reg, 1 << (got & 31))
        else:
            pin, owned = self.value(node)
            self.emit(i_type(1, 0, 0, reg))
            self.emit(r_type(0, pin, reg, 1, reg))
            self.drop(pin, owned)

        return reg

    def wait_clock(self, target):
        """Waits until the clock count reaches the value in a temp."""
        top = self.label()
        reg = self.temp()

        self.place(top)
        self.raw(i_type(0, 31, 0, reg))
        self.emit(r_type(0x20, target, reg, 0, reg))
        self.emit(i_type(2, reg, 1, reg))
        self.branch(4, reg, 0, top)
        self.drop(reg, True)

    def call(self, node, want):
        name = self.word_of(node[1])
        args, line = node[2], node[3]
        core = self.build.core

        if name is None:
            self.fail(line, "a core can call its own words and the other "
                      "core functions of this file")

        def count(n):
            if len(args) != n:
                self.fail(line, "%s takes %d arguments" % (name, n))

        def nothing():
            if want:
                self.fail(line, "%s gives no value" % name)

            return 0, False

        if name in self.homes or name in self.arrays:
            self.fail(line, "%s is not something a core can call" % name)

        if self.build.unit.source(name) is None and name in PIN_WORDS \
                and args:
            self.pin(args[0])

        if self.build.has(name):
            target = self.build.function(name, line, self)

            if len(args) != len(target.params):
                self.fail(line, "%s takes %d arguments"
                          % (name, len(target.params)))

            if want and not target.gives:
                self.fail(line, "%s gives no value" % name)

            for i, arg in enumerate(args):
                if target.pin_params & (1 << i):
                    self.pin(arg)

            return self.runtime(name, args), True

        if name == "tick" or name == "wait_quantum":
            count(0)
            self.raw(i_type(0, 0, 0, 20))

            return nothing()

        if name in ("get", "receive", "fifo_read"):
            if name == "get":
                count(0)
                fifo = core
            else:
                count(1)
                fifo = self.number(args[0])

                if fifo is None or fifo > 3:
                    self.fail(line, "the FIFO is 0, 1, 2 or 3 written out")

            return self.get(16 + fifo), True

        if name in ("put", "send", "fifo_write"):
            if name == "put":
                count(1)
                fifo = (core + 2) & 3
            else:
                count(2)
                fifo = self.number(args[0])

                if fifo is None or fifo > 3:
                    self.fail(line, "the FIFO is 0, 1, 2 or 3 written out")

            self.put(16 + fifo, args[-1])

            return nothing()

        if name in PUT_WORDS:
            count(1)
            self.put(PUT_WORDS[name], args[0])

            return nothing()

        if name == "pins_low":
            count(1)
            reg = self.owned(args[0])
            self.op(i_type(-1, reg, 4, reg))
            self.move(23, reg, True)
            self.drop(reg, True)

            return nothing()

        if name in ("pins_read", "event_read", "mark"):
            count(0)
            reg = self.get({"pins_read": 21, "event_read": 30,
                            "mark": 31}[name])

            if not want:
                self.drop(reg, True)

                return 0, False

            return reg, True

        if name == "clock_count" or name == "since":
            reg = self.get(31)

            if name == "since":
                count(1)
                start, owned = self.value(args[0])
                self.emit(r_type(0x20, start, reg, 0, reg))
                self.drop(start, owned)
            else:
                count(0)

            self.emit(i_type(2, reg, 1, reg))
            self.op(i_type(2, reg, 5, reg))

            return reg, True

        if name == "core_id":
            count(0)
            reg = self.get(31)
            self.shift(False, reg, reg, 30)

            return reg, True

        if name in ("wait_clock", "until", "wait_clocks"):
            if name == "wait_clock":
                count(1)
                target = self.owned(args[0])
            elif name == "until":
                count(2)
                target = self.owned(("bin", "+", args[0], args[1], line))
            else:
                count(1)
                target = self.owned(args[0])
                now = self.get(31)
                self.emit(r_type(0, now, target, 0, target))
                self.drop(now, True)

            self.wait_clock(target)
            self.drop(target, True)

            return nothing()

        if name == "sample":
            count(1)
            pin = self.number(args[0])
            reg = self.get(21)

            if pin is not None:
                self.shift(False, reg, reg, pin & 31)
            else:
                where, owned = self.value(args[0])
                self.emit(r_type(0, where, reg, 5, reg))
                self.drop(where, owned)

            self.op(i_type(1, reg, 7, reg))

            return reg, True

        if name in ("drive", "high", "low"):
            if name == "drive":
                count(2)
                level = self.number(args[1])
            else:
                count(1)
                level = 1 if name == "high" else 0

            bit = self.bit(args[0])
            self.emit(i_type(0, bit, 0, 26))

            if level is not None:
                self.emit(i_type(0, bit if level else 0, 0, 21))
            else:
                reg = self.owned(args[1])
                self.emit(r_type(0, reg, 0, 3, reg))
                self.emit(r_type(0x20, reg, 0, 0, reg))
                self.emit(r_type(0, bit, reg, 7, reg))
                self.emit(i_type(0, reg, 0, 21))
                self.drop(reg, True)

            self.emit(i_type(0, bit, 0, 24))
            self.drop(bit, True)

            return nothing()

        if name == "release":
            count(1)
            bit = self.bit(args[0])
            self.emit(i_type(0, bit, 0, 26))
            self.emit(i_type(0, bit, 0, 25))
            self.drop(bit, True)

            return nothing()

        if name == "notify":
            count(1)
            bit = self.bit(args[0])
            self.emit(i_type(0, bit, 0, 28))
            self.drop(bit, True)

            return nothing()

        if name in ("us", "ms"):
            count(1)

            return self.binary(("bin", "*", args[0],
                                ("num", 700 if name == "us" else 700000),
                                line))

        if name == "peek":
            count(1)
            reg = self.owned(args[0])
            self.op(i_type(0, reg, 2, reg, 0x03))

            return reg, True

        if name == "poke":
            count(2)
            where = self.owned(args[0])
            reg, owned = self.value(args[1])
            self.emit(s_type(0, reg, where))
            self.drop(reg, owned)
            self.drop(where, True)

            return nothing()

        self.fail(line, "%s is not something a core can call" % name)

    # Statements

    def list_size(self, node, line):
        if node[0] == "list":
            return len(node[1]) or None

        if node[0] == "bin" and node[1] == "*" and node[2][0] == "list" \
                and len(node[2][1]) == 1:
            count = self.number(node[3])

            if count is None or not 1 <= count <= 512:
                self.fail(line, "the length of a list on a core is a "
                          "number from 1 to 512")

            return count

        return None

    def store(self, target, reg, owned, line):
        if target[0] == "name":
            where = self.home(target[1])

            if where[0] == "reg":
                self.move(where[1], reg, owned)
            else:
                self.store_slot(reg, where[1])
        else:
            name = target[1][1] if target[1][0] == "name" else None
            thing = self.build.unit.names.get(name)

            if name not in self.arrays and isinstance(thing, (tuple, list)):
                self.fail(line, "a table cannot be changed on a core")

            where = self.address(target)
            self.emit(s_type(0, reg, where))
            self.drop(where, True)

    def assign(self, node):
        target, value, line = node[1], node[2], node[3]

        if target[0] not in ("name", "idx"):
            self.fail(line, "one name on the left of = on a core")

        if target[0] == "name":
            name = target[1]
            size = self.list_size(value, line)

            if size or name in self.arrays:
                self.fill(name, value, size, line)

                return

        reg, owned = self.value(value)
        self.store(target, reg, owned, line)
        self.drop(reg, owned)

    def fill(self, name, value, size, line):
        if name in self.params or name in self.homes:
            self.fail(line, "%s is a number and cannot become a list" % name)

        if name not in self.arrays:
            self.arrays[name] = (self.array_words * 4, size)
            self.array_words += size

        if size != self.arrays[name][1]:
            self.fail(line, "%s is a list of %d numbers and stays one"
                      % (name, self.arrays[name][1]))

        if value[0] == "list":
            for i, item in enumerate(value[1]):
                self.assign(("assign", ("idx", ("name", name, line),
                                        ("num", i), line), item, line))

            return

        reg = self.owned(value[2][1][0])
        where = self.temp(line)
        end = self.temp(line)
        top = self.label()

        self.code.append(("array", where, 2, self.arrays[name][0]))
        self.code.append(("array", end, 2, self.arrays[name][0] + 4 * size))
        self.place(top)
        self.emit(s_type(0, reg, where))
        self.emit(i_type(4, where, 0, where))
        self.branch(1, where, end, top)
        self.drop(end, True)
        self.drop(where, True)
        self.drop(reg, True)

    def block(self, body):
        for node in body:
            self.statement(node)

    def statement(self, node):
        kind = node[0]

        if kind == "assign":
            self.assign(node)
        elif kind == "aug":
            op, target, value, line = node[1], node[2], node[3], node[4]

            if target[0] == "name" and target[1] in self.arrays:
                self.fail(line, "%s is a list and takes an index" % target[1])

            if target[0] == "name" and target[1] not in self.homes:
                self.fail(line, "%s has no value yet" % target[1])

            self.assign(("assign", target, ("bin", op, target, value, line),
                         line))
        elif kind == "expr":
            if node[1][0] != "call":
                self.fail(node[2], "this line does nothing on a core")

            reg, owned = self.call(node[1], False)
            self.drop(reg, owned)
        elif kind == "if":
            end = self.label()

            for test, body in node[1]:
                other = self.label()
                self.test(test, other, 0)
                self.block(body)
                self.jump(end)
                self.place(other)

            if node[2]:
                self.block(node[2])

            self.place(end)
        elif kind == "while":
            top = self.label()
            end = self.label()

            self.place(top)
            self.test(node[1], end, 0)
            self.loops.append((top, end))
            self.block(node[2])
            self.loops.pop()
            self.jump(top)
            self.place(end)
        elif kind == "for":
            self.loop(node)
        elif kind == "break" or kind == "continue":
            if not self.loops:
                self.fail(node[1], "%s outside a loop" % kind)

            self.jump(self.loops[-1][1 if kind == "break" else 0])
        elif kind == "return":
            if node[1] is not None:
                self.into(node[1], 10)
            elif self.gives:
                self.emit(i_type(0, 0, 0, 10))

            self.jump(0)

    def loop(self, node):
        var, args, body, line = node[1], node[2], node[3], node[4]
        step = 1

        if var in self.arrays or var in self.params:
            self.fail(line, "pick another name for the loop")

        if len(args) == 3:
            step = self.number(args[2])

            if step is None or not 1 <= step <= 2047:
                self.fail(line, "the step of range must be a number "
                          "above zero")

        first = args[0] if len(args) > 1 else ("num", 0)
        last = args[-1] if len(args) < 3 else args[1]
        self.loops_made = getattr(self, "loops_made", 0) + 1
        limit = self.home(" end%d" % self.loops_made)

        reg, owned = self.value(last)
        self.store(("name", " end%d" % self.loops_made), reg, owned, line)
        self.drop(reg, owned)
        reg, owned = self.value(first)
        self.store(("name", var), reg, owned, line)
        self.drop(reg, owned)

        top = self.label()
        step_label = self.label()
        end = self.label()

        self.place(top)
        a, a_owned = self.value(("name", var, line))
        b, b_owned = self.value(("name", " end%d" % self.loops_made, line))
        self.branch(7, a, b, end)
        self.drop(a, a_owned)
        self.drop(b, b_owned)
        self.loops.append((step_label, end))
        self.block(body)
        self.loops.pop()
        self.place(step_label)
        self.assign(("assign", ("name", var, line),
                     ("bin", "+", ("name", var, line), ("num", step), line),
                     line))
        self.jump(top)
        self.place(end)

    def scan(self, body):
        """Whether any return gives a value."""
        for node in body:
            kind = node[0]

            if kind == "return" and node[1] is not None:
                return True

            if kind == "if":
                if any(self.scan(arm[1]) for arm in node[1]) \
                        or (node[2] and self.scan(node[2])):
                    return True
            elif kind in ("while", "for"):
                if self.scan(node[2] if kind == "while" else node[3]):
                    return True

        return False

    def make(self):
        """Turns the body into words, with the frame round it."""
        if len(self.params) > len(ARG_REGS):
            self.fail(self.line, "a core function takes up to %d arguments"
                      % len(ARG_REGS))

        for name in self.params:
            self.home(name)

        self.gives = self.scan(self.body)
        self.block(self.body)

        if self.gives:
            self.emit(i_type(0, 0, 0, 10))

        body = self.code
        saves = [(reg, self.new_slot()) for reg in self.used_regs]
        link = self.new_slot() if self.calls else None
        base = 32 * ((self.slots + 5) // 6)
        frame = base + 32 * ((self.array_words * 4 + 31) // 32)

        if frame > 2016:
            self.fail(self.line, "%s keeps too much in lists" % self.name)

        self.code = []

        if frame:
            self.emit(i_type(-frame, 2, 0, 2))

        if link is not None:
            self.store_slot(1, link)

        for reg, slot in saves:
            self.store_slot(reg, slot)

        for i, name in enumerate(self.params):
            where = self.homes[name]

            if where[0] == "reg":
                self.emit(i_type(0, ARG_REGS[i], 0, where[1]))
            else:
                self.store_slot(ARG_REGS[i], where[1])

        self.code += body
        self.place(0)

        for reg, slot in saves:
            self.load_slot(reg, slot)

        if link is not None:
            self.load_slot(1, link)

        if frame:
            self.emit(i_type(frame, 2, 0, 2))

        self.emit(i_type(0, 1, 0, 0, 0x67))

        # Frame places are known now: turn them into words.
        out = []

        for item in self.code:
            if isinstance(item, tuple) and item[0] in ("lw", "sw"):
                offset = self.slot_offset(item[2])

                if item[0] == "lw":
                    out.append(i_type(offset, 2, 2, item[1], 0x03))
                else:
                    out.append(s_type(offset, item[1], 2))
            elif isinstance(item, tuple) and item[0] == "array":
                words = add_words(item[1], item[2], base + item[3])

                if words is None:
                    self.fail(self.line, "%s keeps too much in lists"
                              % self.name)

                out += words
            else:
                out.append(item)

        self.code = out


DIVIDE = (
    # a0 = a0 // a1, a1 = a0 % a1, by shifting and subtracting
    i_type(0, 0, 0, 5),             # t0 = 0, the quotient
    i_type(0, 0, 0, 6),             # t1 = 0, the remainder
    i_type(32, 0, 0, 7),            # t2 = 32
    i_type(1, 6, 1, 6),             # loop: t1 <<= 1
    i_type(31, 10, 5, 12),          # a2 = a0 >> 31
    r_type(0, 12, 6, 6, 6),         # t1 |= a2
    i_type(1, 10, 1, 10),           # a0 <<= 1
    i_type(1, 5, 1, 5),             # t0 <<= 1
    b_type(12, 11, 6, 6),           # if t1 < a1 skip two
    r_type(0x20, 11, 6, 0, 6),      # t1 -= a1
    i_type(1, 5, 6, 5),             # t0 |= 1
    i_type(-1, 7, 0, 7),            # t2 -= 1
    b_type(-36, 0, 7, 1),           # if t2 go round
    i_type(0, 5, 0, 10),            # a0 = t0
    i_type(0, 6, 0, 11),            # a1 = t1
    i_type(0, 1, 0, 0, 0x67),       # back
)


class Build:
    """Everything one function on one core needs, joined into a program."""

    def __init__(self, unit, core):
        self.unit = unit
        self.core = core
        self.done = {}
        self.order = []
        self.tables = {}
        self.pins = 0
        self.prelude = None

    def has(self, name):
        if name == "divide":
            return False

        if name in self.done or self.unit.source(name) is not None:
            return True

        return self.prelude_unit().source(name) is not None

    def prelude_unit(self):
        if self.prelude is None:
            self.prelude = Unit(PRELUDE, {}, "biorun")

        return self.prelude

    def table(self, name, values):
        if name not in self.tables:
            for value in values:
                if not isinstance(value, int):
                    raise BuildError("%s: the table %s holds something that "
                                     "is not a whole number"
                                     % (self.unit.where, name))

            self.tables[name] = [v & WORD for v in values]

    def function(self, name, line=0, caller=None):
        if name in self.done:
            fn = self.done[name]

            if fn is None:
                raise BuildError("%s line %d: %s calls itself, which is not "
                                 "available on a core"
                                 % (self.unit.where, line, name))

            return fn

        unit = self.unit
        found = unit.source(name)

        if found is None:
            unit = self.prelude_unit()
            found = unit.source(name)

        if found is None:
            raise BuildError("%s: there is no function %s at the top level"
                             % (self.unit.where, name))

        text, first = found
        parser = Parser(tokens_of(text, first, unit.where), unit.where)
        got, params, body, where = parser.function()
        fn = Function(self, name, params, body, where, unit.where)
        saved, self.unit = self.unit, unit if unit is self.prelude else \
            self.unit
        self.done[name] = None

        try:
            fn.make()
        finally:
            self.unit = saved

        self.done[name] = fn
        self.order.append(name)

        return fn

    def link(self, entry):
        fn = self.function(entry)
        blocks = [(entry, fn.code)]

        for name in self.order:
            if name != entry:
                blocks.append((name, self.done[name].code))

        if any(isinstance(item, tuple) and item[0] == "call"
               and item[1] == "divide"
               for name, code in blocks for item in code):
            blocks.append(("divide", list(DIVIDE)))

        start = [(1 << 12) | (2 << 7) | 0x37]

        for i in range(len(fn.params)):
            start.append(i_type(0, 16 + self.core, 0, ARG_REGS[i]))

        start += [("call", entry), ("label", -1), ("b", 0, 0, 0, -1)]

        # Where everything lands. A call or a table address is the place
        # divided by 4, loaded with one addi, so a place whose number
        # would read as a FIFO is moved on by an empty instruction.
        def size(code):
            total = 0

            for item in code:
                if isinstance(item, tuple):
                    total += {"label": 0, "call": 3, "la": 2}.get(item[0], 1)
                else:
                    total += 1

            return total

        def safe(place):
            return clean(i_type(place, 0, 0, 1))

        places = {}
        pads = {}
        at = size(start)

        for name, code in blocks:
            pad = 0

            while not safe(at + pad):
                pad += 1

            pads[name] = pad
            places[name] = at + pad
            at += pad + size(code)

        table_at = {}

        for name in sorted(self.tables):
            while not safe(at):
                at += 1

            table_at[name] = at
            at += len(self.tables[name])

        if at * 4 > CORE_BYTES - STACK_ROOM:
            raise BuildError("%s: %s is %d bytes and a core has room for %d"
                             % (self.unit.where, entry, at * 4,
                                CORE_BYTES - STACK_ROOM))

        words = []

        def lay(code):
            labels = {}
            here = len(words)

            for item in code:
                if isinstance(item, tuple):
                    if item[0] == "label":
                        labels[item[1]] = here
                    else:
                        here += {"call": 3, "la": 2}.get(item[0], 1)
                else:
                    here += 1

            for item in code:
                if not isinstance(item, tuple):
                    words.append(item)
                elif item[0] == "b":
                    words.append(b_type((labels[item[4]] - len(words)) * 4,
                                        item[3], item[2], item[1]))
                elif item[0] == "call":
                    words.append(i_type(places[item[1]], 0, 0, 1))
                    words.append(i_type(2, 1, 1, 1))
                    words.append(i_type(0, 1, 0, 1, 0x67))
                elif item[0] == "la":
                    words.append(i_type(table_at[item[2]], 0, 0, item[1]))
                    words.append(i_type(2, item[1], 1, item[1]))

        lay(start)

        for name, code in blocks:
            words.extend([0x13] * pads[name])
            lay(code)

        for name in sorted(self.tables):
            words.extend([0] * (table_at[name] - len(words)))
            words.extend(self.tables[name])

        return words, self.pins, fn.pin_params


def build(text, names, entry, core, where="code.py"):
    """The program for one function on one core.

    Gives (words, pins the source names, which arguments are pins)."""
    return Build(Unit(text, names, where), core).link(entry)
