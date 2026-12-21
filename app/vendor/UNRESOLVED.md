<!-- Copyright (C) 2026 AMBE+2 PC reference codec contributors
SPDX-License-Identifier: GPL-3.0-only
See NOTICE.md for scope and third-party material.
-->

# Unresolved Issues

版0.13、2026-10-06。RESOLVEDは本書の復元プロファイルについて解決。RESOLVED_REFERENCEは出典と導出/明示選択を持つ参照規則が固定済み。confidenceは別記し、公式訂正/製品一致は未検証。PARTIALは前提を限定すると実装できる。OPENは未確定。資料が存在しないと証明したものはない。

版0.13の固定対象について、通常音声の一次式/全数値表と、全eventのPC参照動作契約を定義した。参照選択の根拠と正式標準/製品適合の未確認を別々に管理する。実装時のUNKNOWNを残す旧subsetは、その制限のまま比較用に維持する。

| ID / 優先 | 状態 | 調査結果・現在の不足 | 実装への影響 / 次に必要な証拠 |
|---|---|---|---|
| U-001 / P0(DCR) | PARTIAL / 一般profile OPEN | S48の抽出済み72bitは本書DIBIT36/G/PNに一致、添付49bitとの固定転置を同定。RF→TCH全処理・正式mode・メーカー/全DCRでの量子化/合成一致は未確認 | 当該captureのbit境界は§2.1/TEST_PLAN §7.8で固定。一般化には正規T98音声章またはメーカーmode/bit仕様が必要 |
| U-002 / P0(DIBIT36) | RESOLVED | S28 Annex H p.41/PDF52はsymbol34 Bit1=c0(6)。S01との差はこのcellのみ。全72 bitが1回ずつ出現 | S28表を採用。2014年版の公式corrigendumを発見したという意味ではない |
| U-003 / P0(pitch) | RESOLVED_REFERENCE | Fをcycles/sample、ω=2πFと固定。S02 col.11 Eq1で全120行が元indexに戻り、S28範囲/S29角周波数定義と整合。DERIVED_RULE / INFERRED | コーディング時の単位選択は不要。見出しの正式訂正と製品PCM一致はUNVERIFIED |
| U-004 / P0(mixed VUV) | PARTIAL | Bはencoder metric区間の逆式でdecoderの明示定義ではない。§6.4で公開nominal500Hz geometryを明示採用しj=floor16lfをreference固定。99104 V/UV決定を再現可能にした。欠落lの正式訂正は未取得 | HR-PUBLIC-500HZ-v1は全通常b1を展開可能、INFERRED / SPEC_DECISION。従来strict subsetは変更しない。TIA正式意味/製品一致は独立観測・訂正根拠が必要 |
| U-005 / P0(VUV table) | RESOLVED | S01 Annex M/S28 Annex Bの32×8値が全行一致。標準FF/E0/E0を採用、特許FE/C0/80に置換しない | 本書tableは固定。歴史的理由や全DVSI製品/DCRの採用はUNKNOWN |
| U-006 / P0(PRBA) | RESOLVED | S28 §4.4.2 Eq27 p.10/PDF21の総和m=1..8を画像確認 | S28の明記式を採用できる |
| U-007 / P0(HOC) | RESOLVED_REFERENCE | S28 §4.3.2はH[i,j]=C[i,j+2]、§4.4は逆操作を指定。S02 col.14..15は先頭2係数分離/HOC4要素/超過0を明記。C1/C2保持、C3..6=H1..4、C7以降0を固定 | DERIVED_RULE / INFERRED。literal式のH0/C2衝突を実行しない。公式訂正と製品中間vectorはUNVERIFIED |
| U-008 / P0(UV synth) | RESOLVED | S29 Eq119/120はceil(a)≤abs(m)<ceil(b)、Eq125は正指数/m総和/1/256。S28が参照する合成定義 | S29を採用。PDF画像で確認、適用区間と正規化区間は一致 |
| U-009 / P0(phase) | RESOLVED | S29 Eq136 p.61/PDF77は二次項l(ωcur−ωprev)n²/(2N) | S29を採用。一定pitchで二次項0、端点位相恒等式を検査可能 |
| U-010 / P0(error) | RESOLVED_REFERENCE(§12.6) / 標準接続UNVERIFIED | HR-PUBLIC-E4ZERO-v1はS49の明示ε4役0/τ初期20480をTHIRD_PARTY_ONLYで選択し、一次VM/τ式に接続。全15 valid quality/初回T5/UV・mixedの有限VM分岐を固定 | §12.6を明示すれば正常VOICE/SILENCEのR≤.096で判断不要。旧profileの制限は維持。正式HR接続/全特殊復帰/製品適合はこの参照確定と別 |
| U-011 / P1(numeric) | PARTIAL | §8.1でclean/doubleのM>0/強調分母>0/Λとexp上界/OLA分母≥0.5を導出。LCG10625 frame位置の隣接2 bin energy全検査で0なし | 正常域は実装可。自由state/別RNG/float32/tone-mute後は保証外。独自epsilon/clippingを標準扱いしない |
| U-012 / P1(state/FEC) | RESOLVED_REFERENCE(§12.7) / 正式state UNVERIFIED | 保存モデルの再合成、一次mute条件、全state保持/更新表、missingの非観測R保持、独立J48 comfort seed1、復帰をHR-PUBLIC-ALLFRAMES-v1で固定。S49のR上書き/reset/high-R継続は採らない | 新profileでは実装判断なし。未指定自由度は参照選択であり、TIA/DVSIの正式state/seedを取得した意味ではない。旧subsetは制限維持 |
| U-013 / P1(tone) | RESOLVED_REFERENCE(§12.7) / 正式scale等 UNVERIFIED | marker/AD/ID/一次相対比/周波数と、nominal16bit anchor/half dual/phase32000/ID1優先/復帰状態を明示固定。ID255はnonmuted rendererで全0。S49のID255反復/線形ADを採らない | 参照tone/復帰は実装可能。anchor/配分/phase/tieは出典付き選択、正式機器値や標準投票の確認とは別。Rによるglobal muteの優先も契約に明記 |
| U-014 / P0(validation) | PARTIAL | S48/S49でadapter/品質意味を同定。既存DLLの72/T49+報告quality両経路からref全57600sample一致。正規機器PCMは別にないとのユーザー回答 | 第三者referenceは再現可能。独立実装とのPCM比較は未実施。ユーザー指定どおり参考使用を継続し、実機待ちを停止条件にしない。公式/DVSI/全DCR適合は別判定 |
| U-015 / P2(legal) | OPEN | 2026-10-09追補: S02のActive/調整後2028-05-20表示と公報1876日調整を照合。S20のA02拒絶査定（効力日2010-07-02、イベント日付07-05）を確認、Pending表示との不整合を記録。公的登録簿の網羅照合未実施 | SOURCES §2.1。USPTOの現在のstatus/PTA再決定/disclaimer/年金、JPO査定原本・理由・送達/審判/確定/後続出願、国別familyと必要なclaim chart |
| U-016 / P2(port) | OPEN | ESP32-S3実装・RAM/stack/cycles/float誤差の実測なし。doubleの保守的exp上界はfloat32域を超え得る | 独立実装後に精度/境界/map/高水位/cycleを測定。現時点で20ms保証しない |

### 2026-10-09追補: 米国の期限調整と日本の拒絶査定

[SOURCES §2.1](SOURCES.md#21-s02米国の調整後期限とs20日本の拒絶査定2026-10-09確認)に確認日・出典・日付の区別・取得できなかった公式記録を記録した。S02公報の1876日調整と期限表示は整合する。S20の拒絶査定記録は観察済みだが、審判有無や拒絶の確定は未確認。U-015はOPENを維持し、国別の記録から包括的な権利消滅/非侵害を断定しない。技術profile版0.13の実行規則は変更しない (DEC-140/141)。

### 2026-10-06追補: 既存対応データを優先する

S47の公開入口からcodecbit対は未取得。ユーザー報告EV-USER-001は保存先受領後にS48として実読した。版0.11では当該captureのadapterを解消し、U-001/014をPARTIALへ進めた。refはREADMEによればmbelib由来のTHIRD_PARTY_ONLY。通常speechの比較対象は具体化したが、全error/tone/stateの新規確定規則は増やしていない (DEC-116..123)。

### 版0.11で次に検証すること

先頭352frameを通常speechの比較対象に固定する。全fieldを本書INFO49へ正規化し、calibration0..127/validation128..351、stateは先頭から継続する。VOICE内151 mixedのうち149frameはmapping比較に識別力があり、pitch69種・HOC各field全indexを含む。出力比較自体は独立実装着手後の作業で、現段階はinput/table/fec算術と音声ファイル監査まで実施した。

末尾8frameは規格距離と第三者の誤り報告が異なるため別caseにする。S49から第三者countの意味が解け、S48の360件を全再現した。352..355は本書valid/allVでε4差が出ず、356..359はstrict invalidで、正常voiceのgolden vectorにしない。JSON soft blocksも尾部でrawと異なる。正規機器PCMは別にないとの回答を受け、mbelib-neoを実装参考として継続使用する。tone/erasure/LOST/CNI/対照復帰列は現captureにないので、特殊規則には追加の判別caseが必要。

S49はε4役=0/τ初期20480を明示しており、U-010の実装候補をTHIRD_PARTY_ONLYとして参考にできる。sourceのsilence/初期state/window/PCM変換などには一次規則との差があるので、実用referenceの選択と標準の正式解決を分ける。既存DLLでref全PCMを再現したことを、独立実装の完成とは扱わない。

### 版0.12: 固定対象の参照域を拡張

対象を3600×2450、72/49bit、20ms、8kHz mono PCMに固定した。§12.6 HR-PUBLIC-E4ZERO-v1は、全通常b1/15 valid qualityを扱い、初回T5とVM候補不一致で止まる条件を解消する。U-010はこのprofileの参照規則について確定したが、2選択の出典はTHIRD_PARTY_ONLYで正式標準接続は未確認。missing/quality-invalid/mute/toneは引き続きU-012/013を要する。

追加tone実測で、AD80→100の相対peakがmbelib-neoで約1.25倍、一次式では約5.14倍と判明した。2対2コピーは当該caseでID1側を採る。一次に反するtone振幅やerasure/mute処理をそのまま移植して全仕様を完成したことにはしない。次は全stateの更新/保持/reset表を、一次事実・第三者参考・参照選択の根拠ごとに作る (DEC-128..131)。

### 版0.13: 全eventの参照動作を定義

HR-PUBLIC-ALLFRAMES-v1 (§12.7/12.8) はVOICE/SILENCE/REPEAT/MUTED/TONE/ZERO_TONEと明示20ms欠落について、出力/全state更新/復帰を定義した。U-012/013はこのPC参照契約に限って確定し、accepted branchにUNKNOWNを残さない。未記載自由度を標準事実で埋めたのではなく、出典/導出/参照選択とrule IDを分離した。

公式のε4接続/τ初期、全PLC/tone state、comfort seed、tone絶対scale/dual/phase/コピー投票は引き続きUNVERIFIED。これらの正式意味/製品互換性と、参照契約の一意性を同じ状態欄にしない。既存DLLの再実行/特殊state実測は第三者比較であり、独立decoderの全branch/PCM適合は未実施。U-014の次の作業は新referenceの独立実装検査である。

残る実装前のUNKNOWNは、別variant/全DCR transportの対象外事項、公式互換性の証拠、移植性能などである。新profileで必要な実行パラメータ/規則は固定済み。構造/数値errorのno-commitも契約として定義した。元の6成果物にdecoderコードは追加していない (DEC-132..139)。

## UNRESOLVED_TABLE

標準Half-RateのPITCH、VUV、GAIN、PRBA24/58、HOC1..4、BLOCKS、wR/wSは数値取得済み。2009/2014のPITCH/VUV/BLOCKS/GAIN/PRBA/HOCは全行一致。interleaveはS28から有効な表を確定した。

| table ID | 状態 | 不足 |
|---|---|---|
| DCR_PROFILE_TABLES | UNRESOLVED_TABLE / UNKNOWN | 標準表との同一性、追加/差分表の有無。存在を断定しない |
| DCR_CHANNEL_TO_CODEC | UNRESOLVED_TABLE / UNKNOWN | 具体的TCH/codec bit、追加scrambling/interleave/FEC対象 |
| HALF_RATE_MIXED_VOICING_MAP | PARTIAL | U-004。M500 referenceの列規則は固定、TIA正式訂正/製品同定はUNVERIFIED |
| HALF_RATE_SMOOTHING_RULES | RESOLVED_REFERENCE / 正式接続UNVERIFIED | E4ZERO/ALLFRAMESでは役割0/初期τ/全eventを固定。正式なHR対応/製品一致は未確認 |

## 残りを閉じる順序

U-004については、§6.4/12.5の資料導出referenceを明示選択すれば通常b1を全て実装できる状態へ進めた。encoder metricの逆式Bをdecoderの明示仕様とする根拠はない。ただしM500 referenceをTIAの公式訂正と呼ばない。今後の同定にはTEST_PLAN §3.1/3.2の4入力と§3.3のreference中間値を使い、機器/profileを固定した独立観測を行う。strict subsetを暗黙にM500へ変更しない。

版0.13の参照契約ではU-010/012/013の実行規則を固定した。次はU-014の独立実装検証、正式意味/製品適合の証拠取得。DCRを直接入力する場合は同時にU-001を閉じる。正規DVSIハードウェア測定は非公開SDK/sourceを読む作業とは別である。観測証拠と標準規定を区別する。

引き続き必要な資料はTIA-102.BABGのadditional contentと、S37で保存したと説明されるcodec前後の中間ファイル。今回TIA未ログイン検索UIも確認したが、BABG本文の公開リンクは取得できなかった。S40のrepeat/quantizer説明は既存契約を補強するが全stateは埋めず、S41の品質比較音声もbit対データではない。公開processed audioの入口だけではbit対データを取得したことにならない。連絡先への送信、購入、機器測定は今回行っていない。

追加調査で印刷疑義を解消できたことと、全製品への相互運用が証明されたことを区別する。将来の実装では§12.1を最初の検証経路に使えるが、一般decoder完成を宣言しない。

版0.6のS42は旧Half-Rate量子化を引用するが時間点選択/補間を持つ別表現であり、U-004の訂正根拠を取得できなかった。§12.4でraw uniformからsmoothed mixed vbarを生成できる場合があっても、raw mixed b1の列割当の空白は埋まらない。U-010の未確定区間を潰すには、Half-Rate ε4の正式対応または同一profileでの分岐/parameter観測が必要である。

版0.7ではS03の公開host仕様/errataから独立測定の具体条件を定義し、S27/S43も追加照合した。coreの新規解決件数は増えていない。実機の入出力対取得とCHAND adapter校正が次の検証条件であり、資料検索と未送信packetの算術一致を実測済みへ読み替えない。特に旧releaseの初期化順とpacket mode停止は、誤ったstate推定を避けるために記録する。

版0.8はhostのSAMPLES03/channel0 no dataのreference選択を複数公式定義/具体例から補強した。矛盾するsummary/proseは記録を維持し、メーカー正式errataや実機受理とは区別する。S45の例は16宣言対掲載14byteで未解決。S46のRC/Frame Analyzerも任意のMBE parameter観測を保証しない。原本公開資料の追加照合で任意speech coreを完成できたという結果ではない。

版0.9はtone分類の従来説明の誤りを訂正し、marker優先の構造分類を全32768組で検算した。toneの通常voice表を無視する明示規定を採用するため、診断b0=120..125のtoneをerasure/silenceへ流さない。構文を確定してもtone PCM/復帰stateのU-013とU-012、独立適合U-014は残る。

版0.10は、参照実装規則の固定と製品適合を同じ停止条件にしていた調査方法を修正した。元の依頼は合理的なINFERREDを許すため、一次記述に基づくgeometryをprofileへ明示して通常音声の実装判断をなくした。根拠のないε4/τ/missing品質/tone dual配分・全復帰stateは補っていない。残件を解決する証拠は対応する一次定義か、正規に取得した同一profileのbit/parameter/PCM対であり、出典数や自己生成vectorの追加だけでは代替できない。

U-010には、INFO49 `08 f0 00 00 08 00 00` をclean→T5とする具体的反例を追加した。ε4候補でV={3}とV={1,2,3,4}が分かれる (本書§8.3/TEST_PLAN §4.5)。raw uniformなのでU-004の同定とは独立であり、実装上の自由な丸めやRNG選択で解決できる差ではない。ここを単にε4=0で「完了」と書き換えない。
