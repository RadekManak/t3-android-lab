"""Work that outlives the command that started it: emulator tunnels and the reconnect timer.

Linux uses systemd user units. Windows uses a hidden SSH process and a scheduled task.
"""
from pathlib import Path
import subprocess
import sys

import lab

TIMER = 't3-android-devices'


def systemctl(*args, capture=False):
    return lab.run('systemctl', '--user', *args, capture=capture)


def unit_quote(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%') + '"'


def powershell(script):
    return lab.run('powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command',
                   "$ErrorActionPreference = 'Stop'; " + script, capture=True)


def powershell_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def tunnel_unit(sandbox):
    return f't3-android-emulator-{sandbox}.service'


def start_tunnel(sandbox, command):
    if lab.WINDOWS:
        options = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
        hidden = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            # Terminals and agents can end every process in their job when they close.
            subprocess.Popen(command, creationflags=hidden | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
        except PermissionError:
            # This job keeps its children, so let the Windows management service start the tunnel outside it.
            powershell('$startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }; '
                       '$result = Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{ '
                       f'CommandLine = {powershell_quote(subprocess.list2cmdline(command))}; ProcessStartupInformation = $startup }}; '
                       'if ($result.ReturnValue) { throw "Windows could not start the tunnel: $($result.ReturnValue)" }')
        return
    # The start limit ends retries against a sandbox that has stopped.
    lab.run('systemd-run', '--user', '--quiet', '--collect', f'--unit={tunnel_unit(sandbox)}',
            '-p', 'Restart=on-failure', '-p', 'RestartSec=3',
            '-p', 'StartLimitIntervalSec=120', '-p', 'StartLimitBurst=5', *command, capture=True)


def stop_tunnel(sandbox):
    if lab.WINDOWS:
        # Found by its sandbox ID and forward, so a reused process ID or your own SSH session is never stopped.
        powershell(f"Get-CimInstance Win32_Process -Filter \"Name = 'ssh.exe'\" | "
                   f"Where-Object {{ $_.CommandLine -like {powershell_quote(f'* -N -L * {sandbox}.hvn*')} }} | "
                   "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
        return
    subprocess.run(['systemctl', '--user', 'stop', tunnel_unit(sandbox)], capture_output=True)


def install_timer():
    entry = lab.ROOT / 'bin/t3-android-lab'
    if lab.WINDOWS:
        # conhost --headless keeps a console window from appearing at every run. It hides failures, so keep a log.
        lab.STATE.mkdir(parents=True, exist_ok=True)
        log = lab.STATE / 'reconnect.log'
        arguments = f'--headless cmd /s /c ""{sys.executable}" "{entry}" device keep-alive > "{log}" 2>&1"'
        powershell(f"$action = New-ScheduledTaskAction -Execute conhost.exe -Argument {powershell_quote(arguments)}; "
                   '$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1); '
                   '$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries '
                   '-StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10); '
                   f'Register-ScheduledTask -TaskName {TIMER} -Action $action -Trigger $trigger -Settings $settings '
                   "-Description 'Reconnect managed Android devices on saved ADB ports' -Force | Out-Null; "
                   f'Start-ScheduledTask -TaskName {TIMER}')
        return {'installed': f'{TIMER} scheduled task', 'on_demand_excluded': True}
    units = Path.home() / '.config/systemd/user'
    units.mkdir(parents=True, exist_ok=True)
    (units / f'{TIMER}.service').write_text(f'''[Unit]
Description=Reconnect managed Android devices on saved ADB ports

[Service]
Type=oneshot
ExecStart={unit_quote(entry)} device keep-alive
''')
    (units / f'{TIMER}.timer').write_text('''[Unit]
Description=Maintain managed Android device connections

[Timer]
OnStartupSec=30s
OnUnitInactiveSec=30s
AccuracySec=5s

[Install]
WantedBy=timers.target
''')
    systemctl('daemon-reload')
    systemctl('enable', '--now', f'{TIMER}.timer')
    return {'installed': f'{TIMER}.timer', 'on_demand_excluded': True}


def stop_timer():
    if lab.WINDOWS:
        powershell(f'Get-ScheduledTask -TaskName {TIMER} -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false')
        return {'stopped': f'{TIMER} scheduled task'}
    systemctl('disable', '--now', f'{TIMER}.timer')
    systemctl('stop', f'{TIMER}.service')
    return {'stopped': f'{TIMER}.timer'}
