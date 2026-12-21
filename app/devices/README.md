# devices/

機種ごとの設定テンプレート（backend の TOML）です。**機種の既定だけ**を持ち、
個体固有値（周波数校正 `freq_err_offset`、`serial=` など）は持ちません。

GUI ではこれらを元に **New from device…** で個体プロファイル（実運用ファイル）を
作ります。プロファイルは既定で `~/.config/std-t98/profiles/` に保存され、校正などの
個体固有値はそのファイルに入ります（テンプレートは書き換えません）。テンプレートを
端末で直接使うこともできます:
`STD_T98_BACKEND_CONFIG=devices/hackrf.toml python3 std_t98_multi_service_launcher.py`

各ファイルは通常の backend 設定 TOML（`[sdr]` / `[channelizer]` / `[demod]`）です。
全キーの意味は [`../config.example.toml`](../config.example.toml) を参照してください。

## 収録機種

| ファイル | 機種 | driver |
| --- | --- | --- |
| `rtl-sdr.toml` | RTL2832U ドングル | `rtlsdr` |
| `hackrf.toml` | HackRF One / Pro、351 MHz 帯 97ch | `hackrf` |

HackRF テンプレートは 351.03125～351.63125 MHz を 6.25 kHz 間隔で受信します。
周波数順の内部スロット 1～97 を、GUI では 3R / 3T / 3S / 3U の公称チャンネル番号と共に表示します。

## 機種を追加する

1. 近い機種のファイルをコピーし、判別しやすい名前を付けます（例: `hackrf-bench.toml`）。
2. **先頭のコメント行が Device プルダウンの表示名**になります。2 行目以降のコメントは説明として扱われます。
3. `[sdr]` の `driver` は `rtlsdr` か `hackrf` です（この受信機が直接使う2機種。ほかの機種は
   対応していません）。機種で必要な項目（`sample_rate` / `bandwidth` / `lna_gain` など）を設定します。
   つながっている機器は GUI の Detect SDRs で確認できます。
4. **個体固有値は入れない**でください。`freq_err_offset`（周波数校正）は無線機ごとに実測
   する値、`device_args` の `serial=...` は個体選択で、いずれも各自の環境依存です。
   プリセットは機種の既定だけを持ち、これらは利用者が自分のコピーで足します。

`[meta]` などの独自セクションは backend が拒否するため置けません。表示名・説明は
先頭コメントで表現します。
