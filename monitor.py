import os
import queue
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode
from urllib.request import ProxyHandler, build_opener

BASE = "http://127.0.0.1:8765"
DATA_DIR = Path(os.environ["LOCALAPPDATA"]) / "VLC-Clipstral"
PROJECT_DIR = Path(__file__).resolve().parent
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LOCAL_OPENER = build_opener(ProxyHandler({}))


def request(endpoint, **parameters):
    with LOCAL_OPENER.open(f"{BASE}{endpoint}?{urlencode(parameters)}", timeout=5) as response:
        return [unquote(line) for line in response.read().decode("ascii").splitlines()]


def server_running():
    try:
        reply = request("/ping")
    except HTTPError as exc:
        raise RuntimeError("Le port local 8765 est occupé par un autre service.") from exc
    except (OSError, URLError) as exc:
        try:
            with socket.create_connection(("127.0.0.1", 8765), timeout=1):
                pass
        except OSError:
            return False
        raise RuntimeError("Le port local 8765 est occupé par un service qui ne répond pas.") from exc
    if reply != ["clipstral-v1"]:
        raise RuntimeError("Le port local 8765 est occupé par un autre service.")
    return True


def run_index(uri, events, closed=None):
    try:
        if not server_running():
            subprocess.Popen(
                [str(PROJECT_DIR / ".venv" / "Scripts" / "pythonw.exe"),
                 str(PROJECT_DIR / "server.py")],
                creationflags=CREATE_NO_WINDOW,
            )
            for _ in range(60):
                time.sleep(0.5)
                if server_running():
                    break
            else:
                raise RuntimeError("Le serveur local ne démarre pas. Vérifiez le port 8765.")

        token = (DATA_DIR / "token").read_text(encoding="ascii").strip()
        result = request("/start", token=token, uri=uri)
        if result[0] != "ok":
            raise RuntimeError(result[1] if len(result) > 1 else "Indexation impossible.")
        while closed is None or not closed.is_set():
            result = request("/status", token=token, uri=uri)
            if result[0] == "error":
                raise RuntimeError(result[1] if len(result) > 1 else "Erreur d'indexation.")
            if len(result) != 3 or result[0] not in ("running", "ready"):
                raise RuntimeError("Réponse inattendue du serveur local.")
            events.put(("progress", int(result[1]), result[2]))
            if result[0] == "ready":
                events.put(("ready", 100, "Indexation terminée. Recherchez dans la fenêtre VLC."))
                return
            time.sleep(0.7)
    except Exception as exc:
        events.put(("error", 0, f"Erreur : {exc}"))


def main(request_id):
    if not re.fullmatch(r"\d+-\d{6}", request_id):
        raise ValueError("Identifiant de demande invalide.")
    request_dir = Path(tempfile.gettempdir()) / f"vlc-clipstral-{request_id}"
    request_file = request_dir / "request.txt"
    try:
        uri = request_file.read_text(encoding="utf-8")
    finally:
        request_file.unlink(missing_ok=True)
        request_dir.rmdir()

    root = tk.Tk()
    root.title("Indexation Clipstral")
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=16)
    frame.grid()
    message = tk.StringVar(value="Démarrage de l'indexation...")
    ttk.Label(frame, textvariable=message, wraplength=420).grid(row=0, column=0, sticky="w")
    bar = ttk.Progressbar(frame, orient="horizontal", length=400, mode="determinate", maximum=100)
    bar.grid(row=1, column=0, pady=(12, 4))
    percent = tk.StringVar(value="0 %")
    ttk.Label(frame, textvariable=percent).grid(row=2, column=0)
    events = queue.Queue()
    closed = threading.Event()
    threading.Thread(target=run_index, args=(uri, events, closed)).start()

    def close():
        closed.set()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    ttk.Button(frame, text="Fermer", command=close).grid(row=3, column=0, pady=(12, 0))

    def update():
        try:
            while True:
                state, value, text = events.get_nowait()
                bar["value"] = value
                percent.set(f"{value} %")
                message.set(text)
                if state in ("ready", "error"):
                    return
        except queue.Empty:
            root.after(200, update)

    root.after(200, update)
    root.mainloop()


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as exc:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with (DATA_DIR / "monitor-error.log").open("a", encoding="utf-8") as file:
            traceback.print_exc(file=file)
        messagebox.showerror("Indexation Clipstral", f"Impossible de démarrer : {exc}")
