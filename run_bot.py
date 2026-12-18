#!/usr/bin/env python3
import os, sys, subprocess
# Run as detached process
subprocess.Popen([sys.executable, "-u", "main.py"], 
                 stdout=open("logs/bot.log", "a"), 
                 stderr=subprocess.STDOUT,
                 start_new_session=True,
                 cwd="/storage/emulated/0/Download/funpay-bot")
print("Started")
