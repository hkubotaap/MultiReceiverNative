<!-- Copyright (C) 2026 AMBE+2 PC reference codec contributors
SPDX-License-Identifier: GPL-3.0-only
See NOTICE.md for scope and third-party material.
-->

# HR-HIGHBAND-SHELF-v1 — 高域シェルフ（任意の描画変種）

配布側の追記（2026-10-17）: 位相再構成・軽量APIとの統合が完了しています。統合DLLは
`_ambe2cshelf.dll` / `_ambe2phaseshelf.dll` です。Multi Receiverの「AMBE高域補正」と
記録確認ツールの同名オプションで変更できます。配布アプリは位相再構成＋高域補正を既定ONにしています。
以下は補正OFFを既定とする低レベルAPIと、元実装の根拠資料です。
統合・保存版・同期方法は [AMBE_IMPROVEMENTS.md](AMBE_IMPROVEMENTS.md) を参照してください。

作成日: 2026-10-17
対象: `ambe2/decoder.py`、`c/ambe2.c`、`ambe2/fast.py`
既定: **OFF**。既定のまま使えば出力は従来とbit単位で同一。

## 1. 動機となった観測

受信音の「シャ・シュ・ショ」（無声摩擦音 /ɕ/）が元の音と違って聞こえる、という指摘から調査した。
配布アプリは2026-10-07に mbelib を外して独自デコーダ一本にしている
（`ambe_ai/integration/std_t98_mbelib_cleanup/`）。その前後で差が出るかを実測した。

実録音5本（`std98_data/raw/2026-10-16` の4本と `2026-10-17` の1本）を
`app/tools/compare_ambe_codecs.py` に通し、**同一の受信ビット**を各実装へ渡した。
有効フレーム1316個、RMSを一致させ、20 msごとの256点スペクトルを平均した。

mbelib-neo ÷ 独自デコーダ:

| 周波数 | 差 | 周波数 | 差 |
|---:|---:|---:|---:|
| ≤2500 Hz | ±1.0 dB以内 | 3000 Hz | +2.28 dB |
| 2625 Hz | +1.33 dB | 3375 Hz | +1.91 dB |
| 2750 Hz | +2.27 dB | 3500 Hz | +2.44 dB |
| 2875 Hz | +1.81 dB | 3625 Hz | +2.67 dB |
| | | 3750 Hz | +1.42 dB |
| | | ≥3875 Hz | −0.13 dB |

2.5 kHz以下は一致し、2.6〜3.8 kHzだけ独自デコーダが約2 dB低い。
この帯域は /ɕ/ の主エネルギー帯である。

## 2. 原因の特定

### 2.1 有声/無声の区別ではない

自デコーダの `vbar` でFFT binを有声帯域・無声帯域に分類し、差を別々に集計した
（合成ペア50発話）。両クラスで同じ傾向が出た。倍音番号 l に対する依存は次の通り。

| l | 有声帯域 | 無声帯域 | l | 有声帯域 | 無声帯域 |
|---:|---:|---:|---:|---:|---:|
| 1 | −0.42 dB | −0.65 dB | 7 | +2.44 dB | +2.00 dB |
| 3 | +1.09 dB | +1.32 dB | 9 | +2.94 dB | +2.04 dB |
| 5 | +2.06 dB | +1.54 dB | 15 | +2.00 dB | +1.53 dB |

合成経路（§9）の違いではなく、倍音の周波数に依存する包絡側の違いだと判断した。

### 2.2 `exp2f` と `exp(0.693·Λ)` の差ではない

mbelib-neo は `ambe3600x2450.c:448` で `exp2f(log2Ml)`、本実装は仕様 §7.4 どおり
`exp(0.693·Λ)` を使う（仕様は0.693を ln 2 に置換しないことを明記している）。
比は `exp((ln2−0.693)·Λ)` で、Λ=15 でも **0.02 dB**。`AMBE2_DECODER_SPEC.md` §7.9.3 が
挙げる差の候補のうち、これは今回の2 dBの説明にならない。

### 2.3 原因: mbelib-neo の高域シェルフ

mbelib-neo は §8 のエンハンス直後に、倍音振幅へ周波数依存のゲインを掛けている。

- `src/core/mbelib.c:615` `mbe_high_band_gain(float hz, float gain)`
- `src/core/mbelib.c:631` `mbe_apply_high_band_gain()` — `hz = w0·8000/2π·l` で各倍音に適用
- `src/core/mbelib.c:702` `mbe_spectralAmpEnhanceWithRm0()` の中から呼ばれる
- `src/internal/mbe_adaptive.h:81` `#define MBE_HIGH_BAND_GAIN_AMBE2450 1.33352143f /* +2.5 dB */`

形状は台形である。

```
       ≤2500 Hz          1.0
  2500 → 3000 Hz    直線で立ち上げ
  3000 → 3600 Hz    フルゲイン (1.33352143 = +2.5 dB)
  3600 → 3800 Hz    直線で戻す
       ≥3800 Hz          1.0
```

同ヘッダのコメントは次のように書いている。

> High-band shelf heights per codec (linear amplitude gain above 3 kHz; see
> mbe_apply_high_band_gain), each matched to DVSI's AMBE-3000 decoder for that
> mode on its test vectors.

**この「DVSI実機のテストベクタに合わせた」という主張は第三者ソースのコメントであり、
本プロジェクトでは検証していない**（U-014、公式のPCM oracleが無い）。
`AMBE2_DECODER_SPEC.md` §8 にこのシェルフは無く、仕様に基づく実装としては
本実装のほうが正しい。両者は「仕様に忠実」と「実機に合わせた」の違いである。

### 2.4 検証

mbelib-neo と同じ台形カーブを独自デコーダの出力へ掛け、§1 と同じ5録音で残差を測った。

| | 2.5–3.8 kHz の残差 | 250–4000 Hz の残差 |
|---|---:|---:|
| 現状 | 1.81 dB | 1.09 dB |
| シェルフ適用後 | **0.81 dB** | **0.75 dB** |

帯域ごとの系統的な偏りが消える。

```
  2875 Hz  +1.81 → -0.14      3375 Hz  +1.91 → -0.61
  3000 Hz  +2.28 → -0.23      3500 Hz  +2.44 → -0.05
  3125 Hz  +1.29 → -1.22      3625 Hz  +2.67 → +0.44
```

残る ±1 dB は、シェルフが関与しない 2.5 kHz 以下の残差（同じく ±1 dB）と同程度で、
フレーム間のばらつきである。**2.6–3.8 kHz の系統差はこのシェルフでほぼ全部説明できる。**

## 3. 低域ロールオフ（未実装、記録のみ）

mbelib-neo には別に `mbelib.c:650` `mbe_low_band_gain()` がある。100 Hzの2次ハイパス相当
（−8 dB at 62 Hz、−2 dB at 112 Hz）を**描画する振幅だけ**に掛け、モデル・位相・保存状態は
変えない。コメントは *"On the same test vectors DVSI's decoders roll off everything below
200 Hz … where the TIA-102.BABA synthesis passes it flat"* と述べる。

今回の測定では125 Hz以上に有意な影響が出ず（独自デコーダ出力のDCは −1.59）、
聴感上の優先度が低いため実装していない。仕様との差異として記録する。

## 4. 実装

### 適用位置

§8 のエネルギー再正規化 `E_l = √(RM0/Σ(E'_l)²)·E'_l` の**後**に掛け、再正規化はしない。
`RM0` はenhancement前の値のままで、`SE` も変わらない。
その後 `smooth_e4zero()`（§12.6）が走る。mbelib-neo の
`spectralAmpEnhance → applyAdaptiveSmoothing` と同じ順序である。

シェルフ後の `E` は `store_model()` で `prev_E` に保存されるので、次フレームの合成と
REPEAT が使うモデルにも反映される。mbelib-neo も `mbe_moveMbeParms()` で
エンハンス後の値を保存し、`mbe_synthesizeRepeatedSpeechf()` はそれをそのまま合成する。

| 段 | 対象 |
|---|---|
| VOICE / SILENCE | シェルフ適用（`enhance()` 経由） |
| REPEAT | 保存済みのシェルフ適用後 `E` を再利用 |
| TONE / ZERO_TONE / MUTED | `enhance()` を通らないため無関係 |

### API

```python
from ambe2 import Decoder, fast
Decoder()                    # 既定。仕様プロファイル、従来と同一出力
Decoder(shelf=True)          # HR-HIGHBAND-SHELF-v1、+2.5 dB
Decoder(shelf=1.2)           # 明示的な線形ゲイン（1.0..4.0）
fast.Decoder(shelf=True)     # C版も同じ引数
```

```c
ambe2_decoder *d = ambe2_create();                          /* 既定、shelf OFF */
ambe2_decoder *s = ambe2_create_shelf(AMBE2_HIGH_BAND_GAIN); /* 変種 */
double g = ambe2_high_band_gain();                           /* 既定ゲイン */
```

`ambe2_create_shelf()` は範囲外・非有限のゲインに `NULL` を返す。Python側は
`InputInvalid` を投げる。`ambe2_reset()` は選択したゲインを保持する。
`ambe2_state` の構造は変えていないので `ambe2_state_size()` も従来どおりで、
既存のDLL ABIと状態の保存・復元に影響しない。

有効時は `meta` に識別子が入る。`profile` は FEC経路の識別子なので変えていない。

```python
meta["render_profile"] == "HR-HIGHBAND-SHELF-v1"
meta["shelf"] == 1.33352143
```

### 変更ファイル

| ファイル | 内容 |
|---|---|
| `ambe2/decoder.py` | `SHELF_PROFILE_ID` / `HIGH_BAND_GAIN` / `SHELF_MAX_GAIN`、`high_band_shelf()`、`shelf_gain()`、`enhance(..., shelf=1.0)`、`Decoder(shelf=False)` |
| `c/ambe2.c` | `high_band_shelf()`、`enhance(..., shelf, ...)`、`ambe2_create_shelf()`、`ambe2_high_band_gain()` |
| `c/ambe2.h` | `AMBE2_HIGH_BAND_GAIN` / `AMBE2_SHELF_MAX_GAIN` と新API宣言 |
| `ambe2/fast.py` | `Decoder(shelf=False)`、DLLとPythonの定数一致検査 |
| `ambe2/__init__.py` | `SHELF_PROFILE_ID` / `HIGH_BAND_GAIN` を公開 |
| `tests/test_high_band_shelf.py` | 新規18件 |

## 5. 検証結果

```
py -3.12 -m unittest discover -s tests -t .
```

2026-10-17の実行: **115件成功**（うち新規18件、7件は未配置の試験データによりskip）。
変更前の97件も全て成功したまま。

実録音1発話（258フレーム）での確認:

| 項目 | 結果 |
|---|---|
| shelf OFF: Python版 == C版 | PCM16完全一致 |
| shelf ON: Python版 == C版 | PCM16完全一致（最大差0 sample） |
| shelf OFF == 変更前の出力 | bit単位で一致 |
| shelf ON の帯域ごとの増分 | ≤2400 Hz: 0.00 dB / 3125–3500 Hz: +2.50 dB |
| 全体RMSの変化 | +0.05 dB |
| 不正ゲインの拒否 | Python版・C版ともに `InputInvalid` |

帯域ごとの増分が定義どおり（2.5 kHz以下は厳密に0、プラトーで+2.50 dB）であることを
実フレームで確認した。

## 6. 未確認・注意点

- **DVSI実機との一致は未確認**（U-014）。本変種の根拠は mbelib-neo のコメントと、
  それが実測差を説明するという事実だけである。公式のPCM oracleは無い。
- 聴取評価は未実施。既定をOFFにしているのはこのため。
  配布アプリの匿名A/B試聴で判定してから既定を変える判断をすること。
- 仕様 §14.4 の方針（mbelibに合わせて式を変えない）に従い、
  `HR-PUBLIC-ALLFRAMES-v1` の定義は変更していない。本シェルフは別IDの描画変種である。
- `pyambelib`（`D:/ai/rtlsdr/std_t98_decoder/pyambelib`）が同梱する mbelib-neo は
  **このシェルフが入る前の旧版**である。比較には配布側 `app/vendor/codec_compare` の
  DLLを使うこと。旧版と比較すると 3000–3500 Hz の差が +0.5〜+1.6 dB にしか見えず、
  原因を見落とす。
- **配布側との同期に注意。** `app/vendor/` は `decode_playback()` の軽量化と
  `PhaseDecoder`（`_ambe2phase.dll`）で元ツリーから分岐している
  （`app/vendor/AMBE_IMPROVEMENTS.md`、`app/vendor/ambe_improvement.patch`）。
  `tools/sync_to_app.py` はそれらを上書きするので、先に `ambe_improvement.patch` を
  元ツリーへ取り込んでから同期すること。本変更をそのまま同期すると配布側の改善が消える。

## 7. 出典

| 内容 | 出典 |
|---|---|
| シェルフの形状とゲイン | mbelib-neo `src/core/mbelib.c:615,631,702`、`src/internal/mbe_adaptive.h:81` |
| DVSI実機に合わせたという主張 | 同 `mbe_adaptive.h:76-82` のコメント（未検証） |
| 低域ロールオフ | 同 `src/core/mbelib.c:650` とその前のコメント |
| 比較に使った mbelib-neo の版 | `app/vendor/codec_compare/manifest.json`（commitとSHA-256を記録） |
| §8 エンハンスの定義 | `AMBE2_DECODER_SPEC.md` §8（S01 Eq105〜111 / Annex A） |
| 実装差の候補一覧 | 同 §7.9.3 |
| 公式出力との一致が未確認である件 | 同 §12.7、`UNRESOLVED.md` U-014 |
| mbelib削除の時期 | `ambe_ai/integration/std_t98_mbelib_cleanup/installation.json` |
