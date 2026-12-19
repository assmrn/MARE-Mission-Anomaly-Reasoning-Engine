# Synthetic replay data

No aircraft recordings are included. Each CSV contains 48 snapshots at 5 Hz.
Run `python samples/generate.py` to reproduce these files.

| File | Profile | Injected changes |
|---|---|---|
| nominal.csv | 4S quad | None |
| faulted.csv | Same 4S quad | Rows indexed 12–20 reduce motor 3 RPM by 60% and set vibration to 1.3 m/s². From index 36 voltage drops 1.2 V and charge reads 18%. |
| hexa.csv | 6S hexa | Separate nominal vehicle. Use a different state directory. |

These sequences test software behavior. Simultaneous changes are scripted
and do not establish any physical cause. Do not train on faulted.csv.
