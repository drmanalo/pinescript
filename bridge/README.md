# TradingView alerts → IG trading on Kubernetes

`straddle.pine` decides the levels at 06:00 London and sends them as a webhook. This service
runs in Kubernetes cluster, receives the webhook through a Cloudflare Tunnel,
and places the orders on your **IG** account using the `trading-ig` library.
```
TradingView alert ── HTTPS ──▶ Cloudflare ── tunnel ──▶ cloudflared (pod) ──▶ pinescript-bridge (pod) ──▶ IG REST API
```

What happens each day:

| GMT 0 | TradingView sends | The bridge does |
|-------|---|---|
| 06:00 | `place` with today's entry/SL/TP | Places two IG **working STOP orders**, a buy above the range and a sell below it, with the stop and limit attached. They are good till the cutoff, so IG removes them even if the cluster is down. |
| fill | (nothing) | With OCO on, checks IG every 20 s and deletes the other order once one has filled. |
| 12:00 | `cancel` | Deletes today's unfilled orders (a second safety net after the expiry). |
| 22:00 | `close` | Deletes anything left and closes today's positions at market. The bridge also schedules this itself from the `place` alert. |

Sizing: `risk = CAPITAL × RISK_APPETITE / 100`, `size per point = risk / stop points`,
rounded down to 0.01. The bridge refuses an order below IG's minimum deal size or stop distance.
`MAX_SIZE` caps every order.

The bridge only touches orders it placed. It records their dealIds in `/data/state.json`, a small
volume that survives restarts, and positions are matched by deal reference (`STRDL<yyyyMMdd>L/S`).
A repeated alert, or a restart, does nothing if today's orders already exist.

## TradingView plan

**Essential is enough for webhooks**, but two-factor authentication must be on in your
TradingView account. Alerts on Essential and Plus have an expiry date (about two months at most),
so **recreate the alert before it expires**. TradingView emails you when one expires.

## 1. IG

IG ticker symbols are different than Nasdaq.  When trading cable, add this on `deploy/configmap.yaml` as `EPICS: "GBPUSD=<epic>"` (default `CS.D.GBPUSD.MINI.IP`).

## 2. Build the image on the node

```
cd bridge
docker build -t pinescript-bridge:latest .        # or: nerdctl build / podman build
# k3s uses its own containerd, so import the image there:
docker save pinescript-bridge:latest | sudo k3s ctr images import -
```

The Deployment uses `imagePullPolicy: Never`, so rebuild and import after every code change, then
`kubectl -n trading rollout restart deploy/pinescript-bridge`.

If k3s runs on another machine, see [RUNBOOK.md](RUNBOOK.md).

## 3. Deploy

```
kubectl apply -f deploy/namespace.yaml
cp deploy/secret.env.example deploy/secret.env
kubectl -n trading create secret generic pinescript-secret --from-env-file=deploy/secret.env
rm deploy/secret.env
kubectl apply -f deploy/configmap.yaml -f deploy/bridge.yaml
kubectl -n trading logs -f deploy/pinescript-bridge
```

Generate the webhook secret with `openssl rand -hex 24`. The volume claim uses your cluster's
default storage class (`local-path` on k3s).

## 4. Cloudflare Tunnel

In the Cloudflare dashboard (Zero Trust → Networks → Tunnels), create a tunnel and add a public
hostname, e.g. `straddle.example.com` → `http://pinescript-bridge.trading.svc.cluster.local:8080`.

```sh
kubectl -n trading create secret generic cloudflared --from-literal=TUNNEL_TOKEN=<token>
kubectl apply -f deploy/cloudflared.yaml
```

If cloudflared already runs in your cluster, skip `cloudflared.yaml` and add the hostname to that tunnel.

The bridge reads the caller's address from `Cf-Connecting-IP` (`CLIENT_IP_HEADER`) and accepts only
TradingView's four webhook addresses. Requests must also carry the secret.

Check: `curl https://straddle.example.com/health` → `{"ready": true, "dry_run": true}`.
`ready` turns true once the bridge has logged in to IG. It retries every minute if the login fails.

## 5. TradingView alert

1. Open GBPUSD on the **1 hour** chart, with the settings you backtested.
   Use a feed close to IG's prices. The bridge refuses levels more
   than 1% away from IG's price, which catches a wrong symbol but not small feed differences.
2. Paste the secret into **Automation → Webhook secret**.
3. Create an alert: Condition **Morning Straddle**, **alert() function calls only**,
   Notifications → **Webhook URL** `https://straddle.example.com/webhook`.

Changing the script or its settings means deleting the alert and creating it again, because an
alert keeps the version it was created with.

## Notes

- **Good-till time.** It is sent to IG as epoch milliseconds. Check in the controlled test that IG shows
  the expiry at the cutoff time.
- **OCO after a restart.** OCO watching restarts with the next `place`. If the pod restarts mid-morning
  with OCO on, the other side stays until the cutoff.
- **Rejected orders.** If price is already past a level when the order arrives, IG rejects that side.
  The reason is logged and the other side still stands.
- **Spread and slippage** aren't included in the risk.
