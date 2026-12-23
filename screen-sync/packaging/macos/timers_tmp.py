"""Temporary: how late does this Mac end short waits, and what makes it more punctual?"""
import asyncio
import ctypes
import os
import statistics
import threading
import time

from Foundation import NSProcessInfo

libc = ctypes.CDLL(None)


def waits():
    pause, late = threading.Event(), []
    for _ in range(40):
        start = time.monotonic()
        pause.wait(0.0417)
        late.append(1000 * (time.monotonic() - start - 0.0417))
    return late


def calls():
    """Like strips.Strip._call with a write that's done at once."""
    async def nothing():
        pass

    async def limited():
        task = asyncio.ensure_future(nothing())
        while not task.done():
            await asyncio.wait({task}, timeout=0.1)

    loop, took = asyncio.new_event_loop(), []
    for _ in range(40):
        start = time.monotonic()
        loop.run_until_complete(limited())
        took.append(1000 * (time.monotonic() - start))
        time.sleep(0.02)
    return took


def show(name, measure, qos=None, activity=None):
    result = []

    def run():
        if qos is not None:
            libc.pthread_set_qos_class_self_np(ctypes.c_uint(qos), 0)
        result.extend(measure())

    info = NSProcessInfo.processInfo()
    token = info.beginActivityWithOptions_reason_(activity, "test") if activity else None
    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    if token is not None:
        info.endActivity_(token)
    print(f"{name:48} usually {statistics.median(result):6.1f} ms, a tenth over {statistics.quantiles(result, n=10)[-1]:6.1f} ms",
          flush=True)


show("late: plain thread", waits)
show("took: a call that's done at once", calls)
show("late: thread QoS user-initiated", waits, qos=0x19)
show("late: thread QoS user-interactive", waits, qos=0x21)
show("late: activity user-initiated, as the app does", waits, activity=0x00EFFFFF)
show("late: activity latency-critical too", waits, activity=0xFF00EFFFFF)
show("late: plain thread again", waits)
os.system(f"sudo -n launchctl procinfo {os.getpid()} 2>&1 | grep -iE 'qos|timer|spawn type|role|latency' | head -20; "
          f"sudo -n taskinfo {os.getpid()} 2>&1 | grep -iE 'latency|qos|role|apptype|throughput' | head -30")
