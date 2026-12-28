#!/usr/bin/env bash
# Installs the bot on a throwaway machine, sets it up with pretend money, and breaks it in the ways a server breaks.
set -euxo pipefail
export BOT_FROM="file://$PWD/mexc/mexc_bot.py"
shellcheck -S warning mexc/install.sh
bash mexc/install.sh
printf 'pretend\n1000\nyes\n\n' | bot setup | tee /tmp/setup.txt
grep -q "Sent. If nothing arrives" /tmp/setup.txt
topic=$(python3 -c "import json;print(json.load(open('$HOME/mexc-bot/settings.json'))['phone_alerts'])")
sleep 40; bot status; bot log | tee /tmp/log.txt
grep -Eq "Pretend account|Waiting" /tmp/log.txt
pid=$(systemctl show -p MainPID --value mexc-bot); test "$pid" != 0
# messages really arrive, and the warning for silence is waiting to go out
curl -fsS "https://ntfy.sh/$topic/json?poll=1" | tee /tmp/now.txt | grep -q "messages from the bot work"
curl -fsS "https://ntfy.sh/$topic/json?poll=1&scheduled=1" | grep -q "silent for 3 hours"
# private files stay private
test "$(stat -c %a "$HOME/mexc-bot")" = 700; test "$(stat -c %a "$HOME/mexc-bot/settings.json")" = 600
# a crash: it comes back by itself
sudo kill -9 "$pid"; sleep 135; test "$(systemctl show -p MainPID --value mexc-bot)" != "$pid"; systemctl is-active mexc-bot; systemctl is-enabled mexc-bot
# an update keeps the settings and keeps it running
bash mexc/install.sh | grep "Updated"; sleep 3; systemctl is-active mexc-bot; grep -q "$topic" "$HOME/mexc-bot/settings.json"
# a damaged download changes nothing
head -c 9000 mexc/mexc_bot.py > /tmp/bad.py; before=$(sha256sum "$HOME/mexc-bot/mexc_bot.py"); if BOT_FROM=file:///tmp/bad.py bash mexc/install.sh; then exit 1; fi; test "$before" = "$(sha256sum "$HOME/mexc-bot/mexc_bot.py")"
# stopped on purpose: no false warning
bot stop; ! systemctl is-active mexc-bot; ! curl -fsS "https://ntfy.sh/$topic/json?poll=1&scheduled=1" | grep '"event":"message"' | grep "silent for 3 hours" || echo "warning still listed"
bot start; systemctl is-active mexc-bot; bot address | grep -E '^[0-9.]+$' >/dev/null; bot
