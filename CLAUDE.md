# 이어서 작업할 때

먼저 README.md를 읽는다. 2026-12-22에 시험판(`vox_test`)을 본체로 올리고 ACE-Step 1.5와 `engine` 폴더를 지웠다. 곡은 ACE Music V1 Flash로만 만든다.

- `outputs`(ACE-Step으로 만든 곡)는 건드리지 않는다. 화면에서도 읽기만 한다. 새 곡은 `songs`에 저장한다.
- 멜로디, 박자, 가사 계산은 `voxdraft/`가 맡는다. 사용법은 `voxdraft/SKILL.md`. 화면 코드에서 다시 계산하지 않는다.
- 실행 파이썬은 `find_python.bat`이 고른다. 지금은 `.venv\Scripts\python.exe`(3.11)이고 `setup_pc.bat`이 만들었다. 필요한 패키지는 이미 있으므로 새로 설치하지 않는다.
- Windows에서는 재생 중인 파일을 옮기거나 지울 수 없다. `vox.py`의 `patient`와 `vox.js`의 `voxStop`이 그 처리다.
- VOX Factory의 `.vfp`는 비공개 형식이라 열거나 고치지 않는다. 사이트를 자동으로 누르는 기능도 만들지 않는다.

## ACE Music V1 Flash

- **그래픽 메모리를 쓰는 일은 사용자가 시킬 때만 한다.** 설치와 확인 중에 `service start`, `serve`, `run`을 부르지 않는다.
- 설치와 업데이트는 `install_flash.bat`(→ `studio/flash_setup.py`)이 한다. 위치는 `ace_music/`. 실행 환경에 절대 경로가 들어가므로 이 폴더는 옮기지 않는다.
- 2026-12-17에 0.3.0 설치. RTX 5070 Ti Laptop 12GB, 언어 모델은 `lm-int8`로 자동 선택됨. 최신은 0.3.3(2026-12-21)이고 아직 업데이트하지 않았다.
- 스튜디오가 어떻게 끝나든 `flash.py`의 `guard`가 띄운 도우미가 Flash를 끈다(다른 스튜디오가 열려 있으면 두고, 결과는 `ace_music/stop.log`). 그래서 서버를 다시 켜면 Flash도 꺼진다. 프로세스 트리째 끝내면(`taskkill /T`) 도우미도 죽어 Flash가 남는다.
- 연결은 `studio/flash.py`. 로컬 HTTP API(127.0.0.1:23765)를 쓴다. 문서: https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/API.md
- 키 표기는 플랫만 `♭`, 샵은 `#`이다(`B♭ major`, `F# minor`). 음악 토큰은 1초에 25개이고, 이벤트의 `seconds`는 걸린 시간이다.
- 12-17의 이벤트 기록에는 `abc_final`이 없다. 이벤트로 악보가 오지 않으면 `/api/sessions/{id}/score`로 받는다.
- 드래프트 모델(`--with-drafter`)은 권하지 않는다. Windows 노트북 GPU에서 충돌한다는 미해결 이슈가 있다(12-22 기준): https://github.com/ACE-Music/ACE-Music-V1-Flash/issues/187

## 확인한 것과 못 한 것 (2026-12-22, 0.3.0)

- 고친 코드로 실제 곡 확인: 한국어 노래 106.8초를 68초에 생성. 요청한 언어(ko), 키(F# minor), BPM(92, 악보 93)대로 나왔고 `length`가 아니라 `stop`으로 끝났다. 켜는 데 2~3분 걸린다.
- `이 곡에 보컬`: 악보의 멜로디가 실제 노래와 맞았다. 모델이 마지막 후렴을 두 번 불러 음표가 가사의 두 배가 됐고, 가사에 후렴을 한 번 더 적으니 해결됐다.
- `Flash로 반주 만들기`: 화음 이름만 있는 악보로는 전곡 일치율이 56%, 44%였다(원곡 89%). 악기 성부에 화음을 8분음표로 펼쳐 적으니 99%, 96%가 됐다(`voxdraft/scripts/score.py`의 `mute`). 짧은 비교 세 곡 가운데 악기 멜로디가 이미 있는 곡은 원래도 91%, 94%여서 차이가 없었다(86%, 95%).
- 첫 마디가 비어 있으면 Flash가 그 마디를 건너뛰고 시작해서, 첫 화음을 곡 시작부터 채운다.
- 일치율은 `audio.triads`로 잰다. `audio.harmony`는 추정한 조 밖의 화음에 감점을 주어, 맞게 연주한 반주도 낮게 나왔다(`Flash_시험곡`의 f1, f2에 저장된 58%, 61%는 이전 방식의 값).
- 소리는 측정만 했다. 발음과 음질, 반주에 목소리가 섞이는지는 사람이 들어 봐야 한다.
