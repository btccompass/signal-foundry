#!/usr/bin/env bash
# Installs the bot on a throwaway machine, sets it up with pretend money, and breaks it in the ways a server breaks.
set -euxo pipefail
export BOT_FROM="file://$PWD/mexc/mexc_bot.py"
shellcheck -S warning mexc/install.sh
# the way a server's launch script does it: as root, before anyone has logged in
sudo env BOT_FROM="$BOT_FROM" BOT_USER="$USER" BOT_INSTALLER="file://$PWD/mexc/install.sh" bash mexc/install.sh
test "$(stat -c %U "$HOME/mexc-bot/mexc_bot.py")" = "$USER"; test "$(systemctl show -p User --value mexc-bot)" = "$USER"
# real money is refused here, because GitHub's computers are in the US, and no key is right
{ for x in real Australia no abc def; do sleep 4; echo "$x"; done; sleep 25; echo no; sleep 5; } | script -qec "bot setup" /dev/null | tee /tmp/real.txt || true
grep -q "STOP  Country of this computer" /tmp/real.txt; grep -q "OK    Bitcoin contract" /tmp/real.txt; grep -q "OK    Past prices for the emergency exit: 50 days" /tmp/real.txt; grep -q "STOP  The keys work: 402: the key is wrong" /tmp/real.txt; grep -q "Real money stays off" /tmp/real.txt; rm "$HOME/mexc-bot/keys.json"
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
# a whole made-up trade at MEXC's real prices, and the bot goes on afterwards
bot swing rehearse | tee /tmp/reh.txt; test "$(grep -c RIGHT /tmp/reh.txt)" = 7; grep -q "The rehearsal went right" /tmp/reh.txt; systemctl is-active mexc-bot; test ! -e "$HOME/mexc-bot/pretend_rehearsal.json"
# the two long-term bots, beside the swing bot, each in its own folder
for v in long15 long; do
  printf 'pretend\n1000\n' | bot $v setup | tee /tmp/$v.txt; grep -q "A test message was sent" /tmp/$v.txt; grep -q "The bot is running" /tmp/$v.txt
  test "$(stat -c %a "$HOME/bot-$v")" = 700; grep -q "$topic" "$HOME/bot-$v/settings.json"
done
for v in long15 long; do for _ in $(seq 40); do bot $v log > /tmp/$v.log; grep -q "Pretend account" /tmp/$v.log && break; sleep 10; done; cat /tmp/$v.log; grep -q "Pretend account" /tmp/$v.log; systemctl is-active "long-bot@bot-$v"; done
bot long15 check | tee /tmp/check.txt; grep -q "OK    Contract for the extra half" /tmp/check.txt; grep -q "OK    Today's answer from the page" /tmp/check.txt; ! grep -q STOP /tmp/check.txt
# a wrong key is refused in plain words, on both sides of MEXC
{ for x in real Australia abc def; do sleep 5; echo "$x"; done; sleep 30; echo no; sleep 5; } | script -qec "bot long setup" /dev/null | tee /tmp/realh.txt || true
grep -q "STOP  The key works for spot" /tmp/realh.txt; grep -q "STOP  The key works for futures: 402" /tmp/realh.txt; grep -q "Real money stays off" /tmp/realh.txt; grep "works for" /tmp/realh.txt
pid=$(systemctl show -p MainPID --value long-bot@bot-long15); sudo kill -9 "$pid"; bash mexc/install.sh | tee /tmp/up.txt; grep -q "running again: long15" /tmp/up.txt; sleep 5; bot all; free -m
# close stays closed, a stopped setup leaves the bot as it was
bot long close | tee /tmp/close.txt; grep -q "All in cash" /tmp/close.txt; sleep 60; bot long status | tee /tmp/st.txt; grep -q "0.000000 BTC\|0.00000[0-9] BTC" /tmp/st.txt; grep -q "stays out until you type resume" <(bot long log); bot long resume
bot long15 setup < /dev/null | tee /tmp/half.txt || true; grep -q "goes on as before" /tmp/half.txt
for u in mexc-bot long-bot@bot-long15 long-bot@bot-long; do systemctl is-active $u; systemctl is-enabled $u; done
