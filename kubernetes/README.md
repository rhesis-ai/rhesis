# Kubernetes

Shared manifests for running Rhesis on Kubernetes with Argo CD. The [Kubernetes (Helm) guide](https://docs.rhesis.ai/self-hosting/kubernetes-helm) shows how to use them for your own cluster.

- `bootstrap/argocd/` installs Argo CD.
- `base/` has one folder per component. Values that differ per cluster are `PLACEHOLDER`, and your overlay fills them in.
- `../charts/rhesis/` is the Helm chart for Rhesis itself.

Our own clusters read their config, chart revision and image tags from a private repository. `.github/workflows/k8s-deploy.yml` asks it to deploy and waits for the result.

## Changing the chart

The chart and older images can meet: on dev between a merge and its image builds, or in a self-hosted install that pins an image. So remove a chart value one release after the code stops reading it, not in the same change.
