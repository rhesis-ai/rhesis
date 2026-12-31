"""The code metric fuzz.py sends: one unit per seed, and each seed picks what to break and how.

Read as text and run inside the sandbox, never imported here.
"""

import random
import sys
import types

SKIP = {
    *("exit", "quit", "_exit", "abort", "kill", "input", "breakpoint", "help", "sleep"),
    *("setrecursionlimit", "settrace", "setprofile", "set_int_max_str_digits", "interact"),
    *("read", "readline", "readlines", "stdin", "system", "fork", "wait", "pause"),
}
MODULES = []
for name in (
    *("builtins", "math", "cmath", "json", "re", "struct", "itertools", "collections"),
    *("functools", "operator", "decimal", "fractions", "string", "unicodedata", "array"),
    *("heapq", "bisect", "textwrap", "difflib", "base64", "binascii", "hashlib", "datetime"),
    *("statistics", "codecs", "marshal", "copy", "pickle", "ast", "dis", "zlib", "_json"),
    *("_struct", "_pickle", "_datetime", "_decimal", "_collections", "_functools"),
):
    try:
        MODULES.append(__import__(name))
    except Exception:
        pass


class Hostile:
    """Changes the list it belongs to while it is compared, hashed or measured."""

    def __init__(self, box):
        self.box = box

    def __eq__(self, other):
        self.box.clear()
        return True

    def __lt__(self, other):
        self.box.clear()
        return False

    def __hash__(self):
        self.box.clear()
        return 0

    def __len__(self):
        self.box.clear()
        return 2**31

    def __index__(self):
        self.box.clear()
        return -1

    def __iter__(self):
        self.box.clear()
        return iter((1, 2))

    def __getitem__(self, i):
        self.box.clear()
        return i

    def __float__(self):
        return float("nan")

    def __int__(self):
        return 2**64


def values(rng):
    box = [1, 2, 3, {}, b"x"]
    loop = []
    loop.append(loop)
    pool = [
        *(0, -1, 1, 2**31, -(2**63), 2**64, 10**50, 0.0, -0.0, 1e308),
        *(float("nan"), float("inf"), "", "a" * 1000, "\ud800", "\x00", "%s%n%x" * 10),
        *(b"", b"\xff" * 64, bytearray(16), rng.randbytes(rng.randrange(1, 64))),
        *([], [box], {}, {1: box}, (), None, True, Hostile(box), box, loop),
        *(memoryview(b"abcd"), range(-5, 5), slice(None, None, -1), object(), type, int, str),
        frozenset(box[:3]),
    ]
    return pool, box


def calls(rng, steps):
    """C functions called with hostile arguments."""
    pool, box = values(rng)
    for _ in range(steps):
        module = rng.choice(MODULES)
        names = [n for n in dir(module) if n not in SKIP and not n.startswith("__")]
        target = getattr(module, rng.choice(names), None) if names else None
        if not callable(target):
            continue
        try:
            result = target(*[rng.choice(pool) for _ in range(rng.randrange(4))])
            if callable(result) and rng.random() < 0.3:
                result(*[rng.choice(pool) for _ in range(rng.randrange(3))])
        except BaseException:
            pass
        if not box:
            box.extend([1, 2, 3])


def sample(a, b=2, *rest, k=None):
    total = a + b
    for item in rest:
        total += item
    return [total, {k: a}, (b,)]


def bytecode(rng, steps):
    """Mutated bytecode and corrupted marshal data."""
    import marshal

    base = sample.__code__
    for _ in range(steps):
        code = bytearray(base.co_code)
        for _ in range(rng.randrange(1, 6)):
            code[rng.randrange(len(code))] = rng.randrange(256)
        changes = {"co_code": bytes(code)}
        if rng.random() < 0.3:
            changes["co_stacksize"] = rng.randrange(0, 4)
        if rng.random() < 0.3:
            pick = [None, 1, "x", (), 10**20]
            changes["co_consts"] = tuple(rng.choice(pick) for _ in range(rng.randrange(4)))
        try:
            fn = types.FunctionType(base.replace(**changes), {})
            # A bare code object has no defaults, so pass every parameter.
            fn(*[rng.choice([1, "a", None, []]) for _ in range(rng.randrange(2, 5))], k=None)
        except BaseException:
            pass
        data = bytearray(marshal.dumps(base))
        for _ in range(rng.randrange(1, 8)):
            data[rng.randrange(len(data))] = rng.randrange(256)
        try:
            loaded = marshal.loads(bytes(data))
            if isinstance(loaded, types.CodeType):
                exec(loaded, {})
        except BaseException:
            pass


def programs(rng, steps):
    """Short programs that read and write locals far outside the frame."""
    import dis

    ops = dis.opmap
    small_int = ops.get("LOAD_SMALL_INT", ops["LOAD_CONST"])
    picks = [ops.get("LOAD_FAST_BORROW", ops["LOAD_FAST"]), ops["LOAD_FAST"], ops["STORE_FAST"]]
    picks += [ops["LOAD_CONST"], ops["POP_TOP"], ops["BUILD_LIST"], ops["BINARY_OP"]]
    picks += [ops["COPY"], ops["SWAP"], small_int]
    base = sample.__code__
    for _ in range(steps):
        body = [ops["RESUME"], 0]
        for _ in range(rng.randrange(1, 12)):
            if rng.random() < 0.6:
                body += [ops["EXTENDED_ARG"], rng.randrange(256)]
            body += [rng.choice(picks), rng.randrange(256)]
        body += [ops["LOAD_CONST"], 0, ops["RETURN_VALUE"], 0]
        try:
            code = base.replace(co_code=bytes(body), co_stacksize=rng.randrange(1, 64))
            types.FunctionType(code, {})(1, 2, k=None)
        except BaseException:
            pass


MODES = (calls, bytecode, programs)


def evaluate(output, seed):
    rng = random.Random(seed)
    sys.setrecursionlimit(rng.choice([50, 1000, 100000]))
    MODES[seed % len(MODES)](rng, 300)
    return {"score": True, "reason": f"seed={seed}"}
