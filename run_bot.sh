#!/bin/bash
cd /storage/emulated/0/Download/funpay-bot
exec python3 -u main.py >> logs/bot.log 2>&1
