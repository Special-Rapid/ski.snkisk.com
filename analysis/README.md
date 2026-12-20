# Session quality

Run with Python 3.9+ and the standard library. Keep actual recordings outside the repository. The CLI reads ZIP members as streams without extracting them and makes no network requests.

```sh
python3 -B analysis/session_quality.py /path/to/session.zip
python3 -B analysis/session_quality.py /path/to/session.zip --json --min-screen-off-seconds 1800
python3 -B -m unittest discover -s analysis -v
```

The input is the Android [schema-1 export](../app/README.md). A report contains fixed stream names, counts and relative metrics. It omits the device's absolute timestamps, session ID, paths and native values. Only synthetic fixtures belong in CI.

- Frequency uses the first and last native measurement times. A repeated or reversed timestamp invalidates that rate. If this occurs inside a screen-off interval, that interval also reports null for rate, longest gap and coverage. Other intervals retain their own metrics. The requested frequency is a target.
- A measurement gap exceeds 250 ms. A delayed batch may arrive after a long wait even when measurement intervals are regular. Receipt delay is reported separately. Negative delays and shifts of more than one second in the UTC-to-monotonic mapping are warnings. Neither clock is rewritten.
- When present, screen transitions delimit half-open intervals in session-relative nanoseconds. A final open interval ends at the recorded session end only after a normal stop or time limit. Every active stream must have at least one sample in every interval, and the gaps at both edges and inside each interval must be at most 250 ms. A 5 Hz stream can meet this criterion. Check the actual Hz and each stream's availability separately.
- `within_gap_limit` describes this check only. `insufficient_coverage` indicates an empty interval or a long gap. `unknown` includes legacy archives without transitions, unclean exits, contradictory counts and clock anomalies. Interval measurements remain available when possible. The optional minimum requires one continuous off interval of the requested length, never a sum.
- Exit 0 means no issues were detected under the chosen checks. Legacy files can return 0 with unknown screen state unless the minimum is requested. Exit 1 means review the reported anomalies or insufficient evidence. Exit 2 means unreadable or unsupported input. None of these results validates the physical device, operating system or skiing performance.

Original archives stay local. An incomplete export may contain a partial final row. Only stored and DEFLATE-compressed members are supported. CSV records must fit on one physical line of at most 8192 bytes with at most 32 fields. Truncated CSVs that cannot be parsed are rejected. The report trusts the device's declaration of which sensors were active. Battery, thermal behavior and sensor accuracy need separate field checks.
