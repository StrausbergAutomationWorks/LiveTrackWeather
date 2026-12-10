"""
pybufrkit.bitops, reader only, on Python's own int (vendored; see VENDORED.md).

The published module read bits with the bitstring package, whose version 5 (shipped inside Home Assistant) no
longer has BitStream. Encoding is not vendored, so there is no writer.
"""
import abc

from .constants import NBITS_PER_BYTE, NUMERIC_MISSING_VALUES
from .errors import BitReadError


class BitReader(object):
    @abc.abstractmethod
    def get_pos(self):
        """Retrieve the bit position for next read"""

    def read(self, data_type, nbits):
        """Read nbits for value of given type"""
        func = getattr(self, 'read_' + data_type)
        if data_type == 'bytes':
            return func(nbits // NBITS_PER_BYTE)
        elif data_type == 'bool':
            return func()
        else:
            return func(nbits)

    def read_uint_or_none(self, nbits):
        value = self.read_uint(nbits)
        if nbits > 1 and value == NUMERIC_MISSING_VALUES[nbits]:
            value = None
        return value


class IntBitReader(BitReader):
    """Reads big-endian bit fields from bytes held as one Python int."""

    def __init__(self, s):
        self.nbits_total = len(s) * NBITS_PER_BYTE
        self.value = int.from_bytes(s, 'big')
        self.pos = 0

    def get_pos(self):
        return self.pos

    def read_uint(self, nbits):
        if nbits <= 0:
            return 0
        if self.pos + nbits > self.nbits_total:
            raise BitReadError('cannot read {} bits at bit {} of {}'.format(nbits, self.pos, self.nbits_total))
        self.pos += nbits
        return (self.value >> (self.nbits_total - self.pos)) & ((1 << nbits) - 1)

    def read_bytes(self, nbytes):
        return self.read_uint(nbytes * NBITS_PER_BYTE).to_bytes(nbytes, 'big') if nbytes > 0 else b''

    def read_bool(self):
        return bool(self.read_uint(1))

    def read_bin(self, nbits):
        return format(self.read_uint(nbits), '0{}b'.format(nbits)) if nbits > 0 else ''

    def read_int(self, nbits):
        return (-1 if self.read_bool() else 1) * self.read_uint(nbits - 1)


def get_bit_reader(s):
    """Initialise and return a BitReader for the given byte string."""
    return IntBitReader(s)
