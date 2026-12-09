from io import BytesIO, StringIO
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch


class GuestRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1]
        path = source / "checker.py"
        if not path.is_file():
            path = source / "tests-support/guest-freshness"
        with patch.object(sys, "path", sys.path.copy()):
            cls.helper = runpy.run_path(str(path))

    def test_regular_target_stream_is_consumed_and_preserved(self):
        target = "usr/lib/modules/release/modules.builtin"
        stream = BytesIO((target + "\n").encode())
        self.assertEqual(self.helper["read_targets"](stream), [target])
        self.assertEqual(stream.read(), b"")

    def test_oversized_target_stream_is_drained_without_retaining_evidence(self):
        stream = BytesIO(b"usr/lib/firmware/example.zst\n" * 8000)
        self.assertIsNone(self.helper["read_targets"](stream))
        self.assertEqual(stream.read(), b"")

    def test_ticket_discards_evidence_that_exceeds_encoded_record_limit(self):
        generation = "a" * 32
        transaction = {"pid": 123}
        raw = BytesIO(b"\x01" * 8000 + b"\n")
        targets = self.helper["read_targets"](raw)
        self.assertIsNotNone(targets)
        ticket = self.helper["deployment_ticket"](generation, transaction, targets, {})
        self.assertEqual(ticket, {"generation": generation, "transaction": transaction})

    def test_pilot_enable_does_not_run_for_another_machine(self):
        main = self.helper["main"]

        def unexpected_activation(*_):
            self.fail("Pilot activation ran.")

        with (patch("os.geteuid", return_value=0),
              patch.object(Path, "read_text", return_value="different-machine"),
              patch.dict(main.__globals__, {"configure_pilot": unexpected_activation}),
              patch("sys.stderr", new_callable=StringIO)):
            self.assertEqual(main(["pilot-enable"]), 2)
