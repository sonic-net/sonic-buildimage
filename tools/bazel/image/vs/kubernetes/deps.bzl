"""Pinned Kubernetes master image references and host package interfaces."""

load("@vs_k8s_apt_inputs//:apt_inputs.bzl", "APT_INPUTS")

_MASTER_TAGS = {
    "@vs_k8s_kube_apiserver": "k8s.gcr.io/kube-apiserver:v1.22.2",
    "@vs_k8s_kube_controller_manager": "k8s.gcr.io/kube-controller-manager:v1.22.2",
    "@vs_k8s_kube_scheduler": "k8s.gcr.io/kube-scheduler:v1.22.2",
    "@vs_k8s_kube_proxy": "k8s.gcr.io/kube-proxy:v1.22.2",
    "@vs_k8s_pause": "k8s.gcr.io/pause:3.5",
    "@vs_k8s_coredns": "k8s.gcr.io/coredns/coredns:v1.8.4",
    "@vs_k8s_etcd": "k8s.gcr.io/etcd:3.5.0-0",
    "@vs_k8s_ui_metrics_scraper": "kubernetesui/metrics-scraper:v1.0.8",
    "@vs_k8s_ui_dashboard": "kubernetesui/dashboard:v2.7.0",
}

# Preserve both the Docker tags pulled by Azure and the kubeadm aliases that
# sonic_debian_extension.j2 adds to the same image IDs.
MASTER_IMAGES = {
    label: tag + ",publicmirror.azurecr.io/" + tag.removeprefix("k8s.gcr.io/")
    for label, tag in _MASTER_TAGS.items()
}

MASTER_DEBS = {
    "cri-dockerd": "@vs_k8s_cri_dockerd_deb//file",
    "cri-tools": "@vs_k8s_cri_tools_deb//file",
    "kubeadm": "@vs_k8s_kubeadm_deb//file",
    "kubectl": "@vs_k8s_kubectl_deb//file",
    "kubelet": "@vs_k8s_kubelet_deb//file",
    "kubernetes-cni": "@vs_k8s_kubernetes_cni_deb//file",
}

def additional_packages(installed):
    """Supply the extra host package data and controls, preserving VS source owners."""
    packages = {}
    for target in APT_INPUTS["vs_kubernetes_master_debian"]["amd64"].values():
        package = target.split("//")[1]
        if package not in installed:
            packages[package] = [target + ":raw_data", target + ":control"]
    for package in MASTER_DEBS:
        prefix = "//tools/bazel/image/vs/kubernetes:" + package
        packages[package] = [prefix + ".data.tar.xz", prefix + ".control.tar.xz"]
    return packages
