import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import subprocess
import threading
import time
import traceback
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from urllib.request import url2pathname

import numpy as np

MODEL_ID = "mistralai/mistral-multimodal-embed-1B"
REVISION = "38fe0971eb3944a1273f429338a9cf704f223bff"
CLIP_SECONDS = 16
CLIP_STRIDE = 8
FRAME_COUNT = 16
FRAME_SIZE = 448
DATA_DIR = Path(os.environ["LOCALAPPDATA"]) / "VLC-Clipstral"
INDEX_DIR = DATA_DIR / "indexes"
TOKEN_FILE = DATA_DIR / "token"
PORT = 8765
IDLE_SECONDS = 900
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def video_path(uri):
    parts = urlsplit(uri)
    if parts.scheme != "file" or parts.netloc not in ("", "localhost"):
        raise ValueError("Seuls les fichiers vidéo locaux sont pris en charge.")
    if parts.query or parts.fragment:
        raise ValueError("URI de fichier invalide.")
    path = Path(url2pathname(parts.path)).resolve(strict=True)
    if not path.is_file():
        raise ValueError("Le fichier vidéo est introuvable.")
    return path


def identity(path):
    stat = path.stat()
    value = (f"{path}\0{stat.st_size}\0{stat.st_mtime_ns}\0{REVISION}\0"
             f"{CLIP_SECONDS}\0{CLIP_STRIDE}\0{FRAME_COUNT}\0{FRAME_SIZE}\0v2")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def probe_duration(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=codec_type,duration:format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=True, creationflags=CREATE_NO_WINDOW,
    )
    info = json.loads(result.stdout)
    if not info.get("streams"):
        raise ValueError("Le fichier ne contient pas de piste vidéo.")
    for candidate in (info["streams"][0].get("duration"), info.get("format", {}).get("duration")):
        try:
            duration = float(candidate)
        except (TypeError, ValueError):
            continue
        if math.isfinite(duration) and duration > 0:
            return duration
    raise ValueError("La durée de la vidéo est inconnue ou invalide.")


def read_clip(path, start, duration):
    interval = duration / FRAME_COUNT
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(start), "-i", str(path),
         "-t", str(duration), "-an", "-sn",
         "-vf", f"select='isnan(prev_selected_t)+gt(floor(t/{interval:.12g}),"
                f"floor(prev_selected_t/{interval:.12g}))'",
         "-fps_mode", "passthrough", "-frames:v", str(FRAME_COUNT),
         "-f", "image2pipe", "-vcodec", "ppm", "-pix_fmt", "rgb24", "pipe:1"],
        capture_output=True, check=True, creationflags=CREATE_NO_WINDOW,
    )
    frames = []
    offset = 0
    while offset < len(result.stdout):
        header = re.match(rb"P6\n(\d+) (\d+)\n255\n", result.stdout[offset:offset + 100])
        if not header:
            raise ValueError(f"Images décodées invalides à {start:.1f} s.")
        width, height = map(int, header.groups())
        offset += header.end()
        end = offset + width * height * 3
        if not width or not height or end > len(result.stdout):
            raise ValueError(f"Images décodées incomplètes à {start:.1f} s.")
        frames.append(np.frombuffer(result.stdout, dtype=np.uint8, count=width * height * 3,
                                    offset=offset).reshape(height, width, 3))
        offset = end
    if not frames:
        raise ValueError(f"Impossible de décoder les images à {start:.1f} s.")
    return frames


class Engine:
    def __init__(self):
        self.lock = threading.Lock()
        self.compute_lock = threading.Lock()
        self.job = {"state": "idle", "progress": 0, "message": ""}
        self.job_key = None
        self.model = self.processor = self.tokenizer = None

    def load_model(self):
        if self.model is not None:
            return
        import torch
        from transformers import AutoImageProcessor, AutoModel, AutoTokenizer

        if not torch.cuda.is_available():
            raise RuntimeError("CUDA est indisponible. Vérifiez le pilote NVIDIA et PyTorch.")
        if not torch.cuda.is_bf16_supported():
            raise RuntimeError("Le GPU ne prend pas en charge bfloat16.")
        options = {"trust_remote_code": True, "revision": REVISION}
        model = AutoModel.from_pretrained(MODEL_ID, dtype=torch.bfloat16, **options).eval().to("cuda")
        processor = AutoImageProcessor.from_pretrained(MODEL_ID, size=FRAME_SIZE, **options)
        tokenizer = AutoTokenizer.from_pretrained(MODEL_ID, **options)
        self.model, self.processor, self.tokenizer = model, processor, tokenizer

    def cache_path(self, key):
        return INDEX_DIR / f"{key}.npz"

    def load_index(self, key):
        path = self.cache_path(key)
        try:
            with np.load(path, allow_pickle=False) as data:
                timestamps = data["timestamps"]
                vectors = data["vectors"]
        except (OSError, EOFError, KeyError, ValueError, zipfile.BadZipFile) as exc:
            raise ValueError(
                f"Index illisible ou corrompu : {path}. Supprimez-le manuellement pour le recréer."
            ) from exc
        if (timestamps.ndim != 1 or vectors.shape != (len(timestamps), 1024)
                or not len(timestamps) or not np.isfinite(vectors).all()
                or not np.isfinite(timestamps).all()):
            raise ValueError(
                f"Index invalide : {path}. Supprimez-le manuellement pour le recréer."
            )
        return timestamps, vectors

    def start(self, path):
        key = identity(path)
        with self.lock:
            if self.job["state"] == "running":
                if self.job_key != key:
                    raise ValueError("Une autre vidéo est déjà en cours d'indexation.")
                return
            if self.cache_path(key).is_file():
                self.load_index(key)
                self.job_key = key
                if self.model is not None:
                    self.job = {"state": "ready", "progress": 100, "message": "Index existant chargé."}
                else:
                    self.job = {"state": "running", "progress": 0, "message": "Chargement du modèle..."}
                    threading.Thread(target=self.prepare_cached, daemon=True).start()
                return
            self.job_key = key
            self.job = {"state": "running", "progress": 0, "message": "Chargement du modèle..."}
            threading.Thread(target=self.index, args=(path, key), daemon=True).start()

    def prepare_cached(self):
        try:
            with self.compute_lock:
                self.load_model()
            with self.lock:
                self.job = {"state": "ready", "progress": 100, "message": "Index existant chargé."}
        except Exception as exc:
            logging.exception("Échec du chargement du modèle")
            with self.lock:
                self.job = {"state": "error", "progress": 0, "message": error_message(exc)}

    def index(self, path, key):
        try:
            duration = probe_duration(path)
            count = max(1, math.ceil((duration - CLIP_SECONDS) / CLIP_STRIDE) + 1)
            timestamps = []
            vectors = []
            with self.compute_lock:
                self.load_model()
                import torch
                from PIL import Image

                for i in range(count):
                    start = i * CLIP_STRIDE
                    with self.lock:
                        self.job.update(progress=int(i * 100 / count),
                                        message=f"Analyse du clip {i + 1} sur {count}.")
                    frames = read_clip(path, start, min(CLIP_SECONDS, duration - start))
                    images = [Image.fromarray(frame) for frame in frames]
                    pixels = self.processor(images)["pixel_values"]
                    video = torch.stack(pixels).to(device="cuda", dtype=torch.bfloat16)
                    with torch.inference_mode():
                        vector = self.model.get_video_features([video]).cpu().numpy()[0]
                    if vector.shape != (1024,) or not np.isfinite(vector).all():
                        raise ValueError("Le modèle a produit un vecteur vidéo invalide.")
                    timestamps.append(float(start))
                    vectors.append(vector)
            if identity(path) != key:
                raise ValueError("La vidéo a changé pendant l'indexation. Recommencez.")
            INDEX_DIR.mkdir(parents=True, exist_ok=True)
            temp = self.cache_path(key).with_suffix(".tmp")
            try:
                with temp.open("wb") as file:
                    np.savez_compressed(file, timestamps=np.array(timestamps),
                                        vectors=np.stack(vectors))
                os.replace(temp, self.cache_path(key))
            finally:
                temp.unlink(missing_ok=True)
            with self.lock:
                self.job = {"state": "ready", "progress": 100, "message": "Indexation terminée."}
        except Exception as exc:
            logging.exception("Échec de l'indexation")
            with self.lock:
                self.job = {"state": "error", "progress": 0, "message": error_message(exc)}

    def status(self, path):
        key = identity(path)
        with self.lock:
            if key != self.job_key:
                raise ValueError("La vidéo active a changé. Relancez l'indexation.")
            return self.job.copy()

    def search(self, path, query):
        if not query.strip():
            raise ValueError("Saisissez une description de la scène.")
        if len(query) > 2000:
            raise ValueError("La description dépasse 2 000 caractères.")
        key = identity(path)
        timestamps, vectors = self.load_index(key)
        if not self.compute_lock.acquire(blocking=False):
            raise RuntimeError("Le GPU est occupé par une autre opération. Réessayez.")
        try:
            self.load_model()
            import torch

            inputs = self.tokenizer([query], padding=True, return_tensors="pt")
            with torch.inference_mode():
                embedding = self.model.get_text_features(
                    inputs.input_ids.to("cuda"), inputs.attention_mask.to("cuda")
                ).cpu().numpy()[0]
        finally:
            self.compute_lock.release()
        if embedding.shape != (1024,) or not np.isfinite(embedding).all():
            raise ValueError("Le modèle a produit un vecteur texte invalide.")
        scores = vectors @ embedding
        best = int(np.argmax(scores))
        return float(timestamps[best]), float(scores[best])


def error_message(exc):
    if isinstance(exc, subprocess.CalledProcessError):
        stderr = exc.stderr
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        return f"Échec de {Path(exc.cmd[0]).name} : {(stderr or '').strip()[:500]}"
    if isinstance(exc, FileNotFoundError) and exc.filename in ("ffmpeg", "ffprobe"):
        return f"{exc.filename} est introuvable dans le PATH."
    return str(exc) or type(exc).__name__


engine = Engine()
last_request = time.monotonic()
token = ""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        global last_request
        last_request = time.monotonic()
        parsed = urlsplit(self.path)
        args = parse_qs(parsed.query)
        try:
            if self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site"):
                raise PermissionError("Les requêtes du navigateur sont refusées.")
            if parsed.path == "/ping":
                result = ("clipstral-v1",)
            elif not hmac.compare_digest(args.get("token", [""])[0], token):
                raise PermissionError("Authentification locale incorrecte.")
            elif parsed.path == "/start":
                engine.start(video_path(args.get("uri", [""])[0]))
                result = ("ok",)
            elif parsed.path == "/status":
                status = engine.status(video_path(args.get("uri", [""])[0]))
                result = (status["state"], str(status["progress"]), status["message"])
            elif parsed.path == "/search":
                timestamp, score = engine.search(video_path(args.get("uri", [""])[0]),
                                                 args.get("q", [""])[0])
                result = ("ok", str(timestamp), f"{score:.4f}")
            else:
                raise ValueError("Commande inconnue.")
        except Exception as exc:
            logging.exception("Requête échouée")
            result = ("error", error_message(exc))
        body = "\n".join(quote(str(item), safe="") for item in result).encode("ascii")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=ascii")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def main():
    global token
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=DATA_DIR / "server.log", level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    token = secrets.token_hex(32)
    TOKEN_FILE.write_text(token, encoding="ascii")
    server.timeout = 1
    try:
        while True:
            server.handle_request()
            with engine.lock:
                active = engine.job["state"] == "running"
            if not active and time.monotonic() - last_request > IDLE_SECONDS:
                break
    finally:
        server.server_close()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with (DATA_DIR / "startup-error.log").open("a", encoding="utf-8") as file:
            traceback.print_exc(file=file)
        raise
