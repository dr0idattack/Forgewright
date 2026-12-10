#!/bin/sh
# Install the grayfactory user units on a Linux host (linuxbox). Does not start anything.
#   systemd/install.sh demogame
# Then:  systemctl --user enable --now grayfactory@demogame.timer grayfactory-supervise@demogame.timer
#  Stop: systemctl --user disable --now grayfactory@demogame.timer
#  Log:  tail -f ~/.grayfactory/demogame/review.log
set -e
here=$(cd "$(dirname "$0")" && pwd)
live="$HOME/.grayfactory/factory"
if [ ! -d "$live/.git" ]; then
  git clone -q "$(git -C "$here/.." remote get-url origin)" "$live"
  git -C "$live" checkout -q "$(git -C "$here/.." branch --show-current)"
fi
for p in "$@"; do mkdir -p "$HOME/.grayfactory/$p"; done
mkdir -p "$HOME/.config/systemd/user"
cp "$here/grayfactory@.service" "$here/grayfactory@.timer" "$here/grayfactory-supervise@.service" "$here/grayfactory-supervise@.timer" "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
echo "installed; live copy: $live ($(git -C "$live" branch --show-current)); update it with: git -C $live pull"
