# pybufrkit, vendored

pybufrkit 0.2.25 by Yang Wang, <https://github.com/ywangd/pybufrkit>, MIT (LICENSE in this folder). Made by
`tools/vendor_pybufrkit.py` from the release's source tarball on PyPI (SHA-256 `78894c001d3e171d92f0d0bb827d5fb3d9a1c89c63551d95cd4f7fec2a2162da`). Run it again to remake this
folder; do not edit the files here by hand.

Changed from the release, and why:

- **bitops.py** is a bit reader on Python's own int. The published one read bits with the bitstring package, and
  bitstring 5, which Home Assistant ships in its own Python, no longer has the BitStream class it used (pybufrkit
  issue #49). Encoding is not vendored, so there is no writer.
- **six** (Python 2 compatibility) is replaced by `_six.py`, which names the three things used; `six.moves` imports of
  built-ins are dropped. Nothing outside the standard library is needed.
- Imports are relative, so the package lives inside this integration.
- **Tables:** only the WMO tables of master version 43 are shipped, and every message is read with them (WMO adds
  to the tables and does not change entries, so the newest reads older messages). tables.py's default master
  version is 43 (it was 33), and its fallback messages are debug lines, not a warning for every message.
- Not vendored: the command line, the encoder, the renderer, the table download tool and the tests.
