# DeepFilterNet3 (streaming ONNX)

`denoiser_model.onnx` is DeepFilterNet3 exported for frame-by-frame streaming
(torchDF export path, https://github.com/grazder/DeepFilterNet), taken from
https://huggingface.co/kimtos-labs/denoiser-dfn3 (16,104,687 bytes,
SHA256 `fe5eb64fa2e4154c83f8e4935e82871c850c154387ee892e0ab65fe179e7d8c9`).

- Inputs: `input_frame` float[480] (48 kHz, ±1), `states` float[45304], `atten_lim_db` float.
- Outputs: `enhanced_audio_frame` float[480], `new_states` float[45304], `lsnr` float[1].
- Output delay: 1440 samples (30 ms), measured against `deep-filter` v0.5.6 `-D`.

DeepFilterNet is © 2021 Hendrik Schröter, dual-licensed MIT OR Apache-2.0
(`LICENSE-MIT`, `LICENSE-APACHE`). Used by `core/audio/deepfilter.py`.
