# GNOME usability plan for RTD Virtualization Workstation

**Goal:** A first-time user can find or create a machine, open its console and understand what is happening without knowing libvirt terminology. An experienced operator can switch among hosts and consoles without losing context or control.

**0.2.0 implementation:** The GTK 3 redesign covers all four work areas. See [the new overview](images/desktop.png), [VM workspace](images/machine.png), [setup](images/new-machine.png) and [verification record](TESTING.md). Checkmarks indicate implementation, not user acceptance. Libvirt remains authoritative for permission errors; a full ACL preflight, live console requalification, screen-reader testing and the user study are outstanding.

**Scope:** Keep the workstation’s multi-VM tabs, detachable consoles, profiles, automation, keyboard access and persistent tasks. Preserve the CLI and profile format. Start with the existing GTK 3 application; a toolkit migration is not a prerequisite.

## Original usability issues (0.1.0)

The [overview](images/overview.png) shows a full power toolbar before a VM is open. The [console](images/remote-console.png) competes for space with two rows of tabs, the inventory and the task table. More importantly, in [desktop.py](../rtd_vw/desktop.py), selecting an inventory row can change the toolbar target without changing the visible tab. The inventory also expands every branch on refresh. In [wizard.py](../rtd_vw/wizard.py), six navigation and action buttons compete for attention, and the final review leads with configuration syntax.

**Design rule:** The active work area owns the commands. A user should always be able to answer “Which machine? On which host? What will this button do?”

## 1. Make selecting and controlling a VM predictable — first release

- [x] Give the active workspace a single target: host alias plus domain UUID. Resolve the name for display. If the domain disappears or a different UUID takes its name, show **Machine unavailable** rather than retargeting a command.
- [x] A single click or Enter opens or focuses a VM. Arrow keys move focus without opening a trail of tabs. Switching tabs updates the sidebar and header. A right-click menu acts only on its named row; global actions always follow the visible workspace.
- [ ] Use the same state and permission checks for header actions, menus, shortcuts and context menus. Recheck the target before dispatch. Preserve focus, scroll, search and collapsed branches during refresh.
- [x] Always show the machine name, host and state together. Use a single prominent action: **Start** when stopped, **Resume** when paused, **Open Console** when running outside the console. In the console, prioritize **Full Screen** and the keyboard-release hint.
- [x] Put shutdown and restart in a power menu. Separate **Force Power Off**, **Reset** and **Remove Definition** from routine actions. Use explicit confirmation verbs, not OK. Example: “Force Power Off ‘build-01’ on ‘lab’?” followed by “Unsaved work will be lost.” Buttons: **Cancel** and **Force Power Off**. Keep script trust separate from deployment approval.

**Pass when:** With identically named VMs on two hosts, exercise selection, tab switching, filtering, refresh and disconnection. Assert the displayed host and UUID match every dispatched action. An offline, stale or mismatched target must not receive a command. Test destructive paths with recording test doubles, not real machines.

## 2. Give the console more room — second release

Replace the fixed menu bar and icon strip with a contextual header. Keep **New Virtual Machine** and **Add Host** in the overview, VM actions on VM pages, and application preferences, shortcuts and help in the primary menu. Map every existing command to its new location before removing an old entry.

|Area|Proposed behavior|
|---|---|
|Inventory|Search above the list. Show favorites and hosts with machine names and text states. Put networks, pools and templates on the host page. Hide empty groups and allow the sidebar to collapse.|
|Overview|When empty, explain how to create a VM or connect a host. When populated, show recent machines and active work before host statistics. If the connection failed, show **Retry** and **Connection Details**, not a misleading empty inventory.|
|VM workspace|Keep reorderable tabs for independent machines. Replace the nine inner tabs with **Overview**, **Console** and **Snapshots**. Put performance and notes on Overview, serial access in Console, hardware under Settings, and provisioning history and logs under Activity.|
|Activity|Show a compact task indicator and the current deployment stage. Open details on demand; allow operators to pin the full table. Keep failures visible until acknowledged. Show a percentage only when the underlying operation provides a total.|

**Pass when:** From the inventory, a running guest is visible in at most two activations. A user can close a tab without stopping its VM, recover a hidden panel, find a failed deployment and return to the same console. No command is available only through a right-click.

## 3. Guide the first deployment — third release

Use a sequential flow with **Back**, **Next** and a final **Create Virtual Machine** action. Keep Cancel available. Show progress as “Step 2 of 4,” not as freely competing settings tabs. Let a saved profile prefill the same flow and jump to review once validated.

1. **Machine:** Select a connected host, an OS and a release, then name the VM. Offer Ubuntu Server 24.04 and Debian 13 as tested choices, linked to the exact [tested media and conditions](SUPPORTED_OPERATING_SYSTEMS.md). Clearly distinguish unverified providers. Offer verified downloads by default and a file chooser or target cache as alternatives.
2. **Resources:** Show processors, memory and disk with units. Populate storage and network choices from the host. Explain user networking for an unprivileged session. Put CPU topology, disk bus, firmware, TPM and device models under **Advanced**. Never overwrite manual choices silently when the OS changes.
3. **Account & Setup:** Ask for a username and password or saved credential, not a keyring URI. Keep localization, packages and automation optional. Show script order, source and execution account before trust is granted.
4. **Review:** Present plain-language rows with **Edit** links: target, installer, resources, network, account, scripts and snapshot. Offer **Save as Profile** and **View Redacted Configuration** as secondary actions. Move **Run Scripts Again** to an existing VM’s automation page, outside creation.

Validate on each step. Put the reason and remedy beside the field and focus the first error. Example: “No active storage pool on lab. Choose another host or open Storage.” Retain entries after an error; if submission fails, keep the draft available. On acceptance open the VM workspace or its pending deployment and show the actual stage.

**Pass when:** A first-time tester can create an Ubuntu guest without typing a storage pool, network identifier, keyring reference or YAML. Test missing keyring, inactive pool, duplicate name, changed script and interrupted SSH. Confirm no duplicate submission or loss of entered settings.

## 4. Make advanced work approachable — fourth release

- [x] Replace operation/resource dropdowns with host-specific storage and network lists. Show state, capacity or subnet, and actions on the relevant item. Use explicit on/off controls for autostart.
- [x] Show readable hardware summaries and grouped forms for common edits. Explain which changes require shutdown. Keep XML editing, validation and rollback available under **Advanced**.
- [ ] Translate service errors into a short explanation, a recovery action and expandable technical details. Distinguish “cannot reach host” from “installation failed.” Never offer blind retry when submission status is unknown.

**Pass when:** A tester can inspect a disk, identify a disconnected network, change memory on a stopped guest and recover from a failed connection without reading XML or a traceback.

## Accessibility and verification in every release

Use system typography, spacing, symbolic icons and semantic colors. Keep RTD branding in the application icon and restrained accents rather than a fixed dark sidebar. Label icon buttons for assistive technology; pair status colors with text. Support keyboard navigation and visible focus. Reserve workstation shortcuts only outside guest capture and make the release shortcut discoverable.

Test at 1024 × 600 and a larger desktop size, with large text, light, dark and high-contrast settings. Collapse secondary panels before clipping controls. Check keyboard-only use and Orca announcements for selected VM, validation errors and task transitions. Verify both embedded SPICE and VNC, including detach, reconnect and focus return.

Before changes, record completion, time, wrong turns and requests for help on the same tasks: open a guest, create one, find a failed task, switch between similar VMs, and shut down the intended guest. Repeat with new and experienced users. Proposed release targets: zero wrong-target actions, no unreachable controls, and at least four of five first-time testers completing the standard creation flow unaided. Measure interaction time separately from downloading and installing. These are targets, not observed results.

## Engineering sequence and GNOME references

- First change: isolate action targeting and refresh behavior in [desktop.py](../rtd_vw/desktop.py) and [services.py](../rtd_vw/services.py); add regression tests in [tests/](../tests/). Then simplify the shell using GTK 3 header bars, stacks, list rows and revealers.
- Next change: separate the draft model and validation from [wizard.py](../rtd_vw/wizard.py), reuse [profile.py](../rtd_vw/profile.py), and expose field errors rather than raw exceptions. Reuse those patterns in [hardware.py](../rtd_vw/hardware.py).
- Evaluate GTK 4/libadwaita separately. Require a working SPICE, VNC and terminal prototype with keyboard capture, resizing and detach before committing to a port. Do not trade working consoles for styling.

The GNOME HIG informs the direction; the proposed workflows, priorities and acceptance targets are specific to RTD.

- [Design principles](https://developer.gnome.org/hig/principles.html) and [header bars](https://developer.gnome.org/hig/patterns/containers/header-bars.html)
- [Sidebars](https://developer.gnome.org/hig/patterns/nav/sidebars.html), [tabs](https://developer.gnome.org/hig/patterns/nav/tabs.html) and [view switchers](https://developer.gnome.org/hig/patterns/nav/view-switchers.html)
- [Boxed lists](https://developer.gnome.org/hig/patterns/containers/boxed-lists.html), [text fields](https://developer.gnome.org/hig/patterns/controls/text-fields.html) and [dialogs](https://developer.gnome.org/hig/patterns/feedback/dialogs.html)
- [Placeholder pages](https://developer.gnome.org/hig/patterns/feedback/placeholders.html), [banners](https://developer.gnome.org/hig/patterns/feedback/banners.html) and [progress bars](https://developer.gnome.org/hig/patterns/feedback/progress-bars.html)
- [Keyboard](https://developer.gnome.org/hig/guidelines/keyboard.html), [accessibility](https://developer.gnome.org/hig/guidelines/accessibility.html) and [adaptive layouts](https://developer.gnome.org/hig/guidelines/adaptive.html)

## 0.4.0 workflow update

The [overview](images/desktop.png) now places Deploy Template next to New Virtual Machine, distinguishes host and guest types visually and groups templates separately. The [console](images/console.png) uses one bottom bar. Global [defaults](images/preferences.png) and [sizes](images/sizes.png) live in Preferences. [Creation](images/new-machine.png) skips account entry for interactive boot and custom answers. [Hardware](images/resources.png) is editable before creation. See the [walkthrough](README.md#create-and-deploy-templates).
