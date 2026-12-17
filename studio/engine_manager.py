"""ACE-Step 1.5 Engine lifecycle manager for AI Music Studio."""

from __future__ import annotations

import gc
import os
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

# Ensure ACE-Step engine root is importable
STUDIO_ROOT = Path(__file__).resolve().parent.parent
ENGINE_ROOT = STUDIO_ROOT / "engine"
if not ENGINE_ROOT.is_dir():  # 시험판: 바깥 프로젝트의 엔진을 같이 쓴다
    ENGINE_ROOT = STUDIO_ROOT.parent / "engine"
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))


AVAILABLE_DIT_MODELS = [
    {
        "id": "acestep-v15-turbo",
        "name": "ACE-Step 1.5 Turbo (2B · 빠름/추천)",
        "steps_default": 8,
        "is_turbo": True,
        "min_vram_gb": 4,
    },
    {
        "id": "acestep-v15-sft",
        "name": "ACE-Step 1.5 SFT (2B · 고품질)",
        "steps_default": 32,
        "is_turbo": False,
        "min_vram_gb": 6,
    },
    {
        "id": "acestep-v15-base",
        "name": "ACE-Step 1.5 Base (2B · 스템/확장 지원)",
        "steps_default": 32,
        "is_turbo": False,
        "min_vram_gb": 6,
    },
    {
        "id": "acestep-v15-xl-turbo",
        "name": "ACE-Step 1.5 XL Turbo (4B · ≥12GB VRAM)",
        "steps_default": 8,
        "is_turbo": True,
        "min_vram_gb": 12,
    },
    {
        "id": "acestep-v15-xl-sft",
        "name": "ACE-Step 1.5 XL SFT (4B · ≥12GB VRAM)",
        "steps_default": 32,
        "is_turbo": False,
        "min_vram_gb": 12,
    },
]

AVAILABLE_LM_MODELS = [
    {"id": "acestep-5Hz-lm-0.6B", "name": "5Hz LM 0.6B (경량 · 6~12GB VRAM)"},
    {"id": "acestep-5Hz-lm-1.7B", "name": "5Hz LM 1.7B (균형 · 12~20GB VRAM 추천)"},
    {"id": "acestep-5Hz-lm-4B", "name": "5Hz LM 4B (최고 품질 · ≥20GB VRAM)"},
]


class EngineManager:
    """Manages ACE-Step 1.5 DiT & 5Hz LM handlers with lazy loading and GPU auto-config."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.dit_handler = None
        self.llm_handler = None

        self.dit_initialized = False
        self.lm_initialized = False
        self.initializing = False
        self.init_stage = "대기 중 (모델 미로드)"
        self.init_error: Optional[str] = None

        self.current_dit_model = "acestep-v15-turbo"
        self.current_lm_model = "acestep-5Hz-lm-0.6B"
        self.current_lm_backend = "pt"
        self.current_device = "auto"
        self.offload_to_cpu = True
        self.offload_dit_to_cpu = False
        self.quantization: Optional[str] = "int8_weight_only"
        self.compile_model = False

        self._gpu_info: Optional[Dict[str, Any]] = None
        self.before_load: Optional[Callable[[], None]] = None  # 그래픽 메모리에 올리기 직전에 부른다

    def get_checkpoints_dir(self) -> Path:
        return ENGINE_ROOT / "checkpoints"

    def detect_gpu_info(self) -> Dict[str, Any]:
        if self._gpu_info is not None:
            return dict(self._gpu_info)

        info: Dict[str, Any] = {
            "cuda_available": False,
            "device_name": "CPU",
            "vram_gb": 0.0,
            "tier": "cpu",
            "recommended_dit": "acestep-v15-turbo",
            "recommended_lm": "acestep-5Hz-lm-0.6B",
            "recommended_backend": "pt",
            "recommended_offload_cpu": True,
            "recommended_offload_dit": True,
            "recommended_quantization": None,
            "max_duration": 300,
            "max_batch_size": 2,
            "torch_version": "unknown",
        }
        try:
            import torch
            from acestep.gpu_config import get_global_gpu_config

            info["torch_version"] = torch.__version__
            info["cuda_available"] = bool(torch.cuda.is_available())
            if torch.cuda.is_available():
                props = torch.cuda.get_device_properties(0)
                info["device_name"] = props.name
                info["vram_gb"] = round(props.total_memory / (1024**3), 2)

            cfg = get_global_gpu_config()
            info["tier"] = getattr(cfg, "tier", "unknown")
            info["recommended_lm"] = getattr(cfg, "recommended_lm_model", None) or "acestep-5Hz-lm-0.6B"
            # On Windows, nano-vllm can be less predictable on Blackwell; pt backend is rock-solid while vllm is selectable
            rec_backend = getattr(cfg, "recommended_backend", "pt") or "pt"
            info["recommended_backend"] = rec_backend
            info["recommended_offload_cpu"] = bool(getattr(cfg, "offload_to_cpu_default", True))
            info["recommended_offload_dit"] = bool(getattr(cfg, "offload_dit_to_cpu_default", False))
            quant_default = getattr(cfg, "quantization_default", False)
            info["recommended_quantization"] = "int8_weight_only" if quant_default else None
            info["max_duration"] = int(getattr(cfg, "max_duration_with_lm", 480))
            info["max_batch_size"] = int(getattr(cfg, "max_batch_size_with_lm", 4))

            # Apply sensible defaults on first detection
            self.current_lm_model = info["recommended_lm"]
            self.current_lm_backend = "pt" if sys.platform == "win32" else rec_backend
            self.offload_to_cpu = info["recommended_offload_cpu"]
            self.offload_dit_to_cpu = info["recommended_offload_dit"]
            # Avoid requiring triton/torch.compile on Windows by default
            self.quantization = None if sys.platform == "win32" else info["recommended_quantization"]
            self.compile_model = False
        except Exception as exc:
            info["detect_warning"] = str(exc)

        self._gpu_info = info
        return dict(info)

    def get_downloaded_models(self) -> Dict[str, bool]:
        ckpt_dir = self.get_checkpoints_dir()
        result: Dict[str, bool] = {}
        for m in AVAILABLE_DIT_MODELS + AVAILABLE_LM_MODELS:
            model_dir = ckpt_dir / m["id"]
            exists = model_dir.exists() and any(model_dir.iterdir())
            result[m["id"]] = exists
        return result

    def get_status(self) -> Dict[str, Any]:
        gpu = self.detect_gpu_info()
        return {
            "available": ENGINE_ROOT.is_dir(),
            "dit_initialized": self.dit_initialized,
            "lm_initialized": self.lm_initialized,
            "initializing": self.initializing,
            "init_stage": self.init_stage,
            "init_error": self.init_error,
            "current_dit_model": self.current_dit_model,
            "current_lm_model": self.current_lm_model,
            "current_lm_backend": self.current_lm_backend,
            "offload_to_cpu": self.offload_to_cpu,
            "offload_dit_to_cpu": self.offload_dit_to_cpu,
            "quantization": self.quantization,
            "compile_model": self.compile_model,
            "gpu": gpu,
            "dit_models": AVAILABLE_DIT_MODELS,
            "lm_models": AVAILABLE_LM_MODELS,
            "downloaded": self.get_downloaded_models(),
        }

    def initialize(
        self,
        *,
        dit_model: Optional[str] = None,
        lm_model: Optional[str] = None,
        init_lm: bool = True,
        lm_backend: Optional[str] = None,
        offload_to_cpu: Optional[bool] = None,
        offload_dit_to_cpu: Optional[bool] = None,
        quantization: Optional[str] = None,
        compile_model: Optional[bool] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if self.initializing:
                return {"success": False, "message": "이미 엔진 초기화가 진행 중입니다."}
            if not ENGINE_ROOT.is_dir():  # 없는 폴더를 새로 만들거나 Flash를 끄기 전에 멈춘다
                return {"success": False, "message": "이 PC에는 ACE-Step이 없습니다. 아래에서 ACE Music Flash를 골라 주세요."}
            self.initializing = True
            self.init_error = None

        try:
            if self.before_load:
                self.init_stage = "그래픽 메모리 확인 중..."
                self.before_load()
            self.detect_gpu_info()
            target_dit = dit_model or self.current_dit_model
            target_lm = lm_model or self.current_lm_model
            target_backend = lm_backend or self.current_lm_backend
            use_offload_cpu = self.offload_to_cpu if offload_to_cpu is None else offload_to_cpu
            use_offload_dit = self.offload_dit_to_cpu if offload_dit_to_cpu is None else offload_dit_to_cpu
            use_quant = self.quantization if quantization is None else (quantization or None)
            use_compile = self.compile_model if compile_model is None else compile_model

            ckpt_dir = self.get_checkpoints_dir()
            ckpt_dir.mkdir(parents=True, exist_ok=True)

            from acestep.handler import AceStepHandler
            from acestep.llm_inference import LLMHandler
            from acestep.model_downloader import ensure_dit_model, ensure_lm_model, ensure_main_model

            # 1. Ensure main assets (VAE + TextEncoder + default turbo)
            self.init_stage = "필수 코어 모델(VAE/TextEncoder) 확인 및 다운로드 중..."
            ok, msg = ensure_main_model(checkpoints_dir=ckpt_dir)
            if not ok:
                raise RuntimeError(f"코어 모델 다운로드 실패: {msg}")

            # 2. Ensure requested DiT model
            self.init_stage = f"DiT 모델({target_dit}) 확인 및 다운로드 중..."
            ok, msg = ensure_dit_model(target_dit, checkpoints_dir=ckpt_dir)
            if not ok:
                raise RuntimeError(f"DiT 모델 다운로드 실패: {msg}")

            # 3. Initialize DiT handler
            self.init_stage = f"DiT 모델({target_dit}) GPU 로딩 중..."
            if self.dit_handler is None:
                self.dit_handler = AceStepHandler()

            status_msg, ok = self.dit_handler.initialize_service(
                project_root=str(ENGINE_ROOT),
                config_path=target_dit,
                device="auto",
                use_flash_attention=False,
                compile_model=use_compile,
                offload_to_cpu=use_offload_cpu,
                offload_dit_to_cpu=use_offload_dit,
                quantization=use_quant if use_compile else None,
            )
            if not ok:
                raise RuntimeError(f"DiT 초기화 실패: {status_msg}")

            self.dit_initialized = True
            self.current_dit_model = target_dit
            self.offload_to_cpu = use_offload_cpu
            self.offload_dit_to_cpu = use_offload_dit
            self.quantization = use_quant if use_compile else None
            self.compile_model = use_compile

            # 4. Initialize 5Hz LM if requested
            if init_lm:
                self.init_stage = f"5Hz LM({target_lm}) 확인 및 다운로드 중..."
                ok, msg = ensure_lm_model(target_lm, checkpoints_dir=ckpt_dir)
                if not ok:
                    raise RuntimeError(f"LM 모델 다운로드 실패: {msg}")

                self.init_stage = f"5Hz LM({target_lm}, backend={target_backend}) 로딩 중..."
                if self.llm_handler is None:
                    self.llm_handler = LLMHandler()
                elif self.lm_initialized:
                    self.llm_handler.unload()

                lm_status, lm_ok = self.llm_handler.initialize(
                    checkpoint_dir=str(ckpt_dir),
                    lm_model_path=target_lm,
                    backend=target_backend,
                    device="auto",
                    offload_to_cpu=use_offload_cpu,
                )
                # Automatic fallback from vllm to pt if vllm fails on Windows
                if not lm_ok and target_backend == "vllm":
                    self.init_stage = f"vLLM 로드 실패 → PyTorch 백엔드로 재시도 중 ({target_lm})..."
                    lm_status, lm_ok = self.llm_handler.initialize(
                        checkpoint_dir=str(ckpt_dir),
                        lm_model_path=target_lm,
                        backend="pt",
                        device="auto",
                        offload_to_cpu=use_offload_cpu,
                    )
                    if lm_ok:
                        target_backend = "pt"

                if not lm_ok:
                    self.lm_initialized = False
                    self.init_stage = f"DiT 준비 완료 (LM 로드 경고: {lm_status})"
                else:
                    self.lm_initialized = True
                    self.current_lm_model = target_lm
                    self.current_lm_backend = target_backend
                    self.init_stage = f"준비 완료 ({target_dit} + {target_lm})"
            else:
                if self.llm_handler is not None and self.lm_initialized:
                    self.llm_handler.unload()
                self.lm_initialized = False
                self.init_stage = f"준비 완료 ({target_dit} · DiT 전용)"

            return {"success": True, "message": self.init_stage, "status": self.get_status()}

        except Exception as exc:
            self.init_error = str(exc)
            self.init_stage = f"오류: {exc}"
            traceback.print_exc()
            return {"success": False, "message": str(exc), "status": self.get_status()}
        finally:
            self.initializing = False

    def unload(self) -> Dict[str, Any]:
        with self._lock:
            if self.llm_handler is not None:
                try:
                    self.llm_handler.unload()
                except Exception:
                    pass
                self.llm_handler = None
            self.dit_handler = None
            self.dit_initialized = False
            self.lm_initialized = False
            self.init_stage = "언로드됨 (VRAM 해제 완료)"
            gc.collect()
            try:
                import torch

                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                    torch.cuda.synchronize()
            except Exception:
                pass
            return {"success": True, "status": self.get_status()}

    def ensure_ready(self, need_lm: bool = False) -> None:
        if not self.dit_initialized or (need_lm and not self.lm_initialized):
            res = self.initialize(init_lm=need_lm or True)
            if not res.get("success"):
                raise RuntimeError(res.get("message", "엔진 초기화에 실패했습니다."))

    def generate(
        self,
        payload: Dict[str, Any],
        save_dir: Path,
        progress_cb: Optional[Callable[[float, str], None]] = None,
    ) -> Dict[str, Any]:
        """Run ACE-Step 1.5 music generation synchronously inside worker thread."""
        from acestep.inference import GenerationConfig, GenerationParams, generate_music

        use_thinking = bool(payload.get("thinking", True))
        self.ensure_ready(need_lm=use_thinking)

        task_type = str(payload.get("task_type") or "text2music")
        instrumental = bool(payload.get("instrumental", False))
        lyrics = str(payload.get("lyrics") or "")
        vocal_language = str(payload.get("vocal_language") or "unknown")
        if instrumental:
            lyrics = "[Instrumental]"
            vocal_language = "unknown"

        bpm_raw = payload.get("bpm")
        bpm = int(bpm_raw) if bpm_raw not in (None, "", 0, "0") else None

        duration_raw = payload.get("duration")
        duration = float(duration_raw) if duration_raw not in (None, "", 0, "0") else -1.0

        seed_raw = payload.get("seed", -1)
        seed = int(seed_raw) if seed_raw not in (None, "") else -1
        use_random_seed = bool(payload.get("use_random_seed", seed < 0))

        is_turbo = "turbo" in self.current_dit_model.lower()
        steps_default = 8 if is_turbo else 32
        inference_steps = int(payload.get("inference_steps") or steps_default)
        # Official ACE-Step 1.5 default shift is 3.0 across Turbo, SFT, and Base models
        shift = float(payload.get("shift") or 3.0)

        # Always generate the exact task-specific instruction expected by ACE-Step DiT
        instruction = self.dit_handler.generate_instruction(task_type)

        # Prevent stale cross-mode parameters from corrupting generation
        is_cover_task = task_type in ("cover", "cover-nofsq")
        is_repaint_task = task_type == "repaint"
        src_audio_path = payload.get("src_audio") if (is_cover_task or is_repaint_task) else None
        repaint_start = float(payload.get("repainting_start") or 0.0) if is_repaint_task else 0.0
        repaint_end = (
            float(payload.get("repainting_end"))
            if (is_repaint_task and payload.get("repainting_end") is not None)
            else -1.0
        )
        audio_cover_strength = (
            float(payload.get("audio_cover_strength"))
            if (is_cover_task and payload.get("audio_cover_strength") is not None)
            else 1.0
        )
        cover_noise_strength = (
            float(payload.get("cover_noise_strength") or 0.0) if is_cover_task else 0.0
        )

        params = GenerationParams(
            task_type=task_type,
            instruction=instruction,
            caption=str(payload.get("caption") or ""),
            lyrics=lyrics,
            instrumental=instrumental,
            vocal_language=vocal_language,
            bpm=bpm,
            keyscale=str(payload.get("keyscale") or ""),
            timesignature=str(payload.get("timesignature") or ""),
            duration=duration,
            inference_steps=inference_steps,
            guidance_scale=float(payload.get("guidance_scale") or 7.0),
            seed=seed,
            shift=shift,
            infer_method=str(payload.get("infer_method") or "ode"),
            reference_audio=payload.get("reference_audio") or None,
            src_audio=src_audio_path,
            repainting_start=repaint_start,
            repainting_end=repaint_end,
            repaint_mode=str(payload.get("repaint_mode") or "balanced"),
            repaint_strength=float(payload.get("repaint_strength") if payload.get("repaint_strength") is not None else 0.5),
            repaint_wav_crossfade_sec=float(payload.get("repaint_wav_crossfade_sec") or 0.0) if is_repaint_task else 0.0,
            audio_cover_strength=audio_cover_strength,
            cover_noise_strength=cover_noise_strength,
            thinking=(use_thinking and self.lm_initialized) if task_type == "text2music" else False,
            lm_temperature=float(payload.get("lm_temperature") or 0.85),
            lm_cfg_scale=float(payload.get("lm_cfg_scale") or 2.0),
            use_cot_metas=bool(payload.get("use_cot_metas", True)),
            use_cot_caption=bool(payload.get("use_cot_caption", True)),
            use_cot_language=bool(payload.get("use_cot_language", True)),
            enable_normalization=bool(payload.get("enable_normalization", True)),
            normalization_db=float(payload.get("normalization_db") if payload.get("normalization_db") is not None else -1.0),
            fade_in_duration=float(payload.get("fade_in_duration") or 0.0),
            fade_out_duration=float(payload.get("fade_out_duration") or 0.0),
        )

        batch_size = max(1, min(4, int(payload.get("batch_size") or 1)))
        audio_format = str(payload.get("audio_format") or "flac")
        if audio_format not in {"flac", "wav", "mp3"}:
            audio_format = "flac"

        config = GenerationConfig(
            batch_size=batch_size,
            use_random_seed=use_random_seed,
            seeds=None if use_random_seed else [seed],
            audio_format=audio_format,
        )

        def _progress(value: float, desc: str = "") -> None:
            if progress_cb is not None:
                try:
                    progress_cb(float(value), str(desc))
                except Exception:
                    pass

        save_dir.mkdir(parents=True, exist_ok=True)
        started = time.time()
        with self._lock:
            result = generate_music(
                self.dit_handler,
                self.llm_handler,
                params,
                config,
                save_dir=str(save_dir),
                progress=_progress,
            )
        elapsed = round(time.time() - started, 2)

        if not result.success:
            raise RuntimeError(result.error or result.status_message or "음악 생성에 실패했습니다.")

        return {
            "audios": result.audios,
            "status_message": result.status_message,
            "extra_outputs": result.extra_outputs,
            "elapsed": elapsed,
            "model_info": {
                "dit_model": self.current_dit_model,
                "lm_model": self.current_lm_model if self.lm_initialized else None,
            },
        }

    def create_inspiration(
        self,
        *,
        query: str,
        instrumental: bool = False,
        vocal_language: Optional[str] = None,
        temperature: float = 0.85,
    ) -> Dict[str, Any]:
        from acestep.inference import create_sample

        self.ensure_ready(need_lm=True)
        if not self.lm_initialized:
            raise RuntimeError("5Hz LM 모델이 로드되지 않았습니다.")

        lang = None if instrumental else (vocal_language if vocal_language and vocal_language != "unknown" else None)
        with self._lock:
            res = create_sample(
                self.llm_handler,
                query=query,
                instrumental=instrumental,
                vocal_language=lang,
                temperature=temperature,
            )
        if not res.success:
            raise RuntimeError(res.error or res.status_message or "AI 아이디어 확장에 실패했습니다.")
        return res.to_dict()

    def format_prompt(
        self,
        *,
        caption: str,
        lyrics: str,
        user_metadata: Optional[Dict[str, Any]] = None,
        temperature: float = 0.85,
    ) -> Dict[str, Any]:
        from acestep.inference import format_sample

        self.ensure_ready(need_lm=True)
        if not self.lm_initialized:
            raise RuntimeError("5Hz LM 모델이 로드되지 않았습니다.")

        with self._lock:
            res = format_sample(
                self.llm_handler,
                caption=caption,
                lyrics=lyrics,
                user_metadata=user_metadata,
                temperature=temperature,
            )
        if not res.success:
            raise RuntimeError(res.error or res.status_message or "프롬프트 포맷팅에 실패했습니다.")
        return res.to_dict()

    def analyze_audio(self, audio_path: str) -> Dict[str, Any]:
        from acestep.inference import understand_music

        self.ensure_ready(need_lm=True)
        if not self.lm_initialized:
            raise RuntimeError("오디오 분석을 위해 5Hz LM 모델이 필요합니다.")

        with self._lock:
            codes = self.dit_handler.convert_src_audio_to_codes(audio_path)
            res = understand_music(self.llm_handler, audio_codes=codes)
        if not res.success:
            raise RuntimeError(res.error or res.status_message or "오디오 분석에 실패했습니다.")
        return res.to_dict()
