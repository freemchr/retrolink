#!/bin/sh
# Installs or updates RetroLink from this folder. Run: sudo ./install.sh
set -eu

fail() { echo "Error: $1" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "run this with sudo"
# shellcheck source=/dev/null
. /etc/os-release
case " $ID ${ID_LIKE:-} " in
  *" debian "*) ;;
  *) fail "RetroLink needs Debian 13 or Raspberry Pi OS based on it" ;;
esac
[ "${VERSION_CODENAME:-}" = trixie ] ||
  fail "RetroLink is only tested on Debian 13 (trixie), this is ${PRETTY_NAME:-unknown}"
case "$(uname -m)" in
  x86_64 | aarch64) ;;
  *) fail "a 64-bit system is needed" ;;
esac

here=$(cd "$(dirname "$0")" && pwd)
[ -f "$here/retrolink/cli.py" ] || fail "run this from the RetroLink folder"

if ! command -v python3 > /dev/null || ! [ -f /etc/ssl/certs/ca-certificates.crt ]; then
  apt-get update -q
  apt-get install -y -q --no-install-recommends python3 ca-certificates
fi

# Copy next to the old version, then swap, so an interrupted copy does no harm
lib=/usr/lib/retrolink
rm -rf "$lib.new" "$lib.old"
mkdir -p "$lib.new"
cp -R "$here/retrolink" "$lib.new/"
find "$lib.new" -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R root:root "$lib.new"
chmod -R u=rwX,go=rX "$lib.new"
[ -d "$lib" ] && mv "$lib" "$lib.old"
mv "$lib.new" "$lib"
rm -rf "$lib.old"

cat > /usr/bin/retrolink << 'EOF'
#!/bin/sh
PYTHONPATH=/usr/lib/retrolink exec /usr/bin/python3 -P -B -m retrolink "$@"
EOF
chmod 755 /usr/bin/retrolink

exec /usr/bin/retrolink setup "$@"
