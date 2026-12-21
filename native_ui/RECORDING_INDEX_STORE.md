# Recording index native IO

2026-12-03: `src/index_store.c` and `core/audio/recording_index_native.py` provide default native index read and temporary-file save/replace. JSON parsing/serialization, version 1..5 migration, maps, pruning, locks and dirty-state ownership remain in Python. Old DLLs and unsupported paths use the previous IO path. A native IO failure is reported without replaying a partially completed operation.

Read uses shared Windows handles and releases the allocated buffer after copying. Save closes `path.tmp` before replacing the destination. Replacement failure preserves the previous index; the existing caller retains dirty state and can retry. This follows the prior temporary-file contract and adds no power-loss durability guarantee. Concurrent updates made after the save snapshot remain dirty for the next save. UTF-8 BOM rejection remains unchanged.

Serialization uses `json.dumps` followed by UTF-8 encoding; bytes match the former streaming `json.dump` output. This requires temporary memory for the full JSON string and byte buffer. On the bundled runtime, 5000 RAW header records took median 29.509ms on the reference path and 6.124ms on the native path (8 measured alternating samples after warmup). Scope includes snapshot, JSON and file replacement, excluding scanning, EDU parsing and UI. Results: `D:/ai/ambe_ai/tmp/recording_index_native_20261203_v3/benchmark.json`.

Native folder own-timestamp and cache-reuse predicates are available only through `DirScanCache(native_cache=True)`. The default remains Python: a corrected benchmark measured 1000 settled probes at 44.921ms reference versus 57.544ms native. Native directory enumeration from RECORDING_SCAN.md remains enabled. Cache maps, derived data and tree traversal remain Python.

Validation: 51 related pytest cases, 13 native CTests and bundled-runtime standalone tests passed. Covered byte-exact saved data, Unicode, versions 1..5, malformed input, BOM, real Windows replacement sharing failure, temporary-path failure, concurrent update preservation, timestamp compatibility, signed integer extremes and old-DLL fallback. No UI changes or receiver restart were performed. Staged DLL: `listening_dsp_84d0684fde3b52ef.dll`; picked up by a new process.


## 2026-12-03 EDU root inventory integration

`recording_index._edu_top` now uses the existing C directory snapshot for the EDU root, including flat `.jsonl` file metadata and direct subdirectory names. This removes the remaining Python root enumeration in `RecordingIndex.scan_edu`. Unsupported entries and old DLLs retain the original scandir implementation. A native enumeration error discards the incomplete root snapshot, matching the prior `list(scandir)` behavior. No recursion or file mutation was added.

Date-folder priority, wrong-date rejection, partial-day merge, the identity of untouched day inventories, fallback lookup for unscanned days and stat refresh for growing recordings are unchanged. Python still owns inventory dictionaries, merging, locks and notifications; this is an IO migration, not completion of index management.

Validation: related pytest 54 passed; bundled standalone passed; diff whitespace check passed. Tests compare root inventory against the previous scandir implementation, assert the supported native path never invokes Python scandir, and verify partial refresh, fallback and live growth. Existing native DLL is reused without rebuilding. No receiver restart or UI changes.

Bundled-runtime benchmark: 5000 flat EDU files plus two empty day folders, 10 alternating measured trials after two warmups. Full scan_edu median 11.784ms reference -> 9.312ms native, identical inventories. This excludes JSON content parsing and UI work and represents the flat layout, not a whole-library speed claim. Artifact: `D:/ai/ambe_ai/tmp/recording_edu_inventory_20261203_v1/benchmark.json`.


## 2026-12-03 Index file load/save in C (Claude, package 3)

`RecordingIndex._load` and `_save` now default to `index_codec_py.c` in the package 4 library (`app/core/native/settings_store_<hash>.pyd`): one C pass reads the file, applies the version 1..5 rules (v4 RALCWI and v2/v3 pre-20261029 summary reuse, V3/V4 summary padding, `crc_pct`, the `a` analysis check) and builds `_headers` / `_edus` / `_analysis` directly; saving streams the records (in the former `records.setdefault` order) from the maps to the `separators=(",", ":")` bytes and writes `path.tmp` + replace without retry, as before. Anything the former code would treat in another way (non-object entries, short rows, wrong summary lengths, non-numeric `tot`/`okc`, bool/float versions, odd keys or values) makes C hand the whole file back, and the previous path (`_reference_load`, the DLL IO above, `json`) reads or writes it, keeping its results and exceptions. The C rules are fixed to `VERSION == 5`; another version always uses the reference.

Still Python: the maps themselves (callers read `header()` / `edu_summary()` objects directly, so moving the maps into C would add a crossing per recording to the 18k-per-day listing), pruning in `save(keep)`, `scan_edu` inventory merge, locks and dirty state, pool selection. Package 3 is therefore In progress, not complete.

Validation: `test_settings_store_native.py::test_recording_index_loads_and_saves_as_the_reference` (1500 random documents incl. every version and malformed shape; maps type-exact, `dirty`, and saved bytes equal to the reference; more than 600 read in C); `test_recording_index_native.py` passes on both paths (its concurrent-save test now pauses whichever writer is used). Full pytest: same failure set as f4e4b90.

Real index copy (103,903 records, 21 MB): loaded maps and saved bytes identical between paths, and the saved file equals the original. Best of 3: load 745 -> 510 ms, save 632 -> 277 ms; process private growth after loading 187 -> 134 MB (fewer transient Python objects).


## 2026-12-03 Folder inventories built in C (Claude, package 3 step 2)

`scan_codec_py.c` (settings store library) lists a folder with the rules of the native snapshot in `recording_scan.c` (`.`/`..` skipped, directories kept, case-sensitive extension match, reparse point/device -> `os.scandir`, empty folder without error) but makes the Python rows directly instead of a packed buffer decoded per entry in Python. On top of it C builds what the Python loops built per entry: `DirScanCache.scan_tree` joined paths, the `_edu_top` flat map, the `scan_edu` day map (only when `day_sub` is `recording_scan.day_folder`, which `key_tool._day_sub` now is; names whose first 8 characters are not ASCII go back to `str.isdigit`), and the `set_raw_files` inventory. A tuple of extensions, an older library without these functions, or anything C hands back keeps the previous code.

Validation: `test_settings_store_native.py::test_folder_inventories_match_the_previous_paths` (12 random trees with day/non-day/Unicode/full-width names, extension variants, nested and flat layouts; C, the previous native snapshot and plain scandir give the same tree, listing, day maps, partial rescans and inventory, and the C builders are proven to run); `test_recording_scan_native.py` and the full suite as before (same failure set as f4e4b90).

Real data (read-only, 107,208 RAW and 107,208 EDU files in 21 day folders): identical results (one digest over tree, day maps and inventory). scan_tree 218-222 -> 132-153 ms, scan_edu 355-369 -> 149-150 ms, set_raw_files 100-111 -> 32-33 ms; about 690 -> 330 ms per list refresh.

What stays Python in package 3: the maps and their per-recording accessors (`header`, `edu_file`, `edu_summary`: 2.2 us per recording, already C dict lookups), `save(keep)` pruning, the partial-merge of day maps, locks/dirty state, `DirScanCache` stamps and settle decisions (the native predicate measured slower) and pool selection. They operate on Python objects the Python tool reads directly; moving them would only add crossings until the tool itself is native. Package 3 stays In progress.

## 2026-12-04 The r / e maps owned in C (Claude, package 3 step 3)

`src/index_maps_py.c` holds RecordingIndex's two maps (RAW headers and EDU summaries) in C. Each is an
insertion-ordered hash table with the dict's order rules (replacing keeps the position, delete and add again moves
to the end); a record is cells of one tag byte and 8 bytes: None, bools, int64 and floats as values, str through
one shared intern map (station names repeat), anything else as the Python object. A summary dict is stored as its
key tuple ("shape": the loaded EDU_FIELDS + crc_pct order, parse_summary's order, ...) and its values, and is made
again in the same key order; a value of another form (other lengths, a dict subclass, more than 20 keys) is kept as
the caller's object, as the dict held it. The file is read straight into the tables (`maps_load`, the same rules as
`load_recording_index`) and written from them (`maps_encode`, the same bytes as `encode_recording_index`; a record
the cells do not take goes through the Python-object writer, and anything that writer hands back still reaches the
Python json path, which raises as before). `_headers` / `_edus` are read-only Mapping views (`_TableView`);
`header`, `edu_summary`, `put_header`, `put_edu`, `save(keep)` pruning and the pool_candidates map call C. Without
the functions (older library) the dicts are used as before.

Validation: `test_recording_index_loads_and_saves_as_the_reference` (1,500 random documents: contents, types, key
order, NaN, then the same saved bytes) passes on the C maps; `test_recording_index_maps.py` runs 6 x 1,500 random
operations (puts with odd stamps / values / summary shapes, lookups, pruning saves, pool selection, errors) on both
and compares every result, the saved file and the file read again. Real index (106,000 recordings, 21.6 MB):

| | dicts | C maps |
|---|---|---|
| memory after load (process private bytes) | +142 MB | +62 MB |
| load | 495 ms | 351 ms |
| save (same bytes) | 273 ms | 250 ms |
| pool map | 33 ms | 12 ms |
| `header()` | 0.20 us | 0.38 us |
| `edu_summary()` | 0.20 us | 0.72 us (a 16-key dict made per call) |

Still Python in package 3: the EDU location map (`_edu_parts`) and the RAW inventory (`_raw_files`), both built in C
but held as dicts, `DirScanCache`, the locks and pool ranking. Package 3 stays In progress.

## 2026-12-04 The EDU location map held in C (Claude, package 3 step 4)

`RecordingIndex.scan_edu` kept `{day folder: {base: (path, size, mtime_ns)}}` as Python objects, and
`DirScanCache` kept every EDU day folder's listing as tuples on top: 65 MB for 111,875 recordings (real data,
2026-12-04). With `day_sub is day_folder` (what key_tool passes) each day folder is now listed into a C table
(`native_ui/src/edu_store_py.c`, in `_settings_store`): UTF-8 base names back to back, size and mtime, a hash
index; the path string is made when `edu_file` asks (`join_name(folder, base + ".jsonl")`, the string the dict
held). Listing and filtering follow `scan_directory` and `edu_day_part`; a reparse point, a device, a lone
surrogate or a non-ASCII date prefix hands the folder to the Python code, as before. The old flat layout and
those folders stay Python dicts; a day is held in one place only.

With a `DirScanCache`, a day's table is kept while the folder is settled, decided by the cache's own rules,
now methods (`folder_stamp`, `settled`, used by `_files_in` too); the cache's counters count these folders as
before, `forget()` (a new `generation`) drops the remembered stamps, a failed listing or stat gives the Python
path (an empty day, as the cache gave), a folder with subfolders is listed every time. `_edu_parts` remains as
a property merging the Python parts and `_EduDayView` mappings of the C tables (the same view object while a
table is reused).

`tests/test_recording_edu_store.py` runs random trees through 40 steps each (new days, deletions, growing
files, subfolders, partial and full scans, settled and unsettled folders, `forget`) on a C-table index and a
Python-dict index (an equal day function that is not `day_folder`): every `edu_file`, `_edu_parts`,
`_edu_complete` and the cache counters agree after every step.

Real data (111,875 recordings):

| | Before | C tables |
|---|---|---|
| EDU listing + map, memory | +65.0 MB | +13.5 MB |
| First scan | 133-176 ms | 87-99 ms |
| Rescan (all settled) | 7 ms | 4 ms |
| `edu_file` per call | 1.45 us | 1.85 us |

The lookup is 0.4 us slower (a C call and a new path string per answer: +45 ms over all recordings once);
the memory and the scans are what the list refresh pays every time.

Remaining in package 3: the RAW side (`DirScanCache`'s RAW listings and joined path lists, 55 MB, and the
`_raw_files` inventory, 15 MB), key_tool's per-path dicts, the analysis map and the locks.

## 2026-12-04 RAW listings without name tuples; the RAW inventory in C (Claude, package 3 steps 5 and 6)

Step 5 (95a6bd1): `DirScanCache.scan_tree` keeps, per RAW day folder, only the folder stamp and the joined
`[(path, size, mtime_ns)]` list it hands out again while the folder is settled (`_joined_in`); the per-folder
`(name, size, mtime)` tuples it kept only to rebuild that list are gone. Listing and joining are the C
`scan_directory` / `joined_files` as before; a folder C does not list takes the old `_files_in` + `derived`
path. `tests/test_recording_scan_joined.py` checks results, the reused list object and the scanned/reused
counts against the old path through random trees and 40 operations each. Real data: RAW listing 55.3 -> 35.0
MB, ~155 ms either way.

Step 6: `set_raw_files` holds the inventory in C (`native_ui/src/raw_index_py.c`): the given path list (its
str shared with key_tool's listing) plus UTF-8 bases with a hash index, the dict's rules (first position, later
path); a per-day update is the kept paths in order followed by the new ones, which is `dict(old)` minus the days
then `update(files)`. `_raw_files` is a `_RawFilesView` mapping; `maps_pool` asks the C index directly
(`t98ix_raw_index_has`) instead of a Python `in` per recording. A path that is not str or holds a lone surrogate
keeps the dict. `tests/test_recording_raw_index.py`: 8 x 60 random full and per-day updates (duplicates, names
without or starting with a dot, both separators, non-ASCII) against the original dict logic, order included,
and the pool map with the C index equal to the pool map with the dict. Real data: the index holds 9.1 MB
against 13.6 MB for the dict and its base strings.

Real data (112,186 recordings), the inventory structures together: 142 MB before step 4, 72 MB now (EDU
14 MB, RAW listing 35 MB, RAW inventory ~10 MB, key_tool's local size/time dicts 7 MB). Full pytest: the same
failure set, 2032 passed.
