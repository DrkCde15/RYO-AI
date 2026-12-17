"""Entry point para empacotar o backend Python como sidecar (ex.: PyInstaller).

Uso (PyInstaller, a partir da raiz do repo):
    pyinstaller --name ryo-backend --paths . desktop/sidecar_entry.py
"""

from api.server import start_server

if __name__ == "__main__":
    start_server()
