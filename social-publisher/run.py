"""Lance l'application : installe les outils si besoin, démarre le serveur et ouvre le navigateur."""
import os
import sys

# Python « intégré » (installation par install.ps1) n'ajoute pas le dossier du script au chemin.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import updater  # noqa: E402

updater.update()  # avant tout import de l'application, pour charger la nouvelle version

import logging  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import webbrowser  # noqa: E402

import uvicorn  # noqa: E402

from app import tools  # noqa: E402
from app.db import DATA_DIR  # noqa: E402

PORT = int(os.environ.get("APP_PORT", "8000"))


def already_running() -> bool:
    import socket

    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", PORT)) == 0


def main() -> None:
    if already_running():  # deuxième double-clic : on ouvre simplement la page
        print("L'application est déjà ouverte : ouverture du navigateur.")
        webbrowser.open(f"http://localhost:{PORT}")
        time.sleep(2)
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s : %(message)s",
        handlers=[logging.FileHandler(DATA_DIR / "app.log", encoding="utf-8"), logging.StreamHandler()],
    )
    print("Vérification des outils d'amélioration…")
    tools.ensure_tools()
    url = f"http://localhost:{PORT}"
    print(f"\nApplication prête : {url}\nGardez cette fenêtre ouverte (fermez-la pour arrêter l'application).\n")
    if os.environ.get("NO_BROWSER") != "1":
        threading.Thread(target=lambda: (time.sleep(1.5), webbrowser.open(url)), daemon=True).start()
    # 127.0.0.1 : l'application n'est accessible que depuis cet ordinateur.
    from app.main import app

    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as e:  # noqa: BLE001 — garder la fenêtre ouverte pour lire l'erreur
        import traceback

        traceback.print_exc()
        print(f"\nL'application s'est arrêtée à cause d'une erreur : {e}")
        input("Appuyez sur Entrée pour fermer cette fenêtre…")
