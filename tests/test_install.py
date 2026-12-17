import os
import subprocess
from pathlib import Path


def test_staged_install_and_upgrade(tmp_path):
    checkout = Path(__file__).resolve().parents[1]
    stage = tmp_path / "staging root"
    env = dict(os.environ, DESTDIR=str(stage), XDG_DATA_HOME=str(tmp_path / "data"))
    app = stage / "opt/rtd-virtualization-workstation"
    menu = stage / "usr/local/share/applications/rtd-vw.desktop"
    for attempt in range(2):
        subprocess.run([checkout / "install.sh"], cwd=tmp_path, env=env, check=True)
        assert (
            "Exec=/opt/rtd-virtualization-workstation/rtd-workstation\n"
            in menu.read_text()
        )
        assert (app / "rtd_vw/console.py").read_bytes() == (
            checkout / "rtd_vw/console.py"
        ).read_bytes()
        assert os.access(app / "rtd_vw/ssh-strict", os.X_OK)
        assert not any(
            (app / name).exists() for name in (".git", ".venv", "dist", "build")
        )
        if attempt == 0:
            (app / "rtd_vw/console.py").write_text("outdated")
    subprocess.run(
        [app / "rtd-workstation", "host", "list", "--json"],
        cwd=tmp_path,
        env=env,
        check=True,
    )


def run_helper(script, *args):
    return subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            "source packaging/prerequisites.sh\n" + script,
            "test",
            *args,
        ],
        check=False,
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
    )


def test_package_plans_and_derivatives():
    for distro, like, manager, binding, tools in (
        ("ubuntu", "debian", "apt-get", "gir1.2-spiceclientgtk-3.0", "virt-install"),
        (
            "derivative",
            "ubuntu debian",
            "apt-get",
            "gir1.2-gtk-vnc-2.0",
            "virt-install",
        ),
        ("fedora", "", "dnf", "spice-gtk3", "virt-install"),
        ("derivative", "rhel fedora", "dnf", "gtk-vnc2", "virt-install"),
        (
            "opensuse-tumbleweed",
            "suse",
            "zypper",
            "typelib-1_0-SpiceClientGtk-3_0",
            "virt-install",
        ),
        ("sles", "suse", "zypper", "python3-libvirt-python", "virt-install"),
    ):
        result = run_helper(
            """
ID=$1
ID_LIKE=$2
family=$(detect_family)
select_packages "$family"
apt-cache() { echo "Package: $2"; }
apt-get() { echo apt-get "$@"; }
dnf() { echo dnf "$@"; }
zypper() { echo zypper "$@"; }
install_packages "${packages[@]}"
""",
            distro,
            like,
        )
        assert result.returncode == 0, result.stderr
        words = result.stdout.split()
        assert words[0] == manager
        assert {binding, tools, "guestfs-tools", "swtpm", "osinfo-db"} <= set(words)


def test_installer_fails_closed():
    assert run_helper("ID=unknown; ID_LIKE=; detect_family").returncode != 0
    failed = run_helper("""
manager=apt-get
apt-get() { echo "$1"; return 1; }
install_packages python3
""")
    assert failed.returncode != 0 and failed.stdout.strip() == "update"


def test_legacy_debian_package_name():
    result = run_helper("""
manager=apt-get
apt-get() { echo "$@"; }
apt-cache() { return 1; }
install_packages python3
""")
    assert result.returncode == 0 and "virtinst" in result.stdout.split()


def test_read_only_check_does_not_invoke_installer():
    result = run_helper("""
app=/opt/rtd-virtualization-workstation
install_packages() { echo "unexpected install"; exit 42; }
check_prerequisites() { echo "check"; return 1; }
ensure_prerequisites --check
""")
    assert result.returncode == 1 and result.stdout.strip() == "check"


def test_ubuntu_cd_key_fingerprint():
    checkout = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["gpg", "--batch", "--show-keys", "--with-colons", "packaging/ubuntu-cd.asc"],
        cwd=checkout,
        capture_output=True,
        text=True,
        check=True,
    )
    assert [
        line.split(":")[9]
        for line in result.stdout.splitlines()
        if line.startswith("fpr:")
    ] == ["843938DF228D22F7B3742BC0D94AA3F0EFE21092"]
