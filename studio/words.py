"""곡 설명에 쓰는 말의 한영 단어장.

Flash는 한국어 설명을 자주 엉뚱하게 읽는다(CLAUDE.md의 '곡 설명과 계획'). 그래서 한국어는 영어로 바꿔 보내고,
Flash가 영어로 쓴 계획은 우리말 꼬리표로 줄여 보여 준다. 번역기가 아니라 단어장이라, 모르는 말은 모른다고 알린다.

직접 더하거나 고칠 때는 이 파일이 아니라 화면의 '단어장'이나 `단어장.txt`(한 줄에 '한국어 = 영어')를 쓴다. 고치면 바로 적용되고,
여기 있는 말과 겹치면 그쪽이 이긴다.

표의 한 줄: 갈래 | 꼬리표 | 영어에서 찾는 말(정규식, 쉼표로 나눔) | 한국어=보낼 영어
갈래 앞에 ~가 붙은 말은 뜻이 막연해서, 계획에 없어도 '빠졌다'고 하지 않는다.
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Tuple

MINE = Path(__file__).resolve().parent.parent / "단어장.txt"
HEAD = """# 내 단어장: 곡 설명에 쓰는 말을 Flash에 보낼 영어로 바꿉니다. 저장하면 바로 적용됩니다.
# 한 줄에 하나씩 '한국어 = 영어'로 적습니다. 영어를 비우면 뜻 없는 말로 보고 조용히 뺍니다.
# 처음부터 있는 말을 다시 적으면 여기 적은 영어를 씁니다.
# 예)  포근포근 = soft and cozy
"""

TABLE = r"""
장르 | 로파이 | lo-?fi, chillhop | 로우파이=lo-fi, 로파이=lo-fi, 로우 파이=lo-fi, 칠합=chillhop
장르 | 힙합 | hip[- ]?hop, trap, boom[- ]?bap | 힙합=hip-hop, 트랩=trap, 붐뱁=boom bap
장르 | R&B/소울 | r&b, soul(?!ful), neo-soul | 알앤비=R&B, 소울=soul
장르 | 재즈 | jazz\w*, bebop | 재즈=jazz, 재지=jazzy, 비밥=bebop
장르 | 스윙/빅밴드 | swing, big[- ]band | 스윙=swing, 빅밴드=big band
장르 | 보사노바 | bossa(?: nova)? | 보사노바=bossa nova
장르 | 블루스 | blues\w* | 블루스=blues
장르 | 펑크(funk) | funk\w* | 펑키=funky, 훵크=funk
장르 | 펑크 록 | punk\w* | 펑크록=punk rock, 펑크 락=punk rock
장르 | 디스코 | disco | 디스코=disco
장르 | 시티팝 | city[- ]pop | 시티팝=city pop
장르 | 팝 | (?<!city )(?<!city-)(?<!synth )(?<!synth-)pop(?!corn), k-pop, j-pop | 케이팝=K-pop, K팝=K-pop, k팝=K-pop, 제이팝=J-pop, J팝=J-pop, 팝송=pop, 팝=pop
장르 | 발라드 | ballad\w* | 발라드=ballad
장르 | 인디 | indie | 인디=indie
장르 | 록 | rock(?!ing), grunge, shoegaze | 락 발라드=rock ballad, 록 발라드=rock ballad, 인디록=indie rock, 인디락=indie rock, 록=rock, 락=rock, 슈게이징=shoegaze
장르 | 메탈 | metal(?!lic)\w* | 헤비메탈=heavy metal, 메탈=metal
장르 | 포크 | folk\w* | 포크송=folk, 포크=folk
장르 | 컨트리 | country, bluegrass | 컨트리=country
장르 | 전자음악 | electronic\w*, edm, house, techno, trance, future garage, dubstep | 일렉트로닉=electronic, 전자음악=electronic, 이디엠=EDM, 딥하우스=deep house, 하우스=house, 테크노=techno, 트랜스=trance, 덥스텝=dubstep
장르 | 신스웨이브 | synth-?wave, retrowave, chillwave, vaporwave, synth[- ]pop | 신스웨이브=synthwave, 칠웨이브=chillwave, 베이퍼웨이브=vaporwave, 신스팝=synth-pop
장르 | 앰비언트 | ambient | 앰비언트=ambient, 엠비언트=ambient
장르 | 뉴에이지 | new[- ]age | 뉴에이지=new age
장르 | 클래식 | classical, baroque, chamber music, orchestral | 클래식 기타=nylon-string classical guitar, 클래식=classical
장르 | 영화음악 | cinematic, film score, soundtrack, trailer | 시네마틱=cinematic, 영화 음악=cinematic film score, 영화 같=cinematic, 오에스티=soundtrack, 드라마=drama soundtrack, 전투=epic battle soundtrack
장르 | 게임음악 | video game, chiptune, 8-bit | 게임 음악=video game music, 칩튠=chiptune
장르 | 레게 | reggae\w*, ska, dub(?!step) | 레게=reggae
장르 | 라틴 | latin, salsa, tango, samba, flamenco | 라틴=latin, 살사=salsa, 탱고=tango, 삼바=samba, 플라멩코=flamenco
장르 | 왈츠 | waltz\w* | 왈츠=waltz
장르 | 행진곡 | march(?:ing)?(?: band)? | 행진곡=march
장르 | 가스펠/CCM | gospel, worship, ccm | 가스펠=gospel, 찬양=worship, 복음성가=gospel
장르 | 트로트 | trot | 트로트=Korean trot, 뽕짝=Korean trot
장르 | 국악 | korean traditional, traditional korean, gugak, pansori, gayageum, geomungo, haegeum, daegeum, janggu | 국악=Korean traditional music, 한국 전통=Korean traditional music, 퓨전 국악=Korean traditional music fusion, 사극=Korean traditional music for a historical drama, 판소리=pansori, 사물놀이=Korean traditional percussion, 풍물=Korean traditional percussion
장르 | 동양풍 | east asian | 동양풍=East Asian style
장르 | 중세/판타지 | medieval, fantasy | 중세=medieval, 판타지=fantasy
장르 | 중국 전통음악 | chinese (?:folk|traditional|opera), traditional chinese | 중국풍=traditional Chinese style, 중국 전통=traditional Chinese
장르 | 애니메이션 | anime | 애니메이션=anime soundtrack, 애니=anime soundtrack
장르 | 일본풍 | japanese (?:folk|traditional), traditional japanese | 일본풍=traditional Japanese style
장르 | 동요 | children'?s (?:song|music), nursery | 동요=children's song
장르 | 자장가 | lullab\w+ | 자장가=lullaby
장르 | 캐럴 | christmas, carol | 크리스마스=Christmas, 캐럴=Christmas carol, 캐롤=Christmas carol
장르 | 행사/광고 | corporate, commercial, jingle | 광고 음악=commercial jingle, 로고송=jingle
악기 | 피아노 | (?<!electric )piano\w* | 그랜드 피아노=grand piano, 피아노=piano
악기 | 전자 피아노 | electric piano, rhodes, wurlitzer, e-piano | 일렉트릭 피아노=electric piano, 일렉 피아노=electric piano, 전자 피아노=electric piano, 로즈=Rhodes electric piano
악기 | 어쿠스틱 기타 | acoustic guitar, acoustic (?:\w+ )?guitar, fingerstyle, fingerpick\w*, nylon[- ]string, classical guitar | 어쿠스틱 기타=acoustic guitar, 통기타=acoustic guitar, 핑거스타일=fingerstyle acoustic guitar, 나일론 기타=nylon-string guitar
악기 | 일렉 기타 | electric guitar, lead guitar, slide guitar, distort\w*, overdriven, clean guitar | 일렉트릭 기타=electric guitar, 일렉기타=electric guitar, 전자 기타=electric guitar, 일렉=electric guitar
악기 | 기타 | guitar | 기타=guitar
악기 | 우쿨렐레 | ukulele | 우쿨렐레=ukulele, 우크렐레=ukulele
악기 | 하프 | harp(?!sichord) | 하프=harp
악기 | 베이스 | (?<!sub[- ])bass(?![- ]?drum)\w*, sub-?[- ]?bass\w*, 808 | 슬랩 베이스=slap bass, 베이스 기타=bass guitar, 콘트라베이스=upright bass, 더블 베이스=upright bass, 베이스=bass
악기 | 드럼 | drum\w*, kick\w*, snare\w*, hi-?hat\w*, cymbal\w*, percussion, beat, rimshot | 베이스 드럼=bass drum, 킥=kick drum, 스네어=snare, 하이햇=hi-hats, 심벌=cymbals, 드럼=drums, 퍼커션=percussion, 타악기=percussion, 비트=beat
악기 | 쉐이커 | shaker, tambourine, bongo\w*, conga\w*, clap\w* | 쉐이커=shaker, 셰이커=shaker, 탬버린=tambourine, 봉고=bongos, 콩가=congas, 박수 소리=hand claps
악기 | 신스 | synth(?!wave|-?pop)\w* | 신디사이저=synthesizer, 신시사이저=synthesizer, 신스 패드=synth pads, 신스=synth
악기 | 패드 | (?:synth |atmospheric |string |lush |ambient |warm )?pads | 패드=pads
악기 | 오르간 | organ(?!ic)\w*, hammond | 오르간=organ
악기 | 바이올린/현악 | violin\w*, cello\w*, viola\w*, strings, string section, string quartet, fiddle, orchestral strings | 현악 사중주=string quartet, 현악기=strings, 현악=strings, 스트링=strings, 바이올린=violin, 비올라=viola, 첼로=cello
악기 | 오케스트라 | orchestra\w* | 오케스트라=orchestra, 관현악=orchestra
악기 | 색소폰 | sax\w* | 색소폰=saxophone, 섹소폰=saxophone, 색스폰=saxophone
악기 | 금관악기 | trumpet\w*, trombone\w*, brass\w*, horn(?: section|s)? | 금관악기=brass section, 관악기=horn section, 브라스=brass section, 트럼펫=trumpet, 트롬본=trombone, 호른=French horn
악기 | 플루트 | (?<!pan )flute\w* | 플루트=flute, 플룻=flute
악기 | 클라리넷/오보에 | clarinet\w*, oboe\w*, bassoon | 클라리넷=clarinet, 오보에=oboe
악기 | 하모니카 | harmonica | 하모니카=harmonica
악기 | 아코디언 | accordion | 아코디언=accordion
악기 | 종/벨 | bell\w*, chime\w*, glockenspiel\w*, celesta, music box | 오르골=music box, 글로켄슈필=glockenspiel, 종소리=bells, 풍경 소리=wind chimes, 벨=bells
악기 | 마림바/비브라폰 | marimba, vibraphone, xylophone, kalimba | 마림바=marimba, 비브라폰=vibraphone, 칼림바=kalimba, 실로폰=xylophone
악기 | 가야금 | gayageum, geomungo | 가야금=gayageum, 거문고=geomungo
악기 | 해금/대금 | haegeum, daegeum, danso, ajaeng, piri, taepyeongso | 해금=haegeum, 대금=daegeum, 단소=danso, 아쟁=ajaeng, 피리=piri, 태평소=taepyeongso
악기 | 장구/북 | janggu, kkwaenggwari, buk | 장구=janggu, 꽹과리=kkwaenggwari
악기 | 중국 악기 | dizi, erhu, guzheng, pipa | 얼후=erhu, 고쟁=guzheng
악기 | 휘파람 | whistl\w* | 휘파람=whistling
분위기 | 잔잔함 | calm\w*, gentl\w+, relax\w*, peaceful\w*, seren\w+, tranquil\w*, sooth\w+, mellow, laid[- ]back, chill, quiet\w*, soft(?:ly)?, healing, cozy, contemplative, delicate | 잔잔=calm, 아늑=cozy, 안정=calm and steady, 차분=calm, 고요=serene, 조용=quiet, 평화=peaceful, 평온=peaceful, 편안=relaxing, 힐링=healing, 부드러운=soft, 부드럽=soft, 부드러움=soft, 나른=mellow, 느긋=laid-back, 여유=laid-back, 포근=cozy, 은은=soft and subtle
분위기 | 따뜻함 | warm\w*, comforting, heartwarming | 따뜻=warm, 안전=safe and comforting, 안심=comforting, 따듯=warm, 훈훈=heartwarming, 따스=warm
분위기 | 밝음 | bright(?! (?:lead|tone|clean))\w*, cheerful\w*, uplifting, optimistic, happy, joy\w*, feel[- ]good, sunny, hopeful, fresh, refreshing | 밝은=bright, 밝고=bright, 밝게=bright, 밝음=bright, 행복=happy, 기쁜=joyful, 즐거운=cheerful, 즐겁=cheerful, 희망=hopeful, 희망찬=hopeful, 명랑=cheerful, 화사=bright, 상쾌=refreshing, 청량=refreshing and bright, 산뜻=fresh, 시원=refreshing, 청춘=youthful and bright
분위기 | 신남 | upbeat, groovy, dance(?:able)?, lively, energetic\w*, high[- ]energy, fun, party | 신나는=upbeat, 신나고=upbeat, 신남=upbeat, 신난=upbeat, 경쾌=upbeat and light, 활기=lively, 에너지=energetic, 흥겨운=lively, 흥겹=lively, 그루브=groovy, 그루비=groovy, 댄스=dance, 축제=festive and lively, 파티=party, 응원=lively cheering anthem, 역동=energetic and dynamic
분위기 | 통통 튐 | bouncy, playful\w*, quirky, whimsical | 통통 튀는=bouncy and playful, 통통=bouncy, 톡톡 튀는=playful, 장난스러운=playful, 장난기=playful, 귀여운=cute and playful, 귀엽=cute and playful, 발랄=playful and bright, 깜찍=cute and playful, 익살=quirky
분위기 | 격렬함 | explosive\w*, aggressive\w*, intense, fiery, relentless, furious, hard[- ]hitting, fierce | 격렬=intense, 강렬=intense, 폭발=explosive, 거친=aggressive, 거칠=aggressive, 공격=aggressive
분위기 | 웅장함 | epic, majestic, grand(?! piano), triumphant, anthemic, soaring, powerful, massive | 웅장=epic and majestic, 장엄=majestic, 거대=massive, 벅찬=soaring, 파워풀=powerful, 승리=triumphant
분위기 | 슬픔 | sad\w*, melanchol\w+, sorrow\w*, heartbreak\w*, mournful, bittersweet, lonel\w+ | 슬픈=sad, 슬프=sad, 슬픔=sad, 우울=melancholic, 쓸쓸=lonely and melancholic, 외로운=lonely, 외롭=lonely, 애절=heartbreaking, 애잔=bittersweet, 서글=melancholic, 이별=farewell and heartbreak, 씁쓸=bittersweet
분위기 | 그리움 | nostalg\w+, wistful, longing, retro, vintage | 그리운=nostalgic, 아련=wistful, 그리움=nostalgic, 추억=nostalgic, 향수=nostalgic, 옛날=vintage, 복고=retro, 레트로=retro, 빈티지=vintage
분위기 | 몽환 | dream\w*, ethereal, hazy, floating, otherworldly, psychedelic | 몽환=dreamy, 꿈같은=dreamy, 꿈꾸는=dreamy, 사이키델릭=psychedelic, 환상=fantastical and dreamy
분위기 | 신비 | myster\w+, mystical, enigmatic, magical, enchant\w+ | 신비=mysterious, 마법=magical
분위기 | 어두움 | dark\w*, ominous, eerie, haunting\w*, brooding, tense, suspense\w*, sinister, horror, uneasy | 어두운=dark, 어둡=dark, 어두움=dark, 무서운=eerie, 무섭=eerie, 공포=horror, 긴장=tense, 음산=eerie, 불안=uneasy
분위기 | 로맨틱 | romantic\w*, love(?:ly)?, tender\w*, intimate, sweet | 로맨틱=romantic, 낭만=romantic, 사랑스러운=lovely, 설레는=heart-fluttering and romantic, 설렘=heart-fluttering and romantic, 달콤=sweet, 사랑=love
분위기 | 세련됨 | sophisticated, sleek, stylish, elegant\w*, classy, polished, urban | 세련=sophisticated, 우아=elegant, 고급=elegant, 도시=urban, 스타일리시=stylish
~분위기 | 아름다움 | beaut\w+ | 아름다운=beautiful, 아름답=beautiful, 아름다움=beautiful, 예쁜=beautiful, 예쁘=beautiful
~분위기 | 감성 | emotional\w*, emotive, heartfelt, introspective, soulful, expressive | 감성=emotional, 스피리추얼=spiritual, 감동=moving and emotional, 서정=lyrical, 진솔=heartfelt, 먹먹=deeply emotional
~분위기 | 멋짐 | cool | 멋진=cool, 멋있=cool, 쿨한=cool
~분위기 | 묵직함 | heavy, deep, booming | 묵직=deep and heavy, 깊은=deep, 무거운=heavy, 날카로운=sharp
~분위기 | 귀에 감김 | catchy, hook\w* | 중독성=catchy, 캐치=catchy, 리드미컬=rhythmic, 반짝이는=sparkling, 반짝=sparkling
~분위기 | 깨끗함 | clean, crisp, clear | 깨끗=clean, 맑은=clear and pure, 맑고=clear and pure, 투명=transparent, 청아=clear and pure
~분위기 | 공간감 | spacious, atmospheric, reverb\w*, airy, wide | 공간감=spacious, 울림=reverberant, 넓은=wide, 광활=vast
~분위기 | 단순함 | minimal\w*, simple, sparse | 미니멀=minimal, 단순=simple, 심플=simple, 소박=simple and humble
~분위기 | 화려함 | lush, rich | 화려=lush and rich, 풍성=lush, 풍부=rich
빠르기 | 느림 | slow\w*, downtempo, leisurely | 느린=slow tempo, 느리=slow tempo, 천천=slow tempo, 슬로우=slow tempo
빠르기 | 빠름 | fast\w*, uptempo, rapid\w*, up-tempo | 빠른=fast tempo, 빠르=fast tempo, 업템포=uptempo, 질주=driving and fast
목소리 | 여자 목소리 | female | 여성 보컬=female vocal, 여자 보컬=female vocal, 여성 목소리=female vocal, 여자 목소리=female vocal, 여보컬=female vocal, 소녀=young female vocal
목소리 | 남자 목소리 | male | 남성 보컬=male vocal, 남자 보컬=male vocal, 남성 목소리=male vocal, 남자 목소리=male vocal, 남보컬=male vocal, 소년=young male vocal
목소리 | 합창/코러스 | choir\w*, choral, backing vocals, background vocals, vocal harmon\w+ | 합창=choir, 성가대=choir, 코러스=backing vocals, 화음=vocal harmonies
목소리 | 허밍 | humming, vocalization\w*, vocalise | 허밍=humming
목소리 | 랩 | rap(?:per|ping)?\b | 랩=rap
~목소리 | 노래 | vocal\w* | 보컬=vocal, 목소리=vocal, 속삭이는=whispered, 속삭=whispered
~소리 | 레코드 잡음 | vinyl, crackle, tape hiss | 레코드 잡음=vinyl crackle, 바이닐=vinyl crackle, 엘피=vinyl
~소리 | 빗소리 | rain\w* | 빗소리=rain sounds, 비 오는 날=rainy day, 비오는=rainy, 비 내리는=rainy
~소리 | 자연 | nature, birdsong, bird\w*, ocean, waves, forest | 새소리=birdsong, 파도 소리=ocean waves, 파도=ocean waves, 자연스러운=natural, 자연스럽=natural, 자연=nature, 숲속=forest, 숲=forest, 바다=ocean, 바람=wind, 강가=riverside, 시냇물=stream
~소리 | 밤 | night\w*, midnight, evening | 새벽=late night before dawn, 한밤=midnight, 밤하늘=night sky, 밤=night, 저녁=evening, 노을=sunset, 별빛=starlight, 우주=outer space
~소리 | 계절 | spring(?!y), summer\w*, autumn\w*, winter\w*, snow\w* | 봄날=spring day, 봄=spring, 여름=summer, 가을=autumn, 겨울=winter, 눈 내리는=snowy
~소리 | 아침 | morning, dawn, sunrise | 아침=morning, 햇살=sunlight
~소리 | 장소 | cafe, café, club, street, road | 카페=cafe, 클럽=club, 드라이브=night drive, 여행=travel, 산책=walking, 공부=study, 집중=focus, 수면=sleep, 명상=meditation, 요가=yoga, 운동=workout, 휴식=rest, 결혼식=wedding, 생일=birthday, 모험=adventure, 벚꽃=cherry blossoms, 바닷가=seaside
~짜임 | 선율 | melod\w+ | 선율=melody, 멜로디=melody, 아르페지오=arpeggios, 화성=harmony, 리듬=rhythm, 리프=riff, 솔로=solo
~짜임 | 고조 | build\w*, crescendo, climax | 점점 커지는=gradually building, 고조=building, 점점=gradually, 클라이맥스=powerful climax, 드롭=drop, 반복=repetitive, 후렴=chorus, 전주=intro, 인트로=intro, 도입부=intro, 오프닝=opening theme, 간주=interlude
~짜임 | 반주 | backing track, accompaniment | 연주곡=instrumental, 반주=accompaniment, 배경음악=background music, 배경 음악=background music, 비지엠=background music
~짜임 | 시대 | [1-2]?\d0s, '\d0s | 년대=s
"""

# 뜻을 더하지 않는 말. 바꾸지 못해도 알리지 않는다
EMPTY = set("느낌 느낌의 느낌이 느낌으로 분위기 분위기의 분위기로 분위기가 음악 곡 곡으로 노래 스타일 스타일의 풍 풍의 장르 사운드 사운드의 소리 소리가 매력 매력이 매력의 "
            "있는 있고 있게 있음 좋은 좋고 좋을 듣기 들을 때 위한 같은 나는 나고 나오는 되고 되며 되어 들어간 들어가는 들어가고 들리는 곁들인 그리고 하는 되는 넣은 넣어 넣고 중심 중심의 중심으로 위주 위주로 "
            "이 그 저 것 수 등 및 와 과 의 을 를 은 는 가 에 에서 로 으로 도 만 더 좀 아주 매우 정말 너무 살짝 약간 조금 한 하고 템포 템포의 템포로 빠르기 악기 연주 연주가 연주의 "
            "만들어줘 만들어 주세요 해줘 해주세요 원해 부탁 부탁해 어울리는 가득한 가득 담은 담긴 주는 색 톤 톤의 날 속 함께 어우러진 어우러지는 흐르는 이어지는 듣는 들려주는 섞은 섞인 해지는 지는 중심이 마음 내는 쓰는 쓴 연주하는 부르는 큰 작은".split())
_END = (r"(?:스러운|스럽고|스럽게|스러움|로운|로움|롭고|롭게|적인|적이고|적이며|적으로|적|하면서도|하면서|하고|하며|하게|한데|한|함|해서|하지만|히|찬|차고|거리는|감|있는|있고|있게|있음|"
        r"으로|이고|이며|이나|에서|에는|에|은|는|이|가|을|를|의|과|와|랑|도|만|로|들이|들|고|게|풍의|풍)*")
_NO = r"(?:\s*(없이|없는|없고|없음|빼고|빼줘|제외하고|제외|말고))?"
HANGUL = re.compile(r"[가-힣]")


# 내 단어장에 '아늑한'이라고 적어도 '아늑하고', '아늑하게'까지 알아보도록 떼는 말끝
_TAIL = re.compile(r"(?:스러운|스럽고|스럽게|로운|롭고|롭게|적인|적이고|적으로|하면서|하고|하며|하게|한|함|있는|있고|있게)$")
_bare = lambda s: re.sub(r"\s", "", s)  # noqa: E731


def _read() -> tuple:
    rows, ko, base = [], {}, []
    for line in TABLE.strip().splitlines():
        kind, label, en, words = (x.strip() for x in line.split(" | "))
        # 하이픈으로 이어진 말의 일부도 찾되, 다른 낱말 속의 글자는 찾지 않는다
        rows.append((kind.lstrip("~"), label, kind[0] != "~", re.compile(r"(?<![a-z0-9])(?:" + "|".join(x.strip() for x in en.split(",")) + r")s?(?![a-z0-9])", re.I)))
        for w in words.split(", "):
            k, v = w.split("=")
            if _bare(k) not in ko:                         # 띄어쓰기만 다른 말은 한 번만 보인다
                base.append({"ko": k, "en": v, "kind": kind.lstrip("~")})
            ko[_bare(k)] = (v, k)
    return rows, ko, base


def _finder(ko: Dict[str, Tuple[str, str]]) -> "re.Pattern[str]":
    spaced = lambda k: r"\s*".join(map(re.escape, k.split(" ")))  # noqa: E731 (띄어쓰기는 달라도 된다)
    alts = [(r"(?<![가-힣])" + spaced(k) + r"(?=" + _END + r"(?![가-힣]))" if len(k) == 1 else spaced(k)) for _, k in sorted(ko.values(), key=lambda x: -len(x[1]))]
    return re.compile("(" + "|".join(alts) + ")" + _END + _NO)


ROWS, KO, BASE = _read()
_lock, _kept = threading.RLock(), {}  # type: ignore[var-annotated]


# ---------- 내 단어장 ----------
def _text() -> str:
    """단어장.txt의 내용. 없으면 빈 글이고, 읽지 못하면 오류를 낸다(빈 것으로 여기고 덮어쓰지 않게)"""
    try:
        raw = MINE.read_bytes()
    except FileNotFoundError:
        return ""
    for code in ("utf-8-sig", "cp949"):                    # 메모장에서 ANSI로 저장한 것도 읽는다
        try:
            return raw.decode(code).replace("\r\n", "\n")
        except UnicodeDecodeError:
            pass
    raise ValueError(f"{MINE.name}의 글자를 읽지 못했습니다. 메모장에서 UTF-8로 다시 저장해 주세요.")


def _pair(ko: str, en: str) -> Tuple[str, str]:
    ko, en = " ".join(ko.split()), " ".join(en.split())
    if not HANGUL.search(ko) or re.search(r"[=＝#]", ko) or len(ko) > 40:
        raise ValueError("왼쪽에는 바꿀 한국어를 40자 안으로 적어 주세요.")
    if HANGUL.search(en) or len(en) > 120:
        raise ValueError("오른쪽에는 보낼 영어를 120자 안으로 적어 주세요.")
    return ko, en


def _line(line: str) -> Any:
    """한 줄 -> (한국어, 영어). 빈 줄과 설명은 None, 읽지 못하면 오류"""
    if not line.strip() or line.lstrip().startswith("#"):
        return None
    m = re.match(r"(.+?)\s*[=＝]\s*(.*)$", line)
    if not m:
        raise ValueError("가운데에 =가 없습니다.")
    return _pair(m[1], m[2])


def mine() -> Dict[str, Any]:
    """내 단어장의 말(words)과 읽지 못한 줄(bad)"""
    got, bad = {}, []
    for i, l in enumerate(_text().split("\n"), 1):
        try:
            p = _line(l)
            if p:
                got[_bare(p[0])] = p
        except ValueError as e:
            bad.append(f"{i}번째 줄 '{l.strip()[:30]}': {e}")
    return {"words": [{"ko": k, "en": v} for k, v in got.values()], "bad": bad}


def ensure_file() -> Path:
    """단어장.txt가 없으면 기본 안내 주석과 함께 만든다"""
    with _lock:
        if not MINE.exists():
            tmp = MINE.with_name(f"{MINE.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(HEAD.strip() + "\n", encoding="utf-8")
            os.replace(tmp, MINE)
        return MINE


def put(ko: str, en: str) -> Dict[str, str]:
    """말을 넣거나 바꾼다. 파일의 다른 줄은 그대로 둔다. en이 None이면 지운다"""
    ko, new = _pair(ko, en or "")
    with _lock:
        rows, done = _text().split("\n") if MINE.exists() else HEAD.split("\n"), en is None
        out = []
        for l in rows:
            try:
                hit = (_line(l) or ("",))[0]
            except ValueError:
                hit = ""
            if _bare(hit) != _bare(ko):
                out.append(l)
            elif not done:
                out.append(f"{ko} = {new}")
                done = True
        while out and not out[-1].strip():
            out.pop()
        tmp = MINE.with_name(f"{MINE.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text("\n".join(out + ([] if done else [f"{ko} = {new}"])) + "\n", encoding="utf-8")
        os.replace(tmp, MINE)
    return {"ko": ko, "en": new}


def _rules() -> tuple:
    """지금 쓸 단어: 처음부터 있는 말 위에 내 단어장을 얹는다. 파일이 바뀌었을 때만 다시 만든다"""
    with _lock:
        try:
            s = MINE.stat()
            now = (str(MINE), s.st_mtime_ns, s.st_size)
        except OSError:
            now = (str(MINE), 0, 0)
        if _kept.get("at") != now:
            ko, quiet = dict(KO), set(EMPTY)
            try:
                own = mine()["words"]
            except (OSError, ValueError):                  # 까닭은 단어장 창에 보인다
                own = []
            for w in own:
                k = _bare(w["ko"])
                stem = _TAIL.sub("", w["ko"])
                same = re.search(r"(?:한|하고|하며|하게|함)$", k)   # '나른한'과 '나른'은 같은 말이지만 '도시적인'과 '도시'는 아니다
                if w["en"] or k in KO:
                    ko[k] = (w["en"], w["ko"])
                    if len(_bare(stem)) > 1 and (same or _bare(stem) not in KO):
                        ko[_bare(stem)] = (w["en"], stem)
                else:
                    quiet.add(k)
            _kept.update(at=now, use=({k: v[0] for k, v in ko.items()}, _finder(ko), quiet))
        return _kept["use"]


_NOT = re.compile(r"(?:rather than|instead of|without|avoid\w*|lack\w*|\bno|\bnot|n't|free of|devoid of|like)(?:\s+(?:[\w'-]+\s+){0,3}|\s*)$", re.I)


def english(text: str) -> Dict[str, Any]:
    """설명을 영어로 바꾼다. text는 보낼 글, unknown은 바꾸지 못해 뺀 말, changed는 바꿨는지.

    아는 말이 하나도 없으면 적은 그대로 돌려주고 changed는 False다.
    """
    text = (text or "").strip()
    if not HANGUL.search(text):
        return {"text": text, "unknown": [], "changed": False}
    ko, find, quiet = _rules()
    out: List[str] = []
    unknown: List[str] = []
    hits = 0

    def rest(gap: str) -> List[str]:
        """단어장에 없는 부분. 영어와 숫자는 그대로 두고 한국어는 뺀다"""
        keep = []
        for w in gap.split():
            if not HANGUL.search(w):
                keep.append(w)
                continue
            bare = re.sub(r"[^가-힣]", "", w)
            if not {bare, re.sub(_END + "$", "", bare)} & quiet and bare not in unknown:
                unknown.append(bare)
            keep += re.findall(r"[A-Za-z0-9][\w&'./-]*", HANGUL.sub(" ", w))
        return keep

    for part in re.split(r"[,，、·;\n]+|[.!?]+(?=\s|$)", text):
        if not HANGUL.search(part):
            piece = part.strip()
        else:
            words, at = [], 0
            for m in find.finditer(part):
                words += rest(part[at:m.start()])
                en = ko[_bare(m[1])]
                if en:                                     # 내 단어장에서 비워 둔 말은 조용히 뺀다
                    hits += 1
                    words.append(f"no {en}" if m[2] else en)
                at = m.end()
            words += rest(part[at:])
            piece = re.sub(r"(\d) s\b", r"\1s", " ".join(dict.fromkeys(words)))   # 80년대 -> 80s
        if piece and piece not in out:
            out.append(piece)
    if not hits:
        return {"text": text, "unknown": unknown, "changed": False}
    return {"text": ", ".join(out), "unknown": unknown, "changed": True}


def tags(text: str) -> List[Dict[str, Any]]:
    """영어 글에 나오는 장르, 악기, 분위기. '~없이', '~보다는', '~처럼'에 걸린 말은 세지 않는다"""
    out, text = [], _GLOSS.sub("", text or "")             # 장구를 풀어 적은 'Korean hourglass drum'을 드럼으로 읽지 않는다
    for kind, label, firm, find in ROWS:
        if any(not _NOT.search(text[max(0, m.start() - 48):m.start()]) for m in find.finditer(text)):
            out.append({"kind": kind, "label": label, "firm": firm})
    if any(t["label"] in ("어쿠스틱 기타", "일렉 기타") for t in out):
        out = [t for t in out if t["label"] != "기타"]
    if any(t["label"] == "신스" for t in out):
        out = [t for t in out if t["label"] != "패드"]
    return out


def compare(asked: str, plan: str, instrumental: bool = False, bpm: Any = None) -> Dict[str, Any]:
    """보낸 설명과 Flash의 계획을 견준다. tags의 asked는 요청에도 있는 말, missing은 요청했는데 계획에 없는 말"""
    want, have = tags(asked), tags(plan)
    names, wanted = {t["label"] for t in have}, {t["label"] for t in want}
    if names & {"어쿠스틱 기타", "일렉 기타"}:
        names.add("기타")
    if names & {"메탈", "펑크 록"}:
        names.add("록")
    if re.search(r"\bpads\b", plan or "", re.I):          # 신스가 있으면 꼬리표에서는 뺀다
        names.add("패드")
    for label, ok in (("느림", bpm and float(bpm) <= 90), ("빠름", bpm and float(bpm) >= 120)):   # 글에 없어도 숫자로 안다
        if ok and label in wanted - names:
            names.add(label)
            have.append({"kind": "빠르기", "label": label, "firm": True})
    guitar = {"어쿠스틱 기타", "일렉 기타"} if "기타" in wanted else set()
    show = [{"label": t["label"], "asked": t["label"] in wanted or t["label"] in guitar} for t in have if t["kind"] in ("장르", "악기", "분위기", "빠르기", "목소리") and t["firm"]]
    show.sort(key=lambda t: not t["asked"])
    voice = [t["label"] for t in have if t["kind"] == "목소리" and t["firm"]]
    return {"tags": show, "missing": [t["label"] for t in want if t["firm"] and t["label"] not in names],
            "voice": bool(instrumental and voice)}


# ---------- 국악 ----------
# Flash는 국악이나 한국 악기를 부탁해도 계획을 중국 악기로 쓴다(진짜 계획 52개에 한국 악기가 하나도 없었다). 소리는 계획을 따르므로 계획의 악기를 바꿔 보낸다
PLAYS = {"gayageum": "Korean zither", "geomungo": "Korean six-string zither", "haegeum": "Korean two-string fiddle", "ajaeng": "Korean bowed zither", "daegeum": "Korean bamboo flute",
         "danso": "small Korean bamboo flute", "piri": "Korean double-reed pipe", "taepyeongso": "Korean shawm", "janggu": "Korean hourglass drum", "kkwaenggwari": "small Korean gong", "buk": "Korean barrel drum"}
_GLOSS = re.compile(rf" \((?:{'|'.join(PLAYS.values())})\)")
_GUGAK = {"국악", "가야금", "해금/대금", "장구/북"}
_ELSE = re.compile(r"\b(?:chin(?:a|ese)|japan(?:ese)?|asian|middle eastern|arabic|indian|mongolian|guzheng|guqin|erhu|dizi|pipa|koto|shamisen|shakuhachi|taiko|oud|sitar|tabla)\b", re.I)
# (바꿀 악기, 뒤에 붙는 말, 한국 악기. 앞의 것을 쓰고, 뒤의 것을 부탁했으면 그것을 쓴다)
_SWAP = [(re.compile(rf"\b(?:(?:traditional |ancient )?(?:chinese|japanese|middle eastern|asian) )?(?:{a}|(?:chinese|japanese) (?:bamboo )?(?:{b}))(?: (?:{b})\b)?(?:(?: or| /|/)(?: an?)?(?: similar)?(?: chinese| middle eastern)? (?:{a}|{b})\b)*(?:\s*\([^)]*\))?(?!\w)", re.I), to) for a, b, to in (
    ("guzheng|guqin|yangqin|koto", "zither|harp", ("gayageum", "geomungo")),
    ("pipa|ruan|liuqin|sanxian|shamisen|oud|sitar", "lute", ("geomungo", "gayageum")),
    ("erhu|gaohu|zhonghu|huqin|morin khuur", "fiddle|violin", ("haegeum", "ajaeng")),
    ("dizi|xiao|bawu|hulusi|shakuhachi|bansuri", "(?:bamboo )?flute", ("daegeum", "danso", "piri")),
    ("suona", "shawm|oboe", ("taepyeongso", "piri")),
    ("taiko", "drums?", ("buk", "janggu")),
    ("tabla|djembe|darbuka", "drums?", ("janggu", "buk")))]
# 길게 이어지는 소리를 내는 악기. 뜯는 가야금과 피아노만으로 만든 곡은 오르골처럼 들렸다(2026-12-25, 사용자)
_LONG = ("daegeum", "haegeum", "ajaeng", "piri", "danso", "taepyeongso")
# 국악만 부탁했을 때 계획에 섞인 서양 악기를 바꿀 것
_WEST = [(re.compile(rf"(?<!-)\b(?:{a})\b", re.I), to) for a, to in (
    ("violins?|violas?", "haegeum"), ("cellos?", "ajaeng"), ("(?:bamboo )?flutes?", "daegeum"),
    ("(?:(?:acoustic|nylon-string|steel-string|classical|spanish) )*(?<!bass )(?<!electric )guitars?", "geomungo"), ("(?:grand )?pianos?|music box(?:es)?", "gayageum"))]


def gugak(asked: str) -> bool:
    """국악이나 한국 악기를 부탁한 설명(영어)인지"""
    return any(t["label"] in _GUGAK for t in tags(asked))


def korean(asked: str, plan: str, lead: bool = True) -> str:
    """국악을 부탁했으면 계획에 나온 중국 악기를 한국 악기로 바꾼다. 부탁한 악기가 빠졌거나, 악기를 적지 않았는데
    부는 악기나 켜는 악기, 장단을 치는 악기가 없으면 앞에 적는다. 다른 장르나 서양 악기를 부탁하지 않았으면 서양 악기도 바꾼다.

    lead가 거짓이면 노래와 겹치는 가락 악기는 부탁했을 때만 넣는다(보컬의 반주). 국악을 부탁하지 않았으면 그대로 돌려준다.
    """
    if not plan or not gugak(asked):
        return plan
    named = lambda t: [k for k in PLAYS if re.search(rf"\b{k}\b", t, re.I)]  # noqa: E731
    want, out = named(asked), _GLOSS.sub("", plan)         # 이미 바꾼 계획(고른 계획)이 다시 와도 같은 글이 나온다
    if not want:                                           # 사물놀이는 타악기로, 판소리는 북 하나로 한다
        want = ["janggu", "buk", "kkwaenggwari"] if re.search("percussion", asked, re.I) else ["buk"] if re.search("pansori", asked, re.I) else []
    if not _ELSE.search(asked):                            # 다른 나라 악기도 함께 부탁했으면 그대로 둔다
        for find, to in _SWAP:
            if to[0] == "geomungo" and not re.search("gayageum", out, re.I):
                to = to[::-1]                              # 뜯는 악기가 하나뿐이면 가야금
            to = next((k for k in to if k in want), to[0])
            out = find.sub(lambda m: to.capitalize() if m[0][0].isupper() and not out[:m.start()].rstrip()[-1:].isalpha() else to, out)
        out = re.sub(r"\bwuxia\b", "Korean historical drama", out, flags=re.I)
        out = re.sub(r"\b(?:East Asian|Middle Eastern|Chinese|Japanese|Asian|Oriental)\b", "Korean", out, flags=re.I)
        out = re.sub(r"\bKorean(?:(?:,| or| and|,? and/or) Korean)+\b", "Korean", out)
        out = re.sub(r"\b(haegeum) or (?:an? )?violin\b", r"\1", out)
        others = [t for t in tags(asked) if t["kind"] in ("장르", "악기") and t["label"] not in _GUGAK]
        if lead and not others and not re.search("fusion", asked, re.I):
            for find, to in _WEST:
                if to == "gayageum" and re.search("gayageum", out, re.I):
                    to = "geomungo"                        # 가야금이 이미 있으면 피아노 자리는 거문고
                out = find.sub(to, out)
            out = re.sub(r"\b(?:Spanish|Latin|Flamenco|Celtic)(?: or (?:Spanish|Latin|Flamenco|Celtic))?\b", "Korean", out, flags=re.I)
    have = named(out)
    more = [k for k in want if k not in have]
    if not want and not lead:
        more = [] if have else ["gayageum", "janggu"]
    elif not want:
        more = ["gayageum"] * (not have) + ["daegeum", "haegeum"] * (not {*have} & {*_LONG}) + ["janggu"] * (not {*have} & {"janggu", "buk"})
    if more:
        both = lambda ks: (lambda n: ", ".join(n[:-1]) + " and " * (len(n) > 1) + n[-1])([f"a {k}" for k in ks])  # noqa: E731
        sing, rest = [k for k in more if k in _LONG], [k for k in more if k not in _LONG]
        if sing:                                           # 가락은 길게 이어지는 악기가 맡고, 뜯는 악기는 받친다
            out = re.sub(r"\b(?:led|driven) by (?=(?:an? |the )?(?:[\w-]+,? ){0,3}(?:gayageum|geomungo|piano)\b)", "accompanied by ", out)
            head = f"in which {both(sing)} {'carry' if len(sing) > 1 else 'carries'} the main melody in long, bending notes" + (f", with {both(rest)}" if rest else "")
        else:
            head = f"featuring {both(rest)}"
        out = f"A Korean traditional (gugak) piece {head}. {out}"
    out = re.sub(rf"\b([Aa])n (?=(?:{'|'.join(k for k in PLAYS if k != 'ajaeng')}|Korean)\b)", r"\1 ", out)
    out = re.sub(r"\b([Aa]) (?=ajaeng\b)", r"\1n ", out)
    for k in named(out):                                   # 처음 나올 때 어떤 악기인지 풀어 적는다
        if f"({PLAYS[k]})" not in out:
            out = re.sub(rf"\b({k})\b(?!['’(-]| \()", rf"\1 ({PLAYS[k]})", out, count=1, flags=re.I)
    return out if len(out) <= 2048 else out[:2048].rsplit(". ", 1)[0] + "."
