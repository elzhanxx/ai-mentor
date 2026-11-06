"""A quiet elapsed-time indicator for an interactive terminal only."""

from contextlib import contextmanager
import sys
import threading
import time


@contextmanager
def waiting_status(label='Готовлю ответ', *, stream=None, delay=1.0, interval=0.5):
    stream = sys.stderr if stream is None else stream
    if not getattr(stream, 'isatty', lambda: False)():
        yield
        return
    stop = threading.Event()
    started = time.monotonic()
    written = [False]

    def display():
        if stop.wait(delay):
            return
        while not stop.is_set():
            elapsed = int(time.monotonic() - started)
            try:
                stream.write(f'\r{label}… {elapsed // 60:02d}:{elapsed % 60:02d}  Ctrl+C — остановить')
                stream.flush()
                written[0] = True
            except (OSError, ValueError):
                return
            if stop.wait(interval):
                return

    worker = threading.Thread(target=display, name='mentor-waiting-status', daemon=True)
    try:
        worker.start()
        yield
    finally:
        stop.set()
        if worker.ident is not None:
            worker.join(timeout=1)
        if written[0]:
            try:
                stream.write('\r' + ' ' * 88 + '\r')
                stream.flush()
            except (OSError, ValueError):
                pass
