# UniFi OS Server

<a href="https://github.com/lemker/unifi-os-server/pkgs/container/unifi-os-server"><img src="https://img.shields.io/badge/dynamic/regex?url=https%3A%2F%2Fgithub.com%2Flemker%2Funifi-os-server%2Fpkgs%2Fcontainer%2Funifi-os-server&search=(%3Fs)%3Cspan%5B%5E%3E%5D*%3E%5Cs*Total%5Cs%2Bdownloads%5Cs*%3C%2Fspan%3E.*%3F%3Ch3%5B%5E%3E%5D*%3E%5Cs*(%5B0-9%5D%5B0-9.%2C%5D*%5Cs*%5BKM%5D%3F)%5Cs*%3C%2Fh3%3E&replace=%241&logo=github&label=Downloads&cacheSeconds=3600"></a>
<a href="https://github.com/lemker/unifi-os-server/actions/workflows/build-image.yaml"><img src="https://img.shields.io/github/actions/workflow/status/lemker/unifi-os-server/build-image.yaml?logo=githubactions&logoColor=white&label=Actions"></a>

Run [UniFi OS Server](https://blog.ui.com/article/introducing-unifi-os-server) directly in Docker or Kubernetes.

> The **UniFi OS Server is the new standard for self-hosting UniFi**, replacing the legacy UniFi Network Server. While the Network Server provided basic hosting functionality, it lacked support for key UniFi OS features like Organizations, IdP Integration, or Site Magic SD-WAN. With a fully unified operating system, UniFi OS Server now delivers the same management experience as UniFi-native–including CloudKeys, Cloud Gateways, and Official UniFi Hosting–and is fully compatible with Site Manager for centralized, multi-site control.
>
> <https://help.ui.com/hc/en-us/articles/34210126298775-Self-Hosting-UniFi>

# Installation

## Docker Compose

See [docker-compose.yaml](https://github.com/lemker/unifi-os-server/blob/main/docker-compose.yaml)

## Home Assistant

1. In Home Assistant, go to **[Settings → Apps → App store](https://my.home-assistant.io/redirect/supervisor_store/)**, click **⋮ → Repositories**, fill in `https://github.com/lemker/unifi-os-server`, and click **Add → Close**. Or click the **Add repository** button below, then click **Add → Close**.

   [![Open your Home Assistant instance and show the add app repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Flemker%2Funifi-os-server)

1. Click the **UniFi OS Server** app, click **Install**, and wait until it's installed.
1. Optionally, set **UOS_SYSTEM_IP** on the **Configuration** tab. If left empty, the app uses Home Assistant's IP address.
1. On the **Info** tab, click **Start**, wait a few minutes, and click **Open Web UI**.

For storage, ports, and security notes, see [ha-app/DOCS.md](ha-app/DOCS.md).

## Kubernetes

See [kubernetes](https://github.com/lemker/unifi-os-server/tree/main/kubernetes)

Deployment example uses [ingress-nginx](https://github.com/kubernetes/ingress-nginx) for the ingress and [longhorn](https://github.com/longhorn/longhorn) for storage.

Your ingress controller must be modified to accept extra ports. For example, `ingress-nginx` Helm values:

```yaml
tcp:
  9543: "unifi/unifi-os-server-id-hub-svc:9543" # Optional
  6789: "unifi/unifi-os-server-mobile-speedtest-svc:6789" # Optional
  8080: "unifi/unifi-os-server-communication-svc:8080"
  8444: "unifi/unifi-os-server-hotspot-secured-svc:8444" # Optional
  28082: "unifi/unifi-os-server-support-files-svc:28082" # Optional
  5671: "unifi/unifi-os-server-aqmps-svc:5671" # Optional
  8880: "unifi/unifi-os-server-hotspot-redirect-0-svc:8880" # Optional
  8881: "unifi/unifi-os-server-hotspot-redirect-1-svc:8881" # Optional
  8882: "unifi/unifi-os-server-hotspot-redirect-2-svc:8882" # Optional
udp:
  3478: "unifi/unifi-os-server-stun-svc:3478" # Optional
  5514: "unifi/unifi-os-server-syslog-svc:5514" # Optional
  10001: "unifi/unifi-os-server-discovery-svc:10001"
```

# Parameters

## Environment Variables

| Environment | Description |
|----|----|
| UOS_SYSTEM_IP | Hostname or IP for UniFi OS Server |
| HARDWARE_PLATFORM | Manually set hardware platform |
| UOS_MANAGEMENT_IP | Host LAN IPv4 address for the optional bridge settings below |
| UOS_MANAGEMENT_PORT | Published HTTPS port for those settings (default 11443) |
| UOS_DISCOVERY_CIDRS | Trusted IPv4 sources for on-demand console replies (default empty) |
| UOS_CLOUD_REPORT_OVERRIDE | Enable experimental Site Manager reporting (default false) |

### UOS_SYSTEM_IP

Set UniFi OS Server hostname (recommended) or IP address for inform. To adopt device:

1. SSH into device with username/password: `ubnt`/`ubnt`
2. Set inform address:

   ```bash
   set-inform http://$UOS_SYSTEM_IP:8080/inform
   ```

### HARDWARE_PLATFORM

Overrides your detected hardware platform. Accepted values are: `synology`.

### Advertising a LAN endpoint in Docker bridge mode

The container can see a different address and HTTPS port from those used
by LAN clients. Two independent options let you advertise the published
endpoint. Both are off by default. They leave device inform, port bindings
and the HTTPS listener unchanged.

For example, add these entries to the existing Compose service, substituting
your host's LAN IPv4 address, published port and trusted client network.
Keep the `11443:443/tcp` and `10001:10002/udp` mappings for this example.

```yaml
environment:
  UOS_MANAGEMENT_IP: "192.0.2.10"
  UOS_MANAGEMENT_PORT: "11443"
  UOS_DISCOVERY_CIDRS: "192.0.2.0/24"
  UOS_CLOUD_REPORT_OVERRIDE: "true"
```

**Local console discovery.** Set `UOS_DISCOVERY_CIDRS` to a comma-separated
list of IPv4 client networks (prefixes 1–32, no spaces). Restrict UDP 10001
to trusted networks at the host. The filter uses the source address seen
inside Docker, which can be a proxy address shared by several clients.
Avoid enabling replies if you cannot distinguish trusted clients.

To add the console in the mobile app, open a five-minute window with
`docker exec unifi-os-server touch /run/uos-discovery-window`. Close it
early with `docker exec unifi-os-server rm -f /run/uos-discovery-window`.
Continuous console replies can make the server appear as pending adoption.
Device announcements continue to be forwarded at all times.

The forwarder requires a local UOSSERVER reply containing an IPv4 field
and an HTTPS port. On 6.0.24, if Core tries to reach its local discovery
client via `host.docker.internal:11002` and it only answers on loopback,
one workaround is to replace the `host.docker.internal:host-gateway` entry
under `extra_hosts` with `host.docker.internal:127.0.0.1`. This affects every
process in the container. Check other uses of that name first.

**Experimental Site Manager support.** Set `UOS_CLOUD_REPORT_OVERRIDE=true`
on a single-IPv4 Docker bridge with `eth0`. A runtime systemd drop-in merges
two settings into Core's existing `NODE_CONFIG`. It sets `ports.https` to
the published port and points `discovery.discoveryClientUrl` to a loopback
adapter on TCP 11012. The adapter forwards to the local discovery client
on TCP 11002. Only the matching IPv4 address and optional CIDR in a successful
`GET /interfaces` response change. Do not publish either internal port.
The adapter requires no host alias change. Core runs its original JavaScript.

These settings can affect other Core features using the same inputs. The
adapter does not change Docker networking, device inform settings or nginx
port mappings. Unsupported launch commands, invalid settings or failed
adapter checks leave the original configuration in use. If Core fails
before readiness, the next start uses its original configuration for that
boot. Check `journalctl -u unifi-core -u uos-endpoint` and verify
`reportedState.ip` and `reportedState.mgmt_port` via `GET /v1/hosts` after
upgrades. Omit the flag and recreate to disable it.

Neither option guarantees that a client chooses a particular connection.
Run `python3 test-management.py` and `node --test test-endpoint.cjs` on Linux
with Perl and Node.js 24. Tests use fixtures and loopback sockets.

## Ports

| Protocol | Port | Direction | Usage |
|----|----|----|----|
| TCP | 11443 | Ingress | UniFi OS Server GUI/API |
| TCP | 9543 | Ingress | UniFi Identity Hub |
| TCP | 6789 | Ingress | UniFi mobile speed test |
| TCP | 8080 | Ingress | Device and application communication |
| TCP | 8444 | Ingress | Secure Portal for Hotspot |
| UDP | 3478 | Both | STUN for device adoption and communication *(also required for Remote Management)* |
| UDP | 5514 | Ingress | Remote syslog capture |
| UDP | 10001 | Ingress | Device discovery during adoption |
| TCP | 28082 | Ingress | Device support files download |
| TCP | 5671 | Ingress | AQMPS |
| TCP | 8880 | Ingress | Hotspot portal redirection (HTTP) |
| TCP | 8881 | Ingress | Hotspot portal redirection (HTTP) |
| TCP | 8882 | Ingress | Hotspot portal redirection (HTTP) |

# Frequently Asked Questions

## What is the difference between images?

The `uosserver` image is provided by UniFi, extracted from the installation binary. The `unifi-os-server` image provides better compatibility for Docker and Kubernetes with directory fixes and configuration through environment variables.

## Why does the container need specific settings for cgroup and tmpfs?

The underlying structure of UniFi OS Server runs every component as systemd services which requires access to the host `cgroup`.

# Legal

This project is not affiliated with, endorsed by, or supported by Ubiquiti Inc.
UniFi, the UniFi logo, and UniFi OS are trademarks of Ubiquiti Inc. and are used here only to identify the software this project runs.

This project is licensed under the [GNU Affero General Public License v3.0](LICENSE). UniFi OS Server itself is proprietary software owned by Ubiquiti Inc. and is subject to its own license terms.
