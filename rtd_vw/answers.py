"""Generate guest-native, escaped answer documents without storing installer secrets."""

import base64
import json
import re
from xml.sax.saxutils import escape


def filename(p):
    if p.distribution == "opensuse" and p.version.startswith("16"):
        return "agama.json"
    return {
        "ubuntu": "user-data",
        "debian": "preseed.cfg",
        "fedora": "kickstart.cfg",
        "windows": "Autounattend.xml",
        "kali": "preseed.cfg",
        "zorin": "preseed.cfg",
        "rhel": "kickstart.cfg",
        "opensuse": "autoyast.xml",
        "sles": "autoyast.xml",
    }[p.distribution]


def suse(p, hashed, packages, tools=""):
    if filename(p) == "agama.json":
        user = dict(
            userName=p.username,
            fullName=p.full_name or p.username,
            password=hashed,
            hashedPassword=True,
        )
        if p.ssh_keys:
            user["sshPublicKeys"] = p.ssh_keys
        return json.dumps(
            dict(
                product={"id": "openSUSE_Leap"},
                user=user,
                localization=dict(
                    language=p.locale, keyboard=p.keyboard, timezone=p.timezone
                ),
                hostname={"static": p.hostname},
                software=dict(
                    packages=packages,
                    patterns=[
                        p.recipe.environment
                        if p.recipe
                        else "gnome"
                        if p.vdi
                        else "minimal_base"
                    ],
                ),
            ),
            indent=2,
        )
    keys = "".join(f"<listentry>{escape(k)}</listentry>" for k in p.ssh_keys)
    disk = "vda" if p.bus == "virtio" else "sda"
    items = "".join(
        f"<package>{escape(k)}</package>"
        for k in sorted(set(packages) | {"sudo", "openssh"})
    )
    # Offline SLES media can contain multiple products. Do not start SCC registration.
    product = registration = extra = ""
    if p.distribution == "sles":
        product = '<products config:type="list"><product>SLES</product></products>'
        registration = '<suse_register><do_registration config:type="boolean">false</do_registration></suse_register>'
    elif p.version == "tumbleweed":
        # The DVD lacks several desktop patterns and spice-vdagent.
        extra = """<add-on><add_on_others config:type="list"><listentry>
<media_url>https://download.opensuse.org/tumbleweed/repo/oss/</media_url>
<alias>repo-oss</alias><name>openSUSE Tumbleweed OSS</name>
<ask_on_error config:type="boolean">false</ask_on_error>
</listentry></add_on_others></add-on>"""
    pattern = p.recipe.environment if p.recipe else "gnome" if p.vdi else "base"
    return f"""<?xml version="1.0"?>
<profile xmlns="http://www.suse.com/1.0/yast2ns" xmlns:config="http://www.suse.com/1.0/configns">
<general><mode><confirm config:type="boolean">false</confirm></mode></general>
{registration}{extra}
<language><language>{p.locale.split(".")[0]}</language></language>
<keyboard><keymap>{p.keyboard}</keymap></keyboard><timezone><timezone>{p.timezone}</timezone></timezone>
<networking><dns><hostname>{p.hostname}</hostname></dns><keep_install_network config:type="boolean">true</keep_install_network></networking>
<partitioning config:type="list"><drive><device>/dev/{disk}</device><use>all</use><initialize config:type="boolean">true</initialize></drive></partitioning>
<users config:type="list">
<user><username>root</username><user_password>!</user_password><encrypted config:type="boolean">true</encrypted></user>
<user><username>{p.username}</username><fullname>{escape(p.full_name or p.username)}</fullname><user_password>{hashed}</user_password>
<encrypted config:type="boolean">true</encrypted><gid>100</gid><authorized_keys config:type="list">{keys}</authorized_keys></user></users>
<groups config:type="list"><group><groupname>{p.group}</groupname><userlist>{p.username}</userlist></group></groups>
<software>{product}<patterns config:type="list"><pattern>{pattern}</pattern></patterns><packages config:type="list">{items}</packages></software>
<scripts><chroot-scripts config:type="list"><script><chrooted config:type="boolean">true</chrooted>
<source><![CDATA[#!/bin/sh
set -eu
install -d -m 0750 /etc/sudoers.d
printf '%s\\n' 'Defaults:{p.username} !targetpw' '{p.username} ALL=(ALL) ALL' > /etc/sudoers.d/rtd-user
chmod 0440 /etc/sudoers.d/rtd-user
]]></source></script></chroot-scripts>
<post-scripts config:type="list"><script><filename>rtd-ready.sh</filename>
<source><![CDATA[#!/bin/sh
set -eu
id {p.username} >/dev/null
{tools}
touch /etc/rtd-installed
]]></source></script></post-scripts></scripts>
<services-manager><default_target>{"graphical" if p.vdi else "multi-user"}</default_target><services><enable config:type="list"><service>sshd</service><service>qemu-guest-agent</service></enable></services></services-manager>
</profile>"""


def windows(p, secret=None, *, index=None, accepted=False, product_key=""):
    """Windows Setup consumes an auxiliary CD. Encoded credentials are not encryption."""
    password = (
        base64.b64encode((secret + "Password").encode("utf-16le")).decode()
        if secret
        else "[REDACTED]"
    )
    locale = p.locale.split(".")[0].replace("_", "-")
    keyboard = {
        "us": "en-US",
        "gb": "en-GB",
        "de": "de-DE",
        "se": "sv-SE",
        "fr": "fr-FR",
    }.get(p.keyboard, locale)
    zone = {
        "Etc/UTC": "UTC",
        "Europe/Stockholm": "W. Europe Standard Time",
        "Europe/Berlin": "W. Europe Standard Time",
        "Europe/London": "GMT Standard Time",
        "America/New_York": "Eastern Standard Time",
    }.get(p.timezone, "UTC")
    attrs = 'processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS"'
    intl = f"<InputLocale>{keyboard}</InputLocale><SystemLocale>{locale}</SystemLocale><UILanguage>{locale}</UILanguage><UserLocale>{locale}</UserLocale>"
    uefi = p.firmware != "bios"
    partitions = (
        [("EFI", 260), ("MSR", 16), ("Primary", 0)] if uefi else [("Primary", 0)]
    )
    create = ""
    for i, (kind, size) in enumerate(partitions, 1):
        cap = f"<Size>{size}</Size>" if size else "<Extend>true</Extend>"
        create += f'<CreatePartition wcm:action="add"><Order>{i}</Order><Type>{kind}</Type>{cap}</CreatePartition>'
    modify = (
        '<ModifyPartition wcm:action="add"><Order>1</Order><PartitionID>1</PartitionID><Format>FAT32</Format></ModifyPartition>'
        if uefi
        else ""
    )
    active = "" if uefi else "<Active>true</Active>"
    modify += f'<ModifyPartition wcm:action="add"><Order>{2 if uefi else 1}</Order><PartitionID>{len(partitions)}</PartitionID>{active}<Format>NTFS</Format><Letter>C</Letter></ModifyPartition>'
    selection = ""
    if index is not None:
        selection = f'<InstallFrom><MetaData wcm:action="add"><Key>/IMAGE/INDEX</Key><Value>{int(index)}</Value></MetaData></InstallFrom>'
    consent = ""
    if accepted:
        key = ""
        if product_key:
            if not re.fullmatch(r"(?:[A-Za-z0-9]{5}-){4}[A-Za-z0-9]{5}", product_key):
                raise ValueError(
                    "Use a Windows setup key with five groups of five characters."
                )
            key = f"<ProductKey><Key>{product_key}</Key><WillShowUI>OnError</WillShowUI></ProductKey>"
        consent = f"<UserData><AcceptEula>true</AcceptEula>{key}</UserData>"
    agent = ""
    if accepted and index:
        # The answer CD remains attached across the Windows PE reboot.
        agent = rf"""<component name="Microsoft-Windows-Deployment" {attrs}>
<RunSynchronous><RunSynchronousCommand wcm:action="add"><Order>1</Order>
<Path>powershell.exe -NoProfile -NonInteractive -Command "$cd = @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=5' | Where-Object VolumeName -eq 'RTDSETUP'); if ($cd.Count -ne 1) {{ exit 1 }}; &amp; ($cd[0].DeviceID + '\rtd-agent.cmd'); exit $LASTEXITCODE"</Path>
</RunSynchronousCommand></RunSynchronous></component>"""
    admin = ""
    if p.version.startswith("2k") and secret:
        encoded = base64.b64encode(
            (secret + "AdministratorPassword").encode("utf-16le")
        ).decode()
        admin = f"<AdministratorPassword><Value>{encoded}</Value><PlainText>false</PlainText></AdministratorPassword>"
    return f"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
<settings pass="windowsPE"><component name="Microsoft-Windows-International-Core-WinPE" {attrs}><SetupUILanguage><UILanguage>{locale}</UILanguage></SetupUILanguage>{intl}</component>
<component name="Microsoft-Windows-Setup" {attrs}>
{consent}
<DiskConfiguration><WillShowUI>OnError</WillShowUI><Disk wcm:action="add"><DiskID>0</DiskID><WillWipeDisk>true</WillWipeDisk><CreatePartitions>{create}</CreatePartitions><ModifyPartitions>{modify}</ModifyPartitions></Disk></DiskConfiguration>
<ImageInstall><OSImage>{selection}<WillShowUI>OnError</WillShowUI><InstallTo><DiskID>0</DiskID><PartitionID>{len(partitions)}</PartitionID></InstallTo></OSImage></ImageInstall>
</component></settings>
<settings pass="specialize">{agent}<component name="Microsoft-Windows-Shell-Setup" {attrs}><ComputerName>{p.hostname[:15].rstrip("-")}</ComputerName><TimeZone>{zone}</TimeZone></component></settings>
<settings pass="oobeSystem"><component name="Microsoft-Windows-International-Core" {attrs}>{intl}</component>
<component name="Microsoft-Windows-Shell-Setup" {attrs}><UserAccounts>{admin}<LocalAccounts><LocalAccount wcm:action="add">
<Name>{p.username}</Name><DisplayName>{escape(p.full_name or p.username)}</DisplayName><Group>Administrators</Group><Password><Value>{password}</Value><PlainText>false</PlainText></Password>
</LocalAccount></LocalAccounts></UserAccounts><OOBE><HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE><ProtectYourPC>3</ProtectYourPC><HideOnlineAccountScreens>true</HideOnlineAccountScreens></OOBE></component></settings>
</unattend>"""
