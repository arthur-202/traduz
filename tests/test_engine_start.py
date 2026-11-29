import contextlib
import errno
import io
import json
import sys
import unittest
from unittest.mock import patch

from scripts import start_engine


class EngineStartTests(unittest.TestCase):
    def test_default_command_reuses_a_compatible_engine(self):
        with (patch.object(sys, "argv", ["start_engine.py"]),
              patch.object(start_engine, "HTTPConnection") as connect,
              patch.object(start_engine, "start_engine") as launch,
              contextlib.redirect_stdout(io.StringIO()) as output):
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = json.dumps([
                {"code": "en", "targets": ["en", "pt"]},
                {"code": "es", "targets": ["es", "pt"]},
            ]).encode()

            start_engine.main()

        connect.return_value.request.assert_called_once_with("GET", "/languages")
        launch.assert_not_called()
        self.assertIn("já está disponível em http://127.0.0.1:5000", output.getvalue())

    def test_occupied_port_with_explicit_options_returns_an_actionable_error(self):
        error = OSError(errno.EADDRINUSE, "Porta ocupada")
        with (patch.object(sys, "argv", ["start_engine.py", "--port", "5001"]),
              patch.object(start_engine, "reuse_default_engine") as reuse,
              patch.object(start_engine, "start_engine", side_effect=error),
              self.assertRaisesRegex(SystemExit, "já está em uso.*--port.*TRADUZ_ENGINE_URL")):
            start_engine.main()

        reuse.assert_not_called()

    def test_default_command_rechecks_after_a_port_conflict(self):
        error = OSError(errno.EADDRINUSE, "Porta ocupada")
        with (patch.object(sys, "argv", ["start_engine.py"]),
              patch.object(start_engine, "reuse_default_engine", side_effect=[False, True]) as reuse,
              patch.object(start_engine, "start_engine", side_effect=error)):
            start_engine.main()

        self.assertEqual(reuse.call_count, 2)
