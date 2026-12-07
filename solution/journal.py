"""Recover the committed state of a transactional key-value journal."""

from dataclasses import dataclass, field
import struct
import zlib

MAGIC = b"JRN1"
_FRAME = struct.Struct(">II")   # payload length, crc32
_TX = struct.Struct(">I")
_KEYLEN = struct.Struct(">H")


class JournalError(Exception):
    """A journal that cannot be recovered; `kind` names the rule, `offset` the record start."""

    def __init__(self, kind, offset):
        super().__init__(f"{kind} at offset {offset}")
        self.kind = kind
        self.offset = offset


@dataclass
class Recovery:
    """The result of a successful recovery."""

    state: dict = field(default_factory=dict)
    committed: list = field(default_factory=list)
    aborted: list = field(default_factory=list)
    incomplete: list = field(default_factory=list)
    valid_length: int = 0


def _parse(payload, offset):
    """Decode a payload into (opcode, tx, key, value) or raise a 'malformed' error."""
    size = len(payload)
    if size < 5 or payload[:1] not in (b"B", b"S", b"D", b"C", b"A"):
        raise JournalError("malformed", offset)
    op = payload[:1]
    (tx,) = _TX.unpack_from(payload, 1)
    if op in (b"B", b"C", b"A"):
        if size != 5:
            raise JournalError("malformed", offset)
        return op, tx, None, None
    if op == b"S":
        if size < 7:
            raise JournalError("malformed", offset)
        (klen,) = _KEYLEN.unpack_from(payload, 5)
        if klen == 0 or 7 + klen > size:
            raise JournalError("malformed", offset)
        return op, tx, payload[7:7 + klen], payload[7 + klen:]
    if size == 5:  # DELETE with an empty key
        raise JournalError("malformed", offset)
    return op, tx, payload[5:], None


def recover(data):
    """Rebuild the committed state from the journal bytes `data`.

    Stops quietly at a record torn by a crash at the end of the file; raises
    JournalError for any other damage or for an invalid transaction sequence.
    """
    data = bytes(data)
    result = Recovery()
    if not data:
        return result
    if len(data) < len(MAGIC) or data[:len(MAGIC)] != MAGIC:
        raise JournalError("header", 0)

    opened = set()   # every id ever begun
    pending = {}     # open id -> list of (key, value or None for delete)
    end = len(data)
    pos = len(MAGIC)
    while pos < end:
        if end - pos < _FRAME.size:
            break
        length, crc = _FRAME.unpack_from(data, pos)
        stop = pos + _FRAME.size + length
        if stop > end:
            break
        payload = data[pos + _FRAME.size:stop]
        if zlib.crc32(payload) != crc:
            if stop == end:
                break
            raise JournalError("corrupt", pos)

        op, tx, key, value = _parse(payload, pos)
        if op == b"B":
            if tx in opened:
                raise JournalError("duplicate", pos)
            opened.add(tx)
            pending[tx] = []
        elif tx not in pending:
            raise JournalError("unknown", pos)
        elif op == b"S":
            pending[tx].append((key, value))
        elif op == b"D":
            pending[tx].append((key, None))
        elif op == b"C":
            for k, v in pending.pop(tx):
                if v is None:
                    result.state.pop(k, None)
                else:
                    result.state[k] = v
            result.committed.append(tx)
        else:
            del pending[tx]
            result.aborted.append(tx)
        pos = stop

    result.valid_length = pos
    result.incomplete = sorted(pending)
    return result
