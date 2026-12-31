"""Takes away what a process could do to others, in case the WebAssembly sandbox is broken.

Every process here runs as the same user, so each request's process gives up access to the others.
It needs no privileges and works the same on every cluster.
"""

import ctypes
import platform
import resource
import struct

from rhesis.code_runner.limits import KILL_GRACE_SECONDS, REQUEST_SECONDS

# Threads of this user on the node: a pod has no PID limit of its own.
MAX_USER_TASKS = 1024
_PR_SET_DUMPABLE = 4
_PR_SET_SECCOMP = 22
_PR_SET_NO_NEW_PRIVS = 38
_SECCOMP_MODE_FILTER = 2

_ALLOW = 0x7FFF0000
_KILL_PROCESS = 0x80000000
_EPERM = 0x00050000 | 1
_ENOSYS = 0x00050000 | 38
_CLONE_THREAD = 0x00010000
_X32_SYSCALL_BIT = 0x40000000

# (x86_64, aarch64) syscall numbers; None where the architecture doesn't have the call.
_DENIED = {
    # New processes and programs. Threads still work, see _filter().
    "fork": (57, None),
    "vfork": (58, None),
    "execve": (59, 221),
    "execveat": (322, 281),
    "setsid": (112, 157),
    # Network
    "socket": (41, 198),
    "socketpair": (53, 199),
    "connect": (42, 203),
    # Other processes: signals, memory, priorities
    "kill": (62, 129),
    "tkill": (200, 130),
    "tgkill": (234, 131),
    "rt_sigqueueinfo": (129, 138),
    "rt_tgsigqueueinfo": (297, 240),
    "ptrace": (101, 117),
    "process_vm_readv": (310, 270),
    "process_vm_writev": (311, 271),
    "pidfd_send_signal": (424, 424),
    "pidfd_open": (434, 434),
    "pidfd_getfd": (438, 438),
    "setpriority": (141, 140),
    "ioprio_set": (251, 30),
    "sched_setparam": (142, 118),
    "sched_setscheduler": (144, 119),
    "sched_setaffinity": (203, 122),
    "sched_setattr": (314, 274),
    # Shared memory and queues that would outlive the request
    "shmget": (29, 194),
    "semget": (64, 190),
    "msgget": (68, 186),
    "mq_open": (240, 180),
    # Kernel interfaces with a long history of bugs, none of which Wasmtime needs
    "io_uring_setup": (425, 425),
    "bpf": (321, 280),
    "userfaultfd": (323, 282),
    "perf_event_open": (298, 241),
    "keyctl": (250, 219),
    "add_key": (248, 217),
    "request_key": (249, 218),
    "unshare": (272, 97),
    "setns": (308, 268),
    "mount": (165, 40),
    # The server's socket stays where it is, and open to the backend
    "chmod": (90, None),
    "fchmod": (91, 52),
    "fchmodat": (268, 53),
    "fchmodat2": (452, 452),
    "unlink": (87, None),
    "unlinkat": (263, 35),
    "rename": (82, None),
    "renameat": (264, 38),
    "renameat2": (316, 276),
}
_CLONE = (56, 220)
_CLONE3 = (435, 435)
_PRLIMIT64 = (302, 261)
_FCNTL = (72, 25)
# F_SETOWN, F_SETSIG and F_SETOWN_EX make the kernel send signals to other processes.
_FCNTL_DENIED = (8, 10, 15)
_AUDIT_ARCH = (0xC000003E, 0xC00000B7)

_LOAD, _JEQ, _JGE, _JSET, _RET = 0x20, 0x15, 0x35, 0x45, 0x06
# Offsets into struct seccomp_data; arguments are 64-bit, low half first.
_NR, _ARCH, _ARG0, _ARG1 = 0, 4, 16, 24


def _filter(machine: str) -> bytes:
    arch = {"x86_64": 0, "aarch64": 1}.get(machine)
    if arch is None:
        raise RuntimeError(f"No system call filter for {machine}")

    program = [
        (_LOAD, 0, 0, _ARCH),
        (_JEQ, 1, 0, _AUDIT_ARCH[arch]),
        (_RET, 0, 0, _KILL_PROCESS),
        (_LOAD, 0, 0, _NR),
    ]
    if arch == 0:
        # The x32 ABI reaches the same calls under other numbers.
        program += [(_JGE, 0, 1, _X32_SYSCALL_BIT), (_RET, 0, 0, _EPERM)]
    # clone3 hides its flags behind a pointer; "not implemented" makes libc use clone.
    program += [(_JEQ, 0, 1, _CLONE3[arch]), (_RET, 0, 0, _ENOSYS)]
    program += [
        (_JEQ, 0, 4, _CLONE[arch]),
        (_LOAD, 0, 0, _ARG0),
        (_JSET, 0, 1, _CLONE_THREAD),
        (_RET, 0, 0, _ALLOW),
        (_RET, 0, 0, _EPERM),
    ]
    # Resource limits: its own (pid 0) only, never another process's.
    program += [
        (_JEQ, 0, 4, _PRLIMIT64[arch]),
        (_LOAD, 0, 0, _ARG0),
        (_JEQ, 0, 1, 0),
        (_RET, 0, 0, _ALLOW),
        (_RET, 0, 0, _EPERM),
    ]
    checks = [step for c in _FCNTL_DENIED for step in ((_JEQ, 0, 1, c), (_RET, 0, 0, _EPERM))]
    program += [
        (_JEQ, 0, len(checks) + 2, _FCNTL[arch]),
        (_LOAD, 0, 0, _ARG1),
        *checks,
        (_RET, 0, 0, _ALLOW),
    ]
    for numbers in _DENIED.values():
        if numbers[arch] is not None:
            program += [(_JEQ, 0, 1, numbers[arch]), (_RET, 0, 0, _EPERM)]
    program.append((_RET, 0, 0, _ALLOW))
    return b"".join(struct.pack("HBBI", *instruction) for instruction in program)


class _Program(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("instructions", ctypes.c_void_p)]


def _prctl(option: int, value: int, pointer: object = None) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    zero = ctypes.c_ulong(0)
    if libc.prctl(option, ctypes.c_ulong(value), pointer, zero, zero) != 0:
        raise OSError(ctypes.get_errno(), f"prctl {option} failed")


def hide_memory() -> None:
    """Keep other processes of the same user out of this one's memory and open files.

    Inherited by forked children, reset by exec, so every program calls it for itself.
    """
    _prctl(_PR_SET_DUMPABLE, 0)


def lock_down() -> None:
    """Everything a request's process gives up before it runs user code. Can't be undone."""
    hide_memory()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # CPU time of all threads together, so extra threads can't take the other requests' CPUs.
    cpu_seconds = int(REQUEST_SECONDS + KILL_GRACE_SECONDS)
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_NPROC, (MAX_USER_TASKS, MAX_USER_TASKS))
    instructions = _filter(platform.machine())
    buffer = ctypes.create_string_buffer(instructions, len(instructions))
    program = _Program(len(instructions) // 8, ctypes.addressof(buffer))
    _prctl(_PR_SET_NO_NEW_PRIVS, 1)
    _prctl(_PR_SET_SECCOMP, _SECCOMP_MODE_FILTER, ctypes.byref(program))
