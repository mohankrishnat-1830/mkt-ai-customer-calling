"""Opt-in, local-only speech transcription with a user-installed Whisper model.
No model download or network call; no saved audio file.
"""
import os,io,threading
from pathlib import Path
_LOCK=threading.Lock()
_MODEL=None
_MODEL_PATH=None
def installed_path():
    value=os.environ.get("CRM_WHISPER_MODEL_DIR","")
    if not value:return None
    # Only an existing absolute local model directory is accepted (not a hub name).
    path=Path(value)
    if not path.is_absolute() or not path.is_dir() or not (path/"model.bin").is_file():return None
    return str(path)
def enabled():return installed_path() is not None
def transcribe(audio:bytes,mime:str):
    global _MODEL,_MODEL_PATH
    path=installed_path()
    if not path or not audio or len(audio)>8_000_000:return None
    if mime.split(";",1)[0] not in ("audio/webm","audio/ogg","audio/wav","audio/mp4"):return None
    if not _LOCK.acquire(timeout=0.1):return None
    try:
        from faster_whisper import WhisperModel
        if _MODEL is None or _MODEL_PATH!=path:
            _MODEL=WhisperModel(path,device="cpu",compute_type="int8",local_files_only=True)
            _MODEL_PATH=path
        # BytesIO avoids writing an audio file to disk; all content remains in local process memory.
        segments,_=_MODEL.transcribe(io.BytesIO(audio),beam_size=2,language=None,vad_filter=True)
        text=" ".join(s.text.strip() for s in segments).strip()
        return text[:500] if text else None
    except Exception:return None
    finally:_LOCK.release()
