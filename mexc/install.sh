#!/usr/bin/env bash
# Puts the 3x Bitcoin bot on an Ubuntu or Debian server, so it runs day and night. It starts with pretend money.
# Run it again at any time to get the newest version. Your settings, keys and trades are kept.
#   curl -fsSL https://raw.githubusercontent.com/btccompass/signal-foundry/main/mexc/install.sh | bash
set -euo pipefail
FROM="${BOT_FROM:-https://raw.githubusercontent.com/btccompass/signal-foundry/main/mexc/mexc_bot.py}"
main() {
  local me home dir py new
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
  mv "$new" "$dir/mexc_bot.py"; chmod 600 "$dir/mexc_bot.py"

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

  sudo tee /usr/local/bin/bot >/dev/null <<CMD
#!/usr/bin/env bash
cd "$dir" || exit 1
umask 077
b() { "$py" mexc_bot.py "\$@"; }
case "\${1:-help}" in
  setup)   sudo systemctl stop mexc-bot; b setup && sudo systemctl enable -q --now mexc-bot && echo "The bot is running. It goes on when you close this window." ;;
  test)    sudo systemctl stop mexc-bot; b test; sudo systemctl start mexc-bot ;;
  check)   b check ;;
  status)  systemctl is-active -q mexc-bot && echo "The bot is running." || echo "The bot is NOT running. Type: bot start"; b status ;;
  log)     journalctl -u mexc-bot -n "\${2:-40}" --no-pager -o cat ;;
  start)   sudo systemctl enable -q --now mexc-bot && echo "Running." ;;
  stop)    sudo systemctl disable -q --now mexc-bot; b quiet; echo "Stopped. An open trade stays open, and nothing watches it." ;;
  close)   sudo systemctl stop mexc-bot; b close; sudo systemctl start mexc-bot ;;
  resume)  sudo systemctl stop mexc-bot; b resume; sudo systemctl start mexc-bot ;;
  address) curl -fsS https://checkip.amazonaws.com ;;
  *) echo "Type bot and one of these:
  setup     answer the questions and start
  check     go through everything a real trade needs. It never trades
  status    what it holds
  log       the last things it did
  test      the small real order test, about \\\$10 an order
  close     close the trade and stay out
  resume    go on after it stopped
  stop      switch the bot off
  start     switch it on again
  address   this server's internet address, for the MEXC key" ;;
esac
CMD
  sudo chmod 755 /usr/local/bin/bot; sudo systemctl daemon-reload
  if systemctl is-enabled -q mexc-bot 2>/dev/null; then sudo systemctl restart mexc-bot; echo "Updated, and running again."
  else echo; echo "Installed. Now type:  bot setup"; fi
}
main "$@"
