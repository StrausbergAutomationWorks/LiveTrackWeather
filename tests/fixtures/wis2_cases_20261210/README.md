# WIS2 surface observations, 2026-12-10: one message per case

Messages received on WMO WIS2 between 18:37Z and 00:50Z, each one a case `bufr_obs` must read. WMO core data under the WMO Unified Data Policy (Resolution 1 (Cg-Ext(2021))), exchanged without restriction.

| File | Case | Stations | Header |
|---|---|---|---|
| `il_ims_op203.bufr` | Israel: operator 203014 redefines 007030's reference value; elevation 65 m, not -5000 | 1 | centre 234, master 28, local 0 |
| `ch_meteoswiss_013009.bufr` | MeteoSwiss: 013003 missing, relative humidity in 013009 | 1 | centre 215, master 31, local 0 |
| `us_noaa_nws_ship.bufr` | NOAA NWS ship: position in 005002/006002 | 1 | centre 0, master 30, local 0 |
| `is_birk_utf8_name.bufr` | Iceland (gateway BIRK): station name in UTF-8 in a CCITT IA5 field | 1 | centre 213, master 17, local 0 |
| `kz_padded_missing_name.bufr` | Kazakhstan: missing name as all-ones bytes plus padding | 1 | centre 4, master 28, local 0 |
| `de_dwd_local_descriptors.bufr` | DWD national collection, sub-category 42: local descriptors 020193, 020203, 020237-020239 (local table 8); no temperature | 25 | centre 78, master 31, local 8 |
| `am_ugee_v13_compressed.bufr` | Armenia (GTS bulletin ISMD01 UGEE through DWD's gateway): master table version 13, compressed, 14 stations | 14 | centre 4, master 13, local 0 |
| `de_dwd_local_automatic.bufr` | DWD national collection, sub-category 255: local descriptors 020237-020239 (local table 8), temperature at some stations (message 59 of the file) | 1 | centre 78, master 31, local 8 |

`expected.json` holds each message's values as ecCodes 2.50.1 decoded them, one record per station, except the Icelandic name: ecCodes reads its UTF-8 bytes as replacement characters, so the name is given as the station spells it.
