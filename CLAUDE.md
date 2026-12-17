# 이어서 작업할 때

먼저 README.md를 읽는다. 이 폴더는 바깥 AI_Music_Studio를 개편하기 전의 시험판이다.

- 바깥의 `studio`, `outputs`, `uploads`, `engine`은 사용자가 개편을 확인하기 전까지 고치지 않는다. `engine/checkpoints`와 `outputs`는 그 뒤에도 건드리지 않는다.
- 멜로디, 박자, 가사 계산은 `voxdraft/`가 맡는다. 사용법은 `voxdraft/SKILL.md`. 화면 코드에서 다시 계산하지 않는다.
- 실행 파이썬은 `..\engine\.venv\Scripts\python.exe`(3.11). 필요한 패키지는 이미 있으므로 새로 설치하지 않는다. 바깥에 engine이 없는 PC에서는 `setup_pc.bat`이 이 폴더에 `.venv`를 만든다.
- engine이 없으면 ACE-Step 관련 화면은 숨기고 Flash만 쓴다(`no-ace-step`).
- Windows에서는 재생 중인 파일을 옮기거나 지울 수 없다. `vox.py`의 `patient`와 `vox.js`의 `voxStop`이 그 처리다.
- VOX Factory의 `.vfp`는 비공개 형식이라 열거나 고치지 않는다. 사이트를 자동으로 누르는 기능도 만들지 않는다.

## 원본에 반영하는 순서 (사용자가 확인한 뒤)

1. 바깥 `studio`와 `README.md`, `start_studio.bat`을 `studio_backup_날짜`로 복사한다.
2. `vox_test/install_flash.bat`을 바깥으로, `vox_test/studio`의 파일을 바깥 `studio`로, `vox_test/voxdraft`를 바깥 `voxdraft`로 복사한다.
3. `vox_test/vox_projects`를 바깥으로 옮긴다. 폴더째 옮겨도 열린다.
4. `start_studio.bat`으로 켜서 기존 탭 네 개와 VOX 탭을 확인하고, README에 VOX 설명을 더한다.

## ACE Music V1 Flash

- 설치는 `install_flash.bat`(→ `studio/flash_setup.py`)이 한다. 위치는 바깥 `ace_music/`. 실행 환경에 절대 경로가 들어가므로 이 폴더는 옮기지 않는다.
- **그래픽 메모리를 쓰는 일은 사용자가 시킬 때만 한다.** 설치와 확인 중에 `service start`, `serve`, `run`을 부르지 않는다.
- 2026-12-17 설치 완료. RTX 5070 Ti Laptop 12GB, 언어 모델은 `lm-int8`로 자동 선택됨. 폴더 이름이 정밀도에 따라 달라진다.
- 연결은 `studio/flash.py`. 로컬 HTTP API(127.0.0.1:23765)를 쓴다. 문서: https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/API.md
- Flash는 서버와 별개의 프로세스라 서버를 꺼도 남아 그래픽 메모리를 잡는다. `server.py`가 켤 때 `studio/flash_guard.py`를 따로 띄워, 서버가 끝나면 `/api/shutdown`을 보낸다. 시험용 서버를 띄울 때는 `STUDIO_KEEP_FLASH=1`로 켜야 사용자의 Flash를 끄지 않는다. 2026-12-17 실제 Flash로 확인: 서버 프로세스만 강제로 끄자 10초 만에 Flash가 모두 꺼지고 그래픽 메모리가 15.6GB에서 3.0GB로 줄었다. Flash를 다시 켜는 데는 약 5분 걸린다.
- 2026-12-17 다른 PC(RTX 5080 16GB, `ace_music`이 이 폴더 안)에서 1, 2단계 확인: 켜기 성공, 연주곡 생성과 `.abc` 생성됨. Flash 악보의 `Q:`(125)와 실제 소리(124 BPM)가 다르고, 소리는 악보 1마디 3박부터 시작했다. 그래서 초안은 소리에서 잰 빠르기와 위치를 쓴다.
- 나머지 단계는 사용자가 그래픽카드를 써도 된다고 하면 이 순서로 확인한다.
  1. 설정에서 켜기 → `ace_music/start.log` 확인
  2. 커스텀 탭에서 30초짜리 노래 생성 → 곡 옆에 `.abc`가 생기는지
  3. `이 곡에 보컬` → 초안의 멜로디가 노래와 같은지
  4. `Flash로 반주 만들기` → 노래가 섞이지 않는지, 화음 일치율이 70%를 넘는지
