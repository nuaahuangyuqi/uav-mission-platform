#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C

config=${WIFI_PROFILES_FILE:-/etc/ump/wifi_profiles.conf}
interval=${CHECK_INTERVAL_SEC:-10}
preempt=${PREEMPT_HIGHER_PRIORITY:-0}
iface=${WIFI_IFACE:-}
once=0
if [[ ${1:-} == --once ]]; then
    once=1
    shift
fi

log() { printf '[%s] %s\n' "$(date '+%F %T %z')" "$*"; }
if [[ $# != 0 || ! $interval =~ ^[1-9][0-9]*$ || ! $preempt =~ ^[01]$ ]]; then
    log '用法：wifi_roam_priority.sh [--once]。轮询间隔须为正整数，抢占开关须为 0 或 1。'
    exit 2
fi
if [[ ! -r $config ]]; then
    log "无法读取 Wi-Fi 配置 $config"
    exit 2
fi
if [[ -z $iface ]]; then
    iface=$(nmcli -t -e no -f DEVICE,TYPE device status | awk -F: '$2 == "wifi" && !seen++ { print $1 }')
fi
if [[ -z $iface ]]; then
    log '未检测到无线网卡，请检查 NetworkManager 或设置 WIFI_IFACE。'
    exit 1
fi

ssids=()
profiles=()
while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}
    [[ -z ${line//[[:space:]]/} || $line =~ ^[[:space:]]*# ]] && continue
    if [[ $line != *'|'* || $line == '|'* ]]; then
        log 'Wi-Fi 配置行须使用 SSID|PASSWORD 格式。'
        exit 2
    fi
    ssid=${line%%|*}
    password=${line#*|}
    profile="ump-roam-$iface-$ssid"
    priority=$((100 - 10 * ${#profiles[@]}))

    security=()
    if [[ -n $password ]]; then
        security=(wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$password")
    fi
    options=(connection.autoconnect yes connection.autoconnect-priority "$priority"
             ipv4.method auto ipv4.may-fail no)
    action=(add type wifi ifname "$iface" con-name "$profile" ssid "$ssid")
    if nmcli connection show id "$profile" >/dev/null 2>&1; then
        previous_security=$(nmcli -g wifi-sec.key-mgmt connection show id "$profile" 2>/dev/null || true)
        if [[ -z $password && -n $previous_security && $previous_security != -- ]]; then
            # Wi-Fi 从 PSK 改为开放网络时重建本脚本自己的配置，清除旧安全设置。
            if ! nmcli connection delete id "$profile" >/dev/null 2>&1; then
                log "重建 Wi-Fi 配置失败：$ssid"
                exit 1
            fi
        else
            action=(modify id "$profile")
        fi
    fi
    # 丢弃 nmcli 原始诊断，避免输入有误时把带密码的参数回显至日志。
    if ! nmcli connection "${action[@]}" "${options[@]}" "${security[@]}" >/dev/null 2>&1; then
        log "配置 Wi-Fi 失败：$ssid，请检查网络类型和密码。"
        continue
    fi
    ssids+=("$ssid")
    profiles+=("$profile")
done < "$config"
unset password security line
if (( ${#ssids[@]} == 0 )); then
    log 'Wi-Fi 配置中没有可用网络。'
    exit 2
fi

has_ipv4() {
    local address
    address=$(nmcli -g IP4.ADDRESS device show "$iface" 2>/dev/null) || return 1
    [[ $address =~ (^|$'\n')[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/ ]] &&
        [[ $address != 169.254.* && $address != 0.0.0.0/* ]]
}

check_wifi() {
    local current visible limit index ssid
    limit=${#profiles[@]}
    current=$(nmcli -e no -g GENERAL.CONNECTION device show "$iface" 2>/dev/null) || current=''
    if [[ -n $current && $current != -- ]] && has_ipv4; then
        [[ $preempt == 0 ]] && return 0
        for index in "${!profiles[@]}"; do
            if [[ ${profiles[index]} == "$current" ]]; then
                limit=$index
                break
            fi
        done
        [[ $limit == 0 ]] && return 0
    fi

    nmcli -w 5 device wifi rescan ifname "$iface" >/dev/null 2>&1 || true
    visible=$(nmcli -w 5 -t -e no -f SSID device wifi list --rescan yes ifname "$iface" 2>/dev/null) || return 1
    for index in "${!profiles[@]}"; do
        # 尝试更高优先级时，只有原连接确实掉线了才尝试原网络及其后续备选。
        if (( index >= limit )) && has_ipv4; then return 0; fi
        ssid=${ssids[index]}
        grep -Fxq -- "$ssid" <<< "$visible" || continue
        log "尝试连接 $ssid"
        if nmcli -w 8 connection up id "${profiles[index]}" ifname "$iface" >/dev/null 2>&1 && has_ipv4; then
            log "已连接 $ssid，获得 IPv4 地址"
            return 0
        fi
        log "连接 $ssid 失败，继续尝试后续网络"
    done
    has_ipv4 && return 0
    log '本轮未连接到可用 Wi-Fi。'
    return 1
}

if [[ $once == 1 ]]; then
    check_wifi
    exit $?
fi
while true; do
    check_wifi || true
    sleep "$interval"
done
