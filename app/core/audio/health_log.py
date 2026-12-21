# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Audio dropout log with a CPU snapshot, for telling CPU stalls from RF losses.

Every ``interval`` seconds (default 10) the audio service appends one line to
%TEMP%/std-t98-audio-health.log when anything went wrong in that interval, and a
heartbeat line once a minute otherwise:

    2026-10-10 10:00:10 dry_late=1(0.42s) dry_rf=2 late_gaps=3 max_late=0.42s under=0 trim=0 |
        cpu total=21% backend=140% audio=2% protocol=4% secret=0% gui=25%

* dry_late / dry_rf -- a channel's jitter buffer ran empty during a call (audible
  gap). "late": the next burst arrived with no lost bursts, i.e. it was delivered
  late (processing or scheduling delay -- CPU). "rf": bursts were lost on air.
* late_gaps / max_late -- bursts with no loss that arrived more than 3 burst
  periods after the previous one (absorbed by the buffer unless it ran dry).
* under -- sound card underflows; trim -- bursts dropped because a queue overflowed.
* cpu -- percent of one logical CPU per process over the interval (from the PID
  file the supervisor writes), and the whole machine's share of all CPUs.

Windows only for the CPU part (ctypes); elsewhere the cpu field is omitted.
"""

import ctypes
import json
import os
import sys
import tempfile
import time
from pathlib import Path

LOG_PATH = Path(tempfile.gettempdir()) / "std-t98-audio-health.log"
PID_FILE = Path(tempfile.gettempdir()) / "std-t98-pids.json"
LOG_MAX_BYTES = 20 * 1024 * 1024
BURST_SEC = 0.08
LATE_GAP_SEC = 3 * BURST_SEC
CALL_GAP_SEC = 2.0          # a longer silence is a new transmission, not a gap
DRY_WINDOW_SEC = 2.0
DELIVER_LATE_SEC = 0.24     # 3 bursts: enough to drain a shallow jitter buffer
ROLE_ORDER = ("backend", "audio", "protocol", "secret", "gui")


class _FileTime(ctypes.Structure):
    _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]

    @property
    def value(self):
        return (self.high << 32 | self.low) / 1e7   # 100 ns units -> s


class CpuSampler:
    """CPU use per supervised process and for the machine since the previous sample."""

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    def __init__(self, pid_file=PID_FILE):
        self.pid_file = Path(pid_file)
        self.available = sys.platform == "win32"
        self._last = None
        if self.available:
            self._kernel = ctypes.windll.kernel32
            self._kernel.OpenProcess.restype = ctypes.c_void_p
            self._kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            self._kernel.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(_FileTime)] * 4
            self._kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            self._cpus = os.cpu_count() or 1

    def _roles(self):
        try:
            roles = {name: int(pid) for name, pid in json.loads(self.pid_file.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, TypeError, AttributeError):
            roles = {}
        roles.setdefault("audio", os.getpid())
        roles.setdefault("gui", os.getppid())
        return roles

    def _process_seconds(self, pid):
        handle = self._kernel.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            times = [_FileTime() for _ in range(4)]
            if not self._kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                return None
            return times[2].value + times[3].value   # kernel + user
        finally:
            self._kernel.CloseHandle(handle)

    def _system_seconds(self):
        idle, kernel, user = _FileTime(), _FileTime(), _FileTime()
        if not self._kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return idle.value, kernel.value + user.value   # kernel time includes idle

    def sample(self, roles=None):
        """{role: percent of one CPU, "total": percent of all CPUs}; {} on the first call.

        ``roles`` ({role: pid}) replaces the PID file (the GUI knows its children)."""
        if not self.available:
            return {}
        now = time.monotonic()
        roles = self._roles() if roles is None else roles
        current = {role: (pid, self._process_seconds(pid)) for role, pid in roles.items()}
        system = self._system_seconds()
        last, self._last = self._last, (now, current, system)
        if last is None:
            return {}
        then, previous, previous_system = last
        elapsed = max(1e-6, now - then)
        result = {}
        for role, (pid, seconds) in current.items():
            before = previous.get(role)
            if seconds is not None and before is not None and before[0] == pid and before[1] is not None:
                result[role] = 100.0 * (seconds - before[1]) / elapsed
        if system and previous_system:
            busy = (system[1] - system[0]) - (previous_system[1] - previous_system[0])
            wall = system[1] - previous_system[1]
            if wall > 0:
                result["total"] = 100.0 * busy / wall
        return result


def format_cpu(cpu):
    if not cpu:
        return ""
    parts = [f"total={cpu['total']:.0f}%"] if "total" in cpu else []
    roles = [role for role in ROLE_ORDER if role in cpu] + sorted(set(cpu) - set(ROLE_ORDER) - {"total"})
    return " | cpu " + " ".join(parts + [f"{role}={cpu[role]:.0f}%" for role in roles])


class AudioHealthLog:
    """Counts dropouts between log lines. ``arrival`` and ``ran_dry`` may be called
    from different threads (main loop / audio output); callers hold one lock."""

    def __init__(self, path=LOG_PATH, interval=10.0, heartbeat=60.0, sampler=None):
        self.path = Path(path)
        self.interval = interval
        self.heartbeat = heartbeat
        self.sampler = sampler if sampler is not None else CpuSampler()
        self._dry_at = {}         # channel -> when its buffer ran empty
        self._last_arrival = {}   # channel -> previous burst arrival
        self._reset_counts()
        self._next_at = None
        self._heartbeat_at = 0.0
        self._last_underflows = 0
        self._last_trims = 0

    def _reset_counts(self):
        self.dry_late = []        # gap lengths of empty buffers with no lost bursts
        self.dry_rf = 0
        self.late_gaps = 0
        self.max_late = 0.0
        self.deliver_max = 0.0    # worst RF-backend -> audio service delay (s)
        self.deliver_late = 0     # bursts delivered more than DELIVER_LATE_SEC late

    def delivery(self, seconds):
        """A voice burst reached the audio service ``seconds`` after the RF backend built it."""
        self.deliver_max = max(self.deliver_max, seconds)
        if seconds > DELIVER_LATE_SEC:
            self.deliver_late += 1

    def ran_dry(self, channel_id, now):
        self._dry_at[channel_id] = now

    def arrival(self, channel_id, missed, in_buffer, now, rf_gap=None):
        """A voice burst for ``channel_id`` arrived; ``in_buffer`` False = its queue was empty.

        ``rf_gap`` (s): time since the previous voice burst by the RF backend's frame
        times. When the gap was already there at the backend the bursts were lost on
        air (or never decoded), not delivered late. Without it, a loss longer than the
        ~1 s the correlator tracks arrived with ``missed`` 0 and was counted as late —
        which made 1-2 s sync losses look like processing stalls (2026-10-11)."""
        previous = self._last_arrival.get(channel_id)
        self._last_arrival[channel_id] = now
        dry = self._dry_at.pop(channel_id, None)
        gap = now - previous if previous is not None else None
        lost = bool(missed) or (rf_gap is not None and gap is not None and rf_gap >= max(gap * 0.7, LATE_GAP_SEC))
        if gap is not None and gap < CALL_GAP_SEC and not lost:
            if gap > LATE_GAP_SEC:
                self.late_gaps += 1
                self.max_late = max(self.max_late, gap)
        if not in_buffer and dry is not None and now - dry < DRY_WINDOW_SEC:
            if lost:
                self.dry_rf += 1
            else:
                self.dry_late.append(gap if gap is not None else now - dry)

    def collect(self, now, underflows, trims):
        """The line due for this interval (or None); counters restart. Write it with ``append``
        outside any lock the audio thread waits on."""
        if self._next_at is None:
            self._next_at = now + self.interval
            self._last_underflows, self._last_trims = underflows, trims
            self.sampler.sample()   # baseline
            return None
        if now < self._next_at:
            return None
        self._next_at = now + self.interval
        under, trim = underflows - self._last_underflows, trims - self._last_trims
        self._last_underflows, self._last_trims = underflows, trims
        cpu = self.sampler.sample()
        eventful = self.dry_late or self.dry_rf or self.late_gaps or self.deliver_late or under or trim
        if not eventful and now < self._heartbeat_at:
            self._reset_counts()
            return None
        self._heartbeat_at = now + self.heartbeat
        late = (f"dry_late={len(self.dry_late)}({max(self.dry_late):.2f}s)" if self.dry_late else "dry_late=0")
        line = (f"{time.strftime('%Y-%m-%d %H:%M:%S')} {late} dry_rf={self.dry_rf} late_gaps={self.late_gaps} "
                f"max_late={self.max_late:.2f}s deliver_max={1000 * self.deliver_max:.0f}ms "
                f"deliver_late={self.deliver_late} under={under} trim={trim}{format_cpu(cpu)}")
        self._reset_counts()
        self._forget_stale(now)
        return line

    def _forget_stale(self, now):
        self._dry_at = {ch: t for ch, t in self._dry_at.items() if now - t < DRY_WINDOW_SEC}
        self._last_arrival = {ch: t for ch, t in self._last_arrival.items() if now - t < CALL_GAP_SEC}

    def append(self, line):
        try:
            if self.path.exists() and self.path.stat().st_size > LOG_MAX_BYTES:
                self.path.replace(self.path.with_name(self.path.name + ".1"))
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass
