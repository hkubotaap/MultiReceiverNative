# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""The 音声・録音設定 options without Qt: labels, tooltips, ranges and defaults.

app/audio_controls.py (Qt) and the native window (through core/ui/controller.py)
show the same options and write the same audio_settings.json keys. The texts were
taken verbatim from the Qt window; tests/test_audio_options.py keeps them equal.
"""
from collections import namedtuple

from core.audio.listening_enhance import AGC_SPEEDS, LISTEN_RANGES, OFF_AT_MAXIMUM, clean_speed, clean_value
from app.call_notifier import DEFAULT_COOLDOWN_SEC, parse_csm_list, parse_user_codes
from core.audio.recordings import (DEFAULT_CRC_MIN_PERCENT, DEFAULT_MAX_PLAYBACK_CHANNELS, DEFAULT_MAX_RECORDINGS,
                                   DEFAULT_MIN_RECORDING_SECONDS, DEFAULT_PLAYBACK_BUFFER_FRAMES,
                                   DEFAULT_PRIORITY_DUCK_PERCENT, DEFAULT_RECORD_CRC_MIN_PERCENT,
                                   MAX_MIN_RECORDING_SECONDS, MAX_PLAYBACK_BUFFER_FRAMES, maximum_playback_channels,
                                   maximum_recordings, minimum_recording_seconds, playback_buffer_frames,
                                   priority_duck_percent, recording_crc_percent)

# (settings key, check box label) in the order of the 音声・録音 tab.
CHECKS = (
    ('voice_output', '受信音声を再生'),
    ('speaker_agc', '音量を一定に保つ'),
    ('ralcwi_decode', 'RALCWI音声をデコード・録音（研究版・実機評価保留）'),
    ('ralcwi_fec', 'RALCWI：1〜2ビットの誤りを直す'),
    ('ralcwi_soft_fec', 'RALCWI：軟判定で3ビット以上の誤りも直す（試験中）'),
    ('ralcwi_short_conceal', 'RALCWI：欠落は80msだけ補い、その先は無音'),
    ('noise_suppression', 'ノイズ抑制（復号品質が低い音声を消音）'),
    ('crc_concealment', 'CRC / FECエラーを直前の音声で補間'),
    ('fill_lost_frames', '受信できなかったフレームを埋めて音切れを抑える'),
    ('secret_live_buffer', '秘話にも再生バッファと欠落補間を使う（試験中）'),
    ('rich_undefined_as_voice', 'RICHのモードが規格外のフレームも音声として再生（試験中）'),
    ('hq_resampler', '高品質リサンプリング'),
    ('ambe_high_band_shelf', 'AMBE高域補正（最大+2.5dB・既定ON）'),
    ('soft_voice_fec', '音声の誤り訂正に軟判定を使う'),
    ('pitch_plc', '音切れの補間を声の周期で行う'),
    ('flywheel_recovery', '同期語を取りこぼしたフレームも再生する'),
    ('ai_denoise', 'AI雑音除去（DeepFilterNet3・試験中）'),
    ('recording', 'チャンネル別の生音声・WAVを自動保存'),
    ('record_frame_bits', 'SW・RICH・SACCHも保存（フレーム解析用）'),
    ('ralcwi_synth', 'RALCWI試験合成で鳴らして録音（音色は推定・試験中）'),
    ('ralcwi_pitch_preview', 'RALCWI音程確認（試験・会話の復号は未対応）'),
)
CHECK_TIPS = {
    'ralcwi_decode': 'RALCWIを自動識別し、本体の研究版デコーダーで再生・WAV保存します。既定はオン。\n'
                     '符号表を更新しながら使う実装です。音色・励振には未解明部分があり、実機音による評価は保留中です。\n'
                     '秘話・識別待ち・未対応の音声/データ混在は消音します。\n'
                     '音声は約80ms先読みします。符号表の更新と録音設定の変更は次の通話から反映します。\n'
                     'オンのときはPCの復号音を再生します。無線機入力が選択されていれば、その音は別録音に残します。',
    'ralcwi_soft_fec': '「1〜2ビットの誤りを直す」に、受信の確からしさ（軟判定）を使う処理を足します（試験中・既定オフ）。\n'
                       '検査の掛かるビットのうち確からしさの低い8ビットの反転を組み合わせて試し、検査が成立する候補のうち\n'
                       '反転したビットの確からしさが最も小さいものを採ります。3ビット以上の誤りも直せることがあります。\n'
                       '軟判定の値はこの版以降の受信・録音にだけあります（それより前の録音は従来の訂正のまま）。',
    'ralcwi_fec': '研究版デコーダーで、符号表の検査に1〜2ビットだけ合わないパケットを、検査から誤りの位置を求めて\n'
                  '直してから鳴らします（既定オン）。直せないパケットは従来どおり補います。\n'
                  '検査の掛からない残り96ビットの誤りは、オンでもオフでも見つけられません。\n'
                  '受信中・録音・記録確認の再生に、次の通話から反映します。',
    'ralcwi_short_conceal': '受信できなかった・検査に通らないパケットを、直前の音で1パケット（80ms）だけ補い、\n'
                            'その先は無音にします（既定オン）。従来は最大6パケット（480ms）同じ音を繰り返すため、\n'
                            '取りこぼしが散らばると「てててて」とどもって聞こえました。オンでは途切れて聞こえます。\n'
                            '受信中・録音・記録確認の再生に、次の通話から反映します。',
    'ralcwi_synth': '本体のRALCWIデコードをオフにしたときの従来方式との比較用です。\n'
                    'RALCWIの通話を、研究中の試験合成で鳴らし、WAVにも録音します（_live.wav）。\n'
                    '音程・音量・有声/無声はビットから、音色はベンチで測った表から作る推定の音で、\n'
                    '無線機の音とは違います。会話音声の正式な復号ではありません。\n'
                    '受信できなかったフレームは直前の音で6フレームまで埋めます。音は約80ms遅れます。\n'
                    '「無線機が鳴らした音を録る」で入力を選んだチャンネルでは無線機の音を鳴らし、試験合成は録音だけします。（試験中）',
    'ralcwi_pitch_preview': 'RALCWIの観測済みの音程だけを近似音で確認します。会話音声の復号ではありません。\n'
                            '受信品質が成立しない区間、未観測の音程、秘話は消音し、理由を受信状態に表示します。',
    'ambe_high_band_shelf': '2.5〜3.8kHzの高域を補正し、3.0〜3.6kHzを最大+2.5dB強めます。\n'
                            '位相再構成版のまま切り替えられます。聞き取りやすさを比べて選んでください。\n'
                            '既定はオン。受信中の再生・秘話再生・以降のWAV録音に反映します。',
    'voice_output': '受信した音声をスピーカーから出します。オフでも受信・録音・通知は続きます。',
    'speaker_agc': '声の大小をならして、聞きやすい音量に自動でそろえます。',
    'noise_suppression': '秘話の鍵が合っていないと判断した音声（ザーという雑音）を消音します。\n'
                         '電波が悪いときの消音は「再生する音声有効率」で設定します。',
    'crc_concealment': '誤りのある音声の区切り（20ms）を、直前の正常な音声でなめらかに埋めます。\n'
                       'オフにすると、誤りの部分が無音になり、プツプツと途切れて聞こえます。',
    'hq_resampler': '再生用の 8kHz→48kHz 変換を、直線補間から高品質フィルタ（FIR）に切り替えます。\n'
                    '直線補間で出ていた 4〜8kHz のシャリシャリした折り返し音を除き、3kHz 付近の\n'
                    '高音の減衰（約4dB）もなくします。遅延は約2msです。録音（WAV）は変わりません。\n'
                    '受信中にも反映します。',
    'soft_voice_fec': '音声（AMBE）の誤り訂正で、受信したシンボルの確からしさ（軟判定）も使います。\n'
                      '0/1に丸めてから直す従来の方法より、弱い電波で声のパラメータを正しく直せる率が\n'
                      '上がります。直しきれない区切りは誤りとして扱い、補間します。録音（.t98raw）は\n'
                      '従来どおり受信したままのビットです。受信中にも反映します。',
    'pitch_plc': '受信できなかったフレームや誤りのある区切りを、直前の声の基本周期をくり返して埋めます。\n'
                 '20msごとの区切りをくり返す従来の補間で出ていた「ブー」という50Hzのうなりが出ません。\n'
                 '40ms はそのままの音量、その後80msで消えます。音声が戻るときは5msでなめらかにつなぎます。\n'
                 '「CRC / FECエラーを直前の音声で補間」がオンのときだけ働きます。受信中にも反映します。',
    'flywheel_recovery': '通話中に同期語を検出できなかったフレームも、来るはずの位置から取り出し、\n'
                         '通話識別のパリティと制御情報のCRCが両方正しいときに再生します。\n'
                         '取りこぼしによる音切れが減ります。受信中にも反映します。',
    'ai_denoise': 'スピーカーに出す音から、AI（DeepFilterNet3）で背景の雑音（エンジン音・風・ザー音）を除きます。\n'
                  '声のこもりやAMBE特有の響きは直りません。遅れが約40ms増え、再生中はCPUを1コアの約25%使います。\n'
                  '録音（WAV・.t98raw）は変わりません。受信中にも反映します。（試験中）',
    'recording': '通話ごとに、生音声（鍵を変えて聞き直せる .t98raw）、CRC情報、WAVを自動で保存します。',
    'record_frame_bits': '録音対象の通話フレームに、SW・RICH・SACCHを含む全384ビットも保存します。\n'
                         '復調直後の元ビットと、デホワイトニング後の解析用ビットを edu に追加保存します。\n'
                         'フレーム解析で、HEX・ビット列・各項目の解説を確認できます。保存容量は増えます。\n'
                         '自動録音がオンのときに有効です。変更は次の通話の録音から反映します。',
    'fill_lost_frames': '同期を検出できずに失われたフレーム（1つ80ms）を、同じ長さの補間音で埋めて再生します。\n'
                        '詰めて再生すると再生用のバッファが尽き、ためなおす間の長い音切れになります。\n'
                        '補間音は直前の音声を短くフェードアウトし、その後は無音です（「CRC / FECエラーを\n'
                        '直前の音声で補間」がオフなら無音）。リアルタイム再生だけが対象で、録音は変わりません。\n'
                        '受信中にも反映します。',
    'rich_undefined_as_voice': 'RICHのモード(M)は0〜3だけが定義されています。4〜7はビット誤りがパリティを\n'
                               'すり抜けたもので、今はデータ扱いで80msまるごと無音になります。\n'
                               'オンにすると、パリティ不良と同じく音声として復号します（強い局の一瞬の途切れ対策）。',
    'secret_live_buffer': '秘話の通話は鍵が分かると最初から再生し直し、その後は届いたバーストをすぐ鳴らします。\n'
                          'オンにすると、平文と同じく「再生バッファ」の数だけためてから鳴らし、受信できなかった\n'
                          'フレームも補間音で埋めます（「受信できなかったフレームを埋めて…」がオンのとき）。\n'
                          '途切れが減る代わりに、秘話の音声が平文と同じだけ遅れて聞こえます。受信中にも反映します。',
}
# Checks that stay off until the user turns them on.
OPT_IN_CHECKS = {'ralcwi_soft_fec', 'ai_denoise', 'ralcwi_pitch_preview', 'ralcwi_synth', 'record_frame_bits', 'rich_undefined_as_voice', 'secret_live_buffer'}

Field = namedtuple('Field', 'name label minimum maximum step decimals suffix special tab tip')
FIELDS = (
    Field('playback_quality_min_percent', '再生する音声有効率', 0, 100, 1, 0, ' %', '0 %（閾値無効）', 'audio',
          '直近100音声ブロック（音声・欠落枠2秒分）のうち、割当てと音声FECを確認できた有効ブロックの割合です。\n'
          '欠落・FEC信頼不可・割当不明を有効と数えず、正常なデータ枠は分母から除きます。\n'
          '受信5フレーム以降、この割合が指定値未満なら消音。0%でこの閾値を無効化します。\n'
          'SACCH CRCの成功率とは別の値です。キー待ちの消音は継続します。'),
    Field('playback_buffer_frames', '再生前にためるフレーム数', 1, MAX_PLAYBACK_BUFFER_FRAMES, 1, 0, ' フレーム', '', 'audio',
          'リアルタイム再生で、chごとにこの数の音声フレーム（1フレーム80ms）をためてから再生を始めます。\n'
          '途中で途切れて追い付いた場合も、再びためてから再開します。\n'
          '増やすと音切れが減り、その分ライブ音声が遅れます（最大16 = 約1.3秒）。録音には影響しません。\n'
          '秘話は「秘話にも再生バッファと欠落補間を使う」がオンのときだけ対象です。\n'
          '受信中にも反映し、次に再生を始めるときから適用します。'),
    Field('max_playback_channels', '同時に再生するch数の上限', 0, 97, 1, 0, ' ch', '制限なし', 'audio',
          '同時に再生するチャンネル数の上限。再生中の通話は最後まで再生し、上限に達した時に\n'
          '始まった通話はその通話が終わるまで再生しません（途中から鳴り始めることはありません）。\n'
          '優先チャンネルは上限に関係なく追加で再生し、上限の数にも含めません。\n'
          '聞かない・ソロで止めているチャンネルは数えません。受信・録音・通知には影響しません。\n'
          '受信中にも反映します。'),
    Field('min_recording_seconds', '最短録音時間', 0, MAX_MIN_RECORDING_SECONDS, 0.1, 1, ' 秒', '0.0 秒（制限なし）', 'audio',
          '指定時間以上の交信だけ保存します。終了待ちの2秒は含みません。変更は次の録音から反映します。'),
    Field('record_crc_min_percent', '録音するCRC成功率', 0, 100, 1, 0, ' %', '0 %（制限なし）', 'audio',
          '通話全体のCRC成功率がこの値以上の通話だけ保存します。未満の通話は raw / rec / edu をすべて破棄します。変更は次の録音から反映します。'),
    Field('max_recordings', '同時録音数の上限', 0, 97, 1, 0, ' ch', '制限なし', 'audio',
          '同時に録音するチャンネル数の上限。録音中の通話は継続し、上限に達した時に始まった通話は録音を見送ります。受信・再生には影響しません。'),
    Field('agc_target_db', '揃える音量', -40, -6, 1, 0, ' dB', '', 'listen',
          '「音量を一定に保つ」が声を合わせる目標の大きさです（デジタル最大を0 dBとした値）。\n'
          '大きいほどよく聞こえますが、強い声は余裕が少なくなります。標準は -18 dB です。受信中にも反映します。'),
    Field('agc_max_boost_db', '最大の持ち上げ', 0, 30, 1, 0, ' dB', '', 'listen',
          '小さな声を持ち上げる量の上限です。大きくすると遠い局が聞きやすくなる代わりに、雑音も持ち上がります。\n'
          '標準は +21 dB です。受信中にも反映します。'),
    Field('agc_floor_db', '声と判定する下限', -70, -20, 1, 0, ' dB', '', 'listen',
          'これより小さい音は声とみなさず、音量合わせの対象にしません。雑音で音量が暴れるときは上げてください。\n'
          '標準は -40 dB です。受信中にも反映します。'),
    Field('listen_gain_db', '固定ゲイン', -12, 24, 1, 0, ' dB', '', 'listen',
          '音量を合わせた後に、常に一定量を足し引きします。スピーカー再生だけが対象で、録音は変わりません。\n'
          '上げすぎて音が割れるときは自動で抑えます。受信中にも反映します。'),
    Field('listen_noise_percent', 'ノイズ除去', 0, 100, 1, 0, ' %', 'オフ', 'listen',
          'ザーという定常的な雑音を、声の少ない周波数ごとに下げます。強くすると声がこもり、水の中のような\n'
          '響きが出ます。スピーカー再生だけが対象で、録音は変わりません。'),
    Field('listen_low_cut_hz', '低音カット', 0, 800, 10, 0, ' Hz', 'オフ', 'listen',
          'この周波数より低い音（こもり・低い雑音）を減らします。'),
    Field('listen_high_cut_hz', '高音カット', 1500, 4000, 100, 0, ' Hz', '', 'listen',
          'この周波数より高い音（シャーという音）を減らします。右端（4000 Hz）はオフです。'),
    Field('listen_clarity_db', '声の明瞭さ', 0, 12, 1, 0, ' dB', 'オフ', 'listen',
          '2〜3 kHz を持ち上げて、言葉の子音をはっきりさせます。'),
    Field('listen_compression', '強弱の圧縮', 0, 100, 1, 0, '', 'オフ', 'listen',
          '話の中の小さい音を持ち上げ、大きい音を少し下げて、声の大小の差を縮めます。'),
    Field('priority_duck_percent', '優先CH通話中の他CH音量', 0, 100, 1, 0, ' %', '0 %（消音）', 'channels',
          '優先チャンネルの音声が出ている間（と途切れてから1.5秒）、他のチャンネルをこの音量にします。'),
    Field('notify_cooldown_seconds', '同じ相手の再通知まで', 0, 3600, 1, 0, ' 秒', '0 秒（毎回通知）', 'notify',
          '同じチャンネル・同じ相手の通話は、この時間内なら再通知しません。'),
    Field('health_freq_hz', '周波数のずれ', 0, 5000, 100, 0, ' Hz 以上', '通知しない', 'notify',
          '補正後に残る周波数のずれ（2局以上で推定）がこの値以上のまま2分続いたら知らせます。'),
    Field('health_quiet_minutes', '交信が途絶えたまま', 0, 1440, 1, 0, ' 分', '通知しない', 'notify',
          '受信中、どのchでもこの時間交信がなければ知らせます（アンテナ外れなどの疑い）。\n'
          '夜間など交信の少ない時間帯がある場合は長めにしてください。'),
)
FIELDS_BY_NAME = {field.name: field for field in FIELDS}

NOTIFY_DESKTOP = ('デスクトップ通知（Windows の通知）', '指定した局やチャンネルで通話が始まったら、Windowsの通知で知らせます。')
NOTIFY_SOUND = ('通知音を鳴らす', '通知と一緒に音を鳴らします。')
NOTIFY_SOUNDS = (('information', '情報（従来の通知音）'), ('default', 'Windows標準'),
                 ('warning', '警告'), ('error', 'エラー'), ('question', '問い合わせ'),
                 ('custom', 'WAVファイル'))
DEFAULT_NOTIFY_SOUND = 'information'
# Notice kinds with their own sound. 'call' is the original single setting (notify_sound_kind / _file);
# the others are saved as notify_sound_kind_<id> / notify_sound_file_<id> and fall back to 'call' when unset.
NOTIFY_CATEGORIES = (('call', '通話開始'), ('health', 'RF受信の異常・復帰'), ('quality', '受信品質'),
                     ('perf', '処理落ち'), ('stopped', '受信停止'))
INHERIT_NOTIFY_SOUND = 'inherit'
NOTIFY_INHERIT_LABEL = '通話開始と同じ'
NOTIFY_CSMS = ('通知する CSM', '例: 200100002, 200512345', 'この CSM の局が話し始めたら、どのチャンネルでも通知します。カンマ・空白区切り。')
NOTIFY_USER_CODES = ('通知するユーザーコード', '例: 12, 34',
                     'CRC・パリティが正常な SACCH のユーザーコードと照合します。カンマ・空白区切り。')
HEALTH_STALL = ('RF受信が止まったとき・戻ったとき（SDRの抜け・IQ停止）', 'RF受信処理から5秒以上状態が届かないと知らせます。受信プロセスが終了したときは常に知らせます。')
CHANNEL_TABLE_TIP = 'Ctrl / Shift+クリックで複数選択し、選択中の行のチェックを切り替えるか右クリックすると、まとめて設定できます。周波数で保存するため、中心周波数を変えても同じ周波数に適用します。受信中にも反映します。チャンネル履歴の列を右クリックしても設定できます。'
FOLDER_TIP = '録音（生音声・WAV・CRC情報）の保存先フォルダを変更します。'
FRAME_ANALYSIS_TIP = '保存先の録音フレームを開き、SW・RICH・SACCH・TCHのビットと解説を確認します。'
ROLE_TIPS = {'exclude': '再生・録音・秘話鍵探索を行いません。',
             'mute': '再生だけを止めます。受信・録音・秘話鍵探索・通知は続けます。',
             'solo': 'ソロに指定したチャンネルだけを再生します（録音は全チャンネル継続）。',
             'priority': '優先チャンネルの通話中は、他のチャンネルの音量を下げます。',
             'notify': 'このチャンネルで通話が始まったら通知します（「通知」タブの設定に従います）。'}


def _sound_keys(category):
    if category not in dict(NOTIFY_CATEGORIES):
        raise ValueError('通知の種類が不正です。')
    return ('notify_sound_kind', 'notify_sound_file') if category == 'call' else \
        (f'notify_sound_kind_{category}', f'notify_sound_file_{category}')


def notification_sound(values, category='call', entries=()):
    """Read old or malformed settings without doing filesystem work on each poll.

    A category other than 'call' that has no valid sound of its own plays the 'call' sound.
    A sound saved for a matched CSM / user code (``entries``, in priority order) wins over the category sound."""
    for entry in entries:
        found = entry_sound(values, entry)
        if found:
            return found
    kind_key, file_key = _sound_keys(category)
    kind = values.get(kind_key, DEFAULT_NOTIFY_SOUND if category == 'call' else INHERIT_NOTIFY_SOUND)
    path = values.get(file_key, '')
    if not isinstance(path, str) or '\0' in path:
        path = ''
    if category != 'call' and (not isinstance(kind, str) or kind not in dict(NOTIFY_SOUNDS)
                               or kind == 'custom' and not path):
        return notification_sound(values, 'call')
    if not isinstance(kind, str) or kind not in dict(NOTIFY_SOUNDS) or kind == 'custom' and not path:
        kind = DEFAULT_NOTIFY_SOUND
    return kind, path


def entry_sound_key(prefix, value):
    """Key of a 通知する CSM ('csm') / ユーザーコード ('code') entry in notify_entry_sounds."""
    if prefix not in ('csm', 'code') or isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).strip():
        raise ValueError('通知する局・コードの指定が不正です。')
    return f'{prefix}:{str(value).strip()}'


def entry_sound(values, entry):
    """The sound saved for one CSM / user code, or None when it follows the 通話開始 sound (or is malformed)."""
    saved = values.get('notify_entry_sounds')
    item = saved.get(entry) if isinstance(saved, dict) else None
    if not isinstance(item, dict):
        return None
    kind, path = item.get('kind'), item.get('file', '')
    if not isinstance(path, str) or '\0' in path:
        path = ''
    if not isinstance(kind, str) or kind not in dict(NOTIFY_SOUNDS) or kind == 'custom' and not path:
        return None
    return kind, path


def notification_entries(values):
    """Rows of the 通知 tab, one per notified CSM and user code: key, label, saved kind ('inherit' = follows 通話開始), WAV."""
    csms, codes = notify_lists(values)
    saved = values.get('notify_entry_sounds')
    saved = saved if isinstance(saved, dict) else {}
    rows = []
    for prefix, label, text in (('csm', 'CSM', csms), ('code', 'ユーザーコード', codes)):
        for value in (token.strip() for token in text.split(',')):
            if not value:
                continue
            key = entry_sound_key(prefix, value)
            found = entry_sound(values, key)
            item = saved.get(key)
            path = item.get('file', '') if isinstance(item, dict) else ''
            if not isinstance(path, str) or '\0' in path:
                path = ''
            rows.append(dict(key=key, label=f'{label} {value}', kind=found[0] if found else INHERIT_NOTIFY_SOUND, file=path))
    return rows


def notification_sound_overrides(values):
    """{category: (kind, file)} as saved, with 'inherit' for a category that follows the 通話開始 sound."""
    result = {}
    for category, _ in NOTIFY_CATEGORIES[1:]:
        kind_key, file_key = _sound_keys(category)
        kind, path = values.get(kind_key, INHERIT_NOTIFY_SOUND), values.get(file_key, '')
        if not isinstance(path, str) or '\0' in path:
            path = ''
        if not isinstance(kind, str) or kind not in dict(NOTIFY_SOUNDS) or kind == 'custom' and not path:
            kind = INHERIT_NOTIFY_SOUND
        result[category] = (kind, path)
    return result


def parse_notification_sound(kind, filename, allow_inherit=False):
    """Validate a selected local PCM WAV before replacing the saved preference."""
    from pathlib import Path
    import wave

    if allow_inherit and kind == INHERIT_NOTIFY_SOUND:
        return kind, filename if isinstance(filename, str) and '\0' not in filename else ''
    if not isinstance(kind, str) or kind not in dict(NOTIFY_SOUNDS):
        raise ValueError('通知音の種類が不正です。')
    if not isinstance(filename, str) or '\0' in filename or len(filename) > 32767:
        raise ValueError('通知音のファイル名が不正です。')
    if kind != 'custom':
        return kind, filename
    if not filename.strip():
        raise ValueError('通知音のWAVファイルを選んでください。')
    try:
        path = Path(filename).expanduser().resolve(strict=True)
        if not path.is_file() or path.suffix.lower() != '.wav':
            raise ValueError('通知音にはWAVファイルを選んでください。')
        # PlaySound's filename, including its NUL terminator, is limited to 256 WCHARs.
        if len(str(path).encode('utf-16-le')) // 2 > 255:
            raise ValueError('通知音ファイルを、パスが255文字以内になる場所に置いてください。')
        with wave.open(str(path), 'rb') as sound:
            if sound.getnframes() <= 0 or not sound.readframes(1):
                raise ValueError('通知音のWAVファイルに音声がありません。')
    except (OSError, EOFError, wave.Error) as exc:
        raise ValueError('通知音を読み込めません。PCM形式のWAVファイルを選んでください。') from exc
    return kind, str(path)


def check_value(values, name):
    """A check box as AudioControls reads it from audio_settings.json."""
    value = values.get(name, name not in OPT_IN_CHECKS)
    if name == 'record_frame_bits' and not isinstance(value, bool):
        return False
    return bool(value)


def check_enabled(values):
    """Which check boxes can be changed (AudioControls enabling rules)."""
    native = check_value(values, 'ralcwi_decode')
    enabled = {name: True for name, _ in CHECKS}
    enabled['record_frame_bits'] = check_value(values, 'recording')
    for name in ('ralcwi_synth', 'ralcwi_pitch_preview'):
        enabled[name] = not native
    for name in ('ralcwi_fec', 'ralcwi_short_conceal'):
        enabled[name] = native
    enabled['ralcwi_soft_fec'] = native and check_value(values, 'ralcwi_fec')
    return enabled


def _int_value(value, default):
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def field_value(values, name):
    """A number field as AudioControls reads it (same defaults and normalizers)."""
    if name in LISTEN_RANGES:
        return clean_value(name, values.get(name))
    if name == 'playback_quality_min_percent':
        value = values.get('playback_quality_min_percent', values.get('crc_min_percent', DEFAULT_CRC_MIN_PERCENT))
        return min(max(_int_value(value, DEFAULT_CRC_MIN_PERCENT), 0), 100)
    if name == 'playback_buffer_frames':
        return playback_buffer_frames(values.get(name, DEFAULT_PLAYBACK_BUFFER_FRAMES))
    if name == 'max_playback_channels':
        return maximum_playback_channels(values.get(name, DEFAULT_MAX_PLAYBACK_CHANNELS))
    if name == 'min_recording_seconds':
        return minimum_recording_seconds(values.get(name, DEFAULT_MIN_RECORDING_SECONDS))
    if name == 'record_crc_min_percent':
        return recording_crc_percent(values.get(name, DEFAULT_RECORD_CRC_MIN_PERCENT))
    if name == 'max_recordings':
        return maximum_recordings(values.get(name, DEFAULT_MAX_RECORDINGS))
    if name == 'priority_duck_percent':
        return priority_duck_percent(values.get(name, DEFAULT_PRIORITY_DUCK_PERCENT))
    if name == 'notify_cooldown_seconds':
        return _int_value(values.get(name), DEFAULT_COOLDOWN_SEC)
    if name == 'health_freq_hz':
        return _int_value(values.get(name), 300)
    if name == 'health_quiet_minutes':
        return _int_value(values.get(name), 0)
    raise KeyError(name)


def parse_field(name, value):
    """Validate a number from the window; returns the value to store (raises ValueError)."""
    field = FIELDS_BY_NAME[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('Invalid number')
    if field.decimals == 0:
        if value != int(value):
            raise ValueError('Invalid number')
        value = int(value)
    else:
        value = round(float(value), field.decimals)
    if not field.minimum <= value <= field.maximum:
        raise ValueError(f'{field.label} は {field.minimum}〜{field.maximum} の範囲で指定してください。')
    return value


def playback_buffer_text(frames):
    default = '（標準）' if frames == DEFAULT_PLAYBACK_BUFFER_FRAMES else ''
    return f'再生開始まで約 {frames * 80} ms{default}'


def notify_lists(values):
    """The 通知する CSM / ユーザーコード fields as AudioControls shows them."""
    csms = ', '.join(parse_csm_list(','.join(map(str, values.get('notify_csms', [])))))
    codes = ', '.join(map(str, parse_user_codes(','.join(map(str, values.get('notify_user_codes', []))))))
    return csms, codes


def listen_extras(values):
    """What the 聞き取り補正 sliders need besides the numbers: the AGC speed and which sliders are off at the right end."""
    return dict(agc_speed=clean_speed(values.get('agc_speed')), agc_speeds=[list(item) for item in AGC_SPEEDS],
                off_at_maximum=list(OFF_AT_MAXIMUM))
