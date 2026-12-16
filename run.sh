#!/bin/bash
echo "============================================"
echo "  Tra cuu Hoa don Dien tu"
echo "============================================"
echo ""

if [ ! -f .env ]; then
    echo "[1/3] Tao file .env..."
    cp .env.example .env
else
    echo "[1/3] File .env da ton tai."
fi

echo "[2/3] Kiem tra Docker..."
if ! docker ps > /dev/null 2>&1; then
    echo "[LOI] Docker chua san sang! Mo Docker Desktop roi thu lai."
    exit 1
fi
echo "      Docker OK."
echo ""

echo "[3/3] Build image va khoi dong app (lan dau mat vai phut)..."
docker compose build
docker compose up &

sleep 3
if [[ "$OSTYPE" == "darwin"* ]]; then
    open "http://localhost:8087"
elif [[ "$OSTYPE" == "linux-gnu"* ]]; then
    xdg-open "http://localhost:8087"
fi

wait
