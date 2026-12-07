# Recover a transactional key-value journal

Implement the function `recover(data)` in the module `journal.py` (Python 3.11 or newer, standard
library only). The module must also define the exception class `JournalError` and the result class
`Recovery` described below.

A small key-value store writes every change to an append-only journal file before it changes its data.
After a crash the journal is read back to rebuild the committed state. A crash can leave a
half-written record at the end of the file; that is normal and must be tolerated. Damage anywhere
else is an error.

## API

```python
class JournalError(Exception):
    def __init__(self, kind: str, offset: int): ...
    # attributes: kind (str), offset (int)

@dataclass
class Recovery:
    state: dict        # bytes -> bytes, the committed key-value state
    committed: list    # transaction ids, in the order their COMMIT records appear
    aborted: list      # transaction ids, in the order their ABORT records appear
    incomplete: list   # transaction ids still open when reading stopped, ascending
    valid_length: int  # number of leading bytes of `data` that form the valid journal

def recover(data: bytes | bytearray) -> Recovery: ...
```

`JournalError(kind, offset)` stores both arguments as attributes of the same name. Its `kind` is one of
`"header"`, `"corrupt"`, `"malformed"`, `"duplicate"`, `"unknown"`, and its `offset` is the byte
offset in `data` where the offending record starts (0 for a header error).

## File format

All integers are unsigned and big-endian.

The file starts with the 4-byte header `b"JRN1"`. After the header come records, one after another,
with no padding. A record that starts at byte offset `p` is:

| bytes            | meaning                                         |
|------------------|-------------------------------------------------|
| 4                | `L`, the payload length                         |
| 4                | `C`, the checksum: `zlib.crc32(payload)`        |
| `L`              | the payload                                     |

So a record occupies `8 + L` bytes and the next record starts at `p + 8 + L`.

The first byte of the payload is the opcode. In the table, `tx` is a 4-byte transaction id and `klen`
is a 2-byte key length.

| opcode | name   | payload layout                        | exact size        |
|--------|--------|---------------------------------------|-------------------|
| `B`    | BEGIN  | `B` tx                                | 5                 |
| `S`    | SET    | `S` tx klen key value                 | 7 + klen + len(value) |
| `D`    | DELETE | `D` tx key                            | 5 + len(key)      |
| `C`    | COMMIT | `C` tx                                | 5                 |
| `A`    | ABORT  | `A` tx                                | 5                 |

For SET, the key is the `klen` bytes after the key length and the value is every remaining byte of the
payload (it may be empty). For DELETE, the key is every byte after the transaction id. Keys and values
are arbitrary bytes.

## Rules

Records are read in file order. The first rule that applies to the current record decides what happens,
and the first problem in file order is the one reported.

1. **Header.** If `data` is empty, return an empty `Recovery` with `valid_length` 0. Otherwise, if
   `data` is shorter than 4 bytes or does not start with `b"JRN1"`, raise `JournalError("header", 0)`.
   Reading then starts at offset 4.
2. **Torn record.** If fewer than 8 bytes remain at offset `p`, or fewer than `8 + L` bytes remain,
   the record was cut off by a crash: stop reading. Any value of `L` is allowed here, however large.
3. **Checksum.** If `zlib.crc32(payload) != C`:
   - if the record ends exactly at the end of `data`, it is a torn write: stop reading;
   - otherwise raise `JournalError("corrupt", p)`.
4. **Format.** If the payload is empty, the opcode is not one of `B S D C A`, the size does not match
   the table, a SET has `klen` 0 or a `klen` larger than the bytes left, or a DELETE has an empty key,
   raise `JournalError("malformed", p)`. A record that is too short to hold its transaction id or key
   length is also malformed.
5. **Transactions.**
   - BEGIN opens transaction `tx`. A transaction id may be opened only once in the whole journal: if
     `tx` was opened before (whether it is still open, committed or aborted), raise
     `JournalError("duplicate", p)`.
   - SET, DELETE, COMMIT and ABORT need `tx` to be open (begun and not yet committed or aborted);
     otherwise raise `JournalError("unknown", p)`.
   - SET and DELETE do not change the state yet; they are remembered, in order, as part of `tx`.
   - COMMIT applies the remembered operations of `tx` to the state in the order they were written
     (SET stores the value, DELETE removes the key; deleting a missing key does nothing), closes `tx`
     and appends it to `committed`.
   - ABORT drops the remembered operations, closes `tx` and appends it to `aborted`.
   - Transactions may interleave. Each transaction's operations take effect at its COMMIT, so when two
     transactions write the same key, the one that commits later wins.
6. **Result.** When reading stops, either at the end of `data` or at a torn record (rules 2 and 3),
   `valid_length` is the offset where reading stopped. Transactions still open are listed in
   `incomplete` in ascending order; their operations are not applied.
7. **Purity.** `data` is never modified. All keys and values in `state` are `bytes` objects, also when
   `data` is a `bytearray`. Each call returns new objects.

## Errors (complete list)

| kind          | when                                                    | offset          |
|---------------|---------------------------------------------------------|-----------------|
| `"header"`    | non-empty data shorter than 4 bytes or wrong header     | 0               |
| `"corrupt"`   | checksum mismatch in a record that is not the last one   | record start    |
| `"malformed"` | payload breaks the format rules (rule 4)                | record start    |
| `"duplicate"` | BEGIN for an id that was already opened                 | record start    |
| `"unknown"`   | SET, DELETE, COMMIT or ABORT for an id that is not open | record start    |

## Examples

Below, `rec(payload)` is the record `L C payload` built from that payload, and `tx(n)` is the 4-byte
id `n`. A BEGIN, COMMIT or ABORT record is 13 bytes; `rec(b"S" + tx(1) + b"\x00\x01" + b"a" + b"x")`
is 8 + 9 = 17 bytes.

```text
J = b"JRN1"
     + rec(b"B" + tx(1))                                  # offset 4,  13 bytes
     + rec(b"S" + tx(1) + b"\x00\x01" + b"a" + b"x")      # offset 17, 17 bytes
     + rec(b"C" + tx(1))                                  # offset 34, 13 bytes   (len(J) == 47)

recover(J)
  -> Recovery(state={b"a": b"x"}, committed=[1], aborted=[], incomplete=[], valid_length=47)

recover(J + b"\x00\x00\x00")          # a crash cut a new record after 3 bytes
  -> Recovery(state={b"a": b"x"}, committed=[1], aborted=[], incomplete=[], valid_length=47)

recover(J[:34])                       # the COMMIT record was never written
  -> Recovery(state={}, committed=[], aborted=[], incomplete=[1], valid_length=34)
```

If the checksum of the SET record at offset 17 in `J` is wrong, `recover` raises
`JournalError("corrupt", 17)`, because the COMMIT record follows it. If only the checksum of the last
record (the COMMIT at offset 34) is wrong, the COMMIT counts as torn and the result is the same as for
`J[:34]`.

```text
recover(b"JRN1" + rec(b"B" + tx(7)) + rec(b"B" + tx(7)))   -> JournalError("duplicate", 17)
recover(b"JRN2")                                           -> JournalError("header", 0)
```
