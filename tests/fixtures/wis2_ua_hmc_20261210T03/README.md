# WIS2 surface observations, 2026-12-10 03:00Z

The 59 BUFR messages Ukraine's Hydrometeorological Center published on WMO WIS2 for 03:00Z (its node `ua-hmc`, datasets `synop` and `aws1h`), as carried inline in their WIS2 notifications. WMO core data under the WMO Unified Data Policy (Resolution 1 (Cg-Ext(2021))), exchanged without restriction.

`expected.json` holds, per message, the record `bufr_obs.record()` builds from the elements ecCodes 2.50.1 decoded (read key by key in message order), the reference `bufr_obs` is tested against. ecCodes gives an absent station name as an empty string; it is left out here, as `bufr_obs` leaves it out.
