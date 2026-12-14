#!/usr/bin/env python3
"""
hts2musicxml.py - Rebuild MusicXML from Sinsy (pysinsy) HTS full-context labels.

    python hts2musicxml.py input.lab output.musicxml [options]

Targets the label format that pysinsy / Sinsy produces for Japanese
(NIT-SONG070-style). Both "start end context" lines and context-only lines
are accepted.

What gets rebuilt:
  pitch, note length, rests, time signature (and changes), key signature,
  tempo (and changes), lyrics (phonemes -> kana), slurs/melismas, ties across
  barlines, dynamics, crescendo/decrescendo, accents, staccato, breath marks.

What cannot be recovered (lost in the label conversion):
  kanji spelling, distinction of は/わ を/お ず/づ じ/ぢ etc., sharp vs flat
  spelling (Sinsy always writes flats), major/minor, original tie notation,
  title/composer/layout, fermatas, grace notes, chords, ...

Labels written by older pysinsy / xml2lab (and the original Sinsy):
  these clamp the note length (e8) to 199/96 of a whole note and the tempo (e5)
  to 199 bpm, so everything after a longer note is shifted. Use
  --recover-clamped to restore both from the times and the positions within
  the measure.
"""
import argparse
import re
import sys
from fractions import Fraction
from pathlib import Path

from music21 import (articulations, dynamics, expressions, key, metadata,
                     meter, note, pitch, spanner, stream, tempo)

# ---------------------------------------------------------------- parsing

# Delimiters between the 60 E fields (e1]e2^e3=e4~e5 ... e59^e60)
E_DELIMS = "]^=~!@#+]$|[&]=^~#_;$&%[|]-^+~=@$!%#||-&&+[;];~~^^@[#=!~+!^"
RE_P = re.compile(r"^([^@]+)@([^\^]+)\^([^-]+)-([^+]+)\+([^=]+)=")
RE_B = re.compile(r"/B:([^_]+)_([^_]+)_([^@]+)@([^|]+)\|([^/]+)/")
RE_D = re.compile(r"/D:(.*?)/E:")
RE_E = re.compile(r"/E:(.*?)/F:")
RE_F = re.compile(r"/F:(.*?)/G:")
REST_PHONES = {"pau", "sil"}
VOWELS = {"a", "i", "u", "e", "o", "N"}


def split_fields(s, delims):
    out, i = [], 0
    for d in delims:
        j = s.index(d, i)
        out.append(s[i:j])
        i = j + 1
    out.append(s[i:])
    return out


def parse_line(line):
    t = line.split()
    if not t:
        return None
    ctx = t[-1]
    start, end = (int(t[0]), int(t[1])) if len(t) >= 3 else (None, None)
    m = RE_P.match(ctx)
    b = RE_B.search(ctx)
    return {
        "start": start,
        "end": end,
        "phone": m.group(4),
        "syl_pos": b.group(2),        # b2: position of the syllable within the note
        "long_vowel": b.group(5) == "1",  # b5: "ー" flag
        "D": RE_D.search(ctx).group(1),
        "Estr": RE_E.search(ctx).group(1),
        "E": split_fields(RE_E.search(ctx).group(1), E_DELIMS),
        "F": RE_F.search(ctx).group(1),
    }


def e(n, i):
    """i-th E field (1-based, as in the spec), or None for xx."""
    v = n["E"][i - 1]
    return None if v == "xx" else v


def group_notes(rows):
    """Group consecutive phoneme lines into notes."""
    notes, cur, cur_key = [], None, None
    for r in rows:
        k = (r["D"], r["Estr"], r["F"])
        if cur is None or k != cur_key or r["phone"] in REST_PHONES:
            cur = {"rows": [r], **{x: r[x] for x in ("E", "start", "end")}}
            notes.append(cur)
            cur_key = k
        else:
            cur["rows"].append(r)
            cur["end"] = r["end"]
    return notes


# ---------------------------------------------------------------- clamped labels

# Upper limits older pysinsy / xml2lab apply to e5, e7 and e8
MAX_TEMPO, MAX_CSEC, MAX_LEN = 199, 499, 199


def is_clamped(n, i, limit):
    v = e(n, i)
    return v is not None and int(v) == limit


def warn(msg):
    print(f"[warning] {msg}", file=sys.stderr)


def note_seconds(notes):
    """Return (seconds or None if unknown, whether it comes from the label times) per note."""
    csecs = [int(e(n, 7)) for n in notes]
    times = [(n["end"] - n["start"]) / 1e7 if n["start"] is not None and n["end"] is not None
             else None for n in notes]
    agree = [abs(t * 100 - c - 0.5) <= 1.5 for t, c in zip(times, csecs)
             if t is not None and c < MAX_CSEC]
    # the times may have been re-aligned to a recording: use them only if e7 agrees
    if None in times or sum(agree) < 0.9 * len(agree):
        times = [None] * len(notes)
    out = []
    for t, c in zip(times, csecs):
        if t is not None and (abs(t * 100 - c - 0.5) <= 1.5
                              or (c == MAX_CSEC and t * 100 >= MAX_CSEC - 1)):
            out.append((t, True))
        elif c >= MAX_CSEC:
            out.append((None, False))
        else:
            out.append((c / 100 + 0.005, False))      # e7 is truncated: use the middle
    return out


def recover_tempos(notes, secs):
    """Return the tempo of each note, recovering the clamped ones."""
    tempos = [int(e(n, 5)) if e(n, 5) is not None else None for n in notes]
    i = 0
    while i < len(notes):
        if tempos[i] != MAX_TEMPO:
            i += 1
            continue
        j = i
        while j < len(notes) and tempos[j] == MAX_TEMPO:
            j += 1
        run = range(i, j)
        i = j
        usable = [k for k in run if not is_clamped(notes[k], 8, MAX_LEN)
                  and secs[k][0] and int(e(notes[k], 8))]
        if not usable:
            warn(f"the tempo of events {run[0] + 1}-{run[-1] + 1} cannot be recovered; "
                 f"using {MAX_TEMPO} bpm")
            continue
        known, seg, lo, hi = {}, [], 0, float("inf")
        for k in usable:
            ticks = int(e(notes[k], 8))
            if secs[k][1]:
                known[k] = ticks * 2.5 / secs[k][0]
                continue
            # A truncated e7 only bounds the tempo. Narrow the bounds down over the
            # following notes until they contradict each other (= the tempo changed).
            csec = int(e(notes[k], 7))
            a, b = ticks * 250 / (csec + 1), ticks * 250 / csec if csec else float("inf")
            if max(lo, a) > min(hi, b):
                seg, lo, hi = [], 0, float("inf")
            seg.append(k)
            lo, hi = max(lo, a), min(hi, b)
            known.update(dict.fromkeys(seg, (lo + hi) / 2 if hi != float("inf") else lo))
        last = known[usable[0]]
        for k in run:
            last = known.get(k, last)
            tempos[k] = max(MAX_TEMPO, int(last + 0.5))
    return tempos


def measure_len(n):
    num, den = map(int, e(n, 4).split("/"))
    return Fraction(num * 96, den)


def length_candidates(n, nxt, upto):
    """Lengths (in 1/96 whole notes) that put nxt at its position within the measure."""
    if nxt is None or e(n, 14) is None or e(nxt, 14) is None:
        return []
    a, b = measure_len(n), measure_len(nxt)
    # e14 is clamped to 96, so it is unusable there in longer measures
    if any(int(e(m, 14)) >= 96 < mlen for m, mlen in ((n, a), (nxt, b))):
        return []
    base = int(e(nxt, 14)) - int(e(n, 14))
    out, i = set(), 0
    while base + i * a <= upto + a:
        j = 0
        while base + i * a + j * b <= upto + a + b:
            out.add(base + i * a + j * b)
            j += 1
            if a == b:
                break
        i += 1
    return sorted(int(x) for x in out if x >= MAX_LEN and x.denominator == 1)


def recover_clamped(notes):
    """Restore the tempo (e5) and length (e8) clamped by older pysinsy / xml2lab."""
    secs = note_seconds(notes)
    tempos = recover_tempos(notes, secs)
    for i, n in enumerate(notes):
        fields = list(n["E"])
        if is_clamped(n, 5, MAX_TEMPO):
            fields[4] = str(tempos[i])
        if is_clamped(n, 8, MAX_LEN):
            # rests carry the tempo too, but fall back to a neighbour just in case
            bpm = tempos[i] or next(t for t in tempos[i::-1] + tempos[i:] + [120] if t)
            nxt = notes[i + 1] if i + 1 < len(notes) else None
            sec = secs[i][0]
            est = max(MAX_LEN, (sec or MAX_CSEC / 100) * bpm / 2.5)
            cands = length_candidates(n, nxt, est)
            where = f"event {i + 1} ({e(n, 1) or 'rest'})"
            if sec is None:
                # e7 is clamped as well and there are no times: only a lower bound is known
                length = next((c for c in cands if c >= est - 2), int(est / 3 + 0.5) * 3)
                warn(f"{where}: the length is ambiguous without usable times; assuming {length}/96")
            else:
                length = min(cands, key=lambda c: abs(c - est), default=None)
                if length is None or abs(length - est) > max(3, est * 0.03):
                    length = int(est / 3 + 0.5) * 3     # nearest 32nd note
                    warn(f"{where}: the length does not fit the position of the next event; "
                         f"assuming {length}/96 from the duration")
            print(f"[info] {where}: length {MAX_LEN}/96 -> {length}/96", file=sys.stderr)
            fields[7] = str(length)
        n["E"] = fields
    return notes


# ---------------------------------------------------------------- lyrics

RARE = set("をゐゑづぢヲヰヱヅヂ")


def load_kana_table(path=None):
    if path is None:
        import pysinsy
        path = Path(pysinsy.get_default_dic_dir()) / "japanese.utf_8.table"
    inv = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        t = line.split()
        if len(t) < 2:
            continue
        kana, ph = t[0], tuple(t[1:])
        katakana = any("゠" <= c <= "ヿ" for c in kana)
        rank = (katakana, any(c in RARE for c in kana), len(kana))
        if ph not in inv or rank < inv[ph][0]:
            inv[ph] = (rank, kana)
    return {k: v[1] for k, v in inv.items()}, max(len(k) for k in inv)


def phones_to_kana(ph, table, maxlen):
    out, i = "", 0
    while i < len(ph):
        for L in range(min(maxlen, len(ph) - i), 0, -1):
            k = table.get(tuple(ph[i:i + L]))
            if k:
                out += k
                i += L
                break
        else:
            out += f"[{ph[i]}]"   # unknown phoneme: keep as-is
            i += 1
    return out


def note_lyric(n, prev_vowel, table, maxlen):
    """Return (lyric or None, last vowel)."""
    syls, last = [], None
    for r in n["rows"]:
        if r["phone"] == "br":
            continue
        if last is None or r["syl_pos"] != last:
            syls.append({"ph": [], "long": r["long_vowel"]})
            last = r["syl_pos"]
        syls[-1]["ph"].append(r["phone"])
    text = ""
    for s in syls:
        ph = s["ph"]
        if ph == ["xx"]:          # melisma continuation
            continue
        if s["long"]:
            text += "ー"
        elif ph[-1] == "cl":
            base = ph[:-1]
            if not base or (len(base) == 1 and base[0] == prev_vowel):
                text += "っ"      # Sinsy prepends the previous vowel to a standalone っ
            else:
                text += phones_to_kana(base, table, maxlen) + "っ"
        else:
            text += phones_to_kana(ph, table, maxlen)
        vs = [p for p in ph if p in VOWELS]
        if vs:
            prev_vowel = vs[-1]
    return (text or None), prev_vowel


# ---------------------------------------------------------------- music

# Sinsy's e3 is the key signature (sharps positive, flats negative) mod 12.
# 6 is ambiguous (6 sharps or 6 flats); default to sharps.
def e3_to_fifths(v):
    v = int(v) % 12
    return v if v <= 6 else v - 12
DYN = {"p4": "pppp", "p3": "ppp", "p2": "pp", "p1": "p", "mp": "mp",
       "mf": "mf", "f1": "f", "f2": "ff", "f3": "fff", "f4": "ffff"}


def make_pitch(name, fifths, mode):
    p = pitch.Pitch(re.sub(r"^([A-G])b", r"\1-", name))
    if p.accidental is None:
        return p
    want_sharp = {"sharp": True, "flat": False}.get(
        mode, fifths > 0 or (fifths == 0 and p.name in ("D-", "G-", "A-")))
    if want_sharp and p.accidental.alter < 0:
        p = p.getEnharmonic()
    elif not want_sharp and p.accidental.alter > 0:
        p = p.getEnharmonic()
    return p


def build_score(notes, args, table, maxlen):
    part = stream.Part()
    q = lambda v: Fraction(int(v), 24)    # 1/96 whole note -> quarterLength

    # pickup measure: if the first event does not start a measure, pad it
    first_pos = q(e(notes[0], 14) or 0)
    offset = first_pos
    if first_pos:
        print(f"[info] first event starts mid-measure; padding a {first_pos} quarter rest",
              file=sys.stderr)
        part.insert(0, note.Rest(quarterLength=first_pos))

    if args.strip_leading_rest and e(notes[0], 1) is None:
        notes = notes[1:]
    elif e(notes[0], 1) is None and e(notes[0], 15) and \
            int(e(notes[0], 8)) == int(e(notes[0], 15)) and e(notes[0], 14) == "0":
        print("[info] The first rest is exactly one measure long. If the original score "
              "did not start with a rest, Sinsy may have inserted it "
              "(drop it with --strip-leading-rest)", file=sys.stderr)

    # mode per event (rests borrow it from the next note)
    modes = []
    for n in notes:
        m = None
        if e(n, 1) is not None and e(n, 2) is not None:
            fifths = args.key_fifths if args.key_fifths is not None else \
                e3_to_fifths(e(n, 3)) if e(n, 3) else 0
            tonic_pc = (pitch.Pitch(re.sub(r"^([A-G])b", r"\1-", e(n, 1))).pitchClass - int(e(n, 2))) % 12
            m = "minor" if tonic_pc == ((7 * fifths) % 12 - 3) % 12 else "major"
        modes.append(m)
    raw = list(modes)
    nxt = None
    for i in range(len(modes) - 1, -1, -1):
        modes[i] = raw[i] or nxt
        nxt = modes[i]
    prv = "major"
    for i in range(len(modes)):
        modes[i] = modes[i] or prv
        prv = raw[i] or prv

    cur_ts = cur_key = cur_tempo = cur_dyn = None
    prev_vowel = None
    pending_tempo_barline = None
    events = []
    for n, mode in zip(notes, modes):
        dur = q(e(n, 8))
        ts = e(n, 4)
        mstart = offset - q(e(n, 14) or 0)
        num, den = map(int, ts.split("/"))
        mlen = Fraction(num * 4, den)
        crosses = q(e(n, 14) or 0) + dur > mlen

        if ts != cur_ts:
            part.insert(mstart, meter.TimeSignature(ts))
            cur_ts = ts
        fifths = args.key_fifths if args.key_fifths is not None else \
            e3_to_fifths(e(n, 3)) if e(n, 3) else 0
        if cur_key is None or (fifths, mode) != cur_key:
            part.insert(mstart, key.KeySignature(fifths).asKey(mode))
            cur_key = (fifths, mode)
        fifths = cur_key[0]

        # A note merged from a tie across a barline gets an averaged tempo,
        # so do not trust it; put the change at the barline inside it instead.
        tpo = e(n, 5)
        if tpo is not None:
            tpo = int(tpo)
            if crosses and cur_tempo is not None and tpo != cur_tempo:
                pending_tempo_barline = mstart + mlen
            elif tpo != cur_tempo:
                at = pending_tempo_barline if (pending_tempo_barline is not None
                                               and pending_tempo_barline <= offset) else offset
                part.insert(at, tempo.MetronomeMark(number=tpo))
                cur_tempo = tpo
                pending_tempo_barline = None
            else:
                pending_tempo_barline = None

        dyn = e(n, 28)
        if dyn in DYN and dyn != cur_dyn:
            part.insert(offset, dynamics.Dynamic(DYN[dyn]))
            cur_dyn = dyn

        if e(n, 1) is None:
            obj = note.Rest(quarterLength=dur)
        else:
            obj = note.Note(make_pitch(e(n, 1), fifths, args.accidentals), quarterLength=dur)
            lyr, prev_vowel = note_lyric(n, prev_vowel, table, maxlen)
            if lyr:
                obj.lyric = lyr
            if any(r["phone"] == "br" for r in n["rows"]):
                obj.articulations.append(articulations.BreathMark())
        part.insert(offset, obj)
        events.append((n, obj, offset))
        offset += dur

    # accents/staccato: e33/e34 (e39/e40) are the distances to the next/previous
    # accent (staccato) in 1/96 whole notes
    acc_at, stac_at = set(), set()
    for n, obj, off in events:
        for fld, sign, bag in ((33, 1, acc_at), (34, -1, acc_at), (39, 1, stac_at), (40, -1, stac_at)):
            v = e(n, fld)
            if v is not None:
                bag.add(off + sign * q(v))
    for n, obj, off in events:
        if isinstance(obj, note.Note):
            if off in acc_at:
                obj.articulations.append(articulations.Accent())
            if off in stac_at:
                obj.articulations.append(articulations.Staccato())

    # slurs (e26: slurred from previous, e27: slurred to next)
    run = []
    for n, obj, off in events:
        if isinstance(obj, note.Note) and (run or e(n, 27) == "1"):
            run.append(obj)
            if e(n, 27) != "1":
                if len(run) > 1:
                    part.insert(0, spanner.Slur(run))
                run = []
        else:
            run = []

    # crescendo (e41/e42) and decrescendo (e49/e50)
    for first, last, cls in ((41, 42, dynamics.Crescendo), (49, 50, dynamics.Diminuendo)):
        run = []
        for n, obj, off in events:
            if e(n, first) is not None:
                run.append(obj)
                if e(n, last) == "1":
                    part.insert(0, cls(run))
                    run = []
            else:
                run = []

    score = stream.Score()
    score.metadata = metadata.Metadata(title=args.title or Path(args.input).stem)
    score.insert(0, part)
    return score.makeNotation()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="HTS full-context label (.lab)")
    ap.add_argument("output", help="output MusicXML (.musicxml / .xml)")
    ap.add_argument("--table", help="Sinsy japanese.utf_8.table (default: the one bundled with pysinsy)")
    ap.add_argument("--key-fifths", type=int, help="force key signature (number of sharps; negative = flats)")
    ap.add_argument("--accidentals", choices=["auto", "sharp", "flat"], default="auto",
                    help="how to spell accidentals (default: follow the key)")
    ap.add_argument("--strip-leading-rest", action="store_true",
                    help="drop the leading rest (the one Sinsy inserts when a score does not start with a rest)")
    ap.add_argument("--recover-clamped", action="store_true",
                    help="restore note lengths and tempos clamped to 199 by older pysinsy / xml2lab "
                         "(not needed for labels that carry the actual values)")
    ap.add_argument("--title", help="score title (default: input file name)")
    args = ap.parse_args()

    rows = [r for r in (parse_line(l) for l in Path(args.input).read_text().splitlines()) if r]
    notes = group_notes(rows)
    if args.recover_clamped:
        recover_clamped(notes)
    elif any(is_clamped(n, 8, MAX_LEN) or is_clamped(n, 5, MAX_TEMPO) for n in notes):
        warn("the label contains a note length or tempo of exactly 199. It may have been clamped "
             "by an older pysinsy / xml2lab; if the result looks wrong, try --recover-clamped")
    table, maxlen = load_kana_table(args.table)
    score = build_score(notes, args, table, maxlen)
    score.write("musicxml", fp=args.output)
    print(f"wrote {args.output} ({sum(1 for n in notes if e(n, 1))} notes)", file=sys.stderr)


if __name__ == "__main__":
    main()
