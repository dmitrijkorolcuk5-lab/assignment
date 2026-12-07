# Explanation

## Key idea

Read the journal record by record and keep two things: the set of every transaction id ever begun,
and, for each open transaction, the list of its SET/DELETE operations. Nothing touches the state until
COMMIT, which replays that list in order. Each record goes through the checks in a fixed order:
complete frame → checksum → payload format → transaction rules. A torn record (too few bytes, or a bad
checksum in the very last record) ends reading quietly. Any other problem raises an error at the
record's start offset.

## Order of operations

1. Empty data → empty result. Otherwise check the 4-byte header.
2. For each record at offset `p`:
   1. fewer than 8 bytes left, or fewer than `8 + L` → stop (torn);
   2. checksum mismatch → stop if the record ends exactly at the end of the data, else `corrupt`;
   3. parse the payload → `malformed` on any size or opcode problem;
   4. apply the transaction rules → `duplicate` / `unknown`, or buffer / commit / abort.
3. `valid_length` = offset where reading stopped; `incomplete` = open ids, sorted.

## Three places where a mistake is most likely

1. **Telling a torn write from corruption.** A bad checksum is harmless only when the record ends exactly
   at the end of the data. Even one byte after it makes it corruption, because something was written
   after it. Caught by: `test_bad_checksum_in_last_record_is_torn`,
   `test_bad_checksum_in_middle_is_corrupt`, `test_one_byte_after_bad_record_makes_it_corrupt`.
2. **Checking in the wrong order.** If the payload is parsed before the checksum is checked, a torn last
   record full of garbage raises `malformed` instead of being dropped. Caught by:
   `test_checksum_is_checked_before_format` (and `test_format_is_checked_before_transactions` for the
   next step).
3. **Applying writes too early.** If SET/DELETE change the state immediately, writes of aborted or
   incomplete transactions leak into the result, and the commit order between interleaved transactions
   is lost. Caught by: `test_abort_discards_writes`, `test_open_transaction_writes_are_not_applied`,
   `test_later_commit_wins`.

## Eight injected bugs

Every mutant is a single change to `solution/journal.py`. Each one was run against the full suite, and
each is caught by at least one test.

| # | mutant | change | caught by |
|---|--------|--------|-----------|
| 1 | torn-header check off by one | `end - pos < _FRAME.size` → `end - pos <= _FRAME.size` | `test_empty_payload_is_malformed` |
| 2 | bad checksum always treated as torn | remove the `raise JournalError("corrupt", pos)` branch, always `break` | `test_bad_checksum_in_middle_is_corrupt`, `test_one_byte_after_bad_record_makes_it_corrupt`, `test_error_carries_kind_and_offset` |
| 3 | bad checksum never treated as torn | remove `if stop == end: break` | `test_bad_checksum_in_last_record_is_torn`, `test_checksum_is_checked_before_format` |
| 4 | format checked before checksum | call `_parse(payload, pos)` before the checksum comparison | `test_checksum_is_checked_before_format` |
| 5 | SET key-length bound off by one | `7 + klen > size` → `7 + klen >= size` | `test_empty_value_is_allowed` |
| 6 | duplicate check only against open ids | `if tx in opened:` → `if tx in pending:` | `test_duplicate_begin_after_commit`, `test_duplicate_begin_after_abort` |
| 7 | writes applied at SET instead of COMMIT | after buffering a SET also do `result.state[key] = value` | `test_abort_discards_writes`, `test_open_transaction_writes_are_not_applied`, `test_missing_commit_leaves_transaction_incomplete`, `test_bad_checksum_in_last_record_is_torn` |
| 8 | incomplete in BEGIN order | `sorted(pending)` → `list(pending)` | `test_incomplete_is_sorted` |

## Optional AI check

Not performed.
