# Optional self-hosted relay preview

This is a single-household reference deployment using [frp](https://github.com/fatedier/frp/releases/tag/v0.72.1). No relay is needed if the server is already reachable. The standard container and Compose file do not enable this path.

The browser or agent connects over HTTPS on TCP 443 to the relay. frps passes the encrypted stream over a persistent outbound connection initiated by frpc at home. frpc forwards the original TLS stream to the home's HTTPS proxy, which serves RetroHarbor. The proxy holds the browser certificate and key. The relay observes addresses, timings, sizes and possibly the requested server name. It can drop traffic. It does not need the application signing or proxy keys. The client still verifies ordinary HTTPS and the agent's configured leaf public key pin.

## Reproduce without a public listener

From the repository root with Docker, Go, Python and OpenSSL installed, run

```sh
docker build -t retroharbor:test .
WITH_RELAY=1 sh scripts/proxy.sh retroharbor:test
```

Three temporary internal networks isolate the device, relay path and application. A dedicated short-lived CA signs independent relay and connector certificates. Caddy uses a separate CA. The simulated device has no route to the application network. This tests the actual binaries and configuration templates including refusal of a second connector requesting a disallowed port, the rejected first origin, authentication, game install, backup, replacement and revocation. No system CA or personal network is changed.

## Operator deployment

Use dedicated, patched hosts. The templates target frps and frpc v0.72.1. Review [frp TLS configuration](https://gofrp.org/en/docs/features/common/network/network-tls/) before deployment.

1. Configure the home HTTPS proxy and PUBLIC_URL. Arrange a valid browser certificate for the application name. Use a separate relay control hostname with a matching relay certificate. Split DNS may point the application name directly at the home proxy on trusted networks.
2. On each peer mount a private read-only /run/relay directory with its own cert.pem and key.pem, the shared private CA certificate ca.pem, and a unique high-entropy shared token in token. Never put the CA signing key on either service or reuse the application certificate. Restrict access to the service account.
3. On the reachable relay, run frps with `-c frps.toml`. Only TCP 443 is eligible for forwarding. Expose the mutually authenticated control listener on TCP 7000 only as needed by the home connector. The connector needs outbound 7000, which some networks block. Devices use outbound 443 only.
4. On the home network, set RELAY_HOST to the control certificate's DNS name and EDGE_HOST to the home HTTPS proxy hostname. Run frpc with `-c frpc.toml`. Restrict connector egress to those destinations. Retain TLS verification. No router forwarding at home is required.
5. Point public application DNS to the relay. Verify the same TLS identity on direct and relayed routes. Test off-site without exposing the backend HTTP port. Protect the public edge with appropriate connection limits, update monitoring and bandwidth quotas. Never expose a control dashboard.

Use direct endpoints first in the agent preference list where available. Both routes must share the dedicated application proxy key. Reconnect and HTTP ranges allow retry after a route disappears. There is no automatic NAT traversal, managed service or billing. A managed offering would need independent key provisioning, tenant isolation, abuse handling, cost controls and service monitoring. Keep direct transfer preferred because relay bandwidth, latency and outage costs scale with library size. No public Internet deployment was performed for this test.
