#!/bin/sh
# Install or upgrade the diskit DM response agent as a systemd service.
#
#   sudo sh deploy/install.sh              install, or upgrade after `git pull`
#   sudo sh deploy/install.sh --uninstall  remove the service and its code
#
# What goes where:
#   /opt/diskit-response-agent       virtualenv with the code, owned by root
#   /etc/diskit-response-agent.env   tokens and settings, readable by root only
#   /var/lib/diskit-response-agent   memory files, owned by the service user
#   /etc/systemd/system/diskit-response-agent.service
#
# The service runs as the unprivileged `diskit` user. That user can read the
# code but not change it, and only writes its state directory. systemd reads
# the environment file as root before it drops privileges, so the service
# user has no access to the file itself.
#
# Running this again is safe. It never overwrites the environment file and
# never starts a stopped service: the agent posts from a personal Discord
# account, so starting it stays an explicit step.

set -eu
umask 022
PATH=$PATH:/usr/sbin:/sbin

NAME=diskit-response-agent
SERVICE_USER=diskit
PREFIX=/opt/$NAME
ENV_FILE=/etc/$NAME.env
STATE_DIR=/var/lib/$NAME
UNIT=/etc/systemd/system/$NAME.service
PYTHON=${PYTHON:-python3}

say() { printf '%s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
src=$(dirname -- "$here")

case ${1:-} in
    '') action=install ;;
    --uninstall) action=uninstall ;;
    *) die "unknown option: $1 (usage: install.sh [--uninstall])" ;;
esac

[ "$(id -u)" -eq 0 ] || die 'run as root: sudo sh deploy/install.sh'
[ -d /run/systemd/system ] || die 'systemd is not running on this machine'

if [ "$action" = uninstall ]; then
    systemctl disable --now "$NAME" 2>/dev/null || true
    rm -f "$UNIT"
    systemctl daemon-reload
    if [ -f "$PREFIX/pyvenv.cfg" ]; then
        rm -rf "$PREFIX"
    fi
    say "Removed the $NAME service and $PREFIX."
    say "Kept: $ENV_FILE (tokens), $STATE_DIR (memory), user $SERVICE_USER."
    say "To remove those too:"
    say "  rm -rf $ENV_FILE $STATE_DIR && userdel $SERVICE_USER"
    exit 0
fi

# Check everything that can fail before changing the machine.
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null \
    || die "Python 3.10 or newer is required (tried '$PYTHON'; set PYTHON=/path/to/python3)"
"$PYTHON" -c 'import ensurepip, venv' 2>/dev/null \
    || die "'$PYTHON' cannot create virtualenvs (on Debian or Ubuntu: apt install python3-venv)"

if ! getent passwd "$SERVICE_USER" >/dev/null; then
    if getent group "$SERVICE_USER" >/dev/null; then
        group_option="--gid $SERVICE_USER"
    else
        group_option=--user-group
    fi
    # shellcheck disable=SC2086  # group_option holds one or two words
    useradd --system $group_option --no-create-home --home-dir /nonexistent \
        --shell "$(command -v nologin || echo /usr/sbin/nologin)" "$SERVICE_USER"
    say "Created system user $SERVICE_USER."
fi

if ! "$PREFIX/bin/python" -m pip --version >/dev/null 2>&1; then
    "$PYTHON" -m venv --clear "$PREFIX" || die "could not create a virtualenv in $PREFIX"
fi

# Build from a clean copy. Building inside the checkout as root would leave
# root-owned files there and could pick up a stale build/ directory.
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
cp "$src/setup.py" "$src/README.md" "$build/"
cp -R "$src/diskit" "$build/diskit"
say "Installing diskit into $PREFIX ..."
"$PREFIX/bin/python" -m pip install --quiet --disable-pip-version-check --no-cache-dir \
    --upgrade "$build"

new_env_file=
if [ ! -e "$ENV_FILE" ]; then
    install -m 600 "$here/$NAME.env.example" "$ENV_FILE"
    new_env_file=yes
elif [ "$(stat -c %a "$ENV_FILE")" != 600 ] || [ "$(stat -c %u "$ENV_FILE")" != 0 ]; then
    say "Warning: $ENV_FILE holds tokens but is not private to root."
    say "  Fix with: chown root:root $ENV_FILE && chmod 600 $ENV_FILE"
fi

install -m 644 "$here/$NAME.service" "$UNIT"
systemctl daemon-reload

say "Installed $NAME $("$PREFIX/bin/python" -c 'import diskit; print(diskit.__version__)')."
if [ -n "$new_env_file" ]; then
    say "Next:"
    say "  1. Fill in the tokens and DM channel IDs:  sudoedit $ENV_FILE"
    say "  2. Start it now and at every boot:        sudo systemctl enable --now $NAME"
    say "  3. Watch the log:                         journalctl -u $NAME -f"
elif systemctl is-active --quiet "$NAME"; then
    systemctl restart "$NAME"
    say "Restarted the running service. Log: journalctl -u $NAME -f"
else
    say "The service is not running. Start it with: sudo systemctl enable --now $NAME"
fi
