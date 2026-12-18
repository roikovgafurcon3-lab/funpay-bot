#!/bin/sh
cd /storage/emulated/0/Download/funpay-bot
while true; do
    echo "$(date) Starting bot..."
    python3 -u main.py >> logs/bot.log 2>&1
    echo "$(date) Bot exited with code $?. Restarting in 10s..."
    sleep 10
done
