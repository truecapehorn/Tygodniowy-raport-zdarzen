#!/usr/bin/env bash
# Skrypt startowy dla Linux Ubuntu

set -e

echo ""
echo " ============================================="
echo "  Tygodniowy raport zdarzen DUR"
echo " ============================================="
echo ""

# Przejdź do katalogu skryptu (działa też przy wywołaniu z innego miejsca)
cd "$(dirname "$0")"

# ── Sprawdź Python ──────────────────────────────────────────────────
if command -v python3 &>/dev/null; then
    PYTHON_CMD=$(command -v python3)
elif command -v python &>/dev/null; then
    PYTHON_CMD=$(command -v python)
else
    echo "[BŁĄD] Python nie został znaleziony."
    echo "Zainstaluj: sudo apt-get install python3 python3-pip python3-venv"
    exit 1
fi

PYTHON_VER=$("$PYTHON_CMD" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
echo "[INFO] Python $PYTHON_VER"

# ── Sprawdź python3-venv ────────────────────────────────────────────
if ! "$PYTHON_CMD" -m venv --help &>/dev/null; then
    echo "[BŁĄD] Moduł venv nie jest dostępny."
    echo "Zainstaluj: sudo apt-get install python3-venv"
    exit 1
fi

# ── Środowisko wirtualne ────────────────────────────────────────────
if [ ! -d "venv" ]; then
    echo "[INFO] Tworzenie środowiska wirtualnego..."
    "$PYTHON_CMD" -m venv venv
fi

# ── Aktywacja ───────────────────────────────────────────────────────
echo "[INFO] Aktywacja środowiska wirtualnego..."
source venv/bin/activate
if [ -x "venv/bin/python" ]; then
    VENV_PYTHON="venv/bin/python"
elif [ -x "venv/bin/python3" ]; then
    VENV_PYTHON="venv/bin/python3"
else
    echo "[BŁĄD] Interpreter Python nie został znaleziony w środowisku venv."
    exit 1
fi

# ── Zależności ──────────────────────────────────────────────────────
echo "[INFO] Instalacja/aktualizacja zależności..."
"$VENV_PYTHON" -m pip install -r requirements.txt -q

# ── Uprawnienia do katalogu instance ───────────────────────────────
mkdir -p instance/uploads

# ── Uruchomienie serwera ────────────────────────────────────────────
PORT=$("$VENV_PYTHON" -c "from app import _load_config; print(_load_config()['PORT'])")
URL="http://localhost:${PORT}"

echo ""
echo " Serwer uruchomiony:"
echo "   ${URL}"

# Otwórz przeglądarkę jeśli dostępna (działa na Ubuntu Desktop)
if [ -n "${DISPLAY:-}" ] && command -v xdg-open &>/dev/null; then
    (sleep 2 && xdg-open "${URL}") &
fi

export FLASK_DEBUG=1
"$VENV_PYTHON" app.py
