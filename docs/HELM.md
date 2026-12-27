# Run the team server on Kubernetes (Helm)

This chart runs one Keepfold Business team server. Read [TEAM.md](TEAM.md) first for what the server is. The chart lives in `deploy/helm/keepfold-business/`. The image is built from `deploy/docker/Dockerfile`.

## What the chart makes

- One Deployment with one replica and a `Recreate` strategy.
- A PersistentVolumeClaim for the whole team root and the server's credential files.
- A ClusterIP Service on the HTTPS port (8443).
- A ConfigMap that holds `team.yaml`. At every start a small script merges it into the volume's `team.yaml`. The ConfigMap's keys win. Keys the server wrote itself, such as `backup_recovery`, are kept. Do not put `backup_recovery` in your values unless it is the server's own value. A key you remove from the values stays in the volume's file until you remove it by hand.
- A NetworkPolicy. Egress is DNS only until you add address ranges.
- An Ingress, only if you turn it on.
- The pod runs as user 10001, not root, with a read-only root filesystem, no Linux capabilities, and the default seccomp profile. It never mounts a service account token.

## 1. Build the image

There is no public image. Build it from the repository root:

```
docker build -f deploy/docker/Dockerfile -t registry.example.com/keepfold-business:0.22.0 .
docker push registry.example.com/keepfold-business:0.22.0
```

The base images in the Dockerfile are named by tag, with a TODO to pin each by digest. Fill the digests before a production build. The command is in the Dockerfile.

## 2. Create the KMS credential Secret

Skip this step if you do not use a key service. The credential never goes in `values.yaml`. You make a Secret yourself, with one key. Its content is what [TEAM.md](TEAM.md) names for your provider: the Vault token as text, AWS keys as JSON, Azure tenant, client id and secret as JSON, or the Google service-account JSON file.

```
kubectl create secret generic keepfold-kms --from-file=credential=./credential-file
```

The chart mounts it read-only, as a file in the server's credential store, under the name `kms-<provider>`. Delete `credential-file` from your machine after.

## 3. Install

An example `my-values.yaml`:

```yaml
image:
  repository: registry.example.com/keepfold-business
team:
  hosts: [keepfold.firm.example]
persistence:
  storageClassName: encrypted-ssd
acceptUnencryptedDisk: true   # only because the class above encrypts; see below
kms:
  provider: vault
  key: keepfold-backup
  endpoint: https://vault.internal.example:8200
  existingSecret: keepfold-kms
networkPolicy:
  egress:
    allowedCIDRs:
      - {cidr: 10.20.0.0/24, ports: [8200]}
```

```
helm install team deploy/helm/keepfold-business -f my-values.yaml
```

On the first start an init container runs `keepfold business init` and prints the one-time first-admin link in its log. It works for 72 hours:

```
kubectl logs deploy/team-keepfold-business -c prepare
```

`serve` refuses to start on a disk it cannot show to be encrypted, and it cannot see through a container. Use a StorageClass that encrypts, then set `acceptUnencryptedDisk: true`. The choice is written to the audit trail.

## KMS settings

`kms.provider` is `vault`, `aws`, `azure` or `gcp`. `key`, `endpoint`, `region` and `mount` go into `team.yaml` as `backup_kms`, as TEAM.md describes. The chart stops with an error if you set a provider but no `kms.existingSecret`. Under zero egress (the default) the key service must be on a private address. Add its range to `networkPolicy.egress.allowedCIDRs` as well. Connector hosts need the same two steps: the connector id in `team.extra.zero_egress_except_connectors`, and the host range in the NetworkPolicy.

## Upgrade

Build and push a new image tag, then:

```
helm upgrade team deploy/helm/keepfold-business -f my-values.yaml --set image.tag=<new tag>
```

The pod restarts. Members see a short break. Take a backup first.

## Back up

Run the backup command inside the pod, with the folder on the volume (see TEAM.md, Backup):

```
kubectl exec deploy/team-keepfold-business -- keepfold business backup /data/team --help
```

To make backups sealed, run the setup once inside the pod. The recovery key lands in the volume, in `$HOME/.keepfold/keys/` (the file store, because the container has no secret-tool or session bus), so it survives restarts:

```
kubectl exec -i deploy/team-keepfold-business -- keepfold business backup-setup --root /data/team --passphrase-stdin
```

Also take a snapshot of the volume with your storage tools. With `kms` set, the sealed keyring opens with the key service, the written recovery key, or the passphrase, as TEAM.md says.

## What the chart does not do

- High availability. The server has one writer on one volume. The chart refuses a `replicaCount` above 1.
- Autoscaling.
- A public image. You build and host your own.
- Certificates from an issuer. The server makes its own CA and certificate (`tls: generated`), and members pin the CA. For an Ingress, set the backend protocol to HTTPS in `ingress.annotations`.
- A health route. The server has none, so the probes only check that the port accepts a connection.
- Creating the KMS Secret or the key.
