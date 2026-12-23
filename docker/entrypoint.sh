#!/bin/sh
set -e
umask "${UMASK:-022}"
# Started as root: hand /config to PUID/PGID and drop to that user.
# Started with `user:` in compose: run as is.
if [ "$(id -u)" = 0 ]; then
    mkdir -p /config
    find /config \( ! -uid "$PUID" -o ! -gid "$PGID" \) -exec chown "$PUID:$PGID" {} +
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups "$@"
fi
exec "$@"
