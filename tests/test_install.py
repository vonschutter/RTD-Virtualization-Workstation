#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  test_install.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Stage local and streamed installs to check packaging without changing the host.
#:: Value:        Catch regressions in install before deployment.
#:: Usage:        Run from the checkout as a normal user, without sudo.
#:: Examples:     .venv/bin/python -m pytest -q tests/test_install.py
#:: Dependencies: Workstation test environment, pytest and the dependencies in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Stage local and streamed installs to check packaging without changing the host."""

import os
import re
import subprocess
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def headless_installer(monkeypatch):
    """Never open progress windows on the developer's desktop."""

    for key in ("DISPLAY", "WAYLAND_DISPLAY", "SUDO_UID", "SUDO_GID"):
        monkeypatch.delenv(key, raising=False)

    monkeypatch.setenv("TERM", "dumb")


@pytest.mark.parametrize(
    "frontend", ["zenity", "zenity3", "dialog", "rejected-zenity", "rejected-dialog"]
)
def test_installer_progress_frontends(tmp_path, frontend):
    # Compare phase updates across terminal and graphical progress views.
    # Give dialog a terminal even when the installer has no interactive stdin.
    # Record the viewers' actual stdin, without depending on GTK or curses.
    installer = Path(__file__).resolve().parents[1] / "install.sh"
    env = dict(
        os.environ,
        PATH=f"{tmp_path}:{os.environ['PATH']}",
        TERM="xterm",
        TMPDIR=str(tmp_path),
        DESTDIR=str(tmp_path / "stage"),
        XDG_CONFIG_HOME=str(tmp_path / "desktop"),
        ZENITY_MAJOR="3" if frontend == "zenity3" else "4",
    )
    if "zenity" in frontend:
        env["WAYLAND_DISPLAY"] = "mock-display"
    original = tmp_path / "desktop" / f"gtk-{env['ZENITY_MAJOR']}.0" / "gtk.css"
    original.parent.mkdir(parents=True)
    original.write_text("/* desktop preferences */")

    for viewer in ("zenity", "dialog"):
        path = tmp_path / viewer
        path.write_text(
            """#!/bin/bash
if [[ $1 == --version ]]; then echo "$ZENITY_MAJOR.0"; exit 0; fi
if [[ $1 == --progress ]]; then
    cp "$XDG_CONFIG_HOME/gtk-$ZENITY_MAJOR.0/gtk.css" "$TMPDIR/installer.css" || exit 1
    cp "$XDG_CONFIG_HOME/sidebar.svg" "$TMPDIR/sidebar.svg" || exit 1
fi
"""
            f'echo "$*" >> "$TMPDIR/{viewer}.args"\n'
            + (
                "exit 1\n"
                if frontend == f"rejected-{viewer}"
                else f'cat > "$TMPDIR/{viewer}.frames"\n'
            )
            + "echo viewer-output\n"
        )
        path.chmod(0o755)

    master, terminal = os.openpty()
    try:
        result = subprocess.run(
            [installer],
            stdin=subprocess.DEVNULL,
            stdout=terminal if frontend == "dialog" else subprocess.PIPE,
            stderr=terminal,
            env=env,
            check=True,
            text=True,
            timeout=15,
        )
    finally:
        os.close(terminal)
        os.close(master)
    assert original.read_text() == "/* desktop preferences */"
    assert not list(tmp_path.glob("rtd-zenity.*"))
    if "zenity" in frontend:
        assert (tmp_path / "sidebar.svg").read_bytes() == (
            installer.parent / "doc/images/installer.svg"
        ).read_bytes()
        css = (tmp_path / "installer.css").read_text()
        assert "../sidebar.svg" in css
        assert ("border-spacing: 0" in css) == (env["ZENITY_MAJOR"] == "4")
    viewer = "zenity" if frontend.startswith("zenity") else "dialog"
    args = (tmp_path / f"{viewer}.args").read_text().splitlines()
    assert len(args) == 1
    if result.stdout is not None:
        assert "viewer-output" not in result.stdout and "Installed in" in result.stdout
    if frontend == "rejected-dialog":
        assert "Remaining:" in result.stdout and "100%  Complete" in result.stdout
        return
    frames = (tmp_path / f"{viewer}.frames").read_text()
    if viewer == "zenity":
        assert "--progress" in args[0] and "--no-cancel" in args[0]
        assert not (tmp_path / "dialog.args").exists()
        assert ("<b>" in frames) == (env["ZENITY_MAJOR"] == "4")
        assert "Overall progress: 66%" in frames
        checked, pending = "☑", "☐"
    else:
        assert "--gauge" in args[0] and frames.count("XXX\n") == 8
        assert (tmp_path / "zenity.args").exists() == (frontend == "rejected-zenity")
        checked, pending = "[x]", "[ ]"
    assert re.findall(r"^\d+$", frames, re.MULTILINE) == ["0", "33", "66", "100"]
    labels = [line for line in frames.splitlines() if "Check staging path" in line]
    assert [line.count(checked) for line in labels] == [0, 1, 2, 3]
    assert [line.count(pending) for line in labels] == [3, 2, 1, 0]
    assert "Installation complete" in labels[-1]
    assert "Install packages" not in frames


def test_closed_progress_window_preserves_failure(tmp_path):
    # Check closed progress window preserves failure.
    viewer = tmp_path / "zenity"
    viewer.write_text(
        '#!/bin/bash\nif [[ $1 == --version ]]; then echo 4.2; exit; fi\nread -r line\necho "$line" > "$TMPDIR/first"\n'
    )
    viewer.chmod(0o755)
    result = subprocess.run(
        [
            "bash",
            "-euc",
            """
        source packaging/progress.sh
        trap 'finish_progress "$?"' EXIT
        install_progress 0
        wait "$progress_pid"
        install_progress 1
        exit 37
        """,
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(
            os.environ,
            DISPLAY=":mock",
            PATH=f"{tmp_path}:{os.environ['PATH']}",
            TMPDIR=str(tmp_path),
            DESTDIR="",
        ),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert "Step 1 of 5" in (tmp_path / "first").read_text()
    assert result.returncode == 37
    assert not list(tmp_path.glob("rtd-zenity.*"))
    assert "20%  Install packages" in result.stdout and "100%" not in result.stdout
    assert "Installation failed during: Install packages" in result.stderr


def test_staged_install_and_upgrade(tmp_path):
    # Verify both fresh installation and replacement under a redirected root.
    checkout = Path(__file__).resolve().parents[1]
    stage = tmp_path / "staging root"
    env = dict(os.environ, DESTDIR=str(stage), XDG_DATA_HOME=str(tmp_path / "data"))
    app = stage / "opt/rtd-virtualization-workstation"
    menu = stage / "usr/local/share/applications/rtd-vw.desktop"

    for attempt in range(2):
        log = subprocess.check_output(
            [checkout / "install.sh"], cwd=tmp_path, env=env, text=True
        )
        assert "Remaining:" in log and "100%  Complete" in log
        assert "Install packages" not in log
        assert (
            "Exec=/opt/rtd-virtualization-workstation/rtd-workstation\n"
            in menu.read_text()
        )
        assert "Icon=/opt/rtd-virtualization-workstation/rtd_vw/rtd-vw.svg" in menu.read_text()
        assert (app / "rtd_vw/rtd-vw.svg").is_file()
        assert "rtd_vw/rtd-vw.svg" in (app / ".rtd-files").read_text()

        for asset in (
            "doc/HELP.md",
            "doc/images/desktop.png",
            "doc/images/installer.svg",
            "packaging/installer.css",
        ):
            assert (app / asset).read_bytes() == (checkout / asset).read_bytes()

        assert (app / "rtd_vw/console.py").read_bytes() == (
            checkout / "rtd_vw/console.py"
        ).read_bytes()
        assert os.access(app / "rtd_vw/ssh-strict", os.X_OK)
        assert not any(
            (app / name).exists() for name in (".git", ".venv", "dist", "build")
        )
        if attempt == 0:
            (app / "rtd_vw/console.py").write_text("outdated")
            (app / "rtd_vw/guest_setup.py").write_text("# local changes")
            with (app / ".rtd-files").open("a") as receipt:
                receipt.write("rtd_vw/guest_setup.py\n")
        else:
            assert (app / "rtd_vw/guest_setup.py").read_text() == "# local changes"

    subprocess.run(
        [app / "rtd-workstation", "host", "list", "--json"],
        cwd=tmp_path,
        env=env,
        check=True,
    )


def run_helper(script, *args):
    # Run the installer helper with isolated settings.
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
    # Resolve distribution derivatives to their parent package manager.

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
    # Stop installation when required runtime checks fail.
    assert run_helper("ID=unknown; ID_LIKE=; detect_family").returncode != 0
    failed = run_helper("""
manager=apt-get
apt-get() { echo "$1"; return 1; }
install_packages python3
""")
    assert failed.returncode != 0 and failed.stdout.strip() == "update"


def test_legacy_debian_package_name():
    # Recognize the earlier package name during Debian migration.
    result = run_helper("""
manager=apt-get
apt-get() { echo "$@"; }
apt-cache() { return 1; }
install_packages python3
""")
    assert result.returncode == 0 and "virtinst" in result.stdout.split()


def test_read_only_check_does_not_invoke_installer():
    # Check read only check does not invoke installer.
    result = run_helper("""
app=/opt/rtd-virtualization-workstation
install_packages() { echo "unexpected install"; exit 42; }
check_prerequisites() { echo "check"; return 1; }
ensure_prerequisites --check
""")
    assert result.returncode == 1 and result.stdout.strip() == "check"


def test_ubuntu_cd_key_fingerprint():
    # Compare the bundled Ubuntu image signing key with its expected identity.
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


def test_stream_and_download_clone_current_sources(tmp_path):
    # Check stream and download clone current sources.
    import shutil

    checkout = Path(__file__).resolve().parents[1]
    mirror = tmp_path / "test mirror"
    mirror.mkdir()
    env = dict(
        os.environ,
        HOME=str(tmp_path),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_ALLOW_PROTOCOL="file",
        GIT_CONFIG_GLOBAL=os.devnull,
    )

    def git(*args):
        # Invoke Git against the fixture checkout.
        return subprocess.check_output(["git", *args], cwd=mirror, env=env)

    git("init", "-q", "-b", "master")
    # Use the working files, including changes not published to GitHub.

    for name in (
        ".gitignore",
        "README.md",
        "install.sh",
        "rtd-workstation",
        "rtd-vw.desktop",
        "profile.schema.json",
        "pyproject.toml",
    ):
        shutil.copy2(checkout / name, mirror / name)

    for name in ("rtd_vw", "packaging", "examples", "tools", "tests", "doc"):
        shutil.copytree(
            checkout / name, mirror / name, ignore=shutil.ignore_patterns("__pycache__")
        )

    git("add", ".")
    git(
        "-c",
        "user.name=Installer Test",
        "-c",
        "user.email=test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        "fixture",
    )
    scratch = tmp_path / "temporary files"
    scratch.mkdir()
    env.update(
        TMPDIR=str(scratch),
        GIT_CONFIG_COUNT="1",
        GIT_CONFIG_KEY_0=f"url.{mirror.as_uri()}.insteadOf",
        GIT_CONFIG_VALUE_0="https://github.com/vonschutter/RTD-Virtualization-Workstation.git",
    )
    downloaded = tmp_path / "download.sh"
    trusted = git("rev-parse", "HEAD").decode().strip()
    shutil.copy2(mirror / "install.sh", downloaded)
    # Advance master after saving the standalone script. Both the installer
    # and the files it copies must move together unless --revision is given.
    (mirror / "doc/README.md").write_text("latest version")
    with (mirror / "install.sh").open("a") as script:
        script.write("\n# updated installer\n")
    git(
        "-c",
        "user.name=Installer Test",
        "-c",
        "user.email=test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qam",
        "advance master",
    )
    latest = git("rev-parse", "HEAD").decode().strip()

    for mode in ("pipe", "file", "revision", "development", "checkout"):
        stage = tmp_path / mode
        cmd = ["bash"] if mode == "pipe" else ["bash", str(downloaded)]
        if mode == "revision":
            cmd.extend(["--revision", trusted])
        if mode == "development":
            cmd = ["bash", str(checkout / "install.sh"), "--development"]
        if mode == "checkout":
            cmd = ["bash", str(checkout / "install.sh")]
        result = subprocess.run(
            cmd,
            input=downloaded.read_bytes() if mode == "pipe" else None,
            cwd=tmp_path,
            env=dict(env, DESTDIR=str(stage)),
            stdout=subprocess.PIPE,
            check=True,
        )
        assert (stage / "usr/local/share/applications/rtd-vw.desktop").is_file()
        if mode == "checkout":
            assert b"Downloading RTD" not in result.stdout
        else:
            revision = trusted if mode == "revision" else latest
            assert f"Installing verified checkout: {revision}".encode() in result.stdout
        app = stage / "opt/rtd-virtualization-workstation"
        expected = checkout if mode in ("revision", "checkout") else mirror

        for name in ("doc/README.md", "install.sh"):
            assert (app / name).read_bytes() == (expected / name).read_bytes()

        assert not list(scratch.iterdir())

    env["GIT_CONFIG_KEY_0"] = f"url.{(tmp_path / 'missing').as_uri()}.insteadOf"
    result = subprocess.run(
        ["bash"],
        input=downloaded.read_bytes(),
        cwd=tmp_path,
        env=dict(env, DESTDIR=str(tmp_path / "failed")),
        check=False,
    )
    assert result.returncode != 0 and not list(scratch.iterdir())


@pytest.mark.parametrize("manager", ["apt-get", "dnf", "zypper"])
def test_bootstrap_installs_git_and_propagates_child_failure(tmp_path, manager):
    # Check bootstrap installs Git and propagates child failure.
    checkout = Path(__file__).resolve().parents[1]
    script = (checkout / "install.sh").read_bytes()
    directory = tmp_path / manager
    directory.mkdir()

    for tool in ("mktemp", "rm", "mkdir", "chmod", "cp"):
        (directory / tool).symlink_to("/usr/bin/" + tool)

    def executable(name, text):
        # Create a test executable in the isolated path.
        path = directory / name
        path.write_text("#!/bin/bash\nset -eu\n" + text)
        path.chmod(0o755)

    executable("sudo", 'shift; exec "$@"')
    executable(
        manager,
        """echo "$*" >> actions
if [[ $* == *install* ]]; then cp mock-git git; fi
""",
    )
    executable(
        "mock-git",
        """if [[ $* == *rev-parse* ]]; then echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; exit; fi
if [[ $1 != init ]]; then exit; fi
dest=${!#}
mkdir -p "$dest/packaging" "$dest/rtd_vw"
: > "$dest/packaging/prerequisites.sh"
: > "$dest/rtd_vw/__main__.py"
echo 'exit 37' > "$dest/install.sh"
""",
    )

    def bootstrap(revision):
        # Run the bootstrap using the staged inputs.
        return subprocess.run(
            ["/bin/bash", "-s", "--", "--revision", revision],
            input=script,
            cwd=directory,
            env={"PATH": str(directory), "TMPDIR": str(directory)},
            capture_output=True,
        )

    assert bootstrap("master").returncode == 2
    assert not (directory / "actions").exists()
    mismatch = bootstrap("b" * 40)
    assert mismatch.returncode == 1 and b"does not match" in mismatch.stderr
    assert bootstrap("a" * 40).returncode == 37
    actions = (directory / "actions").read_text()
    assert "git" in actions and "ca-certificates" in actions
    assert not list(directory.glob("rtd-workstation.*"))


def test_launcher_preflight_uses_selected_python_and_skips_cli(tmp_path):
    # Check launcher preflight uses selected Python and skips CLI.
    import shutil

    checkout = Path(__file__).resolve().parents[1]
    root = tmp_path / "test checkout"
    (root / "packaging").mkdir(parents=True)

    for name in ("rtd-workstation", "packaging/prerequisites.sh", "install.sh"):
        shutil.copy2(checkout / name, root / name)

    python = root / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text("""#!/bin/bash
echo "$*" >> calls
if [[ $1 == -I ]]; then exit "$PROBE_STATUS"; fi
""")
    python.chmod(0o755)
    notify = tmp_path / "notify-send"
    notify.write_text("#!/bin/sh\nexit 0\n")
    notify.chmod(0o755)
    launcher = tmp_path / "start"
    launcher.symlink_to(root / "rtd-workstation")
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", PROBE_STATUS="1")
    failed = subprocess.run(
        [launcher], cwd=tmp_path, env=env, capture_output=True, check=False
    )
    assert failed.returncode and b"--check" in failed.stderr
    calls = tmp_path / "calls"
    assert calls.read_text().splitlines() == ["-I -"]
    subprocess.run([launcher, "--help"], cwd=tmp_path, env=env, check=True)
    assert calls.read_text().splitlines() == ["-I -", "-P -m rtd_vw --help"]
    subprocess.run(
        [launcher], cwd=tmp_path, env=dict(env, PROBE_STATUS="0"), check=True
    )
    assert calls.read_text().splitlines()[-3:] == ["-I -", "-I -", "-P -m rtd_vw"]


def test_documentation_links_resolve():
    # Resolve local handbook links in the checkout.
    root = Path(__file__).resolve().parents[1]

    for guide in [*root.glob("*.md"), *(root / "doc").glob("*.md")]:

        for link in re.findall(r"\]\(([^)]+)\)", guide.read_text()):
            if link.startswith(("#", "https:", "http:")):
                continue
            target = (guide.parent / link.split("#", 1)[0]).resolve()
            assert target.is_relative_to(root) and target.exists(), (guide, link)


def test_guide_topics_and_local_screenshots():
    # Check guide topics and local screenshots.
    import re
    from rtd_vw.help_viewer import anchor

    root = Path(__file__).resolve().parents[1]
    source = (root / "doc/HELP.md").read_text()
    topics = re.findall(r"^## (.+)$", source, re.MULTILINE)
    assert len(topics) == len(set(topics)) and "Start here" in topics
    targets = {anchor(title) for title in topics}
    assert len(targets) == len(topics)
    links = set(re.findall(r"\]\(#([^)]+)\)", source))
    assert links and links <= targets, links - targets
    images = re.findall(r"^!\[[^]]+\]\((.+)\)$", source, re.MULTILINE)
    assert images

    for name in images:
        assert re.fullmatch(r"images/[\w-]+\.png", name)
        assert (root / "doc" / name).read_bytes().startswith(b"\x89PNG")


@pytest.mark.parametrize("legacy", [False, True])
def test_uninstall_then_standalone_purge(tmp_path, legacy):
    # Remove tracked packages even after the launcher has been uninstalled.
    installer = Path(__file__).resolve().parents[1] / "install.sh"
    env = dict(os.environ, DESTDIR=str(tmp_path))
    app = tmp_path / "opt/rtd-virtualization-workstation"
    menu = tmp_path / "usr/local/share/applications/rtd-vw.desktop"
    subprocess.run([installer], env=env, check=True)
    if legacy:
        (app / ".rtd-files").unlink()
    (app / ".venv").mkdir()
    (app / ".venv/pyvenv.cfg").touch()
    (app / "ubuntu-cd.gpg").touch()
    (app / "rtd_vw/__pycache__").mkdir()
    (app / "rtd_vw/__pycache__/desktop.cpython-311.pyc").touch()
    disk = app / "my-guest.qcow2"
    disk.write_text("guest")
    subprocess.run([app / "install.sh", "--uninstall"], env=env, check=True)
    assert not menu.exists()
    assert {p.name for p in app.iterdir()} == {
        ".venv",
        "ubuntu-cd.gpg",
        ".rtd-files",
        disk.name,
    }

    for _ in range(2):
        subprocess.run(
            ["bash", "-s", "--", "--purge"],
            input=installer.read_bytes(),
            cwd=tmp_path,
            env=env,
            check=True,
        )

    assert list(app.iterdir()) == [disk]
    assert disk.read_text() == "guest"


def test_purge_is_confined_to_owned_files(tmp_path):
    # Check purge is confined to owned files.
    installer = Path(__file__).resolve().parents[1] / "install.sh"
    env = dict(os.environ, DESTDIR=str(tmp_path))
    app = tmp_path / "opt/rtd-virtualization-workstation"
    menu = tmp_path / "usr/local/share/applications/rtd-vw.desktop"
    subprocess.run([installer], env=env, check=True)
    menu.write_text("Exec=someone-else")
    (app / "doc/images").rename(tmp_path / "outside")
    (app / "doc/images").symlink_to(tmp_path / "outside")
    assert subprocess.run([installer, "--purge"], env=env).returncode
    assert (tmp_path / "outside/desktop.png").is_file()
    (app / "doc/images").unlink()
    subprocess.run([installer, "--purge"], env=env, check=True)
    assert not app.exists() and menu.read_text() == "Exec=someone-else"


@pytest.mark.parametrize("backend", ["deb", "rpm"])
def test_package_receipt_and_dependency_guard(tmp_path, backend):
    # Check package receipt and dependency guard.
    # Exercise the actual receipt functions with isolated state and mock package tools.
    installer = Path(__file__).resolve().parents[1] / "install.sh"
    functions = (
        installer.read_text()
        .split("# Bash must receive")[0]
        .replace("/var/lib/rtd-vw-installer", '"$PWD/receipt"')
    )
    script = (
        functions
        + r"""
dpkg-query() { cat inventory; }
rpm() {
    if [[ $1 == -qa ]]; then cat inventory; else fake_remove "$@"; fi
}
dpkg() { fake_remove "$@"; }
fake_remove() { echo "$*" >> calls; [[ $blocked == no ]]; }
if [[ $1 == rpm ]]; then
    command() { if [[ $2 == dpkg-query ]]; then return 1; fi; builtin command "$@"; }
else
    apt-get() { :; }
fi
printf 'existing\n' > inventory
new_packages() { printf 'newpkg\nnewdep\n' >> inventory; }
tracked_install new_packages
tracked_install true
failed_install() { echo unrelated >> inventory; return 1; }
if tracked_install failed_install; then exit 54; fi
blocked=yes
if purge_packages; then exit 55; fi
test -s receipt/"$1"
blocked=no
purge_packages
test ! -e receipt
"""
    )
    subprocess.run(["bash", "-c", script, "test", backend], cwd=tmp_path, check=True)
    calls = (tmp_path / "calls").read_text().splitlines()
    assert len(calls) == 3
    assert all(line.endswith("newdep newpkg") for line in calls)
    assert calls[0] == calls[1] and calls[1] != calls[2]


@pytest.mark.parametrize(
    "distro,like,manager,plugin",
    [
        ("debian", "", "apt-get", "remmina-plugin-rdp"),
        ("derivative", "ubuntu debian", "apt-get", "remmina-plugin-rdp"),
        ("fedora", "", "dnf", "remmina-plugins-rdp"),
        ("derivative", "rhel fedora", "dnf", "remmina-plugins-rdp"),
        ("opensuse-tumbleweed", "", "zypper", "remmina-plugin-rdp"),
        ("sles", "", "zypper", "remmina-plugin-rdp"),
    ],
)
def test_installer_and_desktop_agree_on_rdp_packages(distro, like, manager, plugin):
    # Check installer and desktop agree on RDP packages.
    from rtd_vw import rdp

    result = run_helper(
        """
ID=$1
ID_LIKE=$2
select_packages "$(detect_family)"
install_transaction() { echo "$@"; }
rdp_available() { return 1; }
install_rdp_client
rdp_available() { return 0; }
install_rdp_client
""",
        distro,
        like,
    )
    assert result.returncode == 0
    lines = result.stdout.splitlines()
    assert len(lines) == 2
    command = rdp.package_command({"ID": distro, "ID_LIKE": like})
    assert command[0] == "/usr/bin/" + manager and command[-2:] == ["remmina", plugin]
    assert lines[-1].split() == [manager, *command[1:]]


def test_repair_mode_staging_is_read_only_and_progress_has_no_copy(tmp_path):
    # Check repair mode staging is read only and progress has no copy.
    installer = Path(__file__).resolve().parents[1] / "install.sh"
    result = subprocess.run(
        [installer, "--repair"],
        env=dict(os.environ, DESTDIR=str(tmp_path)),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2 and not list(tmp_path.iterdir())
    progress = run_helper(
        "set -- --repair; source packaging/progress.sh; install_progress 0; install_progress 3"
    )
    assert (
        progress.returncode == 0
        and "100%  Complete" in progress.stdout
        and "Copy workstation" not in progress.stdout
    )


def test_launcher_repair_requires_consent_and_rechecks(tmp_path):
    # Check launcher repair requires consent and rechecks.
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "packaging").mkdir()
    (tmp_path / "packaging/prerequisites.sh").write_text(
        "check_console_runtime() { echo check >> actions; test -f repaired; }\n"
    )
    launcher = tmp_path / "rtd-workstation"
    launcher.write_text(
        (root / "rtd-workstation")
        .read_text()
        .replace("/usr/bin/pkexec", str(tmp_path / "pkexec"))
        .replace("/usr/bin/sudo", str(tmp_path / "sudo"))
    )
    launcher.chmod(0o755)

    for name, script in {
        "install.sh": 'echo "$1" >> actions; touch repaired',
        "pkexec": 'exec "$@"',
        "zenity": 'exit "$RESPONSE"',
        "notify-send": "exit 0",
        "python3": "echo desktop >> actions",
    }.items():
        tool = tmp_path / name
        tool.write_text("#!/bin/bash\n" + script + "\n")
        tool.chmod(0o755)

    def launch(response):
        # Invoke the staged launcher without starting the real desktop.
        return subprocess.run(
            [launcher],
            cwd=tmp_path,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            env=dict(
                os.environ,
                PATH=f"{tmp_path}:{os.environ['PATH']}",
                DISPLAY=":test",
                RESPONSE=str(response),
            ),
        )

    assert launch(1).returncode == 1
    assert (tmp_path / "actions").read_text().splitlines() == ["check"]
    assert launch(0).returncode == 0
    assert (tmp_path / "actions").read_text().splitlines() == [
        "check",
        "check",
        "--repair",
        "check",
        "desktop",
    ]
