#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  providers.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Build installer inputs at submission time so secrets stay out of profiles.
#:: Value:        Resolve credentials only when building a deployment request.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#::               Linux guests download the current Setup launcher with curl and
#::               run it as root. Setup resolves the guest's preset against its
#::               installed sessions, not the virtualization host's desktop.
#:: Examples:     rtd-vw profile validate examples/ubuntu-dev.yaml
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Build installer inputs at submission time so secrets stay out of profiles."""

import base64
import secrets
import subprocess

import keyring
import yaml

from . import answers, legacy


def password(ref):
    """Resolve the installer password at submission time."""
    if ref == legacy.REFERENCE:
        return legacy.password()
    value = keyring.get_password("rtd-vw", ref.split("/")[-1])
    if not value or "\n" in value or "\r" in value:
        raise ValueError("Set a single-line password in Credentials first")
    return value


def password_hash(secret):
    """Hash the password for the guest answer file."""
    if isinstance(secret, legacy.CryptHash):
        return str(secret)
    hashed = "[REDACTED]"
    if secret:
        hashed = subprocess.run(
            ["openssl", "passwd", "-6", "-stdin"],
            input=secret + "\n",
            text=True,
            check=True,
            capture_output=True,
        ).stdout.strip()
    return hashed


def desktop_setup(p):
    """Select the desktop configuration actions."""
    # A tools selection on a text server must not turn it into a desktop.
    return p.tools_profile in ("desktop", "vdi") and (
        p.vdi or p.preset == "ubuntu-graphical" or p.distribution == "zorin"
    )


def packages(p):
    """Collect the requested guest package list."""
    extra = []
    # Only the i3 desktop needs this renderer. Setup owns the RTD prerequisites.
    if desktop_setup(p) and p.preset == "fedora-i3":
        extra.append("feh")
    if desktop_setup(p) and p.preset == "fedora-sway":
        # The Fedora Sway environment does not require a graphical greeter.
        extra.extend(["sddm", "sway-config-fedora"])
    if p.rtd_tools == "off" and p.preset.endswith("-minecraft"):
        # The standalone Minecraft manager is not an RTD suite install.
        extra.extend(["git", "python3"])
    if p.vdi and not p.recipe and p.distribution == "kali":
        extra.append("kali-desktop-xfce")
    return sorted(
        set(
            [
                "qemu-guest-agent",
                *extra,
                *p.packages,
                *(p.recipe.packages if p.recipe else ()),
            ]
            + (
                ["ubuntu-desktop"]
                if not p.recipe and p.vdi and p.distribution == "ubuntu"
                else []
            )
            + (
                ["task-gnome-desktop"]
                if not p.recipe and p.vdi and p.distribution == "debian"
                else []
            )
            + (["sudo", "curl", "ca-certificates"] if p.rtd_tools != "off" else [])
            + (["spice-vdagent"] if p.display == "spice" else [])
            + (
                ["ansible"]
                if any(s.type == "ansible-pull" for s in p.post_install)
                else []
            )
        )
    )


def checkout_file(repo, relative, action):
    """Run a guest action against the verified file from the current main."""
    # Keep cleanup in a subshell: the SUSE parent has its own EXIT trap.
    # The entire command must survive single-quoted d-i and Ubiquity hooks.
    return (
        'set -e; ( export TERM="${TERM:-dumb}" GIT_TERMINAL_PROMPT=0; '
        'dir=$(mktemp -d); cleanup_checkout() { cd /; rm -rf -- "$dir"; }; '
        'trap cleanup_checkout EXIT; cd "$dir"; '
        "for attempt in 1 2 3; do "
        "git -c fetch.fsckObjects=true clone -q --depth=1 --no-tags --single-branch "
        f'--branch main -- https://github.com/vonschutter/{repo}.git "src$attempt" && break; '
        'test "$attempt" != 3 || exit 1; sleep 5; done; '
        'cd "src$attempt"; '
        "branch=$(git rev-parse --verify refs/remotes/origin/main); "
        'test "$(git rev-parse --verify HEAD)" = "$branch"; '
        f"test -f {relative} && test ! -L {relative} || exit 1; "
        f'git show refs/remotes/origin/main:{relative} > "$dir/original"; '
        'checksum=$(sha256sum "$dir/original"); '
        f'echo "${{checksum%% *}}  {relative}" | sha256sum -c -; '
        f"{action} )"
    )


MINECRAFT_MANAGER = checkout_file(
    "RTD-Core-Admin-Tools",
    "modules/minecraft-server-manager.mod/rtd-minecraft-server",
    "install -m 755 modules/minecraft-server-manager.mod/rtd-minecraft-server /usr/local/bin/rtd-minecraft-server",
)


def setup_command(options):
    """Fetch only the launcher. Keep the SUSE EXIT trap and preseed quoting intact."""
    return (
        'set -e; ( dir=$(mktemp -d); cleanup() { rm -rf -- "$dir"; }; '
        'trap cleanup EXIT; cd "$dir"; '
        "curl -qfsSL --proto =https --retry 3 --max-time 180 -o rtd-me.sh.cmd "
        "https://raw.githubusercontent.com/vonschutter/RTD-Setup/main/rtd-me.sh.cmd; "
        "test -s rtd-me.sh.cmd; "
        f"bash rtd-me.sh.cmd {options} )"
    )


def tools_install(p):
    """Fetch RTD Setup from main, never the developer's host checkout."""
    profile = p.tools_profile
    if profile == "off":
        return ""
    # Send only validated identifiers, never a password or executable payload.
    # The native installer creates the account. Setup can wait for cloud-init.
    server = profile == "headless"
    components = "core" if server else "core,desktop"
    handoff = "oem" if server else "workstation"
    options = (
        f"--auto --components {components} --handoff {handoff} --profile {profile}"
    )
    # Kickstart and YaST already carry native group definitions.
    group = p.user_group and p.distribution in ("ubuntu", "debian", "kali", "zorin")
    login = desktop_setup(p)
    if group or login:
        options += f" --guest-user {p.username}"
    if group:
        options += f" --guest-group {p.group}"
    if login:
        # No-preset VDI builds still install a specific desktop. Name that
        # choice so an extra session package cannot change the first login.
        session = p.preset or {
            "ubuntu": "ubuntu-gnome",
            "zorin": "zorin-core",
            "kali": "kali-standard",
        }.get(p.distribution, "gnome")
        options += f" --first-login {session}"
        if p.template_role != "none":
            options += " --on-clone"
    return setup_command(options)


def ubuntu(p, secret=None):
    """Render Ubuntu installer inputs."""
    hashed = password_hash(secret)
    install = dict(
        version=1,
        locale=p.locale,
        keyboard=dict(layout=p.keyboard),
        timezone=p.timezone,
        identity=dict(
            hostname=p.hostname.lower(),
            username=p.username,
            realname=p.full_name or p.username,
            password=hashed,
        ),
        storage=dict(layout=dict(name="lvm" if p.disk_layout == "lvm" else "direct")),
        ssh={"install-server": True, "allow-pw": True},
        packages=packages(p),
        shutdown="reboot",
        **{
            "late-commands": [
                "curtin in-target --target=/target -- systemctl enable qemu-guest-agent.service",
            ]
        },
    )
    if p.rtd_tools != "off":
        install["late-commands"].append(
            f"curtin in-target --target=/target -- bash -ec '{tools_install(p)}'"
        )
    elif p.preset == "ubuntu-minecraft":
        install["late-commands"].append(
            [
                "curtin",
                "in-target",
                "--target=/target",
                "--",
                "sh",
                "-c",
                MINECRAFT_MANAGER,
            ]
        )
    if p.user_group and p.rtd_tools == "off":
        install["late-commands"].append(
            f"curtin in-target --target=/target -- sh -c 'groupadd -f {p.group} && usermod -aG {p.group} {p.username}'"
        )
    if any(d.kind == "disk" for d in p.devices):
        install["storage"]["layout"]["match"] = {
            "path": "/dev/vda" if p.bus == "virtio" else "/dev/sda"
        }
    install["late-commands"].append("touch /target/etc/rtd-installed")
    if p.ssh_keys:
        install["ssh"]["authorized-keys"] = p.ssh_keys
    return "#cloud-config\n" + yaml.safe_dump({"autoinstall": install}, sort_keys=False)


def script_jobs(p, scripts, trust=False):
    """Translate user scripts into provisioning jobs."""
    if p.post_install and not trust:
        raise ValueError(
            "Review scripts and explicitly trust guest administrator execution"
        )
    jobs = []

    for step in p.post_install:
        job = step.model_dump()
        if step.type != "ansible-pull":
            path = scripts / step.source.split("/")[-1]
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 24576:
                raise ValueError("Missing, linked or oversized script (24 KiB maximum)")
            job["content"] = path.read_text()
        jobs.append(job)

    return jobs


def plan(
    p,
    scripts,
    trust=False,
    override=None,
    commands="",
    *,
    accept_license=False,
    windows_index=None,
    virtio_iso=None,
    windows_key="",
):
    """Assemble the host worker request."""
    jobs = script_jobs(p, scripts, trust)
    if (override or commands) and not trust:
        raise ValueError("Review and trust the custom installation content first")
    data = p.model_dump() | {
        "post_install": jobs,
        "id": secrets.token_hex(16),
        "vdi": p.vdi,
    }
    if p.ubuntu_desktop:
        data["ubuntu_desktop"] = True
    if p.install_mode == "manual":
        return data
    if commands.strip() and not override:
        jobs.insert(0, command_job(p, commands))
    if override is not None:
        if p.rtd_tools != "off":
            raise ValueError("Disable RTD tools for custom answers")
        if not override.strip() or len(override.encode()) > 1024 * 1024:
            raise ValueError("Provide a nonempty answer file up to 1 MiB")
        document = override
        data["custom_answer"] = True
    else:
        secret = password(p.password_ref)
        if p.distribution == "windows" and isinstance(secret, legacy.CryptHash):
            raise ValueError(
                "Windows requires a keyring password, not a Linux RTD password hash."
            )
        if p.distribution == "windows":
            document = answers.windows(
                p,
                secret,
                index=windows_index,
                accepted=accept_license,
                product_key=windows_key,
            )
            if virtio_iso:
                data["virtio_iso"] = virtio_iso
        elif p.distribution == "rhel":
            document = fedora(p, secret, accepted=accept_license)
        else:
            document = RENDERERS[p.distribution](p, secret)
    data["answer_name"] = answers.filename(p)
    if p.rtd_tools != "off":
        data["tools_profile"] = p.tools_profile
        if desktop_setup(p):
            data["desktop_setup"] = True
        if data["answer_name"] in ("autoyast.xml", "agama.json"):
            data["first_boot_setup"] = True
    data["seed" if p.distribution == "ubuntu" else "answer"] = document
    return data


def command_job(p, text):
    """Build an executable guest setup job."""
    if len(text.encode()) > 24576 or "\0" in text:
        raise ValueError(
            "Provide up to 24 KiB of post-install commands without NUL characters."
        )
    return dict(
        name="Initial setup",
        type="powershell" if p.distribution == "windows" else "bash",
        content=text,
        source="Preferences",
        timeout_seconds=1800,
        retries=0,
    )


def debian(p, secret=None):
    """Debian Installer reads /preseed.cfg automatically from the initrd."""
    # Install bootstrap dependencies during pkgsel. In-target apt-get update
    # can still see the netinst CD-ROM and abort before curl is installed.
    required = {"sudo", "openssh-server", *packages(p)}
    late = "set -e"
    if p.user_group and p.rtd_tools == "off":
        late += f"; in-target groupadd -f {p.group}; in-target usermod -aG {p.group} {p.username}"
    if p.rtd_tools != "off":
        late += f"; in-target /bin/bash -ec '{tools_install(p)}' || exit 1"
    elif p.preset == "debian-minecraft":
        late += f"; in-target /bin/bash -ec '{MINECRAFT_MANAGER}' || exit 1"
    # Kali's installer normally loads these from /simple-cdd/kali.preseed.
    # Direct kernel boot bypasses the DVD menu and its profile selection.
    kali = p.distribution == "kali"
    sources = (
        """d-i apt-setup/services-select multiselect
d-i apt-setup/contrib boolean true
d-i apt-setup/non-free boolean true
d-i apt-setup/non-free-firmware boolean true
d-i apt-setup/enable-source-repositories boolean false
d-i pkgsel/update-policy select none
samba-common samba-common/dhcp boolean false
macchanger macchanger/automatically_run boolean false
wireshark-common wireshark-common/install-setuid boolean false
"""
        if kali
        else ""
    )
    mirror = "http.kali.org" if kali else "deb.debian.org"
    directory_name = "kali" if kali else "debian"
    if p.ssh_keys:
        encoded = base64.b64encode(("\n".join(p.ssh_keys) + "\n").encode()).decode()
        directory = f"/home/{p.username}/.ssh"
        late += f"; in-target sh -ec 'mkdir -p {directory}; echo {encoded} | base64 -d > {directory}/authorized_keys; chown -R {p.username} {directory}; chmod 700 {directory}; chmod 600 {directory}/authorized_keys'"
    disk = "vda" if p.bus == "virtio" else "sda"
    partition = (
        f"d-i partman-auto/disk string /dev/{disk}"
        if any(d.kind == "disk" for d in p.devices)
        else ""
    )
    method = "lvm" if p.disk_layout == "lvm" else "regular"
    recipe = "home" if p.disk_layout == "home" else "atomic"
    if method == "lvm":
        partition += """
d-i partman-auto-lvm/guided_size string max
d-i partman-lvm/device_remove_lvm boolean true
d-i partman-lvm/confirm boolean true
d-i partman-lvm/confirm_nooverwrite boolean true"""
    return f"""d-i debian-installer/locale string {p.locale}
d-i keyboard-configuration/xkb-keymap select {p.keyboard}
# Desktop packages configure the keyboard again in the installed system.
keyboard-configuration keyboard-configuration/modelcode string pc105
keyboard-configuration keyboard-configuration/layoutcode string {p.keyboard}
keyboard-configuration debian-installer/keymap string {p.keyboard}
keyboard-configuration keyboard-configuration/layout select
keyboard-configuration keyboard-configuration/variant select
keyboard-configuration keyboard-configuration/xkb-keymap select {p.keyboard}
d-i netcfg/choose_interface select auto
d-i netcfg/get_hostname string {p.hostname}
d-i netcfg/hostname string {p.hostname}
d-i netcfg/get_domain string localdomain
d-i mirror/country string manual
d-i mirror/http/hostname string {mirror}
d-i mirror/http/directory string /{directory_name}
d-i mirror/http/proxy string
d-i passwd/root-login boolean false
d-i passwd/user-fullname string {p.full_name or p.username}
d-i passwd/username string {p.username}
d-i passwd/user-password-crypted password {password_hash(secret)}
d-i clock-setup/utc boolean true
d-i time/zone string {p.timezone}
{partition}
d-i partman-auto/method string {method}
d-i partman-auto/choose_recipe select {recipe}
d-i partman-partitioning/confirm_write_new_label boolean true
d-i partman/choose_partition select finish
d-i partman/confirm boolean true
d-i partman/confirm_nooverwrite boolean true
d-i apt-setup/cdrom/set-first boolean false
d-i apt-setup/cdrom/set-next boolean false
d-i apt-setup/use_mirror boolean true
d-i apt-setup/disable-cdrom-entries boolean true
{sources}tasksel tasksel/first multiselect standard, ssh-server
d-i pkgsel/include string {" ".join(sorted(required))}
d-i pkgsel/upgrade select none
popularity-contest popularity-contest/participate boolean false
d-i grub-installer/only_debian boolean true
d-i grub-installer/bootdev string /dev/{disk}
d-i preseed/late_command string {late}; touch /target/etc/rtd-installed
d-i finish-install/reboot_in_progress note
"""


def fedora(p, secret=None, *, accepted=False):
    """Render Fedora installer inputs."""
    # F44 treats its own graphical ProgressSpoke as interactive with
    # --non-interactive. A complete Kickstart runs it automatically without that flag.
    keys = "\n".join(
        f'sshkey --username={p.username} "{" ".join(key.split()[:2])}"'
        for key in p.ssh_keys
    )
    disk = "vda" if p.bus == "virtio" else "sda"
    env = p.recipe.environment if p.recipe else ""
    if not env and p.vdi:
        env = (
            "@^workstation-product-environment"
            if p.distribution == "fedora"
            else "@^graphical-server-environment"
        )
    services = "sshd,qemu-guest-agent"
    if desktop_setup(p) and p.preset == "fedora-sway":
        services += ",sddm"
    repository = ""
    if p.distribution == "fedora" and (
        p.vdi or p.preset == "fedora-ansible" or p.display == "spice" or p.packages
    ):
        repository = f"repo --name=Everything --baseurl=https://dl.fedoraproject.org/pub/fedora/linux/releases/{p.version}/Everything/x86_64/os/"
    return f"""#version={"RHEL" if p.distribution == "rhel" else "F"}{p.version}
{"graphical" if p.vdi else "cmdline"}
firstboot --disable
{"eula --agreed" if accepted and p.distribution == "rhel" else ""}
cdrom
{repository}
lang {p.locale}
keyboard {p.keyboard}
timezone {p.timezone} --utc
network --bootproto=dhcp --device=link --activate --hostname={p.hostname}
rootpw --lock
user --name={p.username} --gecos="{p.full_name or p.username}" --groups={p.group} --iscrypted --password={password_hash(secret)}
{keys}
ignoredisk --only-use={disk}
zerombr
clearpart --all --initlabel
autopart{"" if p.disk_layout == "default" else " --type=" + p.disk_layout}
services --enabled={services}
firewall --enabled --service=ssh
reboot
{"xconfig --startxonboot" if p.vdi else ""}
%packages
{env or "@core"}
openssh-server
{chr(10).join(packages(p))}
%end
%post --erroronfail
{tools_install(p)}
touch /etc/rtd-installed
%end
"""


def suse(p, secret=None):
    """Render SUSE installer inputs."""
    return answers.suse(p, password_hash(secret), packages(p), tools_install(p))


def suse_repair(p):
    """Update an installed suite or stage missing setup without repeating login."""
    if (
        p.distribution not in ("opensuse", "sles")
        or p.tools_profile == "off"
        or p.template_role != "none"
    ):
        raise ValueError("Choose an automatic SUSE machine with RTD tools")
    stage = answers.suse_stage(p, tools_install(p))
    update = setup_command("--update --handoff tools-only")
    return f"""#!/bin/bash
# RTD Workstation: repair administration and refresh the installed RTD suite
# or schedule missing setup on a SUSE guest. Never repeat the original login.
# Run inside the guest as the intended account: sudo bash ./repair-rtd.sh
# No partitions or passwords are changed. Review the instructions on completion.
set -eu
[ "$EUID" = 0 ] || {{ echo "Run inside the guest with sudo bash $0" >&2; exit 1; }}
systemd-detect-virt --vm --quiet && command -v zypper >/dev/null || {{
    echo "This repair is for an installed SUSE virtual machine only." >&2; exit 1;
}}
[ "${{SUDO_USER:-{p.username}}}" = "{p.username}" ] && id {p.username} >/dev/null || {{
    echo "Sign in as {p.username} or regenerate the script with the correct username." >&2; exit 1;
}}
if [ -e /etc/rtd-installed ] || [ -e /var/lib/rtd/workstation-login-used ]; then
    test -f /opt/rtd/.rtd-install.json && test -f /var/lib/rtd/components-ready || {{
        echo "No managed RTD suite found. Automatic login was not rearmed." >&2; exit 1
    }}
    test "${{SUDO_USER:-}}" = "{p.username}" || {{
        echo "Run the repair with sudo from the original administrator account." >&2; exit 1
    }}
    if [ -f /etc/rtd-desktop-status ] && ! grep -Fxq 'started:{p.username}' /etc/rtd-desktop-status; then
        echo "This is not the original desktop account or this guest is a template." >&2; exit 1
    fi
    echo "Restoring desktop administrator prompts and updating RTD applications…"
{answers.suse_admin(p)}
    {update}
    echo "Update complete. Sign out and back in to refresh the application menu."
    exit 0
fi
{answers.suse_admin(p)}
{stage}
systemctl daemon-reload
echo "RTD setup for {p.username} is scheduled. Save your work and reboot the guest."
"""


def zorin(p, secret=None):
    """Render Zorin installer inputs."""
    text = debian(p, secret)
    late = next(
        line
        for line in text.splitlines()
        if line.startswith("d-i preseed/late_command string ")
    ).split(" string ", 1)[1]
    # Ubiquity uses the live image's repositories, not Debian installer mirrors.
    text = "\n".join(
        line
        for line in text.splitlines()
        if not line.startswith(
            ("d-i mirror/", "d-i preseed/late_command", "tasksel ", "d-i pkgsel/")
        )
    )
    return (
        text
        + f"""
ubiquity ubiquity/summary note
ubiquity ubiquity/use_nonfree boolean false
ubiquity ubiquity/download_updates boolean false
ubiquity ubiquity/minimal_install boolean false
ubiquity ubiquity/no_zorin_os_census boolean true
ubiquity ubiquity/success_command string set -e; in-target apt-get update && in-target env DEBIAN_FRONTEND=noninteractive apt-get -y install openssh-server {" ".join(packages(p))} && {late}
ubiquity ubiquity/reboot boolean true
"""
    )


RENDERERS = {
    "kali": debian,
    "zorin": zorin,
    "rhel": fedora,
    "ubuntu": ubuntu,
    "debian": debian,
    "fedora": fedora,
    "sles": suse,
    "opensuse": suse,
    "windows": answers.windows,
}
