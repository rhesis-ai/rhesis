"""What one request may use."""

MAX_UNITS = 25
MAX_CODE_BYTES = 20_000
# As Python objects, JSON can take over 20 times its size. The memory limits count on this.
MAX_BODY_BYTES = 4 * 1024 * 1024

UNIT_SECONDS = 5.0
REQUEST_SECONDS = 30.0
# After its budget a request's process is killed, whatever it is doing.
KILL_GRACE_SECONDS = 2.0
# Open connections, each with a thread.
MAX_CONNECTIONS = 100
# How long a request waits for a free slot before the runner answers "busy". Longer than a
# one-unit request can hold a slot, so a waiting organization gets the next one.
QUEUE_SECONDS = UNIT_SECONDS + KILL_GRACE_SECONDS

GUEST_MEMORY_BYTES = 256 * 1024 * 1024
# One unit's whole answer: score, reason, details, printed text and traceback, as JSON.
MAX_RESULT_BYTES = 256 * 1024
MAX_REASON_CHARS = 4_000
MAX_STDOUT_CHARS = 10_000
MAX_DETAILS_CHARS = 16_000
