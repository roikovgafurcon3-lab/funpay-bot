#!/usr/bin/env python3
import os, sys, signal

def daemonize():
    # Fork and exit parent
    pid = os.fork()
    if pid > 0:
        sys.exit(0)
    # Child continues
    os.setsid()
    # Fork again to prevent acquiring controlling terminal
    pid = os.fork()
    if pid > 0:
        sys.exit(0)
    # Grandchild continues
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    # Redirect stdio
    sys.stdout.flush()
    sys.stderr.flush()
    with open('/dev/null', 'r') as f:
        os.dup2(f.fileno(), sys.stdin.fileno())
    with open('logs/bot.log', 'a') as f:
        os.dup2(f.fileno(), sys.stdout.fileno())
        os.dup2(f.fileno(), sys.stderr.fileno())

if __name__ == '__main__':
    daemonize()
    # Now run the bot
    os.chdir('/storage/emulated/0/Download/funpay-bot')
    os.execv(sys.executable, [sys.executable, '-u', 'main.py'])
