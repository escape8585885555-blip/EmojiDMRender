"""Thread-level CPU efficiency mode (Windows EcoQoS + below-normal priority)."""

from __future__ import annotations

import ctypes
import logging
import os
from contextlib import contextmanager

logger = logging.getLogger(__name__)

THREAD_PRIORITY_BELOW_NORMAL = -1
THREAD_PRIORITY_ERROR_RETURN = 0x7FFFFFFF
THREAD_POWER_THROTTLING_INFO_CLASS = 3  # ThreadPowerThrottling
THREAD_POWER_THROTTLING_CURRENT_VERSION = 1
THREAD_POWER_THROTTLING_EXECUTION_SPEED = 0x1


class _ThreadPowerThrottlingState(ctypes.Structure):
    _fields_ = [
        ("Version", ctypes.c_ulong),
        ("ControlMask", ctypes.c_ulong),
        ("StateMask", ctypes.c_ulong),
    ]


def _load_kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentThread.restype = ctypes.c_void_p
    kernel32.GetThreadPriority.argtypes = [ctypes.c_void_p]
    kernel32.GetThreadPriority.restype = ctypes.c_int
    kernel32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
    kernel32.SetThreadPriority.restype = ctypes.c_int
    kernel32.SetThreadInformation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_ulong,
    ]
    kernel32.SetThreadInformation.restype = ctypes.c_int
    return kernel32


@contextmanager
def thread_efficiency_mode():
    """Prefer E-cores / low-power P-states for the current thread on Windows."""
    if os.name != "nt":
        yield
        return

    kernel32 = None
    handle = None
    prev_priority = None
    priority_changed = False
    throttling_changed = False

    try:
        kernel32 = _load_kernel32()
        handle = kernel32.GetCurrentThread()
        current_priority = kernel32.GetThreadPriority(handle)
        if (
            current_priority != THREAD_PRIORITY_ERROR_RETURN
            and current_priority > THREAD_PRIORITY_BELOW_NORMAL
        ):
            if kernel32.SetThreadPriority(handle, THREAD_PRIORITY_BELOW_NORMAL):
                prev_priority = current_priority
                priority_changed = True
            else:
                logger.debug(
                    "SetThreadPriority(BELOW_NORMAL) failed (err=%s)",
                    ctypes.get_last_error(),
                )

        state = _ThreadPowerThrottlingState(
            THREAD_POWER_THROTTLING_CURRENT_VERSION,
            THREAD_POWER_THROTTLING_EXECUTION_SPEED,
            THREAD_POWER_THROTTLING_EXECUTION_SPEED,
        )
        if kernel32.SetThreadInformation(
            handle,
            THREAD_POWER_THROTTLING_INFO_CLASS,
            ctypes.byref(state),
            ctypes.sizeof(state),
        ):
            throttling_changed = True
        else:
            logger.debug(
                "SetThreadInformation(EcoQoS) failed (err=%s)",
                ctypes.get_last_error(),
            )
    except Exception as exc:
        logger.debug("Failed to enable thread efficiency mode: %s", exc)

    try:
        yield
    finally:
        try:
            if throttling_changed and kernel32 is not None and handle is not None:
                reset_state = _ThreadPowerThrottlingState(
                    THREAD_POWER_THROTTLING_CURRENT_VERSION, 0, 0
                )
                if not kernel32.SetThreadInformation(
                    handle,
                    THREAD_POWER_THROTTLING_INFO_CLASS,
                    ctypes.byref(reset_state),
                    ctypes.sizeof(reset_state),
                ):
                    logger.debug(
                        "Failed to reset thread EcoQoS (err=%s)",
                        ctypes.get_last_error(),
                    )
            if (
                priority_changed
                and kernel32 is not None
                and handle is not None
                and prev_priority is not None
            ):
                if not kernel32.SetThreadPriority(handle, prev_priority):
                    logger.debug(
                        "Failed to restore thread priority to %s (err=%s)",
                        prev_priority,
                        ctypes.get_last_error(),
                    )
        except Exception as exc:
            logger.debug("Failed to restore thread efficiency mode: %s", exc)
