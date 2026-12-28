#!/usr/bin/env bash
# Sourced by install.sh. Report actual phase boundaries in one read-only
# checklist. A missing display or closed viewer must never stop installation.

progress_title='RTD Virtualization Workstation · Installer'
progress_steps=('Check system' 'Install packages' 'Verify runtime' 'Copy workstation' 'Register desktop menu')
if [[ ${1:-} == --repair ]]; then
    progress_steps=('Check system' 'Install packages' 'Verify runtime')
elif [[ -n ${DESTDIR:-} ]]; then
    progress_steps=('Check staging path' 'Copy workstation' 'Register desktop menu')
fi
progress_ui=
progress_pid=
progress_phase=
progress_log=
progress_theme=
progress_markup=false

# Give this one Zenity process a private GTK stylesheet. Neither the user's
# GTK settings nor the installer's environment should be changed.
prepare_zenity_theme() {
    local assets=${BASH_SOURCE[0]%/*} gtk=$1
    [[ -r $assets/installer.css && -r $assets/../doc/images/installer.svg ]] || return 1
    progress_theme=$(mktemp -d -- "${TMPDIR:-/tmp}/rtd-zenity.XXXXXXXX") || return 1
    install -m 644 "$assets/../doc/images/installer.svg" "$progress_theme/sidebar.svg" || return 1
    install -Dm 644 "$assets/installer.css" "$progress_theme/$gtk/gtk.css" || return 1
    if [[ $gtk == gtk-4.0 ]]; then
        # GTK 3 doesn't understand Adwaita's border-spacing property.
        printf '\n.message-area { border-spacing: 0; }\n' >> "$progress_theme/$gtk/gtk.css" || return 1
    fi
    if (( EUID == 0 )) && [[ ${SUDO_UID:-0} != 0 ]]; then
        # Only the two public assets are here. The desktop user needs read
        # access, but must not be able to replace files in a root-owned tree.
        chmod 755 "$progress_theme" "$progress_theme/$gtk" || return 1
    fi
}

# A stale display, rejected GTK connection or invalid terminal can fail just
# after exec. Check before starting the potentially long package transaction.
viewer_started() {
    progress_pid=$!
    sleep 0.1
    if ! kill -0 "$progress_pid" 2>/dev/null; then
        stop_viewer
        return 1
    fi
}

# Don't run GTK as root against the invoking user's display under sudo.
start_zenity_progress() {
    local -a desktop=() theme=()
    local version gtk width=420
    [[ -n ${DISPLAY:-}${WAYLAND_DISPLAY:-} ]] && command -v zenity >/dev/null || return 1
    if (( EUID == 0 )) && [[ ${SUDO_UID:-0} != 0 ]]; then
        [[ $SUDO_UID =~ ^[0-9]+$ && ${SUDO_GID:-} =~ ^[0-9]+$ ]] || return 1
        command -v setpriv >/dev/null || return 1
        desktop=(setpriv --reuid="$SUDO_UID" --regid="$SUDO_GID" --init-groups --reset-env
            env "XDG_RUNTIME_DIR=/run/user/$SUDO_UID" "LANG=${LANG:-C.UTF-8}"
            ${DISPLAY+"DISPLAY=$DISPLAY"} ${WAYLAND_DISPLAY+"WAYLAND_DISPLAY=$WAYLAND_DISPLAY"}
            ${XAUTHORITY+"XAUTHORITY=$XAUTHORITY"})
    fi
    version=$(timeout 3 "${desktop[@]}" zenity --version </dev/null 2>/dev/null) || version=
    case $version in
        3.*) gtk="gtk-3.0" ;;
        4.*) gtk="gtk-4.0"; progress_markup=true ;;
        *) gtk= ;;
    esac
    if [[ -n $gtk ]] && prepare_zenity_theme "$gtk"; then
        theme=(env "XDG_CONFIG_HOME=$progress_theme")
        width=360
    fi
    exec {progress_fd}> >(exec "${desktop[@]}" "${theme[@]}" zenity --progress --title="$progress_title" \
        --width="$width" --no-cancel --auto-close --percentage=0 --text="Preparing installation…" \
        >/dev/null 2>&1)
    viewer_started || return 1
    progress_ui=zenity
}

start_terminal_progress() {
    progress_ui=
    [[ -t 2 && -n ${TERM:-} && $TERM != dumb ]] && command -v dialog >/dev/null || return 0
    exec {progress_fd}> >(exec dialog --keep-tite --title "$progress_title" --gauge '' 12 56 0 >&2)
    viewer_started || return 0
    progress_ui=dialog
    # Buffer scrolling output, but keep stderr prompts visible. Replay the log
    # when curses restores the screen so failure details don't disappear.
    if progress_log=$(mktemp); then
        exec {progress_stdout}>&1 {progress_stderr}>&2
        if [[ -t 1 ]]; then exec >>"$progress_log"; fi
        exec 2> >(exec tee -a "$progress_log" >&"$progress_stderr")
        progress_tee=$!
    fi
}

stop_viewer() {
    if [[ -n $progress_log ]]; then
        exec 1>&"$progress_stdout" 2>&"$progress_stderr" {progress_stdout}>&- {progress_stderr}>&-
        wait "$progress_tee" || :
    fi
    if [[ -n $progress_pid ]]; then
        exec {progress_fd}>&-
        wait "$progress_pid" || :
        progress_pid=
    fi
    if [[ -n $progress_theme ]]; then
        rm -r -- "$progress_theme" || :
        progress_theme=
    fi
    if [[ -n $progress_log ]]; then
        cat -- "$progress_log" >&2 || :
        rm -f -- "$progress_log" || :
        progress_log=
    fi
}

finish_progress() {
    stop_viewer
    if (( $1 != 0 )); then
        printf 'Installation failed during: %s (exit %s).\n' "$progress_phase" "$1" >&2
    fi
}

# Zenity consumes one escaped label per line. Dialog's XXX blocks replace
# both the gauge percentage and prompt without reopening the terminal.
progress_frame() {
    local index=$1 percent=$2 n mark checklist='' heading checked='[x]' pending='[ ]'
    heading="Step $((index+1)) of ${#progress_steps[@]}: $progress_phase"
    if (( percent == 100 )); then heading='Installation complete'; fi
    if [[ $progress_ui == zenity ]]; then checked='☑'; pending='☐'; fi
    for n in "${!progress_steps[@]}"; do
        if (( n < index )); then mark=$checked; else mark=$pending; fi
        checklist+="\\n$mark  ${progress_steps[n]}"
    done
    if [[ $progress_ui == zenity ]]; then
        if [[ $progress_markup == true ]]; then heading="<b>$heading</b>"; fi
        printf '# %s\\n%s\\n\\nOverall progress: %d%%\n%d\n' "$heading" "$checklist" "$percent" "$percent"
    else
        printf 'XXX\n%d\n%s\\n%s\nXXX\n' "$percent" "$heading" "$checklist"
    fi
}

install_progress() {
    local index=$1 n remaining='' bar='' percent
    if [[ -n ${DESTDIR:-} ]] && (( index >= 3 )); then index=$((index - 2)); fi
    progress_phase=${progress_steps[index]:-Complete}
    percent=$((100 * index / ${#progress_steps[@]}))
    if (( index == 0 )); then
        start_zenity_progress || start_terminal_progress
    fi
    while [[ -n $progress_pid ]]; do
        # A subshell contains SIGPIPE if the viewer quits between two phases.
        if (progress_frame "$index" "$percent" >&"$progress_fd") 2>/dev/null; then
            return 0
        fi
        stop_viewer
        if [[ $progress_ui == zenity ]]; then
            start_terminal_progress
        else
            progress_ui=
        fi
    done
    if [[ $progress_ui != text ]]; then
        printf '\n  RTD Virtualization Workstation  |  Installer\n  --------------------------------------------\n'
        progress_ui=text
    fi
    for ((n=0; n<25; n++)); do
        if (( n * 4 < percent )); then bar+='#'; else bar+='-'; fi
    done
    for ((n=index+1; n<${#progress_steps[@]}; n++)); do
        remaining+="${remaining:+ → }${progress_steps[n]}"
    done
    if (( percent < 100 )); then remaining+="${remaining:+ → }Complete"; fi
    printf '\n  [%s] %3d%%  %s\n' "$bar" "$percent" "$progress_phase"
    if [[ -n $remaining ]]; then printf '  Remaining: %s\n' "$remaining"; fi
}
