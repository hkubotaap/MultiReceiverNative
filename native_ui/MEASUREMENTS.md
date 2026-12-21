# Native Preview measurements

The original prototype measurements are superseded by the design compatibility revision.
Current verified results: diagnostics/native_design_compat_20261105_220208/final/summary.json.
Input: 97 synthetic channels, 4096 spectrum bins, 180 frames, 20 warmup frames excluded.
Hardware: NVIDIA GeForce RTX 4070. CPU frame preparation and GPU rendering are measured separately.
The design-compatible revision takes about 1.4-1.6 ms CPU per frame at 100/150/200 percent scale.
WARP, resizing, internal Japanese input and scrolling are also verified.
This excludes startup, presentation/vsync, RF, decoding and audio.
It is not a whole-application speedup measurement.
See DESIGN_COMPATIBILITY.md for appearance requirements and remaining rasterization differences.

Latest snapshot-v2 verification (extended status strings and elapsed time):
diagnostics/native_snapshot_v2_20261105_224155/final/summary.json.
The 97-channel demo now uses version 2 and includes the extended states.
