"""Generate guest-native, escaped answer documents without storing installer secrets."""

import base64
import json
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


def suse(p, hashed, packages):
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
                        if p.template_role == "vdi"
                        else "minimal_base"
                    ],
                ),
            ),
            indent=2,
        )
    keys = "".join(f"<listentry>{escape(k)}</listentry>" for k in p.ssh_keys)
    items = "".join(f"<package>{escape(k)}</package>" for k in packages)
    pattern = (
        p.recipe.environment
        if p.recipe
        else "gnome"
        if p.template_role == "vdi"
        else "base"
    )
    return f"""<?xml version="1.0"?>
<profile xmlns="http://www.suse.com/1.0/yast2ns" xmlns:config="http://www.suse.com/1.0/configns">
<general><mode><confirm config:type="boolean">false</confirm></mode></general>
<language><language>{p.locale.split(".")[0]}</language></language>
<keyboard><keymap>{p.keyboard}</keymap></keyboard><timezone><timezone>{p.timezone}</timezone></timezone>
<networking><dns><hostname>{p.hostname}</hostname></dns><keep_install_network config:type="boolean">true</keep_install_network></networking>
<partitioning config:type="list"><drive><use>all</use><initialize config:type="boolean">true</initialize></drive></partitioning>
<users config:type="list"><user><username>{p.username}</username><fullname>{escape(p.full_name or p.username)}</fullname><user_password>{hashed}</user_password>
<encrypted config:type="boolean">true</encrypted><groups>users,{p.group}</groups><authorized_keys config:type="list">{keys}</authorized_keys></user></users>
<software><patterns config:type="list"><pattern>{pattern}</pattern></patterns><packages config:type="list">{items}</packages></software>
<services-manager><services><enable config:type="list"><service>sshd</service><service>qemu-guest-agent</service></enable></services></services-manager>
</profile>"""


def windows(p, secret=None):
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
    return f"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
<settings pass="windowsPE"><component name="Microsoft-Windows-International-Core-WinPE" {attrs}>{intl}</component>
<component name="Microsoft-Windows-Setup" {attrs}>
<DiskConfiguration><Disk wcm:action="add"><DiskID>0</DiskID><WillWipeDisk>true</WillWipeDisk><CreatePartitions>{create}</CreatePartitions><ModifyPartitions>{modify}</ModifyPartitions></Disk></DiskConfiguration>
<ImageInstall><OSImage><InstallTo><DiskID>0</DiskID><PartitionID>{len(partitions)}</PartitionID></InstallTo></OSImage></ImageInstall>
</component></settings>
<settings pass="specialize"><component name="Microsoft-Windows-Shell-Setup" {attrs}><ComputerName>{p.hostname[:15].rstrip('-')}</ComputerName><TimeZone>{zone}</TimeZone></component></settings>
<settings pass="oobeSystem"><component name="Microsoft-Windows-International-Core" {attrs}>{intl}</component>
<component name="Microsoft-Windows-Shell-Setup" {attrs}><UserAccounts><LocalAccounts><LocalAccount wcm:action="add">
<Name>{p.username}</Name><DisplayName>{escape(p.full_name or p.username)}</DisplayName><Group>Administrators</Group><Password><Value>{password}</Value><PlainText>false</PlainText></Password>
</LocalAccount></LocalAccounts></UserAccounts><OOBE><HideOnlineAccountScreens>true</HideOnlineAccountScreens></OOBE></component></settings>
</unattend>"""
