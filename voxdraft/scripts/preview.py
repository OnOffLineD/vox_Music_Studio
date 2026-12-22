"""미리듣기: 멜로디를 부드러운 악기 소리로 만들어 반주에 얹는다."""
import os, shutil, subprocess
import numpy as np
from scipy.io import wavfile

HARM = (1, .42, .26, .12, .07, .04)
REV = 2          # 만드는 방식이 바뀌면 올린다. 줄마다 듣기 캐시 이름에 들어가 예전 파일을 다시 쓰지 않게 한다


def lead(notes, bpm, sr, length):
    """notes: [시작틱, 끝틱, 음, 글자]"""
    y = np.zeros(length + sr)
    sec = 60 / bpm / 480
    prev_end, prev_f = -1, None
    for a, b, k, _ in notes:
        s, d = a * sec, (b - a) * sec
        n = int((d + .05) * sr)
        t = np.arange(n) / sr
        f = np.full(n, float(k))
        if prev_f is not None and abs(a - prev_end) < 2:            # 붙어 있는 음은 살짝 미끄러지듯
            f += (prev_f - k) * np.exp(-t / .018)
        f += .22 * np.clip((t - .28) / .25, 0, 1) * np.sin(2 * np.pi * 5.4 * t)
        ph = 2 * np.pi * np.cumsum(440 * 2 ** ((f - 69) / 12)) / sr
        w = sum(h * np.sin((i + 1) * ph) for i, h in enumerate(HARM))
        env = np.minimum(1, t / .012) * (.72 + .28 * np.exp(-t / .12)) * np.clip((d - .012 + .05 - t) / .05, 0, 1)
        o = int(s * sr)
        if 0 <= o < length:
            m = min(n, len(y) - o)
            y[o:o + m] += (w * env)[:m]
        prev_end, prev_f = b, k
    return y[:length]


def _mp3(path, pcm, sr):
    """soundfile로 mp3 저장. 안 되면 False.
    libsndfile 1.2는 정수(int16)를 mp3로 쓰면 소리를 크게 일그러뜨린다(0.5 사인파가 1.14로 솟고 지지직거림). 그래서 -1~1 실수로 쓴다"""
    pcm = pcm.astype(np.float32) / 32768 if pcm.dtype.kind in "iu" else pcm.astype(np.float32)
    try:
        import soundfile
        with soundfile.SoundFile(path, "w", sr, pcm.shape[1], format="MP3", subtype="MPEG_LAYER_III", bitrate_mode="CONSTANT", compression_level=.55) as f:
            for i in range(0, len(pcm), 1 << 16):
                f.write(pcm[i:i + (1 << 16)])
        return True
    except Exception:
        return False


def render(notes, bpm, per, wav, out, first=None, last=None, skip=4):
    """노래가 있는 마디를 앞뒤 한 마디씩 붙여 저장한다. skip 마디 넘게 비면 건너뛴다. 반환: (파일, 길이 초, 건너뛴 횟수)"""
    if wav:
        sr, x = wavfile.read(wav, mmap=True)
    else:                                                       # 반주 없이 멜로디만
        sr = 44100
        x = np.zeros((int((notes[-1][1] / 480 + 2 * per) * 60 / bpm * sr), 2), np.int16)
    bar, tb = per * 60 / bpm, per * 480
    used = sorted({k for a, b, *_ in notes for k in range(a // tb + 1, (b - 1) // tb + 2) if (first or 0) <= k <= (last or 10 ** 6)})
    seg = [[used[0], used[0]]]
    for k in used[1:]:
        if k - seg[-1][1] > skip + 1:
            seg.append([k, k])
        seg[-1][1] = k
    bks, vs, e = [], [], int(.03 * sr)
    for f, l in seg:
        f, l = max(1, f - 1), l + 1
        a, b = int((f - 1) * bar * sr), min(len(x), int(l * bar * sr))
        bk = x[a:b].astype(np.float32) / 32768
        off, end = (f - 1) * tb, l * tb
        bk[:e] *= np.linspace(0, 1, e)[:, None]
        bk[-4 * e:] *= np.linspace(1, 0, 4 * e)[:, None]
        bks.append(bk)
        vs.append(lead([[p - off, q - off, k, c] for p, q, k, c in notes if off <= p < end], bpm, sr, b - a))
    bk, v = np.concatenate(bks), np.concatenate(vs)
    on = np.abs(v) > 1e-3
    rb = np.sqrt((bk[on] ** 2).mean()) if on.any() else 0
    rv = np.sqrt((v[on] ** 2).mean()) if on.any() else 1
    g = max(rb * .62, .05) * 1.25 / rv
    y = bk * .62 + (v * g)[:, None]
    y = y * (.89 / (np.abs(y).max() + 1e-9))                   # 크기를 맞추되, mp3는 풀면 봉우리가 조금 솟으므로 1dB 여유
    pcm = (y * 32767).astype(np.int16)
    if _mp3(out + ".mp3", y, sr):
        return out + ".mp3", len(y) / sr, len(seg) - 1
    ff = shutil.which("ffmpeg")
    if ff:
        r = subprocess.run([ff, "-v", "error", "-y", "-f", "s16le", "-ar", str(sr), "-ac", "2", "-i", "-", "-b:a", "160k", out + ".mp3"], input=pcm.tobytes(), capture_output=True)
        if r.returncode == 0:
            return out + ".mp3", len(y) / sr, len(seg) - 1
    wavfile.write(out + ".wav", sr, pcm)
    return out + ".wav", len(y) / sr, len(seg) - 1
