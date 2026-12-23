#!/usr/bin/env bash
# Sourced by install.sh. Report actual phase boundaries in one read-only
# checklist. A missing display or closed viewer must never stop installation.

progress_title='RTD Virtualization Workstation · Installer'
progress_steps=('Check system' 'Install packages' 'Verify runtime' 'Copy workstation' 'Register desktop menu')
if [[ -n ${DESTDIR:-} ]]; then
    progress_steps=('Check staging path' 'Copy workstation' 'Register desktop menu')
fi
progress_ui=
progress_pid=
progress_phase=
progress_log=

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
    local -a desktop=()
    [[ -n ${DISPLAY:-}${WAYLAND_DISPLAY:-} ]] && command -v zenity >/dev/null || return 1
    if (( EUID == 0 )) && [[ ${SUDO_UID:-0} != 0 ]]; then
        [[ $SUDO_UID =~ ^[0-9]+$ && ${SUDO_GID:-} =~ ^[0-9]+$ ]] || return 1
        command -v setpriv >/dev/null || return 1
        desktop=(setpriv --reuid="$SUDO_UID" --regid="$SUDO_GID" --init-groups --reset-env
            env "XDG_RUNTIME_DIR=/run/user/$SUDO_UID" "LANG=${LANG:-C.UTF-8}"
            ${DISPLAY+"DISPLAY=$DISPLAY"} ${WAYLAND_DISPLAY+"WAYLAND_DISPLAY=$WAYLAND_DISPLAY"}
            ${XAUTHORITY+"XAUTHORITY=$XAUTHORITY"})
    fi
    exec {progress_fd}> >(exec "${desktop[@]}" zenity --progress --title="$progress_title" \
        --width=420 --no-cancel --auto-close --percentage=0 --text="Preparing installation…" \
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
        printf '# <b>%s</b>\\n%s\n%d\n' "$heading" "$checklist" "$percent"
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
