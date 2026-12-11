"""Lance l'application : installe les outils si besoin, démarre le serveur et ouvre le navigateur."""
import logging
import os
import threading
import time
import webbrowser

import uvicorn

from app import tools
from app.db import DATA_DIR

PORT = int(os.environ.get("APP_PORT", "8000"))


def main() -> None:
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
    uvicorn.run("app.main:app", host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
