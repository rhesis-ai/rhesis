"""Exception helpers shared by the SDK and the backend."""


class RebuiltFromInitArgs:
    """Mixin for exceptions whose ``__init__`` takes more than the message.

    An exception pickles as ``cls(*self.args)``, and ``args`` holds only what was passed
    on to ``Exception.__init__``, usually the message. Unpickling then calls ``__init__``
    with the wrong arguments, so Celery reports ``UnpickleableExceptionWrapper`` instead
    of the real error. This keeps the constructor arguments and rebuilds from those.
    """

    def __new__(cls, *args, **kwargs):
        # BaseException.__new__ takes the positional args only; __init__ gets both.
        self = super().__new__(cls, *args)
        self._init_args = (args, kwargs)
        return self

    def __reduce__(self):
        args, kwargs = self._init_args
        return _rebuild_exception, (type(self), args, kwargs), self.__dict__


def _rebuild_exception(cls, args, kwargs):
    return cls(*args, **kwargs)
