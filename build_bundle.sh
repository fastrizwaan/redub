#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds Redub's Flatpak and installs it for the current user.
# With --bundle, writes it to dist/redub.flatpak instead: a single file to
# share, which takes longer.
set -euo pipefail
cd "$(dirname "$0")"

APP_ID=io.github.fastrizwaan.Redub
MANIFEST=build-aux/flatpak/$APP_ID.json
FLATHUB_REPO=https://dl.flathub.org/repo/flathub.flatpakrepo

bundle=
case "${1:-}" in
    ""|--install) ;;
    --bundle) bundle=1 ;;
    *) echo "Usage: $0 [--bundle]" >&2; exit 2 ;;
esac

GNOME=$(sed -n 's/.*"runtime-version": *"\([^"]*\)".*/\1/p' "$MANIFEST" | head -n1)
for ref in "org.gnome.Platform//$GNOME" "org.gnome.Sdk//$GNOME"; do
    flatpak info "$ref" >/dev/null 2>&1 && continue
    echo "Installing $ref..."
    flatpak remote-add --user --if-not-exists flathub "$FLATHUB_REPO"
    flatpak install --user -y flathub "$ref"
done

if [ -z "$bundle" ]; then
    flatpak-builder --user --install --force-clean --disable-rofiles-fuse \
        --default-branch=master _build/flatpak "$MANIFEST"
    echo "Run it with: flatpak run $APP_ID"
    exit
fi

mkdir -p dist
flatpak-builder --force-clean --disable-rofiles-fuse --default-branch=master \
    --repo=_build/repo _build/flatpak "$MANIFEST"
flatpak build-bundle --runtime-repo="$FLATHUB_REPO" \
    _build/repo dist/redub.flatpak "$APP_ID" master
echo "Built dist/redub.flatpak"
