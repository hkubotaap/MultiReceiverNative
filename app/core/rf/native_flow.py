# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""A small flowgraph runtime for the receiver without GNU Radio.

The receiver's blocks are Python objects with GNU Radio's ``work(input_items, output_items)`` shape. This
gives them what they used from GNU Radio: the base classes (``gr.sync_block`` ...), the handful of
standard blocks the live graph uses (files, null sink, throttle), the filter designs and resamplers
(core/rf/native_firdes.py, native_dsp.py), and a ``top_block`` that connects, starts, stops and waits:

  * a block without inputs is a source: its thread calls ``work([], [out])`` until it returns < 0;
  * every other block has a thread and a bounded queue: it gets each chunk its upstream produced and
    hands on what it makes (a full queue blocks the producer, like a full GNU Radio buffer);
  * a block with a ``feed(port, chunk)`` method takes the chunks itself and returns [(port, chunk)] -
    the C front end, which batches its input;
  * a block's ``native_ratio`` (output samples per input sample, default 1) sizes its output buffers.

Chunks go to every reader of a port and must not be modified. A failure in any block prints its traceback
and stops the whole graph, so the supervisor restarts the receiver.
"""
import queue
import threading
import time
import traceback
import types

import numpy as np

from core.rf import native_dsp, native_firdes

QUEUE_DEPTH = 16
SOURCE_CHUNK = 16384
_EOF = object()
sizeof_gr_complex = 8


class _Block:
    """What gr.sync_block / gr.basic_block gave the receiver's blocks."""

    def __init__(self, name="", in_sig=None, out_sig=None, *_args, **_kwargs):
        self._block_name = name
        self._n_in = 0 if in_sig is None else len(in_sig)
        self._n_out = 0 if out_sig is None else len(out_sig)

    def name(self):
        return self._block_name

    # sizing hints for the GNU Radio scheduler: nothing to do here
    def set_min_output_buffer(self, *_args):
        pass

    def set_output_multiple(self, *_args):
        pass

    def set_min_noutput_items(self, *_args):
        pass

    # the general_work protocol: only the GNU Radio flowgraph uses it
    def consume_each(self, _count):
        pass

    def consume(self, _port, _count):
        pass

    def start(self):
        return True

    def stop(self):
        return True

    def nitems_read(self, _port):
        return 0


class sync_block(_Block):
    pass


class basic_block(_Block):
    pass


class hier_block2(_Block):
    """Only the GNU Radio graph builds one (correct_iq.CorrectIQ)."""

    def __init__(self, name="", in_sig=None, out_sig=None):
        _Block.__init__(self, name, in_sig, out_sig)

    def connect(self, *_args):
        raise RuntimeError("hierarchical blocks need GNU Radio")


def io_signature(*_args):
    return None


class top_block:
    """Connect blocks, start threads, stop, wait."""

    def __init__(self, name="flow", catch_exceptions=True):
        self._flow_name = name
        self._edges = []                 # (source, source port, sink, sink port)
        self._blocks = []
        self._queues = {}
        self._threads = []
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._started = False
        self._stopped_blocks = False
        self.failure = None

    # -- building ------------------------------------------------------------------------------------
    @staticmethod
    def _endpoint(item):
        return item if isinstance(item, tuple) else (item, 0)

    def connect(self, *items):
        endpoints = [self._endpoint(item) for item in items]
        for block, _port in endpoints:
            if not any(block is known for known in self._blocks):
                self._blocks.append(block)
        for (source, source_port), (sink, sink_port) in zip(endpoints, endpoints[1:]):
            self._edges.append((source, source_port, sink, sink_port))

    # -- running -------------------------------------------------------------------------------------
    def start(self):
        if self._started:
            return
        self._started = True
        sinks = {id(sink) for _s, _sp, sink, _dp in self._edges}
        for block in self._blocks:
            if id(block) in sinks:
                self._queues[id(block)] = queue.Queue(maxsize=QUEUE_DEPTH)
        for block in self._blocks:
            start = getattr(block, "start", None)    # the C filters (core/rf/native_dsp.py) have none
            if start is not None:
                start()
        for block in self._blocks:
            target = self._work if id(block) in sinks else self._pump
            thread = threading.Thread(target=target, args=(block,), name=f"flow {type(block).__name__}", daemon=True)
            self._threads.append(thread)
        for thread in self._threads:
            thread.start()

    def stop(self):
        self._stopping.set()

    def wait(self):
        for thread in self._threads:
            thread.join()
        with self._lock:
            if self._stopped_blocks:
                return
            self._stopped_blocks = True
        for block in self._blocks:
            try:
                stop = getattr(block, "stop", None)
                if stop is not None:
                    stop()
            except Exception:
                traceback.print_exc()

    def run(self):
        self.start()
        self.wait()

    # -- threads ---------------------------------------------------------------------------------------
    def _fail(self, block):
        self.failure = self.failure or f"{type(block).__name__}: {traceback.format_exc().splitlines()[-1]}"
        print(f"Flowgraph block {type(block).__name__} failed:\n{traceback.format_exc()}", flush=True)
        self._stopping.set()

    def _put(self, sink, item):
        target = self._queues[id(sink)]
        while not self._stopping.is_set():
            try:
                target.put(item, timeout=0.2)
                return
            except queue.Full:
                continue

    def _emit(self, block, port, chunk):
        for source, source_port, sink, sink_port in self._edges:
            if source is block and source_port == port:
                self._put(sink, (sink_port, chunk))

    def _end(self, block):
        """Tell the readers this block will produce nothing more (they finish after what is queued)."""
        for source, _sp, sink, _dp in self._edges:
            if source is block:
                try:
                    self._queues[id(sink)].put_nowait(_EOF)
                except queue.Full:
                    while not self._stopping.is_set():
                        try:
                            self._queues[id(sink)].put(_EOF, timeout=0.2)
                            break
                        except queue.Full:
                            continue

    def _pump(self, block):
        chunk = getattr(block, "native_chunk", SOURCE_CHUNK)
        try:
            while not self._stopping.is_set():
                out = np.empty(chunk, dtype=np.complex64)
                count = block.work([], [out])
                if count is None or count < 0:
                    break
                if count:
                    self._emit(block, 0, out[:count])
        except Exception:
            self._fail(block)
        finally:
            self._end(block)

    def _work(self, block):
        incoming = self._queues[id(block)]
        readers = sum(1 for _s, _sp, sink, _dp in self._edges if sink is block)
        finished = 0
        try:
            while finished < readers:
                try:
                    item = incoming.get(timeout=0.2)
                except queue.Empty:
                    if self._stopping.is_set():
                        break
                    continue
                if item is _EOF:
                    finished += 1
                    continue
                port, chunk = item
                if len(chunk):
                    for out_port, out_chunk in self._call(block, port, chunk):
                        self._emit(block, out_port, out_chunk)
        except Exception:
            self._fail(block)
        finally:
            self._end(block)

    @staticmethod
    def _call(block, port, chunk):
        if hasattr(block, "feed"):
            return block.feed(port, chunk)
        if block._n_out == 0:
            block.work([chunk], [])
            return []
        size = int(len(chunk) * getattr(block, "native_ratio", 1.0)) + 16
        outs = [np.empty(size, dtype=np.complex64) for _ in range(block._n_out)]
        count = block.work([chunk], outs)
        if not count or count < 0:
            return []
        return [(index, out[:count]) for index, out in enumerate(outs)]


# ---------------------------------------------------------------------------------------------------------
# the standard blocks the live graph uses
# ---------------------------------------------------------------------------------------------------------
class null_sink(sync_block):
    def __init__(self, _item_size=sizeof_gr_complex):
        sync_block.__init__(self, "null_sink", in_sig=[0], out_sig=None)

    def work(self, input_items, _output_items):
        return len(input_items[0])


class file_sink(sync_block):
    """Writes what arrives while a file is open (the IQ recording opens and closes it live)."""

    def __init__(self, _item_size, path, append=False):
        sync_block.__init__(self, "file_sink", in_sig=[0], out_sig=None)
        self._file = None
        self._file_lock = threading.Lock()
        self._unbuffered = False
        self.open(path, append)

    def open(self, path, append=False):
        with self._file_lock:
            if self._file is not None:
                self._file.close()
            self._file = open(path, "ab" if append else "wb")

    def close(self):
        with self._file_lock:
            if self._file is not None:
                self._file.close()
                self._file = None

    def set_unbuffered(self, unbuffered):
        self._unbuffered = bool(unbuffered)

    def work(self, input_items, _output_items):
        chunk = input_items[0]
        with self._file_lock:
            if self._file is not None:
                self._file.write(np.ascontiguousarray(chunk, dtype=np.complex64).tobytes())
                if self._unbuffered:
                    self._file.flush()
        return len(chunk)

    def stop(self):
        self.close()
        return True


class file_source(sync_block):
    """A recording from the start; ends at its end (or loops with ``repeat``)."""

    def __init__(self, _item_size, path, repeat=False):
        sync_block.__init__(self, "file_source", in_sig=None, out_sig=[0])
        self._path, self._repeat, self._file = str(path), bool(repeat), None
        self.native_chunk = 16384

    def start(self):
        self._file = open(self._path, "rb")
        return True

    def work(self, _input_items, output_items):
        out = output_items[0]
        raw = self._file.read(len(out) * sizeof_gr_complex)
        count = len(raw) // sizeof_gr_complex
        if count == 0:
            if not self._repeat:
                return -1
            self._file.seek(0)
            return 0
        out[:count] = np.frombuffer(raw[:count * sizeof_gr_complex], dtype=np.complex64)
        return count

    def stop(self):
        if self._file is not None:
            self._file.close()
            self._file = None
        return True


class throttle(sync_block):
    """Passes samples on no faster than ``rate`` a second."""

    def __init__(self, _item_size, rate, _ignore_tags=True, *_args):
        sync_block.__init__(self, "throttle", in_sig=[0], out_sig=[0])
        self._rate, self._started, self._count = float(rate), None, 0

    def work(self, input_items, output_items):
        chunk = input_items[0]
        now = time.monotonic()
        if self._started is None:
            self._started = now
        self._count += len(chunk)
        wait = self._started + self._count / self._rate - now
        if wait > 0:
            time.sleep(wait)
        output_items[0][:len(chunk)] = chunk
        return len(chunk)


class _Unavailable(types.SimpleNamespace):
    """A GNU Radio module with nothing in it: using a block from it says why it cannot work."""

    def __init__(self, module):
        super().__init__(_module=module)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        raise RuntimeError(f"GNU Radio's {self._module}.{name} is not available in the native runtime "
                           "(this receiver mode needs the C channel bank and front end)")


def _namespace(**members):
    return types.SimpleNamespace(**members)


gr = _namespace(sync_block=sync_block, basic_block=basic_block, hier_block2=hier_block2, top_block=top_block,
                io_signature=io_signature, sizeof_gr_complex=sizeof_gr_complex, sizeof_float=4, WORK_DONE=-1)
blocks = _namespace(null_sink=null_sink, file_sink=file_sink, file_source=file_source, throttle=throttle)
filter = _namespace(  # noqa: A001 - the name GNU Radio gives it
    firdes=_namespace(low_pass=native_firdes.low_pass, low_pass_2=native_firdes.low_pass_2),
    rational_resampler_ccc=native_dsp.RationalResampler,
    freq_xlating_fir_filter_ccc=native_dsp.FreqXlatingFIR)
window = _namespace(WIN_HAMMING=native_firdes.WIN_HAMMING, WIN_HANN=native_firdes.WIN_HANN,
                    WIN_BLACKMAN=native_firdes.WIN_BLACKMAN, WIN_RECTANGULAR=native_firdes.WIN_RECTANGULAR,
                    WIN_KAISER=native_firdes.WIN_KAISER, WIN_BLACKMAN_HARRIS=native_firdes.WIN_BLACKMAN_HARRIS,
                    WIN_BARTLETT=native_firdes.WIN_BARTLETT, WIN_FLATTOP=native_firdes.WIN_FLATTOP)
pfb = _Unavailable("filter.pfb")
analog = _Unavailable("analog")
digital = _Unavailable("digital")
