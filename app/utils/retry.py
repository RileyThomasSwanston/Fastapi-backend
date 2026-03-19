from __future__ import annotations

import random
import time
from functools import wraps
from typing import Callable, ParamSpec, Type, Tuple, TypeVar

P = ParamSpec("P")
T = TypeVar("T")


def retry(
    exceptions: Tuple[Type[BaseException], ...],
    *,
    tries: int = 3,
    base_delay: float = 0.6,
    max_delay: float = 5.0,
) -> Callable[[Callable[P, T]], Callable[P, T]]:
    def deco(fn: Callable[P, T]) -> Callable[P, T]:
        @wraps(fn)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
            attempt = 0
            while True:
                try:
                    return fn(*args, **kwargs)
                except exceptions:
                    attempt += 1
                    if attempt >= tries:
                        raise
                    delay = min(max_delay, base_delay * (1.6 ** (attempt - 1))) + random.random() * 0.2
                    time.sleep(delay)

        return wrapper

    return deco
