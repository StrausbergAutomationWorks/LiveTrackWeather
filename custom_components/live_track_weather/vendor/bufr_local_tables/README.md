# Local BUFR tables

Local descriptors some services use in the BUFR they publish, in pybufrkit's table form
(`0/<centre>_<sub-centre>/<local table version>/`). Made by `tools/vendor_bufr_local_tables.py`; do not edit by hand.

| Folder | Centre | From |
|---|---|---|
| `0/78_0/8/` | Deutscher Wetterdienst (DWD) | ecCodes `6018e991e181`, `definitions/bufr/tables/0/local/8/78/0/`: 352 elements, 344 sequences |

The tables come from ecCodes (ECMWF, <https://github.com/ecmwf/eccodes>, Apache-2.0: `LICENSE` and `NOTICE` in this
folder), `definitions/bufr/tables/0/local/`, converted from ecCodes' `element.table` and `sequence.def` without
changing an entry. Deutscher Wetterdienst publishes its local descriptors on dwd.de (Meteorological Codes, BUFR
extensions national). Code and flag table texts are not included: `code_and_flag.json` is empty, and a code is
decoded as its number.
