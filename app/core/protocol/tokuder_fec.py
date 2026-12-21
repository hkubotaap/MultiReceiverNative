"""TOKUDER TCH channel code: 72 received bits / 20 ms -> the 48 voice bits the neural decoder takes.

From tokuder-neurodec (github.com/tallcat4/tokuder-neurodec, commit fcd92e9, tokuder_neurodec/fec.py,
GPL-3.0-or-later), reduced to the maximum-likelihood decoder. The layout is not in ARIB STD-T99; it
was recovered from received frames (two extended Golay [24,12] words plus 24 uncoded bits,
interleaved by 3):

  position 3i     -> Golay word A, bit i
  position 3i + 1 -> Golay word B, bit i
  position 3i + 2 -> uncoded voice bit i

``info48`` uses a fixed information set, so its 48 bits are a fixed linear relabelling of the true
voice bits; the decoder was trained on exactly this relabelling. Kept here (numpy only) so the audio
service never imports PyTorch: the bundled numpy and torch load two OpenMP runtimes that abort when
both run in one process.
"""
import numpy as np

N_BITS = 72
INFO_BITS = 48
GOLAY_A = np.arange(0, 72, 3)
GOLAY_B = np.arange(1, 72, 3)
UNCODED = np.arange(2, 72, 3)

_H_ROWS = (
    "100000010001011100100100", "010000010001010001001110", "001000010001001000011101",
    "000100010001000101111000", "000010010000011000111010", "000001010000010101100011",
    "000000110000001101010110", "000000001001011001101001", "000000000101010101010101",
    "000000000011001100110011", "000000000000111100001111", "000000000000000011111111",
)
H = np.array([[int(c) for c in row] for row in _H_ROWS], np.uint8)   # [12, 24]
INFO = np.array([7, 11, 13, 14, 15, 17, 18, 19, 20, 21, 22, 23])     # non-pivot columns of H
_PIVOTS = np.array([c for c in range(24) if c not in INFO])


def _codebook():
    """All 4096 codewords [4096, 24]; row k carries info bits = binary k (MSB first) on INFO."""
    k = np.arange(4096)
    info = ((k[:, None] >> np.arange(11, -1, -1)) & 1).astype(np.uint8)
    words = np.zeros((4096, 24), np.uint8)
    words[:, INFO] = info
    words[:, _PIVOTS] = (info @ H[:, INFO].T) % 2
    return words


CODEBOOK = _codebook()
_SIGNS = CODEBOOK.astype(np.float32) * 2 - 1


def soft_decode(llr):
    """Maximum-likelihood decoding of both Golay words from LLRs [N, 72] (positive = 1).

    Returns the corrected bits [N, 72] (uncoded bits = sign) and the Hamming distance of each Golay
    word from the hard decision [N, 2]. With +-1 "LLRs" from hard bits this is minimum-distance
    decoding (3 errors corrected per word, the closest codeword guessed beyond)."""
    llr = np.asarray(llr, np.float32).reshape(-1, N_BITS)
    hard = (llr > 0).astype(np.uint8)
    out, distance = hard.copy(), np.zeros((len(llr), 2), np.int64)
    for word, columns in enumerate((GOLAY_A, GOLAY_B)):
        best = np.argmax(llr[:, columns] @ _SIGNS.T, axis=1)
        out[:, columns] = CODEBOOK[best]
        distance[:, word] = (out[:, columns] != hard[:, columns]).sum(1)
    return out, distance


def info48(bits):
    """Corrected frames [..., 72] -> 48 voice bits [..., 48]: A info (12), B info (12), uncoded (24)."""
    bits = np.asarray(bits)
    return np.concatenate([bits[..., GOLAY_A[INFO]], bits[..., GOLAY_B[INFO]], bits[..., UNCODED]], axis=-1)


def encode48(info):
    """48 voice bits -> a valid 72-bit TCH frame (inverse of info48; used by tests)."""
    info = np.asarray(info, np.uint8)
    weights = 1 << np.arange(11, -1, -1)
    out = np.zeros(info.shape[:-1] + (N_BITS,), np.uint8)
    for word, columns in enumerate((GOLAY_A, GOLAY_B)):
        out[..., columns] = CODEBOOK[info[..., 12 * word:12 * word + 12] @ weights]
    out[..., UNCODED] = info[..., 24:]
    return out


def frames_to_info48(frames):
    """Hard-decision TCH frames [N, 72] (0/1) -> (info48 [N, 48] uint8, Golay distances [N, 2])."""
    frames = np.asarray(frames, np.uint8).reshape(-1, N_BITS)
    fixed, distance = soft_decode(frames.astype(np.float32) * 2 - 1)
    return info48(fixed).astype(np.uint8), distance
