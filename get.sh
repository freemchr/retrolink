#!/bin/sh
# Downloads the latest RetroLink release and installs or updates it:
#   wget -qO- https://github.com/freemchr/retrolink/releases/latest/download/get.sh | sudo sh
set -eu

url=https://github.com/freemchr/retrolink/releases/latest/download/retrolink.tar.gz

main() {
  [ "$(id -u)" -eq 0 ] || { echo "Error: run this with sudo" >&2; exit 1; }
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  echo "Downloading RetroLink"
  if command -v wget > /dev/null; then
    wget -qO "$work/retrolink.tar.gz" "$url"
  elif command -v curl > /dev/null; then
    curl -fsSL -o "$work/retrolink.tar.gz" "$url"
  else
    echo "Error: install wget first" >&2
    exit 1
  fi
  tar -xzf "$work/retrolink.tar.gz" -C "$work" --no-same-owner
  # This script arrives through a pipe, so questions have to go to the terminal
  if (: < /dev/tty) 2> /dev/null; then
    sh "$work/retrolink/install.sh" "$@" < /dev/tty
  else
    sh "$work/retrolink/install.sh" "$@"
  fi
}

main "$@"       # last line, so that half a download does nothing
