#!/bin/sh
# Надёжный запуск FunPay-бота 24/7 (телефон/VPS): защита от двойного запуска,
# автоперезапуск при падении, ротация лога, heartbeat.
cd "$(dirname "$0")" || exit 1
mkdir -p logs
LOCK="logs/bot.lock"
if command -v flock >/dev/null 2>&1; then
    exec 9>"$LOCK"
    if ! flock -n 9; then
        echo "Бот уже запущен (lock $LOCK)"
        exit 0
    fi
fi
while true; do
    echo "$(date -u +%FT%TZ) starting bot..." >> logs/watchdog.log
    python3 -u main.py >> logs/bot.log 2>&1
    code=$?
    date -u +%FT%TZ > .heartbeat_local
    echo "$(date -u +%FT%TZ) bot exited code=$code, restart in 10s" >> logs/watchdog.log
    # ротация лога > 10 МБ
    if [ -f logs/bot.log ]; then
        size=$(wc -c < logs/bot.log 2>/dev/null || echo 0)
        if [ "$size" -gt 10485760 ]; then
            mv logs/bot.log "logs/bot.$(date +%Y%m%d%H%M%S).log"
        fi
    fi
    sleep 10
done
