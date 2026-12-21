# ソフト品質付きT49の単一フレーム復号

`library_decode_soft_info` が既存C復号器のFECを借りてソフト符号を検証する。C0/C1が有効符号で、非保護C2/C3が受信ビットと同じ場合にのみソフト符号を採用する。既存のS28 Annex Hインターリーブのword所属を使ってビット距離を数え、e0上限4・e1上限3・e0=4でfailureを適用する。合成用符号表・係数は追加しない。

無効なソフト符号ではsoft_rejectsを1増やし、hard品質付き復号へ一度だけ戻る。正常なsoft品質と秘話解除後T49は品質モードで既存C復号器に渡す。入力・数値エラー時の欠落入力とinput_errors更新、PCMと最終メタデータの所有を維持する。Cに入った後の失敗を同じ状態で再試行しない。

製品の `IndependentAmbe.decode_info` のsoft入力をCに接続した。通常ソフト生入力用の `library_decode_soft_frame` も作成・検証したが、速度比較で有効softの生入力は従来経路が速かったため `decode_raw` は変更しない。C APIの生入力は、strict softのNumericInvalidを欠落へ置換せず専用ステータスで返す。旧DLL・カスタム処理・長さ不正は参照経路を維持する。

2026-12-03検証: 実C参照合成/位相再生成と高域補正on/offで混合480フレームを比較。正しいソフト符号、非保護ビット不一致、ランダムな不正soft、複数の受信ビット誤りを含め、PCM、action、メタデータ、全公開復号器状態、棄却/入力エラー数が完全一致。同梱Pythonでも通常終了。関連pytest186件成功・1件スキップ、ネイティブCTest5件成功。

同梱Python、固定符号の品質評価+decode_infoを1200回、交互順・ウォームアップ後6試行で比較。採用softは89.811→29.415 ms、棄却softは99.245→28.925 msの中央値。IO・AGC・UI・デバイス遅延を含まない。参照はno-op native hookでPython経路を選択。測定結果は `D:/ai/ambe_ai/tmp/soft_frame_native_20261203_v1/benchmark.json`。

UI変更・受信停止なし。ハッシュ名DLLは次回プロセス起動時に適用する。SACCH識別・鍵/PN生成・受信側FECレポートなどにはPythonが残る。
