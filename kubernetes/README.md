# Kubernetes GitOps Bootstrap

## Prerequisites

- `kubectl` configured and pointing at the target cluster
 # Verify you're pointing at the correct cluster
- `kubectl config current-context`
- Cluster connectivity verified: `kubectl get nodes`

# List available clusters                                    
- `kubectl config get-contexts`

 # Switch to a different cluster (GKE example)                
- `gcloud container clusters get-credentials CLUSTER_NAME --region REGION --project PROJECT_ID` 

The command above only works from the WireGuard VPN -- dev/stg/prd clusters
are private, with `master_authorized_networks_config` locked to the VPN CIDR
(see `terraform/infrastructure/modules/kubernetes/gcp`). For interactive/local
use, connect to the VPN first.

### CI access without a VPN: Connect Gateway

CI workflows (including ones in other repos, e.g. `rhesis-ai/rhesis-ee`) can't
join the VPN, and per-repo self-hosted runners (`arc-runner-<env>`, see
`terraform/infrastructure/modules/arc-gha`) only pick up jobs dispatched from
the repo they're registered against -- a workflow in a different repo can
never reach them. `terraform/infrastructure/modules/connect-gateway/gcp`
registers each cluster with GKE Hub (Fleet) and creates a dedicated
`license-ci-<env>` service account granted `roles/gkehub.gatewayReader` +
`roles/gkehub.viewer` (the latter read-only, needed because
`gatewayReader` alone doesn't cover `gkehub.memberships.list`, which
`gcloud container fleet memberships get-credentials` requires), so CI can
fetch working credentials over HTTPS with no network-level access to the
cluster at all:

`license-ci-<env>` is a purpose-built identity, not `terraform-<env>` (the
infra-admin identity `terraform-infrastructure.yml` authenticates as via
WIF). `terraform-<env>` holds `roles/editor` +
`roles/iam.securityAdmin` + `roles/resourcemanager.projectIamAdmin` on the
whole project, which `rhesis-ee`'s licensing workflows don't need. They
federate to `license-ci-<env>` through the same WIF pool, from the `main`
branch and the GitHub Environment `<env>` only. It is scoped to exactly what
those workflows do: reach the cluster via Connect Gateway, read/manage the two licensing
Secret Manager entries per environment, resolve the latest image tag from
Artifact Registry, and deploy/execute the self-hosted mint Cloud Run Job
(see the module's `main.tf` for the exact role grants).

The same module creates `enterprise-ci-<env>` for `rhesis-ee`'s Rhesis
Enterprise licensing registry workflows. Those run under GitHub Environments
without a reviewer gate, so that identity is scoped further: Connect Gateway,
push access to the `rhesis-enterprise` Artifact Registry repository, and
`kubernetes/clusters/<env>/rhesis-enterprise/runner-rbac.yaml`, which lets it run
Jobs only in the `rhesis-enterprise` namespace. That namespace holds nothing but
the registry's credentials, so a Job there can't mount app secrets. No Secret
Manager access.

`terraform/infrastructure/modules/deploy-ci/gcp` creates `deploy-ci-<env>`,
the identity `.github/workflows/k8s-build-push.yml` uses to push images. It is
keyless. GitHub Actions exchanges its OIDC token for it through workload identity
federation, so no key exists. The workflow reads `WIF_PROVIDER` and
`DEPLOY_CI_SA_<ENV>`.

```bash
gcloud container fleet memberships get-credentials <dev|stg|prd> --project=PROJECT_ID
kubectl get pods -n rhesis   # ordinary kubectl from here on
```

This only grants *reachability* -- what the caller can actually do once
connected is still governed entirely by normal Kubernetes RBAC
(`Role`/`RoleBinding`), same as any other identity. See
`kubernetes/clusters/<env>/rhesis/license-issuer-rbac.yaml` for an example
consumer (`rhesis-ee`'s `license-issue.yml`).

## Bootstrap ArgoCD

```bash
kubectl create ns argocd
kubectl apply -n argocd --server-side --force-conflicts -k ./kubernetes/bootstrap/argocd/
kubectl wait --for=condition=available deployment/argocd-server -n argocd --timeout=300s
```

## Connect ArgoCD to this repo

Apply the root Application for your environment:

```bash
# dev
kubectl apply -f ./kubernetes/clusters/dev/base.yaml

# stg
kubectl apply -f ./kubernetes/clusters/stg/base.yaml
```

After this, ArgoCD manages itself and all resources under `clusters/<env>/` automatically via Git.

## Access the dashboard

```bash
# Get admin password
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d && echo

# Port-forward
kubectl port-forward svc/argocd-server -n argocd 8080:80
```

Open http://localhost:8080 — login with user `admin` and the password above.

## Directory structure

```
kubernetes/
├── base/                              # Shared Kustomize bases, one folder per component
│   ├── alloy/                         # Grafana Alloy (logs to Loki)
│   ├── arc/                           # Actions Runner Controller (self-hosted CI runners)
│   ├── cert-manager/                  # TLS certificates
│   ├── cnpg-cluster/                  # CNPG Postgres cluster
│   ├── cnpg-system/                   # CNPG namespace, AppProject, nested Argo CD Application
│   ├── external-dns/                  # Public DNS records for `external` ingresses
│   ├── external-secrets/              # ESO templates with placeholders
│   ├── grafana-operator/              # Grafana Operator
│   ├── grafana-resources/             # Grafana CR, ingress, datasources, dashboards, alerts
│   ├── ingress-nginx-external/        # Public ingress controller
│   ├── ingress-nginx-internal/        # Private ingress controller
│   ├── internal-dns/                  # Private DNS records for `internal` ingresses
│   ├── keda/                          # KEDA (queue-based worker autoscaling)
│   ├── kube-prometheus-stack/         # Prometheus Operator stack (Grafana disabled)
│   └── loki/                          # Loki singleBinary
├── bootstrap/
│   └── argocd/                        # ArgoCD installation (Kustomize)
├── monitoring/                        # Monitoring prerequisites
└── clusters/
    ├── dev/                           # Dev environment (no cnpg-*, uses the Bitnami subchart)
    ├── stg/                           # Staging environment
    └── prd/                           # Production environment
        ├── <component>.yaml           # ArgoCD Application per component, sourcing <component>/
        ├── kustomization.yaml         # What the root Application deploys
        ├── volumesnapshotclass.yaml   # pd-retain snapshot class
        ├── alloy/
        ├── arc/                       # Runner set + its credentials
        ├── argocd/                    # ArgoCD self-management, ingress, deploy-ci RBAC
        ├── cert-manager/
        ├── cluster-dns/               # kube-dns forwarding to BIND9
        ├── cnpg-cluster/              # Postgres cluster, pooler, backups, PodMonitor
        ├── cnpg-operator.yaml         # (stg/prd) Argo CD Application for CNPG stack, omitted in dev
        ├── cnpg-system/               # CNPG operator Helm chart version
        ├── external-dns/
        ├── external-secrets/          # ExternalSecrets (env-specific values)
        ├── grafana-operator/
        ├── grafana-resources/         # prd-only datasources and Grafana credentials (after CRDs)
        ├── ingress-nginx-external/    # Includes the Cloudflare origin lock
        ├── ingress-nginx-internal/
        ├── internal-dns/
        ├── keda/
        ├── kube-prometheus-stack/
        ├── loki/
        ├── rhesis/                    # Rhesis Application, namespace, license-issuer RBAC
        └── rhesis-enterprise/         # Enterprise registry namespace and runner RBAC
```

Any YAML added under `clusters/<env>/` and pushed to `main` is automatically deployed by the root `*-base` Application (unless you change that Application’s sync policy).

### Versions

Our own clusters read their config, chart revision and image tags from a private repository. `.github/workflows/k8s-deploy.yml` asks it to deploy and waits for the result.

Because the chart and older images can still meet (dev between a merge and its image builds, or a self-hosted install that pins an image), remove a chart value one release after the code stops reading it, not in the same change.

### CloudNativePG operator (`cnpg-system`)

- **Dev:** CNPG is **not** installed. Rhesis in dev uses the Bitnami PostgreSQL subchart (`charts/rhesis/values-dev.yaml`); the operator is unnecessary and was removed from the dev root kustomization to avoid a failing sync and extra operators on the cluster.
- **Stg** (`kubernetes/clusters/stg/cnpg-operator.yaml`) tracks `main` with automated sync, so operator changes reach stg as soon as they merge.
- **Prd** (`kubernetes/clusters/prd/cnpg-operator.yaml`) pins `targetRevision` to a **commit SHA** and has **automated sync disabled**. To promote, validate the change on stg first. The operator only changes once you **Sync** `prd-cnpg-operator` by hand in Argo CD.
- **Chart version per environment:** edit `kubernetes/clusters/<env>/cnpg-system/cnpg-operator-helm-chart.yaml` (e.g. upgrade stg first, then prd).
- **AppProject:** `cnpg-system` restricts sources and destinations for the CNPG Helm Application (`kubernetes/base/cnpg-system/argocd-project.yaml`).

Before syncing the monitoring stack, create the Grafana admin password in GCP Secret Manager per environment — see [`monitoring/PREREQUISITES.md`](monitoring/PREREQUISITES.md).

---

## Testing External Secrets Operator (dev only)

Use this to validate ESO and the GCP Secret Manager integration on the dev cluster without applying Terraform, then optionally run a full e2e test.

### 1. Validate Terraform (no apply)

Confirms the external-secrets module is valid and shows the 4 new resources (SA, IAM binding, Workload Identity binding, Secret Manager API).

```bash
cd terraform/infrastructure/envs/dev
terraform init
terraform plan
```

### 2. Test Kubernetes manifests with kubectl

Ensure `kubectl` is pointed at the dev cluster (`kubectl config current-context`).

**Step 2a — Preview the Kustomize output:**

```bash
kubectl kustomize kubernetes/clusters/dev/external-secrets/
```

For staging or production, run `kubectl kustomize` against `kubernetes/clusters/stg/external-secrets/` or `kubernetes/clusters/prd/external-secrets/` instead; each overlay sets the GCP project ID and ESO service account for that environment.

This should output the Namespace, ClusterSecretStore, Application, and a local ConfigMap — all with the correct `rhesis-dev` project ID for this example.

**Step 2b — Apply Namespace and ESO Application first:**

The ClusterSecretStore depends on the ESO webhook, which is deployed by the ArgoCD Application. Apply without the ClusterSecretStore first:

```bash
kubectl apply -k kubernetes/clusters/dev/external-secrets/ --server-side --force-conflicts 2>&1 || true
```

The ClusterSecretStore will fail on the first apply — this is expected because the ESO webhook isn't running yet.

**Step 2c — Wait for ESO to deploy:**

```bash
kubectl -n argocd get applications external-secrets -w
```

Wait until the Application is **Synced** and **Healthy**, then press Ctrl+C.

**Step 2d — Verify ESO is running:**

```bash
kubectl -n external-secrets get pods
```

You should see the controller and webhook pods.

**Step 2e — Verify CRDs:**

```bash
kubectl get crd clustersecretstores.external-secrets.io
```

**Step 2f — Apply again to create the ClusterSecretStore:**

Now that the webhook is running, re-apply to create the ClusterSecretStore:

```bash
kubectl apply -k kubernetes/clusters/dev/external-secrets/
```

**Step 2g — Verify ClusterSecretStore:**

Inspect status (expect `Ready: False` until Terraform has been applied for the GCP SA and Workload Identity):

```bash
kubectl get clustersecretstore gcp-secret-manager -o yaml
```

### 3. Full end-to-end (optional; requires Terraform apply)

To test Workload Identity and secret sync:

```bash
cd terraform/infrastructure/envs/dev
terraform apply
```

Verify the ESO Kubernetes SA is annotated with the GCP SA:

```bash
kubectl -n external-secrets get sa external-secrets -o yaml | grep gcp-service-account
```

Create a secret in GCP Secret Manager (if you don’t have one):

```bash
echo -n "my-secret-value" | gcloud secrets create test-secret --data-file=- --project=rhesis-dev
```

Create a test ExternalSecret (replace the `remoteRef.key` if you use another secret name):

```bash
kubectl apply -f - <<'EOF'
apiVersion: external-secrets.io/v1beta1
kind: ExternalSecret
metadata:
  name: test-secret
  namespace: default
spec:
  refreshInterval: 1m
  secretStoreRef:
    name: gcp-secret-manager
    kind: ClusterSecretStore
  target:
    name: test-secret
  data:
    - secretKey: value
      remoteRef:
        key: test-secret
EOF
```

Check that the Kubernetes Secret was created:

```bash
kubectl get secret test-secret -n default -o jsonpath='{.data.value}' | base64 -d && echo
```

### 4. Clean up before merge

Remove manually applied resources so ArgoCD can manage them from Git after merge:

```bash
kubectl delete clustersecretstore gcp-secret-manager
kubectl -n argocd delete application external-secrets
kubectl delete configmap eso-config
kubectl delete namespace external-secrets
```

If you created a test ExternalSecret and GCP secret, delete them as needed:

```bash
kubectl delete externalsecret test-secret -n default
kubectl delete secret test-secret -n default
gcloud secrets delete test-secret --project=rhesis-dev --quiet
```
