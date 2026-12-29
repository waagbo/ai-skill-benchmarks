#!/usr/bin/env python3
"""Moves the time limit of a benchmark run that is in progress, without stopping it.

    python3 extend_limit.py <pid> check             looks only, changes nothing
    python3 extend_limit.py <pid> <minutes>         sets the limit of the whole run to this many minutes

<pid> is the python process of `bench run`, not the `uv` in front of it. Needs gdb and root. The process stands
still while gdb is attached, normally less than a second. Written for CPython 3.13 and `benchkit/driver.py`.

The limit is found by its value: the start of the run plus its limit. "The deadline furthest away" would be wrong,
because the wait for a background agent has a timeout of an hour, and that can end later than the run."""

import json
import os
import subprocess
import sys
import tempfile
import time

INSIDE = '''
def _extend_limit():
    import asyncio, gc, json, time, traceback
    target, out = {target!r}, {out!r}
    def write(**data):
        with open(out + ".tmp", "w") as f:
            json.dump(data, f)
        import os
        os.replace(out + ".tmp", out)
    try:
        objects = gc.get_objects()
        runs = [o for o in objects if type(o).__name__ == "Run" and type(o).__module__ == "benchkit.driver" and not o.log.file.closed]
        if len(runs) != 1:
            return write(error=f"{{len(runs)}} runs in progress in this process")
        run = runs[0]
        now, minutes = time.monotonic(), run.limits["agent_minutes"]
        active = [o for o in objects if type(o) is asyncio.Timeout and o.when() is not None and o._state.name == "ENTERED"]
        del objects
        expected = run.log.start + minutes * 60
        near = [t for t in active if abs(t.when() - expected) < 30]
        facts = dict(run=run.run_id, minutes_so_far=round((now - run.log.start) / 60, 2), limit_minutes=minutes,
                     seconds_left=[round(t.when() - now, 1) for t in active])
        if len(near) != 1:
            return write(error=f"{{len(near)}} timeouts fit the limit of the run", **facts)
        if target is None:
            return write(found=True, **facts)
        timeout, old = near[0], near[0].when()
        new = old + (target - minutes) * 60
        if new < now + 5:
            return write(error="the new limit is over already", **facts)
        def change():
            try:
                timeout.reschedule(new)
                run.limits["agent_minutes"] = target  # for the message when this limit is reached, and for a second change
                write(changed=True, old_deadline=old, new_deadline=timeout.when(), seconds_left_now=round(timeout.when() - time.monotonic(), 1), **facts)
            except BaseException:
                write(error=traceback.format_exc(), **facts)
        timeout._task.get_loop().call_soon_threadsafe(change)
    except BaseException:
        write(error=traceback.format_exc())
_extend_limit()
del _extend_limit
'''

# Runs in gdb. It goes ahead only while the main thread waits for events, never in the middle of other work.
GDB = '''
import gdb
main = [t for t in gdb.selected_inferior().threads() if t.ptid[1] == {pid}][0]
main.switch()
frame = gdb.newest_frame()
names = []
while frame is not None and len(names) < 3:
    names.append(frame.name() or "")
    frame = frame.older()
if any("epoll" in n for n in names):
    gdb.execute("set $gil = ((int (*)(void)) PyGILState_Ensure)()")
    gdb.execute("""set $result = ((int (*)(const char *)) PyRun_SimpleString)("exec(open({code!r}).read())")""")
    gdb.execute("call ((void (*)(int)) PyGILState_Release)($gil)")
    print("INJECTED", gdb.parse_and_eval("$result"))
else:
    print("BUSY", names)
'''


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    pid, target = int(sys.argv[1]), None if sys.argv[2] == "check" else float(sys.argv[2])
    if target is not None and target == int(target):
        target = int(target)
    if "python" not in os.path.basename(os.readlink(f"/proc/{pid}/exe")):
        print("This is not a python process")
        return 2
    with tempfile.TemporaryDirectory(prefix="extend-") as tmp:
        out, code, script = (os.path.join(tmp, n) for n in ("result.json", "inside.py", "gdb.py"))
        with open(code, "w") as f:
            f.write(INSIDE.format(target=target, out=out))
        with open(script, "w") as f:
            f.write(GDB.format(pid=pid, code=code))
        for _ in range(20):
            started = time.monotonic()
            gdb = subprocess.run(["gdb", "-nx", "-batch", "-p", str(pid), "-ex", "set confirm off", "-ex", f"source {script}", "-ex", "detach"],
                                 capture_output=True, text=True, stdin=subprocess.DEVNULL)
            seconds = time.monotonic() - started
            if "INJECTED" in gdb.stdout:
                break
            if "BUSY" not in gdb.stdout:
                print("gdb failed. The run was not changed.\n" + (gdb.stdout + gdb.stderr)[-3000:])
                return 1
            time.sleep(1)
        else:
            print("The process was busy each time. The run was not changed.")
            return 1
        for _ in range(100):  # the change itself happens in the event loop, right after gdb has left
            if os.path.exists(out):
                break
            time.sleep(0.1)
        else:
            print("No answer from the process. Use check to see its state.\n" + gdb.stdout[-2000:])
            return 1
        with open(out) as f:
            result = json.load(f)
    result["gdb_seconds"] = round(seconds, 2)
    print(json.dumps(result))
    return 1 if "error" in result else 0


if __name__ == "__main__":
    sys.exit(main())
