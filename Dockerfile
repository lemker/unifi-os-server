FROM ghcr.io/lemker/uosserver:afd1c817e292-multiarch

LABEL org.opencontainers.image.source="https://github.com/lemker/unifi-os-server"

ENV container="docker"
ENV APP_VERSION="6.0.24"
ENV APP_MODEL="UOSSERVER"
ENV PRODUCT_NAME="UniFi OS Server"

STOPSIGNAL SIGRTMIN+3

RUN ["systemctl", "mask", "getty.target", "getty@.service", "serial-getty@.service", "console-getty.service", "container-getty@.service"]

COPY uos-patch-ui.sh /tmp/uos-patch-ui.sh
RUN ["bash", "-c", "bash /tmp/uos-patch-ui.sh && rm /tmp/uos-patch-ui.sh"]

COPY uos-discovery-forwarder.pl /usr/local/sbin/uos-discovery-forwarder
COPY uos-lan-report.sh /usr/local/sbin/uos-lan-report
RUN ["useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin", "uos-endpoint"]
COPY uos-endpoint.cjs /usr/local/sbin/uos-endpoint.cjs
COPY uos-entrypoint.sh /root/uos-entrypoint.sh

RUN ["chmod", "+x", "/usr/local/sbin/uos-discovery-forwarder", "/root/uos-entrypoint.sh"]
ENTRYPOINT ["/root/uos-entrypoint.sh"]
