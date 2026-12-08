# koe-vc

> **개인 사용 목적 프로젝트 안내**  
> 이 저장소는 다른 사람에게 배포하거나 범용 제품으로 제공하기 위해 만든 것이 아니라, **개인적으로 직접 사용하기 위해 만든 macOS 전용 실시간 AI 보이스 체인저**입니다.  
> Beatrice v2 포맷(`.toml`)의 커스텀 음성 모델을 로컬 모델 폴더에 자유롭게 추가·전환해 사용할 수 있으며, 저작권 및 개인정보 보호를 위해 학습된 음성 모델 가중치(`models/`), 학습 오디오 데이터, 서드파티 바이너리(`.vst3`, `.driver`, `.dmg`)는 저장소에 포함하지 않았습니다.

![macOS](https://img.shields.io/badge/macOS-13.0%2B%20(Apple%20Silicon)-111827?logo=apple&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/GUI-PySide6%20Dark-41CD52?logo=qt&logoColor=white)
![Beatrice](https://img.shields.io/badge/Engine-Beatrice%20v2-6366F1)

Apple Silicon Mac에서 초저지연(체감 40-60 ms 수준)으로 실시간 음성을 변환하기 위해 만든 데스크톱 앱과 `.dmg` 패키징 도구입니다.

<p align="center">
  <img src="docs/ui_preview.png" alt="koe-vc GUI" width="460" />
</p>

---

## 주요 기능

- **플러그형 모델 자동 탐색 & 무설정 로드**: `~/Library/Application Support/KoeVC/models/`(또는 로컬 `models/`)에 Beatrice v2 모델 폴더를 넣어 두면 앱이 `.toml` 파일을 자동으로 인식하며, Beatrice v2 VST3 내부 바이너리 `ParameterState`를 직접 구성해 별도 플러그인 창 조작 없이 즉시 모델을 불러옵니다.
- **초저지연 실시간 처리**: 48 kHz / 256-sample(5.33 ms) 블록 기준 CPU만으로 블록당 약 **0.44 ms**(`RTF = 0.083`)에 추론합니다.
- **가상 마이크 라우팅 & 원클릭 드라이버 관리**: [BlackHole](https://github.com/ExistentialAudio/BlackHole) 기반 가상 오디오 드라이버(`.driver`)를 번들링한 경우 앱 안에서 원클릭 설치/제거를 지원하며, Discord·OBS·Zoom 입력으로 바로 연결할 수 있습니다.
- **실시간 모니터링 & 원본 비교**: 내 이어폰/스피커로 변환 음성을 바로 듣는 모니터링 토글·볼륨 조절과, 원본 목소리 비교(바이패스) 모드를 지원합니다.
- **정밀 튜닝 UI**: 피치·포먼트·억양·입출력 게인 슬라이더에 숫자 직접 입력(`SpinBox`)과 슬라이더 더블 클릭 기본값 초기화를 지원하며, 입력/변환 출력 실시간 VU 미터를 제공합니다.
- **독립 `.app` / `.dmg` 패키징 및 Apple 공증**: PyInstaller 기반 드래그 설치형 `.dmg` 생성과 Apple Developer ID Inside-Out 코드 서명·공증(`notarytool`) 옵션을 지원합니다.

---

## 권장 및 최소 사양

Beatrice v2 엔진은 별도의 GPU 없이 **CPU만으로도 매우 가볍게 동작**합니다.

| 항목 | 최소 사양 | 권장 사양 | 비고 |
| --- | --- | --- | --- |
| **OS** | macOS 13.0 (Ventura) | macOS 14 이상 | CoreAudio 기반 |
| **CPU** | Apple Silicon M1 | Apple Silicon M1-M5 | M2 Pro 실측 0.44 ms / 5.33 ms 블록 (싱글코어 약 8-10%) |
| **GPU** | 불필요 | 불필요 | CPU 전용 초경량 추론 |
| **메모리 (RAM)** | 8 GB | 16 GB 이상 | 앱 실행 시 약 150-300 MB 사용 |
| **저장공간** | 약 200 MB | 약 300 MB | 독립 `.app` 기준 |

> 현재 `scripts/build_dmg.py` 패키징은 Apple Silicon(`arm64`) Mac을 기준으로 구성되어 있습니다.

---

## 저장소 구성

```text
.
├── koe_vc_ui.py                # PySide6 다크 모드 메인 GUI + 실시간 오디오 파이프라인
├── koe_vc_cli.py               # 터미널(CLI)용 실시간 실행 스크립트
├── check.svg                   # 체크박스 아이콘 리소스
├── chevron_down.svg            # 드롭다운 화살표 아이콘 리소스
├── korean_recording_script.md  # 한국어 발음 보강용 녹음 대본
├── requirements.txt            # 최소 런타임 의존성
├── docs/
│   └── ui_preview.png          # 앱 UI 미리보기
└── scripts/
    ├── build_dmg.py            # .icns 생성 + .app 빌드 + 코드 서명/공증 + .dmg 패키징
    └── entitlements.plist      # Hardened Runtime / 마이크 권한용 Entitlements
```

---

## 모델 추가 및 로컬 실행 방법

### 1) 준비 사항
1. 공식 Beatrice v2 VST3 플러그인 설치: `~/Library/Audio/Plug-Ins/VST3/beatrice_2.0.0-rc.3.vst3`
2. 사용할 Beatrice v2 음성 모델 폴더(`.toml` + `.bin` 파일 포함)를 아래 경로에 배치:
   ```text
   ~/Library/Application Support/KoeVC/models/<원하는_모델_이름>/
   ```
   *(앱 실행 후 상단의 **`모델 폴더`** 버튼을 눌러 Finder로 바로 열고 넣은 뒤 **`새로고침`**을 눌러도 됩니다.)*

### 2) 로컬 실행
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python koe_vc_ui.py
```

---

## `.app` / `.dmg` 빌드 및 Apple 공증

### 1) 로컬 자체 서명(Ad-hoc) 빌드

```bash
python3 -m venv .build_venv
source .build_venv/bin/activate
pip install -r requirements.txt pyinstaller pillow

python scripts/build_dmg.py
```

### 2) Apple Developer ID 서명 및 공증(Notarization)

Apple 개발자 계정의 **`Developer ID Application`** 인증서와 `notarytool` 키체인 프로필이 있으면 아래 명령으로 공증·스테이플링된 `.dmg`를 생성할 수 있습니다.

```bash
# 최초 1회: notarytool 키체인 프로필 등록
xcrun notarytool store-credentials "koe-notary" \
  --apple-id "YOUR_APPLE_ID" \
  --team-id "YOUR_TEAM_ID" \
  --password "APP_SPECIFIC_PASSWORD"

# Developer ID Inside-Out 서명 + 공증 + 스테이플링 일괄 실행
python scripts/build_dmg.py \
  --sign-identity "Developer ID Application: Your Name (TEAMID)" \
  --notary-profile "koe-notary"
```

---

## 크레딧 및 오픈소스

- [Beatrice v2](https://prj-beatrice.com/) — 초저지연 실시간 음성 변환 엔진
- [ExistentialAudio / BlackHole](https://github.com/ExistentialAudio/BlackHole) — macOS 가상 오디오 드라이버 아키텍처 기반
- [Spotify Pedalboard](https://github.com/spotify/pedalboard) — Python VST3 호스팅
- [PySide6](https://doc.qt.io/qtforpython-6/) & [python-sounddevice](https://python-sounddevice.readthedocs.io/) — macOS GUI 및 CoreAudio 스트리밍
