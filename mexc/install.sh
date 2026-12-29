#!/usr/bin/env bash
# Puts the three Bitcoin bots on an Ubuntu or Debian server, so they run day and night: the 3x swing bot, the 1.5x long-term bot and the
# normal long-term bot. Each has its own folder, key and account, and does nothing until it is set up. They start with pretend money.
# Run it again at any time to get the newest version. Your settings, keys and trades are kept.
#   curl -fsSL https://raw.githubusercontent.com/btccompass/signal-foundry/main/mexc/install.sh | bash
set -euo pipefail
FROM="${BOT_FROM:-https://raw.githubusercontent.com/btccompass/signal-foundry/main/mexc/mexc_bot.py}"
main() {
  local me home dir py new new2 v
  if [ "$(id -u)" -eq 0 ]; then          # a server's launch script runs as root, so hand over to the normal user
    me="${BOT_USER:-$(getent passwd 1000 | cut -d: -f1)}"; [ -n "$me" ] || { echo "Please run this as the server's normal user, not as root."; exit 1; }
    curl -fsSL --retry 5 --retry-all-errors "${BOT_INSTALLER:-https://raw.githubusercontent.com/btccompass/signal-foundry/main/mexc/install.sh}" -o /tmp/bot-install.sh; chmod 644 /tmp/bot-install.sh
    exec sudo -H -u "$me" BOT_FROM="$FROM" bash /tmp/bot-install.sh
  fi
  command -v systemctl >/dev/null || { echo "This needs an Ubuntu or Debian server."; exit 1; }
  me="$(id -un)"; home="$HOME"; dir="$home/mexc-bot"; py="$(command -v python3 || true)"
  if [ -z "$py" ]; then sudo apt-get update -qq; sudo apt-get install -y -qq python3; py="$(command -v python3)"; fi
  "$py" -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "Python on this server is too old. Choose a newer Ubuntu."; exit 1; }
  mkdir -p "$dir"; chmod 700 "$dir"; new="$(mktemp "$dir/new.XXXXXX")"
  curl -fsSL --retry 3 "$FROM" -o "$new"
  "$py" -c 'import ast, sys; t = open(sys.argv[1], encoding="utf-8").read(); ast.parse(t); assert "Signal Foundry" in t and "a == \"loop\"" in t' "$new" || { rm -f "$new"; echo "The download was damaged. Nothing was changed. Try again."; exit 1; }
  new2="$(mktemp "$dir/new.XXXXXX")"; curl -fsSL --retry 3 "${FROM%/*}/hold_bot.py" -o "$new2" || { rm -f "$new" "$new2"; echo "The download failed. Nothing was changed. Try again."; exit 1; }
  "$py" -c 'import ast, sys; t = open(sys.argv[1], encoding="utf-8").read(); ast.parse(t); assert "Signal Foundry" in t and "a == \"loop\"" in t' "$new2" || { rm -f "$new" "$new2"; echo "The download was damaged. Nothing was changed. Try again."; exit 1; }
  for v in long15 long; do mkdir -p "$home/bot-$v"; chmod 700 "$home/bot-$v"; install -m 600 "$new" "$home/bot-$v/mexc_bot.py"; install -m 600 "$new2" "$home/bot-$v/hold_bot.py"; done
  rm -f "$new2"; mv "$new" "$dir/mexc_bot.py"; chmod 600 "$dir/mexc_bot.py"

  sudo tee /etc/systemd/system/mexc-bot.service >/dev/null <<UNIT
[Unit]
Description=3x Bitcoin bot
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
User=$me
WorkingDirectory=$dir
ExecStart=$py $dir/mexc_bot.py loop
Restart=always
RestartSec=120
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ReadWritePaths=$dir

[Install]
WantedBy=multi-user.target
UNIT

  sudo tee /etc/systemd/system/long-bot@.service >/dev/null <<UNIT
[Unit]
Description=Long-term Bitcoin bot (%i)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
User=$me
WorkingDirectory=$home/%i
ExecStart=$py $home/%i/hold_bot.py loop
Restart=always
RestartSec=120
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ReadWritePaths=$home/%i

[Install]
WantedBy=multi-user.target
UNIT

  sudo tee /usr/local/bin/bot >/dev/null <<CMD
#!/usr/bin/env bash
which=swing; case "\${1:-}" in swing|long15|long) which="\$1"; shift ;; esac
if [ "\$which" = swing ]; then d="$dir"; file=mexc_bot.py; unit=mexc-bot; else d="$home/bot-\$which"; file=hold_bot.py; unit="long-bot@bot-\$which"; fi
cd "\$d" || exit 1
umask 077
b() { "$py" "\$file" "\$@"; }
case "\${1:-help}" in
  setup)   sudo systemctl stop \$unit; if b setup; then sudo systemctl enable -q --now \$unit; echo "The bot is running. It goes on when you close this window."; elif systemctl is-enabled -q \$unit 2>/dev/null; then sudo systemctl start \$unit; echo "Setup was not finished. The bot goes on as before."; else echo "Setup was not finished."; fi ;;
  keys)    sudo systemctl stop \$unit; b keys; sudo systemctl start \$unit; b check ;;
  test)    sudo systemctl stop \$unit; b test; sudo systemctl start \$unit ;;
  rehearse) trap '' HUP; sudo systemctl stop \$unit; b rehearse; sudo systemctl start \$unit ;;
  check)   b check ;;
  status)  systemctl is-active -q \$unit && echo "The bot is running." || echo "The bot is NOT running. Type: bot start"; b status ;;
  log)     journalctl -u \$unit -n "\${2:-40}" --no-pager -o cat ;;
  start)   sudo systemctl enable -q --now \$unit && echo "Running." ;;
  stop)    sudo systemctl disable -q --now \$unit; b quiet; echo "Stopped. Whatever it holds stays there, and nothing watches it." ;;
  close)   sudo systemctl stop \$unit; b close; sudo systemctl start \$unit ;;
  resume)  sudo systemctl stop \$unit; b resume; sudo systemctl start \$unit ;;
  all)     for w in swing long15 long; do echo; echo "== \$w"; bot "\$w" status; done ;;
  address) curl -fsS https://checkip.amazonaws.com ;;
  *) echo "Type bot, then which one (swing, long15 or long), then what to do. For example: bot long15 status
  all       how all three are doing
  setup     answer the questions and start
  keys      put in a new MEXC key
  check     go through everything a real trade needs. It never trades
  status    what it holds
  log       the last things it did
  test      the small real order test, about \\\$10 an order
  rehearse  only swing: a whole real trade in a minute or two, at full size. Costs about 1.5%
  close     sell everything and stay out
  resume    go on after it stopped
  stop      switch the bot off
  start     switch it on again
  address   this server's internet address, for the MEXC key" ;;
esac
CMD
  sudo chmod 755 /usr/local/bin/bot; sudo systemctl daemon-reload
  for v in long15 long; do if systemctl is-enabled -q "long-bot@bot-$v" 2>/dev/null; then sudo systemctl restart "long-bot@bot-$v"; echo "Updated, and running again: $v."; fi; done
  if systemctl is-enabled -q mexc-bot 2>/dev/null; then sudo systemctl restart mexc-bot; echo "Updated, and running again."
  else echo; echo "Installed. Now type:  bot swing setup, bot long15 setup or bot long setup"; fi
}
main "$@"
