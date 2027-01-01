"""Opt-in local speech; bounded uncompressed PCM WAV. No external API or audio file."""
import os,io,threading,wave,struct
from pathlib import Path
_LOCK=threading.Lock()
_MODEL=None
_MODEL_PATH=None
MAX_AUDIO_BYTES=520_000
SAMPLE_RATE=16000
MAX_FRAMES=15*SAMPLE_RATE
def installed_path():
    value=os.environ.get("CRM_WHISPER_MODEL_DIR","")
    if not value:return None
    # Existing absolute CTranslate2 directory and local tokenizer, never a hub model name.
    path=Path(value)
    if not path.is_absolute() or not path.is_dir() or not all((path/name).is_file() for name in ("model.bin","config.json","tokenizer.json")):return None
    return str(path)
def enabled():return installed_path() is not None
def pcm_bytes(audio:bytes,mime:str):
    # No compressed media codecs or unbounded decoder invocation on customer data.
    if not isinstance(audio,bytes) or not 12<=len(audio)<=MAX_AUDIO_BYTES or mime.split(";",1)[0]!="audio/wav":return None
    try:
        with wave.open(io.BytesIO(audio),"rb") as clip:
            n=clip.getnframes()
            if clip.getnchannels()!=1 or clip.getsampwidth()!=2 or clip.getframerate()!=SAMPLE_RATE or clip.getcomptype()!="NONE" or not 1<=n<=MAX_FRAMES:return None
            pcm=clip.readframes(n)
            if len(pcm)!=n*2:return None
            return pcm
    except (wave.Error,EOFError,OSError,struct.error):return None
def transcribe(audio:bytes,mime:str):
    global _MODEL,_MODEL_PATH
    path=installed_path();pcm=pcm_bytes(audio,mime)
    if not path or pcm is None:return None
    if not _LOCK.acquire(timeout=0.1):return None
    try:
        # Defensive: optional dependencies cannot fetch missing model/tokenizer files.
        os.environ["HF_HUB_OFFLINE"]="1";os.environ["TRANSFORMERS_OFFLINE"]="1"
        from faster_whisper import WhisperModel
        import numpy as np
        if _MODEL is None or _MODEL_PATH!=path:
            _MODEL=WhisperModel(path,device="cpu",compute_type="int8",local_files_only=True)
            _MODEL_PATH=path
        samples=np.frombuffer(pcm,dtype="<i2").astype(np.float32)/32768.0
        segments,_=_MODEL.transcribe(samples,beam_size=2,language=None,vad_filter=True)
        text=" ".join(s.text.strip() for s in segments).strip()
        return text[:500] if text else None
    except Exception:return None
    finally:_LOCK.release()
