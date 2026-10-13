#!/bin/bash
set -e
cd "$(dirname "$0")/.."
sudo apt-get update -y && sudo apt-get install -y python3 python3-venv python3-pip
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
if [ ! -f .env ]; then echo "ERROR: create .env first (see deploy/env.example)"; exit 1; fi
chmod 600 .env
U=$(whoami)
for f in jobbot-approve.service jobbot-fetch.service jobbot-fetch.timer; do
  sudo sed "s/%i/$U/g" deploy/$f | sudo tee /etc/systemd/system/$f >/dev/null
done
sed -i 's/^export //' .env
sudo systemctl daemon-reload
sudo systemctl enable --now jobbot-approve.service jobbot-fetch.timer
echo; echo "Done. Useful commands:"
echo "  systemctl status jobbot-approve      # is the button bot running?"
echo "  journalctl -u jobbot-approve -f      # live bot logs"
echo "  systemctl list-timers jobbot-fetch   # when is the next fetch?"
echo "  sudo systemctl start jobbot-fetch    # fetch right now"
echo "  journalctl -u jobbot-fetch -n 50     # last fetch output"
