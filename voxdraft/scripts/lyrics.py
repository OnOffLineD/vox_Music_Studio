"""가사 처리: 마디/시간 표시 읽기, 소리 나는 대로 바꾸기, 음절 나누기."""
import re

CH="ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"; JU="ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"; JO=["",*"ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"]
dec=lambda c:[CH[(ord(c)-0xAC00)//588],JU[(ord(c)-0xAC00)%588//28],JO[(ord(c)-0xAC00)%28]]
enc=lambda s:chr(0xAC00+CH.index(s[0])*588+JU.index(s[1])*28+JO.index(s[2]))
SP={"ㄳ":"ㄱㅅ","ㄵ":"ㄴㅈ","ㄶ":"ㄴㅎ","ㄺ":"ㄹㄱ","ㄻ":"ㄹㅁ","ㄼ":"ㄹㅂ","ㄽ":"ㄹㅅ","ㄾ":"ㄹㅌ","ㄿ":"ㄹㅍ","ㅀ":"ㄹㅎ","ㅄ":"ㅂㅅ"}
REP={**{c:"ㄱ" for c in"ㄱㄲㅋㄳㄺ"},**{c:"ㄷ" for c in"ㄷㅅㅆㅈㅊㅌㅎ"},**{c:"ㅂ" for c in"ㅂㅍㅄㄿ"},"ㄵ":"ㄴ","ㄶ":"ㄴ","ㄻ":"ㅁ","ㄼ":"ㄹ","ㄽ":"ㄹ","ㄾ":"ㄹ","ㅀ":"ㄹ"}
TENSE=dict(zip("ㄱㄷㅂㅅㅈ","ㄲㄸㅃㅆㅉ")); ASP=dict(zip("ㄱㄷㅂㅈ","ㅋㅌㅍㅊ")); NAS=dict(zip("ㄱㄷㅂ","ㅇㄴㅁ"))
def word(w):
    """한 어절을 소리 나는 대로. 사전이 필요한 된소리(창가→창까 등)는 다루지 않음"""
    s=[dec(c) for c in w]
    for a,b in zip(s,s[1:]):
        o=a[2]
        if not o: continue
        if o=="ㄹ" and b[0]=="ㄱ" and b[1] in "ㅔㅓ" and b is s[-1]: b[0]="ㄲ"; continue          # -ㄹ게/-ㄹ걸
        if b[0]=="ㅇ":
            if o=="ㅇ": continue
            if o=="ㅎ": a[2]=""; continue
            if o in("ㄶ","ㅀ"): a[2]="";b[0]=SP[o][0]; continue
            if o in SP: x,y=SP[o]; a[2]=x;b[0]="ㅆ" if y=="ㅅ" else y
            else: a[2]="";b[0]=o
            if b[1]=="ㅣ" and b[0] in"ㄷㅌ": b[0]={"ㄷ":"ㅈ","ㅌ":"ㅊ"}[b[0]]
            continue
        if o in("ㅎ","ㄶ","ㅀ"):
            if b[0] in ASP: b[0]=ASP[b[0]]; a[2]="" if o=="ㅎ" else SP[o][0]; continue
            if b[0]=="ㅅ": b[0]="ㅆ"; a[2]="" if o=="ㅎ" else SP[o][0]; continue
        r=REP.get(o,o)
        if b[0]=="ㅎ" and r in"ㄱㄷㅂ": b[0]="ㅊ" if o in"ㅈㄵ" else ASP[r]; a[2]=""; continue
        if r in"ㄱㄷㅂ" and b[0] in TENSE: b[0]=TENSE[b[0]]
        elif r in"ㄱㄷㅂ" and b[0] in"ㄴㅁ": r=NAS[r]
        elif r in"ㄱㄷㅂ" and b[0]=="ㄹ": b[0]="ㄴ"; r=NAS[r]
        elif r in"ㅁㅇ" and b[0]=="ㄹ": b[0]="ㄴ"
        elif {r,b[0]}=={"ㄴ","ㄹ"}: r=b[0]="ㄹ"
        a[2]=r
    if s[-1][2]: s[-1][2]=REP.get(s[-1][2],s[-1][2])
    return "".join(map(enc,s))


HAN = re.compile("[가-힣]")
MARK = re.compile(r"^\s*[\[(]\s*(?:(\d+)\s*[:분]\s*(\d+(?:\.\d+)?)\s*초?|(\d+(?:\.\d+)?)\s*(s|초)|(\d+)(?:\.(\d))?\s*(?:마디|bar)?)\s*(?:/\s*(\d+))?\s*[\])]\s*(.*)$", re.I)


HEAD = re.compile(r"^(?:#+\s*(.*)|\[\s*(?!\d)([^\]]+)\]\s*)$")
NAMES = (("pre-chorus", "pre-chorus|prechorus|프리|후렴 ?앞|코러스 ?전"), ("post-chorus", "post-chorus|후렴 ?뒤"), ("chorus", "chorus|hook|후렴|코러스|사비"), ("verse", "verse|절|벌스"),
         ("bridge", "bridge|브리지|브릿지|조용|잔잔"), ("outro", "outro|끝|마무리|아웃트로"), ("intro", "intro|전주|인트로"), ("interlude", "interlude|inst|solo|간주"))


def section(name):
    """구간 제목을 악보에서 쓰는 영어 이름으로. 모르면 None"""
    return next((k for k, r in NAMES if re.search(r, name, re.I)), None)


def parse(text):
    """[9마디] 가사 / [9.3] 9마디 셋째 박 / [1:24.5] 또는 [84.5초] 원곡 시간 / [9/4] 4마디에 걸쳐. 표시가 없으면 앞 줄에 이어서.
    '# 후렴'이나 [Chorus]처럼 제목만 있는 줄은 다음 줄부터의 구간 이름. 빈 줄이나 제목 뒤의 첫 줄은 brk(새 덩어리)."""
    out, sec, brk = [], None, False
    for raw in text.replace("\r", "").split("\n"):
        l = raw.strip()
        if not l:
            brk = True
            continue
        h = HEAD.match(l)
        if h:
            sec = section(h[1] or h[2] or "") or sec
            brk = True
            continue
        m = MARK.match(l)
        d = dict(bar=None, beat=None, sec=None, span=None, text=l, part=None, brk=brk and bool(out))
        if m:
            if m[1]:
                d["sec"] = int(m[1]) * 60 + float(m[2])
            elif m[3]:
                d["sec"] = float(m[3])
            else:
                d["bar"], d["beat"] = int(m[5]), int(m[6]) if m[6] else None
            d["span"] = int(m[7]) if m[7] else None
            d["text"] = m[8].strip()
        if d["text"]:
            d["part"], sec, brk = sec, None, False
            out.append(d)
    return out


def syllables(text):
    """-> [(표기, 낱말 첫 음절?, 낱말 끝 음절?, 늘임 횟수)], 주의할 점. 쉼표·마침표 앞 음절은 반 번 더 늘인다(숨 쉴 자리)"""
    out, warn = [], []
    for w in text.split():
        hold = w.count("~") + (.5 if re.search(r"[,.!?…]$", w.rstrip("~")) else 0)
        w = re.sub(r"[^0-9A-Za-z가-힣']", "", w)
        if not w:
            if hold and out:
                out[-1] = out[-1][:3] + (out[-1][3] + hold,)
            continue
        if re.search(r"\d", w):
            warn.append(f"숫자 '{w}'는 한글로 풀어 써 주세요")
            w = re.sub(r"\d", "", w)
        units = []
        if re.match(r"거(야|예|에|라|니|지|고|다|면|죠|든|$)", w) and out and HAN.match(out[-1][0]) and dec(out[-1][0])[2] == "ㄹ":
            w = "꺼" + w[1:]                                  # 할 거야 -> 할 꺼야
        for part in re.findall(r"[가-힣]+|[A-Za-z']+", w):
            if HAN.match(part):
                units += list(word(part))
            else:
                units.append(part)
                if len(re.findall(r"[aeiouy]+", re.sub(r"e$", "", part.lower()))) > 1:
                    warn.append(f"영어 '{part}'는 음표 하나에 통째로 넣었습니다")
        for i, u in enumerate(units):
            last = i == len(units) - 1
            out.append((u, i == 0, last, hold if last else 0))
    return out, warn
