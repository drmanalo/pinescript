# Runbook: homelab k3s on a VM

Use this when k3s runs on another machine. The VM needs SSH access with passwordless `sudo`. Both machines must have the same CPU architecture (`uname -m`), or build with `docker buildx --platform`.

Below, `VM=user@vm-ip` and `KEY=~/.ssh/<key>` stand for your SSH login.

## Kube context

Copy the VM's kubeconfig into its own file, pointed at the VM instead of `127.0.0.1`:

```sh
ssh -i $KEY $VM 'sudo cat /etc/rancher/k3s/k3s.yaml' \
  | sed -e "s#https://127.0.0.1:6443#https://<vm-ip>:6443#" -e 's/: default$/: homelab/' \
  > ~/.kube/homelab.yaml
chmod 600 ~/.kube/homelab.yaml
export KUBECONFIG=~/.kube/config:~/.kube/homelab.yaml   # add to your shell profile
kubectl --context homelab get nodes
```

The VM's IP must be in the k3s server's `tls-san` list, or kubectl rejects the certificate.

## Ship the image

Run this after every code change, then restart the deployment:

```sh
docker build -t pinescript-bridge:latest .
docker save pinescript-bridge:latest | ssh -i $KEY $VM 'sudo k3s ctr images import -'
kubectl --context homelab -n trading rollout restart deploy/pinescript-bridge
```

## First deploy

Same as [3. Deploy](README.md#3-deploy) and [4. Cloudflare Tunnel](README.md#4-cloudflare-tunnel), with
`--context homelab` on each `kubectl` command.

## Moving from another cluster

Move only when the account is **flat**: no working orders or open positions from the bridge.
The bridge's state (`/data/state.json`, plus the close and OCO timers it keeps in memory) only
tracks today's orders. With nothing open, there's nothing to carry over, and the new cluster can
start fresh.

The easiest window is after the 22:00 close and before the 06:00 `place`. If you need to move
mid-day, first cancel the working orders and close the positions in the IG platform. Check
**Working orders** and **Positions** in IG are both empty before you start.

Then do these steps in order:

1. **Copy the secret and ConfigMap.** This saves re-entering the IG credentials.
   ```
   kubectl --context homelab apply -f deploy/namespace.yaml
   for r in secret/pinescript-secret configmap/pinescript-config; do
     kubectl --context <old> -n trading get $r -o json \
       | jq 'del(.metadata.uid,.metadata.resourceVersion,.metadata.creationTimestamp,.metadata.managedFields,.metadata.annotations)' \
       | kubectl --context homelab apply -f -
   done
   ```
2. **Deploy.**
   ```
   kubectl --context homelab apply -f deploy/bridge.yaml
   kubectl --context homelab -n trading rollout status deploy/pinescript-bridge
   ```
3. **Cut over.**
   ```
   kubectl --context <old> -n trading scale deploy/pinescript-bridge deploy/cloudflared --replicas=0
