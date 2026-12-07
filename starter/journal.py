"""Recover the committed state of a transactional key-value journal."""

from dataclasses import dataclass, field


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


def recover(data):
    """Rebuild the committed state from the journal bytes `data`."""
    raise NotImplementedError("not implemented")
