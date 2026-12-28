"""Present sandbox results without querying services or changing their data."""
import time

from text import fields


def expiry(value):
    until = time.strftime('%H:%M', time.localtime(value['expires_at']))
    return f'until {until} ({value["expires_in_minutes"]} min left)'


def render(key, value):
    if key == 'sandbox status':
        session = value['session']
        reservation = f'{session["owner"]} for {session["worktree"]}, {expiry(session)}' if session else 'none (phone is free)'
        phone = (f'{value["device"]} at {value["serial"] or "port not saved"} (from devices.local.json; not probed)'
                 if value.get('device') else f'{value["serial"]} (from config.local.json; not probed)')
        lines = [f'Reservation: {reservation}',
                 f'Sandbox phone: {phone}',
                 f'Ports: Metro {value["metro_port"]}, backend {value["backend_port"]}',
                 f'Container: {value["container"]}',
                 'Services: ' + ', '.join(f'{name} {state}' for name, state in value['services'].items())]
        if not session:
            lines.append('Next: t3-android-lab sandbox prepare <worktree> --owner <thread-id>')
        return '\n'.join(lines)
    if key == 'sandbox connect':
        return f'Connected sandbox phone at {value["connected"]}.\nReverse ports: ' + ', '.join(map(str, value['reverse_ports']))
    if key == 'sandbox release':
        return 'Nothing to release.' if value.get('already_released') else f'Released reservation for {value["owner"]}; Metro stopped.'
    if key == 'sandbox extend':
        return f'Reservation for {value["owner"]}: {expiry(value)}.'
    return '\n'.join(fields(value))
