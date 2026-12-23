#!/bin/bash
# Run from the repo root with Docker. Use real users and file ownership from
# the pinned base image, without starting systemd or mounting any app data.
set -eu
base=$(awk '$1 == "FROM" {print $2; exit}' Dockerfile)
docker run --rm -i --network none --entrypoint /bin/bash \
    --mount "type=bind,source=$PWD/uos-entrypoint.sh,target=/entry.sh,readonly" \
    "$base" -es <<'TEST'
# Exercise the Home Assistant block only. Simulate the binds by aliasing the
# test paths so the same test also works with mount verification enabled.
sed '/^# Expected by /,$d' /entry.sh > /tmp/setup.sh
grep -q 'Home Assistant setup applied!' /tmp/setup.sh
mountpoint() { [[ $2 == /config ]]; }
mount() {
    [[ $1 == --bind ]] || return 0
    [[ ! "$2" -ef "$3" ]] || return 0
    rmdir "$2" && ln -s "$3" "$2"
}
setup() (
    APP_MODEL=$1
    source /tmp/setup.sh
)
mkdir -p /config /data /persistent /var/lib/unifi /var/log/{postgresql,rabbitmq}
echo '{}' > /data/options.json
cd /var/log
rm -f /persistent/.migrated60
touch rabbitmq/service.log postgresql/server.log rabbitmq/keep.log
chown root:root rabbitmq postgresql /var/lib/unifi rabbitmq/service.log postgresql/server.log
chown nobody:nogroup rabbitmq/keep.log
mkdir rabbitmq/subdir
touch rabbitmq/subdir/nested.log rabbitmq/unrelated link-target hard-target
ln -s /var/log/link-target rabbitmq/link.log
ln hard-target rabbitmq/hard.log
chmod 640 rabbitmq/service.log

setup UOSSERVER
test "$(stat -c %U rabbitmq/service.log)" = root
touch /persistent/.migrated60
setup PROTECT_SERVER
test "$(stat -c %U rabbitmq/service.log)" = root
for attempt in 1 2; do
    setup UOSSERVER
    test "$(stat -c %U rabbitmq)" = rabbitmq
    test "$(stat -c '%U %a' rabbitmq/service.log)" = 'rabbitmq 640'
    test "$(stat -c %U postgresql)" = postgres
    test "$(stat -c %U postgresql/server.log)" = postgres
    test "$(stat -c %U /var/lib/unifi)" = unifi
    test "$(stat -c %U rabbitmq/keep.log)" = nobody
    for path in rabbitmq/subdir rabbitmq/subdir/nested.log rabbitmq/unrelated link-target hard-target rabbitmq/link.log; do
        test "$(stat -c %U "$path")" = root
    done
done
mv rabbitmq saved
mkdir external
touch external/test.log
ln -s external rabbitmq
setup UOSSERVER
test "$(stat -c %U external/test.log)" = root
# The log directory can have setgid. Model Supervisor's ownership explicitly.
touch postgresql/fail.log
chown root:root postgresql/fail.log
test "$(stat -c %u:%g postgresql/fail.log)" = 0:0
mkdir -p /tmp/bin
cat > /tmp/bin/chown <<'EOF'
#!/bin/sh
case "$*" in
    *fail.log*) touch /tmp/repair-attempted; exit 1 ;;
    *) exec /usr/bin/chown "$@" ;;
esac
EOF
chmod +x /tmp/bin/chown
export PATH="/tmp/bin:$PATH"
if setup UOSSERVER; then
    echo "A failed ownership repair was ignored" >&2
    exit 1
fi
test -f /tmp/repair-attempted
echo 'Home Assistant restore ownership checks passed'
TEST
