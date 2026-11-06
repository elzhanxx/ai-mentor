import io
import threading
import unittest

from mentor_local.console import waiting_status


class TerminalStream(io.StringIO):
    def __init__(self):
        super().__init__()
        self.updated = threading.Event()

    def isatty(self):
        return True

    def write(self, value):
        result = super().write(value)
        self.updated.set()
        return result


class WaitingChecks(unittest.TestCase):
    def test_redirected_output_remains_clean(self):
        stream = io.StringIO()
        with waiting_status(stream=stream, delay=0):
            pass
        self.assertEqual(stream.getvalue(), '')

    def test_interrupt_stops_the_indicator_and_restores_the_terminal_line(self):
        stream = TerminalStream()
        with self.assertRaises(KeyboardInterrupt):
            with waiting_status(stream=stream, delay=0, interval=0.01):
                self.assertTrue(stream.updated.wait(1))
                raise KeyboardInterrupt
        self.assertIn('00:00', stream.getvalue())
        self.assertTrue(stream.getvalue().endswith('\r'))
        self.assertFalse(any(worker.name == 'mentor-waiting-status' and worker.is_alive()
                             for worker in threading.enumerate()))
