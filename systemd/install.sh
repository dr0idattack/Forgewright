#!/bin/sh
# Install the forgewright user units on a Linux host (linuxbox). Does not start anything.
#   systemd/install.sh demogame
# Then:  systemctl --user enable --now forgewright@demogame.timer forgewright-supervise@demogame.timer
#  Daily report (optional): systemctl --user enable --now forgewright-report@demogame.timer
#  Stop: systemctl --user disable --now forgewright@demogame.timer
#  Log:  tail -f ~/.forgewright/demogame/review.log
set -e
here=$(cd "$(dirname "$0")" && pwd)
live="$HOME/.forgewright/factory"
if [ ! -d "$live/.git" ]; then
  git clone -q "$(git -C "$here/.." remote get-url origin)" "$live"
  git -C "$live" checkout -q "$(git -C "$here/.." branch --show-current)"
fi
for p in "$@"; do mkdir -p "$HOME/.forgewright/$p"; done
mkdir -p "$HOME/.config/systemd/user"
cp "$here/forgewright@.service" "$here/forgewright@.timer" "$here/forgewright-supervise@.service" "$here/forgewright-supervise@.timer" "$here/forgewright-dash.service" "$here/forgewright-report@.service" "$here/forgewright-report@.timer" "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
echo "installed; live copy: $live ($(git -C "$live" branch --show-current)); update it with: git -C $live pull"
