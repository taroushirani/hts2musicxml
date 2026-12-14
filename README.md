# hts2musicxml

Sinsy 形式の HTS フルコンテキストラベル（`.lab`）から MusicXML の楽譜を復元するスクリプトです。

*Rebuilds MusicXML scores from the Japanese HTS full-context labels written by [Sinsy](http://sinsy.sourceforge.net/), [pysinsy](https://github.com/r9y9/pysinsy) and [xml2lab](https://github.com/taroushirani/xml2lab). Run `python hts2musicxml.py --help` for a description in English.*

対象は、pysinsy や xml2lab が出力する日本語のラベルです。時刻付き（`開始 終了 コンテキスト`）と、コンテキストのみの両方を読み込めます。モノフォンラベルは変換できません。

## 必要なもの

- Python 3.11 以降
- [music21](https://github.com/cuthbertLab/music21)
- [pysinsy](https://github.com/r9y9/pysinsy)（付属の仮名→音素辞書を歌詞の復元に使います）

```
pip install music21 pysinsy
```

`--table` で Sinsy の `japanese.utf_8.table` を指定すれば、pysinsy は不要です。

## 使い方

```
python hts2musicxml.py input.lab output.musicxml
```

| オプション | 説明 |
|---|---|
| `--recover-clamped` | 199 で頭打ちになった音長とテンポを復元する（[下記](#音長とテンポの頭打ち)） |
| `--strip-leading-rest` | 冒頭の休符を削除する |
| `--accidentals {auto,sharp,flat}` | 臨時記号の表記（既定の `auto` は調号に合わせる） |
| `--key-fifths N` | 調号を指定する（♯の数。♭は負の数） |
| `--title TITLE` | 曲名（既定は入力ファイル名） |
| `--table PATH` | 仮名→音素辞書（既定は pysinsy 付属のもの） |

## 音長とテンポの頭打ち

オリジナルの Sinsy と、それを使う従来の pysinsy / xml2lab は、ラベルに書く音長を 199/96 全音符（4/4 拍子で約2小節）、テンポを 199 BPM までに制限しています。これを超える音があると、そのまま変換した楽譜では以降の音符がすべて前にずれます。

`--recover-clamped` を付けると、ラベルの時刻と小節内の位置から本来の値を復元します。

```
python hts2musicxml.py input.lab output.musicxml --recover-clamped
```

時刻のないラベルや、時刻を録音に合わせ直したラベルでは、次の制約があります。

- テンポが 1 BPM ほどずれることがあります。
- 約5秒以上の音は長さを特定できません。警告を出し、推定値を使います。

次の版は制限のない値を出力するので、このオプションは不要です。

- [taroushirani/pysinsy](https://github.com/taroushirani/pysinsy/tree/mixed_lang_support) の `mixed_lang_support` ブランチ
- [taroushirani/xml2lab](https://github.com/taroushirani/xml2lab)

## 復元できるもの

- 音高、音価、休符
- 拍子、調（長調・短調の区別を含む）、テンポと、それぞれの途中変更
- 歌詞（仮名。拗音、促音、長音、1音に複数の仮名が付く場合を含む）
- スラー、メリスマ、小節をまたぐタイ
- 強弱記号、クレッシェンド／デクレッシェンド、アクセント、スタッカート、音符に付いたブレス記号

## 元の楽譜と異なる点

ラベルに残らない情報は復元できません。

- **臨時記号**: ラベルでは常に♭で書かれるため、調号に合わせて書き直します。
- **歌詞の表記**: は／わ、を／お、ず／づなどは区別できず、一般的な方の仮名になります。漢字も戻りません。メリスマの途中の「ー」は消えます。
- **冒頭の休符**: 楽譜が休符で始まらない場合、Sinsy は1小節分の休符を補います。元からある休符とは区別できないため、不要なら `--strip-leading-rest` で削除してください。
- **アウフタクト**: Sinsy が1小節分に引き伸ばすため、元に戻りません。
- **♯6つと♭6つの調**: 区別できないため♯として扱います。♭にするには `--key-fifths -6` を指定します。
- **タイの途中でのテンポ変更**: ラベルには平均のテンポしか残らないため、変更位置がずれることがあります。
- **休符に付いたブレス記号**: ラベルには残りますが、現在は変換に対応していません。
- **その他**: 曲名、作者、フェルマータ、装飾音、和音、2番以降の歌詞などは失われます。

## ライセンス

[MIT License](LICENSE)
