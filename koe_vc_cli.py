#!/usr/bin/env python3
"""
Ultra-low-latency (~50ms) macOS real-time AI Voice Changer (CLI)
using Beatrice 2.0.0-rc.3 VST3 + CoreAudio (sounddevice) + Pedalboard.
"""

import argparse
import sys
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd
from pedalboard import load_plugin

VST3_PATH = Path.home() / "Library/Audio/Plug-Ins/VST3/beatrice_2.0.0-rc.3.vst3"
USER_MODELS_DIR = Path.home() / "Library/Application Support/KoeVC/models"


def find_default_model() -> Path | None:
    for root in [USER_MODELS_DIR, Path(__file__).resolve().parent / "models"]:
        if root.exists():
            tomls = sorted(root.rglob("*.toml"))
            if tomls:
                return tomls[0]
    return None


def list_devices() -> None:
    print("\n=== 사용 가능한 오디오 장치 목록 ===")
    for idx, dev in enumerate(sd.query_devices()):
        io = []
        if dev["max_input_channels"] > 0:
            io.append(f"입력 {dev['max_input_channels']}ch")
        if dev["max_output_channels"] > 0:
            io.append(f"출력 {dev['max_output_channels']}ch")
        print(f"  [{idx:2d}] {dev['name']} ({', '.join(io)})")
    print()


def find_device(keyword: str, is_input: bool) -> int | None:
    kw = keyword.lower()
    for idx, dev in enumerate(sd.query_devices()):
        ch = dev["max_input_channels"] if is_input else dev["max_output_channels"]
        if ch > 0 and kw in dev["name"].lower():
            return idx
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Koe VC — 실시간 초저지연 AI 보이스 체인저 (Beatrice v2)")
    parser.add_argument("--list", action="store_true", help="오디오 장치 목록 출력 후 종료")
    parser.add_argument("--model", default="", help="Beatrice v2 모델 .toml 경로 (미지정 시 자동 탐색)")
    parser.add_argument("--input", default="", help="입력(마이크) 장치 이름 일부 또는 번호")
    parser.add_argument("--output", default="", help="출력(헤드폰/BlackHole) 장치 이름 일부 또는 번호")
    parser.add_argument("--pitch", type=float, default=9.0, help="피치 시프트 반음 (기본: +9.0)")
    parser.add_argument("--blocksize", type=int, default=256, help="오디오 버퍼 크기 (기본: 256 = 5.3ms)")
    parser.add_argument("--no-gui", action="store_true", help="Beatrice VST3 GUI 창을 띄우지 않음")
    args = parser.parse_args()

    if args.list:
        list_devices()
        return

    if not VST3_PATH.exists():
        sys.exit(f"오류: Beatrice VST3 플러그인을 찾을 수 없습니다: {VST3_PATH}")

    in_dev = None
    if args.input:
        in_dev = int(args.input) if args.input.isdigit() else find_device(args.input, True)
    out_dev = None
    if args.output:
        out_dev = int(args.output) if args.output.isdigit() else find_device(args.output, False)
    else:
        # Prefer BlackHole 2ch automatically if installed, otherwise default output
        bh = find_device("blackhole", False)
        if bh is not None:
            out_dev = bh

    list_devices()
    in_name = sd.query_devices(in_dev, "input")["name"] if in_dev is not None else sd.query_devices(kind="input")["name"]
    out_name = sd.query_devices(out_dev, "output")["name"] if out_dev is not None else sd.query_devices(kind="output")["name"]

    model_path = Path(args.model) if args.model else find_default_model()
    print(f"입력 마이크 : {in_name}")
    print(f"출력 장치   : {out_name}")
    print(f"버퍼 크기   : {args.blocksize} samples ({args.blocksize/48.0:.1f} ms @ 48kHz)")
    print(f"초기 피치   : +{args.pitch} 반음")
    print(f"음성 모델   : {model_path or '(미발견 — Beatrice 창에서 직접 선택)'}")
    print("\n[사용법] Beatrice 창이 열리면 모델 로드 버튼으로 .toml 파일을 선택하세요.")
    print("        (종료: 창 닫기 또는 Ctrl+C)\n")

    plugin = load_plugin(str(VST3_PATH))
    if "pitch_shift_st" in plugin.parameters:
        plugin.pitch_shift_st = args.pitch

    lock = threading.Lock()
    sr = 48000

    def audio_callback(indata, outdata, frames, time_info, status):
        if status:
            pass
        mono = indata[:, 0:1].T.astype(np.float32)  # shape (1, frames)
        with lock:
            processed = plugin(mono, sr, reset=False)
        out_mono = processed[0]
        if outdata.shape[1] == 1:
            outdata[:, 0] = out_mono
        else:
            outdata[:, 0] = out_mono
            outdata[:, 1] = out_mono

    stream = sd.Stream(
        samplerate=sr,
        blocksize=args.blocksize,
        device=(in_dev, out_dev),
        channels=(1, 2),
        dtype="float32",
        latency="low",
        callback=audio_callback,
    )

    with stream:
        print(f"실시간 변환 가동 중! (CoreAudio 입출력 지연: {stream.latency[0]*1000:.1f}ms + {stream.latency[1]*1000:.1f}ms)")
        if args.no_gui:
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                print("\n종료합니다.")
        else:
            # Show native Beatrice 2.0.0-rc.3 VST3 GUI on main thread
            plugin.show_editor()


if __name__ == "__main__":
    main()
