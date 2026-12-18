"""Build installer inputs at submission time so secrets stay out of profiles."""

import base64
import secrets
import subprocess

import keyring
import yaml

from . import answers


def password(ref):
    value = keyring.get_password("rtd-vw", ref.split("/")[-1])
    if not value or "\n" in value or "\r" in value:
        raise ValueError("Set a single-line password in Credentials first")
    return value


def password_hash(secret):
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


def packages(p):
    return sorted(
        set(
            ["qemu-guest-agent", *p.packages]
            + (
                ["ubuntu-desktop"]
                if p.template_role == "vdi" and p.distribution == "ubuntu"
                else []
            )
            + (
                ["task-gnome-desktop"]
                if p.template_role == "vdi" and p.distribution == "debian"
                else []
            )
            + (["spice-vdagent"] if p.display == "spice" else [])
            + (
                ["ansible"]
                if any(s.type == "ansible-pull" for s in p.post_install)
                else []
            )
        )
    )


def ubuntu(p, secret=None):
    hashed = password_hash(secret)
    install = dict(
        version=1,
        locale=p.locale,
        keyboard=dict(layout=p.keyboard),
        timezone=p.timezone,
        identity=dict(hostname=p.name.lower(), username=p.username, password=hashed),
        storage=dict(layout=dict(name="direct")),
        ssh={"install-server": True, "allow-pw": True},
        packages=packages(p),
        shutdown="reboot",
        **{
            "late-commands": [
                "curtin in-target --target=/target -- systemctl enable qemu-guest-agent.service",
                "touch /target/etc/rtd-installed",
            ]
        },
    )
    if any(d.kind == "disk" for d in p.devices):
        install["storage"]["layout"]["match"] = {
            "path": "/dev/vda" if p.bus == "virtio" else "/dev/sda"
        }
    if p.ssh_keys:
        install["ssh"]["authorized-keys"] = p.ssh_keys
    return "#cloud-config\n" + yaml.safe_dump({"autoinstall": install}, sort_keys=False)


def script_jobs(p, scripts, trust=False):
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


def plan(p, scripts, trust=False, override=None, commands=""):
    jobs = script_jobs(p, scripts, trust)
    if (override or commands) and not trust:
        raise ValueError("Review and trust the custom installation content first")
    data = p.model_dump() | {"post_install": jobs, "id": secrets.token_hex(16)}
    if p.install_mode == "manual":
        return data
    if commands.strip() and not override:
        jobs.insert(0, command_job(p, commands))
    if override is not None:
        if not override.strip() or len(override.encode()) > 1024 * 1024:
            raise ValueError("Provide a nonempty answer file up to 1 MiB")
        document = override
        data["custom_answer"] = True
    else:
        document = RENDERERS[p.distribution](p, password(p.password_ref))
    data["answer_name"] = answers.filename(p)
    data["seed" if p.distribution == "ubuntu" else "answer"] = document
    return data


def command_job(p, text):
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
    late = "touch /target/etc/rtd-installed"
    if p.ssh_keys:
        encoded = base64.b64encode(("\n".join(p.ssh_keys) + "\n").encode()).decode()
        directory = f"/home/{p.username}/.ssh"
        late += f"; in-target sh -c 'mkdir -p {directory}; echo {encoded} | base64 -d > {directory}/authorized_keys; chown -R {p.username} {directory}; chmod 700 {directory}; chmod 600 {directory}/authorized_keys'"
    disk = "vda" if p.bus == "virtio" else "sda"
    partition = (
        f"d-i partman-auto/disk string /dev/{disk}"
        if any(d.kind == "disk" for d in p.devices)
        else ""
    )
    return f"""d-i debian-installer/locale string {p.locale}
d-i keyboard-configuration/xkb-keymap select {p.keyboard}
d-i netcfg/choose_interface select auto
d-i netcfg/get_hostname string {p.name}
d-i netcfg/hostname string {p.name}
d-i netcfg/get_domain string localdomain
d-i mirror/country string manual
d-i mirror/http/hostname string deb.debian.org
d-i mirror/http/directory string /debian
d-i mirror/http/proxy string
d-i passwd/root-login boolean false
d-i passwd/user-fullname string {p.username}
d-i passwd/username string {p.username}
d-i passwd/user-password-crypted password {password_hash(secret)}
d-i clock-setup/utc boolean true
d-i time/zone string {p.timezone}
{partition}
d-i partman-auto/method string regular
d-i partman-auto/choose_recipe select atomic
d-i partman-partitioning/confirm_write_new_label boolean true
d-i partman/choose_partition select finish
d-i partman/confirm boolean true
d-i partman/confirm_nooverwrite boolean true
d-i apt-setup/cdrom/set-first boolean false
d-i apt-setup/use_mirror boolean true
tasksel tasksel/first multiselect standard, ssh-server
d-i pkgsel/include string sudo openssh-server {" ".join(packages(p))}
d-i pkgsel/upgrade select none
popularity-contest popularity-contest/participate boolean false
d-i grub-installer/only_debian boolean true
d-i grub-installer/bootdev string default
d-i preseed/late_command string {late}
d-i finish-install/reboot_in_progress note
"""


def fedora(p, secret=None):
    keys = "\n".join(
        f'sshkey --username={p.username} "{" ".join(key.split()[:2])}"'
        for key in p.ssh_keys
    )
    disk = "vda" if p.bus == "virtio" else "sda"
    return f"""#version=F{p.version}
text
cdrom
lang {p.locale}
keyboard {p.keyboard}
timezone {p.timezone} --utc
network --bootproto=dhcp --device=link --activate --hostname={p.name}
rootpw --lock
user --name={p.username} --groups=wheel --iscrypted --password={password_hash(secret)}
{keys}
ignoredisk --only-use={disk}
zerombr
clearpart --all --initlabel
autopart
services --enabled=sshd,qemu-guest-agent
firewall --enabled --service=ssh
reboot
%packages
{"@^graphical-server-environment" if p.template_role == "vdi" else "@core"}
openssh-server
{chr(10).join(packages(p))}
%end
%post --erroronfail
touch /etc/rtd-installed
%end
"""


def suse(p, secret=None):
    return answers.suse(p, password_hash(secret), packages(p))


RENDERERS = {
    "ubuntu": ubuntu,
    "debian": debian,
    "fedora": fedora,
    "sles": suse,
    "opensuse": suse,
    "windows": answers.windows,
}
