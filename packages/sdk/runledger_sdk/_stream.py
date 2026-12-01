"""
Shared helpers for instrumenting provider streams (``stream=True``).

The OpenAI and Anthropic Python SDKs return a ``Stream`` / ``AsyncStream``
object for streaming calls. Callers depend on that object itself (iteration,
``with`` blocks, ``close()``, ``.response``, ``isinstance`` checks), so the
instrumentation never replaces it. Instead it swaps the stream's private
``_iterator`` for a generator that observes each item, and wraps ``close()``,
so the model call is recorded exactly once when the stream:

* is read to the end            → ``"success"``
* raises while being read       → ``"error"`` (the exception is re-raised)
* is closed or dropped early    → ``"aborted"``

A stream that is never read and never closed is recorded when it is garbage
collected (the wrapping generator is finalised then).
"""

from __future__ import annotations

import weakref
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any, Literal

StreamOutcome = Literal["success", "error", "aborted"]
Observe = Callable[[Any], None]
Finish = Callable[[StreamOutcome, BaseException | None], None]


class AbortError(Exception):
    """Recorded as ``error_type`` when a stream is closed before it finished."""


def _once(finish: Finish) -> Finish:
    done = False

    def record(outcome: StreamOutcome, exc: BaseException | None = None) -> None:
        nonlocal done
        if done:
            return
        done = True
        finish(outcome, exc)

    return record


def instrument_sync_stream(stream: Any, observe: Observe, finish: Finish) -> bool:
    """Patch a sync SDK ``Stream`` in place. Returns False if it is not one."""
    try:
        source: Iterator[Any] = stream._iterator  # noqa: SLF001
        cls_close = type(stream).close
    except AttributeError:
        return False

    record = _once(finish)

    def wrapped() -> Iterator[Any]:
        completed = False
        try:
            for item in source:
                observe(item)
                yield item
            completed = True
            record("success", None)
        except Exception as exc:
            completed = True
            record("error", exc)
            raise
        finally:
            if not completed:
                record("aborted", AbortError("stream closed before completion"))
                close_source = getattr(source, "close", None)
                if close_source is not None:
                    close_source()

    # A weak reference keeps the patched ``close`` from forming a reference
    # cycle with the stream (the SDKs rely on refcounting to close dropped streams).
    ref = weakref.ref(stream)

    def close() -> None:
        record("aborted", AbortError("stream closed before completion"))
        target = ref()
        if target is not None:
            cls_close(target)

    stream._iterator = wrapped()  # noqa: SLF001
    stream.close = close
    return True


def instrument_async_stream(stream: Any, observe: Observe, finish: Finish) -> bool:
    """Patch an async SDK ``AsyncStream`` in place. Returns False if it is not one."""
    try:
        source: AsyncIterator[Any] = stream._iterator  # noqa: SLF001
        cls_close = type(stream).close
    except AttributeError:
        return False

    record = _once(finish)

    async def wrapped() -> AsyncIterator[Any]:
        completed = False
        try:
            async for item in source:
                observe(item)
                yield item
            completed = True
            record("success", None)
        except Exception as exc:
            completed = True
            record("error", exc)
            raise
        finally:
            if not completed:
                record("aborted", AbortError("stream closed before completion"))
                aclose_source = getattr(source, "aclose", None)
                if aclose_source is not None:
                    await aclose_source()

    ref = weakref.ref(stream)

    async def close() -> None:
        record("aborted", AbortError("stream closed before completion"))
        target = ref()
        if target is not None:
            await cls_close(target)

    stream._iterator = wrapped()  # noqa: SLF001
    stream.close = close
    return True
