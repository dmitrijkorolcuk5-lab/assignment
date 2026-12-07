import importlib
import os
import struct
import sys
import unittest
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", os.environ.get("IMPL", "solution")))
journal = importlib.import_module("journal")
recover = journal.recover
JournalError = journal.JournalError

# Independent encoder, written from the file format in PROMPT.md.
# Record sizes: BEGIN/COMMIT/ABORT = 13, SET = 15 + len(key) + len(value), DELETE = 13 + len(key).
H = b"JRN1"


def rec(payload, crc=None):
    return struct.pack(">II", len(payload), zlib.crc32(payload) if crc is None else crc) + payload


def bad(record):
    """The same record with a wrong checksum."""
    (crc,) = struct.unpack_from(">I", record, 4)
    return record[:4] + struct.pack(">I", crc ^ 1) + record[8:]


def tx(n):
    return struct.pack(">I", n)


def B(n):
    return rec(b"B" + tx(n))


def C(n):
    return rec(b"C" + tx(n))


def A(n):
    return rec(b"A" + tx(n))


def S(n, key, value):
    return rec(b"S" + tx(n) + struct.pack(">H", len(key)) + key + value)


def D(n, key):
    return rec(b"D" + tx(n) + key)


# The journal of the first example: offsets 4 (BEGIN), 17 (SET), 34 (COMMIT), length 47.
J = H + B(1) + S(1, b"a", b"x") + C(1)


class RecoverTest(unittest.TestCase):
    def check(self, result, state, committed=(), aborted=(), incomplete=(), valid_length=None):
        self.assertEqual(result.state, state)
        self.assertEqual(result.committed, list(committed))
        self.assertEqual(result.aborted, list(aborted))
        self.assertEqual(result.incomplete, list(incomplete))
        self.assertEqual(result.valid_length, valid_length)

    def check_error(self, data, kind, offset):
        with self.assertRaises(JournalError) as ctx:
            recover(data)
        self.assertEqual((ctx.exception.kind, ctx.exception.offset), (kind, offset))

    # --- header (rule 1)

    def test_empty_input(self):
        self.check(recover(b""), {}, valid_length=0)

    def test_header_only(self):
        self.check(recover(H), {}, valid_length=4)

    def test_wrong_header(self):
        self.check_error(b"JRN2" + B(1), "header", 0)

    def test_header_prefix_is_not_a_header(self):
        self.check_error(b"JRN", "header", 0)

    # --- examples from the task statement

    def test_single_committed_transaction(self):
        self.assertEqual(len(J), 47)
        self.check(recover(J), {b"a": b"x"}, committed=[1], valid_length=47)

    def test_missing_commit_leaves_transaction_incomplete(self):
        self.check(recover(J[:34]), {}, incomplete=[1], valid_length=34)

    # --- torn records (rules 2 and 3)

    def test_torn_frame_header_is_dropped(self):
        self.check(recover(J + b"\x00\x00\x00"), {b"a": b"x"}, committed=[1], valid_length=47)

    def test_seven_trailing_bytes_are_torn(self):
        self.check(recover(J + B(2)[:7]), {b"a": b"x"}, committed=[1], valid_length=47)

    def test_torn_payload_is_dropped(self):
        # full 8-byte frame header announcing 5 bytes, but only 2 payload bytes present
        self.check(recover(J + B(2)[:10]), {b"a": b"x"}, committed=[1], valid_length=47)

    def test_huge_length_is_torn(self):
        data = J + struct.pack(">II", 0xFFFFFFFF, 0) + b"xyz"
        self.check(recover(data), {b"a": b"x"}, committed=[1], valid_length=47)

    def test_bad_checksum_in_last_record_is_torn(self):
        data = H + B(1) + S(1, b"a", b"x") + bad(C(1))
        self.check(recover(data), {}, incomplete=[1], valid_length=34)

    def test_bad_checksum_in_middle_is_corrupt(self):
        self.check_error(H + B(1) + bad(S(1, b"a", b"x")) + C(1), "corrupt", 17)

    def test_one_byte_after_bad_record_makes_it_corrupt(self):
        # the record at 4 ends at 17, the data at 18: it is not the last record
        self.check_error(H + bad(B(1)) + b"\x00", "corrupt", 4)

    # --- transactions (rule 5)

    def test_abort_discards_writes(self):
        data = H + B(1) + S(1, b"a", b"x") + A(1)
        self.check(recover(data), {}, aborted=[1], valid_length=47)

    def test_later_commit_wins(self):
        data = H + B(1) + B(2) + S(1, b"a", b"1") + S(2, b"a", b"2") + C(2) + C(1)
        self.check(recover(data), {b"a": b"1"}, committed=[2, 1], valid_length=90)

    def test_later_set_in_same_transaction_wins(self):
        data = H + B(1) + S(1, b"k", b"old") + S(1, b"k", b"new") + C(1)
        self.check(recover(data), {b"k": b"new"}, committed=[1], valid_length=4 + 13 + 19 + 19 + 13)

    def test_delete_removes_committed_key(self):
        data = H + B(1) + S(1, b"k", b"v") + C(1) + B(2) + D(2, b"k") + C(2)
        self.check(recover(data), {}, committed=[1, 2], valid_length=4 + 13 + 17 + 13 + 13 + 14 + 13)

    def test_delete_of_missing_key_does_nothing(self):
        data = H + B(1) + D(1, b"nope") + C(1)
        self.check(recover(data), {}, committed=[1], valid_length=47)

    def test_set_then_delete_in_same_transaction(self):
        data = H + B(1) + S(1, b"k", b"v") + D(1, b"k") + C(1)
        self.check(recover(data), {}, committed=[1], valid_length=4 + 13 + 17 + 14 + 13)

    def test_delete_then_set_in_same_transaction(self):
        data = H + B(1) + D(1, b"k") + S(1, b"k", b"v") + C(1)
        self.check(recover(data), {b"k": b"v"}, committed=[1], valid_length=4 + 13 + 14 + 17 + 13)

    def test_empty_value_is_allowed(self):
        data = H + B(1) + S(1, b"k", b"") + C(1)
        self.check(recover(data), {b"k": b""}, committed=[1], valid_length=46)

    def test_incomplete_is_sorted(self):
        data = H + B(5) + B(2) + B(9) + B(3) + C(3)
        self.check(recover(data), {}, committed=[3], incomplete=[2, 5, 9], valid_length=69)

    def test_open_transaction_writes_are_not_applied(self):
        data = H + B(1) + B(2) + S(1, b"a", b"x") + S(2, b"b", b"y") + C(2)
        self.check(recover(data), {b"b": b"y"}, committed=[2], incomplete=[1], valid_length=77)

    def test_aborted_keeps_record_order(self):
        data = H + B(1) + B(2) + A(2) + A(1)
        self.check(recover(data), {}, aborted=[2, 1], valid_length=56)

    def test_binary_keys_and_extreme_ids(self):
        top = 0xFFFFFFFF
        data = (H + B(0) + S(0, b"\x00\xff", b"\x00") + C(0)
                + B(top) + S(top, b"\x00", b"z") + C(top))
        self.check(recover(data), {b"\x00\xff": b"\x00", b"\x00": b"z"}, committed=[0, top],
                   valid_length=4 + 13 + 18 + 13 + 13 + 17 + 13)

    def test_duplicate_begin_of_open_transaction(self):
        self.check_error(H + B(7) + B(7), "duplicate", 17)

    def test_duplicate_begin_after_commit(self):
        self.check_error(H + B(1) + C(1) + B(1), "duplicate", 30)

    def test_duplicate_begin_after_abort(self):
        self.check_error(H + B(1) + A(1) + B(1), "duplicate", 30)

    def test_set_for_unknown_transaction(self):
        self.check_error(H + B(1) + S(2, b"a", b"x"), "unknown", 17)

    def test_commit_after_abort_is_unknown(self):
        self.check_error(H + B(1) + A(1) + C(1), "unknown", 30)

    def test_commit_twice_is_unknown(self):
        self.check_error(H + B(1) + C(1) + C(1), "unknown", 30)

    def test_commit_without_begin(self):
        self.check_error(H + C(4), "unknown", 4)

    # --- format (rule 4)

    def test_empty_payload_is_malformed(self):
        self.check_error(H + rec(b""), "malformed", 4)

    def test_unknown_opcode(self):
        self.check_error(H + rec(b"X" + tx(1)), "malformed", 4)

    def test_begin_with_extra_byte(self):
        self.check_error(H + rec(b"B" + tx(1) + b"\x00"), "malformed", 4)

    def test_commit_too_short(self):
        self.check_error(H + B(1) + rec(b"C\x00\x00\x00"), "malformed", 17)

    def test_set_with_zero_key_length(self):
        self.check_error(H + B(1) + rec(b"S" + tx(1) + b"\x00\x00" + b"v"), "malformed", 17)

    def test_set_key_length_past_payload(self):
        self.check_error(H + B(1) + rec(b"S" + tx(1) + b"\x00\x03" + b"ab"), "malformed", 17)

    def test_set_without_full_key_length(self):
        self.check_error(H + B(1) + rec(b"S" + tx(1) + b"\x00"), "malformed", 17)

    def test_delete_with_empty_key(self):
        self.check_error(H + B(1) + rec(b"D" + tx(1)), "malformed", 17)

    # --- order of checks

    def test_first_problem_in_file_order_wins(self):
        # the SET at 4 is unknown; the corrupt BEGIN at 21 comes later
        self.check_error(H + S(1, b"a", b"x") + bad(B(1)) + C(1), "unknown", 4)

    def test_checksum_is_checked_before_format(self):
        data = H + B(1) + rec(b"X", crc=0)
        self.check(recover(data), {}, incomplete=[1], valid_length=17)

    def test_format_is_checked_before_transactions(self):
        self.check_error(H + rec(b"C" + tx(9) + b"\x00"), "malformed", 4)

    # --- purity (rule 7)

    def test_bytearray_input_is_not_modified(self):
        data = bytearray(J)
        result = recover(data)
        self.assertEqual(data, bytearray(J))
        key, value = next(iter(result.state.items()))
        self.assertIs(type(key), bytes)
        self.assertIs(type(value), bytes)

    def test_each_call_returns_new_objects(self):
        first, second = recover(J), recover(J)
        self.assertIsNot(first, second)
        self.assertIsNot(first.state, second.state)
        self.assertIsNot(first.committed, second.committed)

    def test_error_carries_kind_and_offset(self):
        with self.assertRaises(JournalError) as ctx:
            recover(H + B(1) + bad(B(2)) + C(1))
        err = ctx.exception
        self.assertIsInstance(err, Exception)
        self.assertEqual(err.kind, "corrupt")
        self.assertEqual(err.offset, 17)


if __name__ == "__main__":
    unittest.main()
