# Windows recording filter performance (2026-12-17)

Changing filter conditions previously enumerated every RAW and EDU directory,
rebuilt file-stamp maps and formatted all visible rows again. The window now uses
`request(query, false)` for condition/sort/date changes. Initial startup, the Update
button, edits to tables and returning from a hidden window still refresh inventory.
The public API keeps its refresh-by-default behavior for other callers.

Completed rows are reused across queries, bounded to 100,000 cached rows. Explicit
refresh clears them. Live updates invalidate changed RAWs and independently detect
EDU additions, changes and removals in the selected day, including metadata arriving
after a RAW stopped growing. New snapshots are immutable after publication, preserving
the existing scroll anchoring. Filename sort keys are computed once per file; date,
time and duration conditions run before metadata-dependent conditions. Candidate-value
counts use a hash lookup instead of scanning every distinct value for each file.

Real data, 11,415 recordings of 2026-12-16:

| Operation | Time |
|---|---:|
| Previous warm re-list | 2,026–2,042 ms |
| Cached re-list | 142–143 ms |
| Change CRC condition | 123 ms |
| Change duration sort | 128 ms |
| Return to default date list | 122 ms |

Times include the test tool's 10 ms polling and row comparison/serialization.
First loading of previously unread metadata remains necessary; this measurement
does not claim that cold startup is as fast as subsequent filtering.
Results: `diagnostics/recording_filter_fast_20261217/benchmark.json`.

Tests cover cached queries versus fresh listings, sorting/filter parity, deletion,
explicit refresh after RAW/EDU changes, live insertion and EDU-only live updates.
